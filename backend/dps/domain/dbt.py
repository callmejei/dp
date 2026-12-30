"""Reads dbt 1.11 artifacts (manifest schema v12) without importing dbt."""

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field

SUPPORTED = "v12"
RELATION_TYPES = {"model", "seed", "snapshot"}
# What a developer may set for a data product under meta.dps
PRODUCT_TEXT = (
    "domain subdomain purpose business_owner technical_owner steward support_contact classification allowed_use "
    "access_method refresh freshness"
).split()


class DbtFormatError(Exception):
    pass


@dataclass
class DbtAsset:
    unique_id: str
    name: str
    catalog: str
    schema: str
    object_name: str
    object_type: str
    columns: list[dict]
    description: str | None
    sql: str | None
    details: dict


@dataclass
class DbtProjectData:
    project: str
    dbt_version: str
    assets: list[DbtAsset] = field(default_factory=list)
    edges: list[tuple[str, str]] = field(default_factory=list)
    # unique id -> location, including dbt sources, used to connect lineage to assets
    locations: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    # Data products described by the project: {key, name, values, models}
    products: list[dict] = field(default_factory=list)


def _meta(node: dict) -> dict:
    """From dbt 1.10 meta lives under config; the older place is still read."""
    return {**(node.get("meta") or {}), **((node.get("config") or {}).get("meta") or {})}


def _location(node: dict) -> tuple[str, str, str]:
    name = node.get("alias") or node.get("identifier") or node["name"]
    return node.get("database") or "", node.get("schema") or "", name


def _words(name: str) -> str:
    text = re.sub(r"[_\-\s]+", " ", name).strip()
    return text[:1].upper() + text[1:]


def _placement(value) -> dict | None:
    """Accepts {domain, subdomain} or "Domain / Sub-domain"."""
    if isinstance(value, str):
        domain, _, sub = value.partition("/")
        value = {"domain": domain, "subdomain": sub}
    if not isinstance(value, dict) or not str(value.get("domain") or "").strip():
        return None
    return {"domain": str(value["domain"]).strip(), "subdomain": str(value.get("subdomain") or "").strip()}


def _internal(asset: "DbtAsset") -> bool:
    """Staging and intermediate models, seeds and snapshots are steps on the way, not something to publish."""
    parts = re.split(r"[/\\]", (asset.details["path"] or "").lower())
    steps = {"staging", "intermediate"} & set(parts)
    return bool(steps) or asset.details["resource_type"] != "model" or asset.name.startswith(("stg_", "int_"))


def _products(manifest: dict, data: "DbtProjectData") -> list[dict]:
    """Each exposure marked with meta.dps.data_product is one data product. Without any, the project is one."""
    assets = {a.unique_id: a for a in data.assets}
    found = []
    for uid, node in (manifest.get("exposures") or {}).items():
        meta = _meta(node).get("dps")
        if not isinstance(meta, dict) or not meta.get("data_product"):
            continue
        models = [u for u in (node.get("depends_on") or {}).get("nodes") or [] if u in assets]
        owner = node.get("owner") or {}
        values = {"description": node.get("description"), "support_contact": owner.get("email")}
        values |= {k: meta[k] for k in PRODUCT_TEXT if meta.get(k)}
        values = {k: str(v).strip()[:4000] for k, v in values.items() if isinstance(v, (str, int, float)) and v}
        tags = set(node.get("tags") or []) | set((node.get("config") or {}).get("tags") or [])
        values["tags"] = sorted(str(t) for t in tags)[:20]
        places = meta.get("also_in")
        values["also_in"] = [p for p in map(_placement, places if isinstance(places, list) else []) if p]
        name = str(node.get("label") or _words(node["name"]))
        found.append({"key": uid, "name": name, "values": values, "models": models})
    if not found and assets:
        models = [u for u, a in assets.items() if not _internal(a)] or list(assets)
        found.append({"key": "", "name": _words(data.project), "values": {}, "models": models})
    for product in found:
        _add_domains(product, [assets[u].details["hints"] for u in product["models"]])
    return found


def _add_domains(product: dict, hints: list[dict]) -> None:
    """If the product names no domain, the models' domains are used: the most common first, the others beside it."""
    values = product["values"]
    if values.get("domain"):
        return
    places = [(p["domain"], p["subdomain"]) for p in map(_placement, hints) if p]
    if places:
        ordered = [p for p, _ in Counter(places).most_common()]
        values["domain"], values["subdomain"] = ordered[0]
        values["also_in"] = [{"domain": d, "subdomain": s} for d, s in ordered[1:]]


def _tests(nodes: dict) -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {}
    for node in nodes.values():
        if node.get("resource_type") != "test" or not node.get("attached_node"):
            continue
        info = node.get("test_metadata") or {}
        test = {"name": info.get("name") or node["name"], "column": node.get("column_name")}
        if test["name"] == "relationships":
            kwargs = info.get("kwargs") or {}
            target = re.search(r"ref\(\s*['\"]([^'\"]+)['\"]", str(kwargs.get("to", "")))
            test |= {"to": target.group(1) if target else None, "field": kwargs.get("field")}
        found.setdefault(node["attached_node"], []).append(test)
    return found


def parse(manifest_raw: bytes, catalog_raw: bytes | None) -> DbtProjectData:
    try:
        manifest = json.loads(manifest_raw)
        version = manifest["metadata"]["dbt_schema_version"].rsplit("/", 1)[1].removesuffix(".json")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise DbtFormatError("manifest.json is not a dbt manifest") from exc
    if version != SUPPORTED:
        raise DbtFormatError(f"manifest schema {version} is not supported; {SUPPORTED} (dbt 1.11) is needed")

    try:
        return _parse(manifest, json.loads(catalog_raw) if catalog_raw else {})
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise DbtFormatError(f"the dbt files are incomplete ({type(exc).__name__})") from exc


def _parse(manifest: dict, catalog: dict) -> DbtProjectData:
    nodes, sources = manifest["nodes"], manifest.get("sources") or {}
    data = DbtProjectData(manifest["metadata"].get("project_name") or "", manifest["metadata"].get("dbt_version") or "")
    if not catalog:
        data.warnings.append("catalog.json is missing, so column types come from the live source")
    tests = _tests(nodes)
    catalog_nodes = catalog.get("nodes") or {}

    for uid, source in sources.items():
        data.locations[uid] = _location(source)
    for uid, node in nodes.items():
        if node.get("resource_type") not in RELATION_TYPES:
            continue
        data.edges += [(up, uid) for up in (node.get("depends_on") or {}).get("nodes") or []]
        config = node.get("config") or {}
        if config.get("materialized") == "ephemeral":
            continue  # no physical object
        database, schema, name = data.locations[uid] = _location(node)
        documented = {k.lower(): v for k, v in (node.get("columns") or {}).items()}
        real = (catalog_nodes.get(uid) or {}).get("columns") or {}
        ordered = sorted(real.values(), key=lambda c: c["index"]) if real else list(documented.values())
        columns = []
        for col in ordered:
            doc = documented.get(col["name"].lower()) or {}
            columns.append(
                {
                    "name": col["name"].lower(),
                    "type": (col.get("type") or doc.get("data_type") or "unknown").lower(),
                    "nullable": None,
                    "comment": doc.get("description") or None,
                }
            )
        missing = documented.keys() - {c["name"] for c in columns}
        if missing:
            data.warnings.append(f"{node['name']}: documented columns not found: {', '.join(sorted(missing))}")
        metadata = (catalog_nodes.get(uid) or {}).get("metadata") or {}
        is_view = config.get("materialized") == "view" or "VIEW" in (metadata.get("type") or "").upper()
        sql = node.get("compiled_code") or node.get("raw_code") or None
        hints = _meta(node).get("dps") or {}
        data.assets.append(
            DbtAsset(
                unique_id=uid,
                name=node["name"],
                catalog=database,
                schema=schema,
                object_name=name,
                object_type="VIEW" if is_view else "TABLE",
                columns=columns,
                description=node.get("description") or None,
                sql=sql,
                details={
                    "model": node["name"],
                    "resource_type": node["resource_type"],
                    "description": node.get("description") or None,
                    "tests": tests.get(uid, []),
                    "tags": sorted(set(node.get("tags") or []) | set(config.get("tags") or [])),
                    "hints": hints if isinstance(hints, dict) else {},
                    "sql_hash": hashlib.sha256((node.get("raw_code") or "").encode()).hexdigest(),
                    "path": node.get("original_file_path"),
                },
            )
        )
    data.products = _products(manifest, data)
    return data
