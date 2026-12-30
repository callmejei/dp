"""Assets, dbt runs, enrichment, suggestions and semantics."""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from dps.core.access import Principal, audit, current_user, needs
from dps.core.db import db
from dps.core.errors import ApiError
from dps.core.models import (
    Asset,
    AssetVersion,
    ChangeEvent,
    DbtArtifactRun,
    Definition,
    EnrichmentRun,
    LineageEdge,
    Mapping,
    ProductAsset,
    ProductVersion,
    Source,
    Suggestion,
)
from dps.domain import enrichment, semantics
from dps.domain.assets import current_structure

router = APIRouter()
DB = Depends(db, scope="function")
Reader = Depends(needs("catalog.read"))


def get(s: Session, model, key: str, name: str = "This item"):
    try:
        found = s.get(model, str(uuid.UUID(key)))
    except ValueError:
        found = None
    if not found:
        raise ApiError(404, "not_found", f"{name} does not exist.")
    return found


def page(s: Session, query, order, limit: int, offset: int):
    total = s.scalar(select(func.count()).select_from(query.subquery()))
    return total, s.scalars(query.order_by(*order).limit(limit).offset(offset)).all()


def like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def asset_row(a: Asset) -> dict:
    return {
        "id": a.id,
        "name": a.object_name,
        "display_name": a.display_name,
        "location": a.location,
        "source": a.source.key,
        "source_kind": a.source.kind,
        "type": a.object_type,
        "state": a.state,
        "domain": a.domain,
        "classification": a.classification,
        "description": a.description,
        "tags": a.tags,
        "origins": sorted({o.kind for o in a.origins}),
        "version": a.version,
    }


@router.get("/assets")
def list_assets(
    q: str = "",
    state: str = "",
    origin: str = "",
    source: str = "",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    s: Session = DB,
    user: Principal = Reader,
):
    query = select(Asset)
    if q:
        fields = (Asset.object_name, Asset.display_name, Asset.description, Asset.search_text, Asset.schema_name)
        query = query.where(or_(*(f.ilike(like(q)) for f in fields)))
    if state:
        query = query.where(Asset.state == state)
    if origin:
        query = query.where(Asset.origins.any(kind=origin))
    if source:
        query = query.where(Asset.source.has(key=source))
    total, rows = page(s, query, (Asset.object_name, Asset.id), limit, offset)
    return {"total": total, "items": [asset_row(a) for a in rows]}


class Ids(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)


@router.post("/assets/register")
def register(body: Ids, s: Session = DB, user: Principal = Depends(needs("asset.register"))):
    rows = s.scalars(select(Asset).where(Asset.id.in_(body.ids)).with_for_update(of=Asset)).all()
    if len(rows) != len(set(body.ids)):
        raise ApiError(404, "not_found", "One of these assets does not exist.")
    for a in rows:
        if a.state == "DISCOVERED":
            a.state = "REGISTERED"
            audit(s, user, "asset.registered", "asset", a.id, location=a.location)
    return {"registered": len(rows)}


@router.get("/assets/{asset_id}")
def asset_detail(asset_id: str, s: Session = DB, user: Principal = Reader):
    a = get(s, Asset, asset_id, "This asset")
    structure = current_structure(s, a.id)
    mappings = s.scalars(select(Mapping).where(Mapping.asset_id == a.id)).all()
    by_column = {m.column_name: m.key for m in mappings}
    dbt = next((o.details for o in a.origins if o.kind == "DBT"), {})
    notes, tests = dbt.get("column_descriptions") or {}, dbt.get("tests") or []
    columns = [
        {
            "name": c["name"],
            "type": c["type"],
            "nullable": c.get("nullable"),
            "description": a.column_docs.get(c["name"]),
            "source_description": notes.get(c["name"]) or c.get("comment"),
            "tests": [t["name"] for t in tests if t.get("column") == c["name"]],
            "property": by_column.get(c["name"]),
        }
        for c in structure["columns"]
    ]
    edges = s.scalars(
        select(LineageEdge).where(or_(LineageEdge.upstream_asset_id == a.id, LineageEdge.downstream_asset_id == a.id))
    ).all()
    products = s.scalars(
        select(ProductVersion)
        .join(ProductAsset, ProductAsset.product_version_id == ProductVersion.id)
        .where(ProductAsset.asset_id == a.id, ProductVersion.status.not_in(["RETIRED", "SUPERSEDED"]))
    ).all()
    versions = s.scalars(
        select(AssetVersion).where(AssetVersion.asset_id == a.id).order_by(AssetVersion.number.desc()).limit(20)
    ).all()
    changes = s.scalars(
        select(ChangeEvent).where(ChangeEvent.asset_id == a.id).order_by(ChangeEvent.created_at.desc()).limit(30)
    ).all()
    return {
        **asset_row(a),
        "row_version": a.row_version,
        "source_description": dbt.get("description") or structure.get("comment"),
        "concept": by_column.get(""),
        "columns": columns,
        "keys": structure.get("keys"),
        "sql": dbt.get("sql") or structure.get("view_sql"),
        "found_by": [
            {
                "kind": o.kind,
                "ref": o.ref,
                "git_commit": o.details.get("git_commit"),
                "path": o.details.get("path"),
                "last_seen_at": o.last_seen_at,
            }
            for o in a.origins
        ],
        "upstream": [
            {"name": e.upstream.split(".")[-1], "asset_id": e.upstream_asset_id, "kind": e.kind}
            for e in edges
            if e.downstream_asset_id == a.id
        ],
        "downstream": [
            {"name": e.downstream.split(".")[-1], "asset_id": e.downstream_asset_id, "kind": e.kind}
            for e in edges
            if e.upstream_asset_id == a.id
        ],
        "products": [
            {"id": p.product_id, "version_id": p.id, "name": p.content["name"], "status": p.status} for p in products
        ],
        "versions": [
            {"number": v.number, "observed_at": v.observed_at, "columns": len(v.structure["columns"])} for v in versions
        ],
        "changes": [{"kind": c.kind, "severity": c.severity, "detail": c.detail, "at": c.created_at} for c in changes],
        "enrichment": [
            {"kind": r.kind, "status": r.status, "model": r.model, "saved": r.saved, "at": r.created_at}
            for r in s.scalars(
                select(EnrichmentRun)
                .where(EnrichmentRun.asset_id == a.id)
                .order_by(EnrichmentRun.created_at.desc())
                .limit(6)
            )
        ],
        "can_review": user.can("metadata.review", a.domain),
    }


class AssetEdit(BaseModel):
    row_version: int
    fields: dict[str, str | list[str]] = Field(min_length=1)


@router.patch("/assets/{asset_id}")
def edit_asset(asset_id: str, body: AssetEdit, s: Session = DB, user: Principal = Depends(current_user)):
    a = get(s, Asset, asset_id, "This asset")
    user.require("metadata.review", a.domain)
    if a.row_version != body.row_version:
        raise ApiError(409, "conflict", "Someone else changed this asset. Reload it to see their changes.")
    names = {c["name"] for c in current_structure(s, a.id)["columns"]}
    for path, value in body.fields.items():
        if path.startswith("columns.") and path.split(".")[1] not in names:
            raise ApiError(422, "invalid_value", "This column does not exist.")
        semantics.set_asset_field(a, path, value)
    audit(s, user, "asset.edited", "asset", a.id, fields=sorted(body.fields))
    s.flush()
    return {"row_version": a.row_version}


class LineageIn(BaseModel):
    upstream_id: str
    downstream_id: str


@router.post("/lineage")
def declare_lineage(body: LineageIn, s: Session = DB, user: Principal = Depends(needs("lineage.manage"))):
    up, down = get(s, Asset, body.upstream_id), get(s, Asset, body.downstream_id)
    if up.id == down.id:
        raise ApiError(422, "invalid_value", "Choose two different assets.")
    owner = f"declared:{up.id}:{down.id}"
    if not s.scalar(select(LineageEdge.id).where(LineageEdge.owner_ref == owner)):
        s.add(
            LineageEdge(
                owner_ref=owner,
                kind="declared",
                upstream=up.location,
                upstream_asset_id=up.id,
                downstream=down.location,
                downstream_asset_id=down.id,
            )
        )
        audit(s, user, "lineage.declared", "asset", down.id, upstream=up.location)
    return {"ok": True}


@router.get("/dbt-runs")
def dbt_runs(s: Session = DB, user: Principal = Reader):
    rows = s.scalars(select(DbtArtifactRun).order_by(DbtArtifactRun.processed_at.desc()).limit(100)).all()
    fields = ("environment", "project", "run_id", "status", "error", "details", "generated_at", "processed_at")
    return {"items": [{f: getattr(r, f) for f in fields} for r in rows]}


@router.get("/changes")
def changes(
    severity: str = "",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    s: Session = DB,
    user: Principal = Reader,
):
    query = select(ChangeEvent).join(Asset, Asset.id == ChangeEvent.asset_id).where(Asset.state != "DISCOVERED")
    if severity:
        query = query.where(ChangeEvent.severity == severity)
    total, rows = page(s, query, (ChangeEvent.created_at.desc(), ChangeEvent.id), limit, offset)
    items = []
    for c in rows:
        a = s.get(Asset, c.asset_id)
        used = s.scalars(
            select(ProductVersion)
            .join(ProductAsset, ProductAsset.product_version_id == ProductVersion.id)
            .where(ProductAsset.asset_id == a.id, ProductVersion.status == "PUBLISHED")
        ).all()
        promised = [
            p.content["name"]
            for p in used
            if not c.column_name or any(x["name"] == c.column_name for x in p.content["columns"].get(a.id, []))
        ]
        metrics = s.scalars(
            select(Definition.label).where(
                Definition.kind == "METRIC",
                Definition.status == "APPROVED",
                Definition.data["asset_id"].as_string() == a.id,
                *([Definition.data["column"].as_string() == c.column_name] if c.column_name else []),
            )
        ).all()
        items.append(
            {
                "id": c.id,
                "asset_id": a.id,
                "asset": a.object_name,
                "kind": c.kind,
                "severity": c.severity,
                "detail": c.detail,
                "at": c.created_at,
                "contracts": promised,
                "products": [p.content["name"] for p in used],
                "metrics": metrics,
            }
        )
    return {"total": total, "items": items}


# ------------------------------------------------------------------ enrichment
class EnrichIn(BaseModel):
    asset_ids: list[str] = Field(min_length=1, max_length=50)
    kinds: list[Literal["METADATA", "SEMANTIC", "METRIC"]] = Field(min_length=1)
    force: bool = False


@router.post("/enrichment-runs", status_code=202)
def start_enrichment(body: EnrichIn, s: Session = DB, user: Principal = Depends(needs("enrichment.run"))):
    jobs = []
    for asset_id in dict.fromkeys(body.asset_ids):
        a = get(s, Asset, asset_id, "This asset")
        if a.state != "REGISTERED":
            raise ApiError(422, "not_registered", f"Register {a.object_name} first.")
        for kind in dict.fromkeys(body.kinds):
            jobs.append(enrichment.queue(s, a.id, kind, user.username, body.force))
        audit(s, user, "enrichment.requested", "asset", a.id, kinds=body.kinds)
    return {"job_ids": jobs}


@router.get("/suggestions")
def list_suggestions(
    kind: str = "",
    asset_id: str = "",
    status: str = "",  # empty: everything that is still open
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    s: Session = DB,
    user: Principal = Reader,
):
    query = select(Suggestion).where(Suggestion.status == status if status else Suggestion.status.in_(semantics.OPEN))
    if kind:
        query = query.where(Suggestion.kind == kind)
    if asset_id:
        query = query.where(Suggestion.asset_id == asset_id)
    total, rows = page(s, query, (Suggestion.asset_id, Suggestion.created_at, Suggestion.field_path), limit, offset)
    return {
        "total": total,
        "items": [
            {
                "id": x.id,
                "asset_id": x.asset_id,
                "asset": x.asset.object_name,
                "kind": x.kind,
                "field": x.field_path,
                "proposed": x.final if x.status == "CHOSEN" else x.proposed,
                "chosen_by": x.decided_by if x.status == "CHOSEN" else None,
                "reworded": x.status == "CHOSEN" and x.final != x.proposed,
                "current": _current(x),
                "evidence": x.evidence,
                "strength": x.strength,
                "status": x.status,
                "outdated": x.asset_version != x.asset.version,
                "can_decide": user.can(semantics.reviewer(x.kind), x.asset.domain),
                "missing": semantics.missing_fields("METRIC", semantics.metric_data(x)) if x.kind == "METRIC" else [],
                "can_choose": semantics.can_choose(user, x),
            }
            for x in rows
        ],
    }


def _current(x: Suggestion):
    if x.kind != "METADATA":
        return None
    if x.field_path.startswith("columns."):
        return x.asset.column_docs.get(x.field_path.split(".")[1])
    return getattr(x.asset, x.field_path) or None


class DecisionIn(BaseModel):
    action: Literal["accept", "reject", "choose", "undo"]
    edited: dict | None = None


@router.post("/suggestions/{suggestion_id}/decision")
def decide_suggestion(suggestion_id: str, body: DecisionIn, s: Session = DB, user: Principal = Depends(current_user)):
    get(s, Suggestion, suggestion_id, "This suggestion")
    row = semantics.decide_suggestion(s, user, suggestion_id, body.action, body.edited)
    return {"status": row.status}


@router.post("/suggestions/accept-descriptions")
def accept_descriptions(body: Ids, s: Session = DB, user: Principal = Depends(current_user)):
    """Bulk acceptance is only for descriptions, never for classification, relationships or metrics."""
    rows = s.scalars(select(Suggestion).where(Suggestion.id.in_(body.ids))).all()
    if len(rows) != len(set(body.ids)) or any(
        r.kind != "METADATA" or not r.field_path.endswith("description") for r in rows
    ):
        raise ApiError(422, "not_bulk", "Only descriptions can be accepted together.")
    for r in rows:
        semantics.decide_suggestion(s, user, r.id, "accept", None)
    return {"accepted": len(rows)}


# ------------------------------------------------------------------ definitions
class DefinitionIn(BaseModel):
    kind: Literal["TERM", "CONCEPT", "PROPERTY", "RELATIONSHIP", "METRIC"]
    key: str
    label: str = Field(max_length=200)
    domain: str | None = None
    data: dict


def definition_row(d: Definition) -> dict:
    return {
        "id": d.id,
        "kind": d.kind,
        "key": d.key,
        "version": d.version,
        "status": d.status,
        "label": d.label,
        "domain": d.domain,
        "data": d.data,
        "created_by": d.created_by,
        "decided_by": d.decided_by,
        "missing": semantics.missing_fields(d.kind, d.data) if d.status == "PROPOSED" else [],
    }


@router.get("/definitions")
def list_definitions(kind: str, status: str = "", q: str = "", s: Session = DB, user: Principal = Reader):
    query = select(Definition).where(Definition.kind == kind)
    query = query.where(Definition.status == status) if status else query.where(Definition.status != "REPLACED")
    if q:
        query = query.where(or_(Definition.key.ilike(like(q)), Definition.label.ilike(like(q))))
    rows = s.scalars(query.order_by(Definition.label, Definition.version).limit(500)).all()
    uses: dict[str, list] = {}
    for m in s.scalars(select(Mapping).where(Mapping.kind == kind)).all():
        text = m.asset.object_name + (f".{m.column_name}" if m.column_name else "")
        uses.setdefault(m.key, []).append({"asset_id": m.asset_id, "text": text})
    items = []
    for d in rows:
        row = definition_row(d) | {
            "mapped_to": uses.get(d.key, []),
            "can_approve": user.can("semantics.approve", d.domain),
        }
        if kind == "METRIC" and d.data.get("asset_id"):
            row["asset"] = s.get(Asset, d.data["asset_id"]).object_name
        items.append(row)
    return {"items": items}


@router.post("/definitions")
def save_definition(body: DefinitionIn, s: Session = DB, user: Principal = Depends(current_user)):
    return definition_row(semantics.propose(s, user, body.kind, body.key, body.label, body.domain, body.data))


class ActionIn(BaseModel):
    action: Literal["approve", "reject", "deprecate"]


@router.post("/definitions/{definition_id}/decision")
def decide_definition(definition_id: str, body: ActionIn, s: Session = DB, user: Principal = Depends(current_user)):
    get(s, Definition, definition_id, "This definition")
    row = s.scalar(select(Definition).where(Definition.id == definition_id).with_for_update())
    return definition_row(semantics.decide_definition(s, user, row, body.action))


class MappingIn(BaseModel):
    kind: Literal["TERM", "CONCEPT", "PROPERTY"]
    key: str
    asset_id: str
    column: str = ""


@router.post("/mappings")
def add_mapping(body: MappingIn, s: Session = DB, user: Principal = Depends(current_user)):
    a = get(s, Asset, body.asset_id, "This asset")
    if body.column and body.column not in {c["name"] for c in current_structure(s, a.id)["columns"]}:
        raise ApiError(422, "invalid_value", "This column does not exist.")
    semantics.add_mapping(s, user, body.kind, body.key, a, body.column)
    return {"ok": True}


@router.get("/source-keys")
def source_keys(s: Session = DB, user: Principal = Reader):
    return {"items": s.scalars(select(Source.key).order_by(Source.key)).all()}


@router.get("/metric-fields")
def metric_fields(user: Principal = Reader):
    return semantics.METRIC_FIELDS
