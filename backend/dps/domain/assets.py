"""Asset identity, versions, change detection, scanning and dbt ingestion."""

import hashlib
import json
import logging
import re
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from dps.adapters.artifacts import SAFE_NAME, make_store
from dps.adapters.sources import FoundAsset, connect
from dps.core.access import SYSTEM, audit, notify
from dps.core.db import utcnow
from dps.core.jobs import PermanentError, enqueue
from dps.core.models import (
    Asset,
    AssetOrigin,
    AssetVersion,
    CatalogMapping,
    ChangeEvent,
    DbtArtifactRun,
    DbtProject,
    LineageEdge,
    ProductAsset,
    ProductVersion,
    Source,
    SourceScan,
)
from dps.core.settings import Settings
from dps.domain.dbt import DbtFormatError, parse

log = logging.getLogger("dps.assets")
LIVE, MAPPED, DBT = 3, 2, 1
BREAKING, POTENTIAL, SAFE = "BREAKING", "POTENTIAL", "NON_BREAKING"
_WIDER = [("tinyint", "smallint", "integer", "bigint"), ("real", "double")]


def structure_hash(structure: dict) -> str:
    return hashlib.sha256(json.dumps(structure, sort_keys=True).encode()).hexdigest()


def type_change(old: str, new: str) -> str:
    """A wider type is potentially breaking; anything else is breaking."""
    for family in _WIDER:
        if old in family and new in family:
            return POTENTIAL if family.index(new) > family.index(old) else BREAKING
    pattern = re.compile(r"(\w[\w ]*?)(?:\((\d+)(?:,\s*(\d+))?\))?")
    a, b = pattern.fullmatch(old), pattern.fullmatch(new)
    if a and b and a[1] == b[1] and a[2]:
        if not b[2]:
            return POTENTIAL
        scale_old, scale_new = int(a[3] or 0), int(b[3] or 0)
        whole_ok = int(b[2]) - scale_new >= int(a[2]) - scale_old
        return POTENTIAL if whole_ok and scale_new >= scale_old else BREAKING
    return BREAKING


def compare(old: dict, new: dict) -> list[tuple[str, str, str | None, str]]:
    """Returns (kind, severity, column, detail) for each difference."""
    changes = []
    before = {c["name"]: c for c in old["columns"]}
    after = {c["name"]: c for c in new["columns"]}
    for name in before.keys() - after.keys():
        changes.append(("COLUMN_REMOVED", BREAKING, name, f"Column {name} was removed."))
    for name in after.keys() - before.keys():
        changes.append(("COLUMN_ADDED", SAFE, name, f"Column {name} was added."))
    for name in before.keys() & after.keys():
        a, b = before[name], after[name]
        if a["type"] != b["type"] and "unknown" not in (a["type"], b["type"]):
            changes.append(
                ("TYPE_CHANGED", type_change(a["type"], b["type"]), name, f"{a['type']} became {b['type']}.")
            )
        if a.get("nullable") is False and b.get("nullable") is True:
            changes.append(("NULLABLE", POTENTIAL, name, f"Column {name} can now be empty."))
        if (a.get("comment") or "") != (b.get("comment") or ""):
            changes.append(("DESCRIPTION", SAFE, name, f"The source description of {name} changed."))
    if old.get("object_type") != new.get("object_type"):
        changes.append(("OBJECT_TYPE", POTENTIAL, None, f"{old.get('object_type')} became {new.get('object_type')}."))
    if old.get("view_sql") and new.get("view_sql") and old["view_sql"] != new["view_sql"]:
        changes.append(("SQL_CHANGED", POTENTIAL, None, "The view SQL changed."))
    return sorted(changes, key=lambda c: (c[0], c[2] or ""))


def record_changes(s: Session, asset: Asset, changes: list) -> None:
    for kind, severity, column, detail in changes:
        s.add(ChangeEvent(asset_id=asset.id, kind=kind, severity=severity, column_name=column, detail=detail))
    serious = [c for c in changes if c[1] != SAFE]
    if not serious:
        return
    live = s.scalars(
        select(ProductVersion)
        .join(ProductAsset, ProductAsset.product_version_id == ProductVersion.id)
        .where(ProductAsset.asset_id == asset.id, ProductVersion.status == "PUBLISHED")
    )
    for product in live:
        c = product.content
        people = [c.get("business_owner"), c.get("technical_owner"), product.product.created_by]
        message = f"{asset.object_name} changed and is used by {product.content['name']}: {serious[0][3]}"
        notify(s, people, message, "/data-products/changes")


def canonical(s: Session, source: Source, catalog: str, schema: str, name: str) -> tuple[Source, str, str, str, bool]:
    """One physical object has one location, even when Trino shows a PostgreSQL table."""
    if source.kind == "trino":
        catalog, schema, name = catalog.lower(), schema.lower(), name.lower()
        mapping = s.scalar(
            select(CatalogMapping).where(CatalogMapping.trino_source_id == source.id, CatalogMapping.catalog == catalog)
        )
        if mapping:
            real = s.get(Source, mapping.postgres_source_id)
            return real, real.database, schema, name, True
    return source, catalog, schema, name, False


def upsert(s: Session, source: Source, found: FoundAsset, kind: str, ref: str, authority: int, details: dict) -> Asset:
    real, catalog, schema, name, mapped = canonical(s, source, found.catalog, found.schema, found.name)
    if mapped and authority == LIVE:
        authority = MAPPED
    where = (
        (Asset.source_id == real.id)
        & (Asset.catalog == catalog)
        & (Asset.schema_name == schema)
        & (Asset.object_name == name)
    )
    asset = s.scalar(select(Asset).where(where).with_for_update())
    if not asset:
        asset = Asset(source_id=real.id, catalog=catalog, schema_name=schema, object_name=name)
        asset.object_type = found.object_type
        asset.column_docs, asset.tags = {}, []
        s.add(asset)
        s.flush()
    if asset.state == "MISSING":
        asset.state = "REGISTERED"

    origin = s.scalar(
        select(AssetOrigin).where(AssetOrigin.asset_id == asset.id, AssetOrigin.kind == kind, AssetOrigin.ref == ref)
    )
    changes = []
    if origin:
        old_sql, new_sql = origin.details.get("sql_hash"), details.get("sql_hash")
        if old_sql and new_sql and old_sql != new_sql:
            changes.append(("SQL_CHANGED", POTENTIAL, None, "The dbt model SQL changed."))
        origin.details, origin.last_seen_at = details, utcnow()
    else:
        s.add(AssetOrigin(asset_id=asset.id, kind=kind, ref=ref, details=details))

    latest = s.scalar(
        select(AssetVersion).where(AssetVersion.asset_id == asset.id).order_by(AssetVersion.number.desc()).limit(1)
    )
    structure = {
        "object_type": found.object_type,
        "columns": found.columns,
        "comment": found.comment,
        "keys": found.keys,
        "view_sql": found.view_sql,
    }
    digest = structure_hash(structure)
    # A weaker observation never replaces a stronger one: dbt files do not override the live table.
    if not latest or (authority >= latest.authority and digest != latest.structure_hash):
        # Types are written differently by each kind of source, so only like is compared with like.
        if latest and latest.authority == authority:
            changes += compare(latest.structure, structure)
        elif latest:
            names = [{**c, "type": "unknown", "comment": None, "nullable": None} for c in latest.structure["columns"]]
            changes += compare({"columns": names}, {"columns": [{**c, "comment": None} for c in found.columns]})
        asset.version = (latest.number if latest else 0) + 1
        s.add(
            AssetVersion(
                asset_id=asset.id,
                number=asset.version,
                authority=authority,
                structure=structure,
                structure_hash=digest,
            )
        )
        asset.object_type = found.object_type
        asset.search_text = " ".join([found.comment or "", *(c["name"] for c in found.columns)])
    record_changes(s, asset, changes)
    return asset


def current_structure(s: Session, asset_id: str) -> dict:
    found = s.scalar(
        select(AssetVersion.structure)
        .where(AssetVersion.asset_id == asset_id)
        .order_by(AssetVersion.number.desc())
        .limit(1)
    )
    return found or {"columns": [], "keys": {"state": "unknown"}, "comment": None, "view_sql": None}


# ------------------------------------------------------------------ scanning
def scan_source(sessions: sessionmaker[Session], settings: Settings, source_id: str) -> dict:
    with sessions() as s, s.begin():
        source = s.get(Source, source_id)
        if not source:
            raise PermanentError("The source no longer exists.")
        scopes = [(x.catalog, x.schema_name) for x in source.scopes]
        scan = SourceScan(source_id=source_id, status="RUNNING")
        s.add(scan)
    counts, errors = {"found": 0, "missing": 0}, []
    for catalog, schema in scopes:
        # A failed scope is reported, and its assets are not treated as missing.
        try:
            found = connect(source, settings).scan(catalog, schema)
        except Exception as exc:
            log.warning("scan of %s failed: %s", source.key, type(exc).__name__)
            errors.append(f"{catalog}.{schema}: {exc if isinstance(exc, PermanentError) else type(exc).__name__}")
            continue
        with sessions() as s, s.begin():
            src = s.get(Source, source_id)
            seen = set()
            for item in sorted(found, key=lambda f: f.name):
                ref = f"{src.key}:{item.catalog}.{item.schema}.{item.name}"
                seen.add(upsert(s, src, item, "SCAN", ref, LIVE, {"source": src.key}).id)
            counts["found"] += len(seen)
            prefix = f"{src.key}:{catalog}.{schema}."
            gone = select(AssetOrigin).where(
                AssetOrigin.kind == "SCAN", AssetOrigin.ref.startswith(prefix, autoescape=True)
            )
            for origin in s.scalars(gone).all():
                if origin.asset_id in seen:
                    continue
                asset = s.get(Asset, origin.asset_id)
                s.delete(origin)
                s.flush()
                others = select(AssetOrigin.id).where(AssetOrigin.asset_id == asset.id, AssetOrigin.kind == "SCAN")
                if s.scalar(others.limit(1)) or asset.state in ("MISSING", "RETIRED"):
                    continue
                asset.state = "MISSING"
                counts["missing"] += 1
                record_changes(
                    s, asset, [("MISSING", BREAKING, None, f"{asset.object_name} is no longer in the source.")]
                )
    with sessions() as s, s.begin():
        row = s.get(SourceScan, scan.id)
        row.status = "FAILED" if errors and not counts["found"] else "PARTIAL" if errors else "DONE"
        row.counts, row.error, row.finished_at = counts, "; ".join(errors) or None, utcnow()
    if errors and not counts["found"]:
        raise PermanentError("; ".join(errors))
    return {**counts, "errors": errors}


# ------------------------------------------------------------------ dbt ingestion
def ingest_artifacts(sessions: sessionmaker[Session], settings: Settings) -> dict:
    store = make_store(settings)
    results = {"done": 0, "failed": 0, "skipped": 0}
    for environment in settings.environments:
        with sessions() as s:
            known = set(
                s.execute(
                    select(DbtArtifactRun.project, DbtArtifactRun.run_id).where(
                        DbtArtifactRun.environment == environment
                    )
                ).all()
            )
        waiting = []
        for project, run_id in store.completed_runs(environment):
            if (project, run_id) in known:
                continue
            try:
                meta = _read_metadata(store, environment, project, run_id)
                waiting.append((meta["generated_at"], project, run_id, meta))
            except DbtFormatError as exc:
                _save_run(sessions, environment, project, run_id, "failed", str(exc))
                results["failed"] += 1
        for generated_at, project, run_id, meta in sorted(waiting, key=lambda w: w[0]):
            try:
                status = _ingest_run(sessions, store, environment, project, run_id, meta, generated_at)
            except DbtFormatError as exc:
                status = "failed"
                _save_run(sessions, environment, project, run_id, "failed", str(exc), generated_at)
            results[status] += 1
    return results


def _read_metadata(store, environment, project, run_id) -> dict:
    raw = store.read(environment, project, run_id, "metadata.json")
    if raw is None:
        raise DbtFormatError("metadata.json is missing")
    try:
        meta = json.loads(raw)
        stamp = datetime.fromisoformat(meta["generated_at"])
        meta["generated_at"] = stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
        matches = (meta["project"], meta["environment"], meta["run_id"]) == (project, environment, run_id)
        valid = matches and SAFE_NAME.fullmatch(project) and isinstance(meta["source_key"], str)
        valid = valid and "manifest.json" in meta["files"]
    except (ValueError, KeyError, TypeError) as exc:
        raise DbtFormatError("metadata.json is incomplete") from exc
    if not valid:
        raise DbtFormatError("metadata.json does not match its folder")
    return meta


def _save_run(sessions, environment, project, run_id, status, error=None, generated_at=None, details=None):
    with sessions() as s, s.begin():
        s.add(
            DbtArtifactRun(
                environment=environment,
                project=project,
                run_id=run_id,
                status=status,
                error=error,
                generated_at=generated_at,
                details=details or {},
            )
        )


def _ingest_run(sessions, store, environment, project_name, run_id, meta, generated_at) -> str:
    files = {}
    for name in ("manifest.json", "catalog.json"):
        expected = meta["files"].get(name)
        raw = store.read(environment, project_name, run_id, name) if expected else None
        if expected and (raw is None or hashlib.sha256(raw).hexdigest() != expected.get("sha256")):
            raise DbtFormatError(f"{name} is missing or does not match its checksum")
        files[name] = raw
    data = parse(files["manifest.json"], files["catalog.json"])

    with sessions() as s, s.begin():
        source = s.scalar(select(Source).where(Source.key == meta["source_key"], Source.kind == "trino"))
        if not source:
            raise DbtFormatError(f"there is no Trino source with the key {meta['source_key']}")
        project = s.scalar(
            select(DbtProject)
            .where(DbtProject.name == project_name, DbtProject.environment == environment)
            .with_for_update()
        )
        if not project:
            project = DbtProject(name=project_name, environment=environment, source_id=source.id)
            s.add(project)
            s.flush()
        details = {"git_commit": meta.get("git_commit"), "dbt_version": data.dbt_version, "warnings": data.warnings}
        run = DbtArtifactRun(
            environment=environment, project=project_name, run_id=run_id, generated_at=generated_at, status="done"
        )
        run.details = details
        s.add(run)
        if project.latest_generated_at and generated_at <= project.latest_generated_at:
            run.status, run.error = "skipped", "A newer run was already processed."
            return "skipped"

        prefix = f"{environment}/{project_name}:"
        mine = AssetOrigin.ref.startswith(prefix, autoescape=True)
        origins = s.scalars(select(AssetOrigin).where(AssetOrigin.kind == "DBT", mine)).all()
        adopted = {o.ref: o.details.get("adopted") for o in origins}
        ids: dict[str, str] = {}
        for item in data.assets:
            found = FoundAsset(
                catalog=item.catalog,
                schema=item.schema,
                name=item.object_name,
                object_type=item.object_type,
                columns=item.columns,
                comment=item.description,
            )
            info = {**item.details, "sql": item.sql, "run_id": run_id, "git_commit": meta.get("git_commit")}
            info["column_descriptions"] = {c["name"]: c["comment"] for c in item.columns if c["comment"]}
            if adopted.get(prefix + item.unique_id):
                info["adopted"] = adopted[prefix + item.unique_id]
            ids[item.unique_id] = upsert(s, source, found, "DBT", prefix + item.unique_id, DBT, info).id
        current = {prefix + uid for uid in ids}
        for origin in origins:
            if origin.ref not in current:
                asset = s.get(Asset, origin.asset_id)
                record_changes(s, asset, [("DBT_REMOVED", POTENTIAL, None, "The dbt model was removed.")])
                s.delete(origin)

        def asset_id(uid: str) -> str | None:
            if uid in ids or uid not in data.locations:
                return ids.get(uid)
            real, catalog, schema, name, _ = canonical(s, source, *data.locations[uid])
            return s.scalar(
                select(Asset.id).where(
                    Asset.source_id == real.id,
                    Asset.catalog == catalog,
                    Asset.schema_name == schema,
                    Asset.object_name == name,
                )
            )

        s.execute(delete(LineageEdge).where(LineageEdge.owner_ref == prefix))
        for up, down in sorted(set(data.edges)):
            s.add(
                LineageEdge(
                    owner_ref=prefix,
                    kind="dbt",
                    upstream=up,
                    upstream_asset_id=asset_id(up),
                    downstream=down,
                    downstream_asset_id=asset_id(down),
                )
            )
        from dps.domain import projects  # it builds on this module

        projects.sync(s, project, data.products, ids)
        project.latest_generated_at = generated_at
        run.details = {**details, "assets": len(ids)}
        audit(s, SYSTEM, "dbt.ingested", "dbt_run", run_id, project=project_name, assets=len(ids))
        # Look at the live tables too, because they were probably rebuilt.
        enqueue(s, "scan_source", {"source_id": source.id}, "system")
    return "done"
