"""AI suggestions. The model proposes; people decide."""

import hashlib
import json
import logging
import re
from typing import Literal

import sqlglot
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlglot import exp

from dps.adapters.llm import make_llm
from dps.core.db import utcnow
from dps.core.jobs import PermanentError, enqueue
from dps.core.models import (
    Asset,
    AssetOrigin,
    Definition,
    EnrichmentRun,
    Mapping,
    ProductSuggestion,
    ProductVersion,
    Source,
    Suggestion,
)
from dps.core.settings import Settings
from dps.domain.assets import current_structure

log = logging.getLogger("dps.enrichment")
PROMPT_VERSION = "v5"
METRIC_TEXTS = ("filters", "grain", "additivity", "time_field", "unit", "null_handling")
KINDS = ("METADATA", "SEMANTIC", "METRIC")
COLUMN_BATCH = 20
CLASSIFICATIONS = ("PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED")
_UNSAFE = re.compile(r"https?://|www\.|<[a-z/!]|javascript:|\]\(", re.I)
_INSTRUCTION = re.compile(
    r"\b(ignore|disregard|forget)\b.{0,40}\b(instruction|prompt|above|previous)|system prompt|you are an? ", re.I | re.S
)
_NUMERIC = re.compile(r"tinyint|smallint|int|bigint|real|double|decimal|numeric|money", re.I)


# ------------------------------------------------------------------ answers
class ColumnText(BaseModel):
    name: str
    description: str = Field(max_length=500)


class MetadataAnswer(BaseModel):
    description: str = Field(max_length=800)
    display_name: str = Field(max_length=120)
    domain: str = Field(default="", max_length=60)
    tags: list[str] = Field(default_factory=list, max_length=8)
    classification: Literal["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED", ""] = ""
    columns: list[ColumnText]


class ConceptOut(BaseModel):
    key: str = Field(description="domain:Name, for example banking:Loan", max_length=80)
    label: str = Field(max_length=80)
    definition: str = Field(max_length=500)


class PropertyOut(ConceptOut):
    column: str


class SemanticAnswer(BaseModel):
    concept: ConceptOut
    properties: list[PropertyOut] = Field(default_factory=list, max_length=60)


class MetricOut(BaseModel):
    key: str = Field(description="domain.metric_name in lower case", max_length=80)
    label: str = Field(max_length=100)
    definition: str = Field(max_length=500)
    column: str
    aggregation: Literal["SUM", "AVG", "MIN", "MAX", "COUNT", "COUNT_DISTINCT"]
    filters: str = Field(
        default="", description="The condition, for example is_active is true. None if all rows count", max_length=200
    )
    dimensions: list[str] = Field(default_factory=list, max_length=10)
    grain: str = Field(default="", description="What one row means", max_length=200)
    additivity: str = Field(default="", description="Across what it can be added up", max_length=200)
    time_field: str = Field(default="", description="A listed date column, or Not applicable", max_length=200)
    unit: str = Field(default="", description="For example a currency, or number of loans", max_length=200)
    null_handling: str = Field(default="", description="How empty values are treated", max_length=200)
    questions: list[str] = Field(default_factory=list, max_length=8)


class MetricAnswer(BaseModel):
    metrics: list[MetricOut] = Field(max_length=6)


class ProductAnswer(BaseModel):
    description: str = Field(max_length=800)
    purpose: str = Field(max_length=600)
    domain: str = Field(max_length=60)
    subdomain: str = Field(default="", max_length=60)
    tags: list[str] = Field(default_factory=list, max_length=8)
    classification: Literal["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED", ""] = ""
    allowed_use: str = Field(default="", max_length=400)


PRODUCT_PROMPT = (
    "You describe a bank's data product, which is a set of tables published together for other teams. From its name, "
    "tables and columns, write a short description, the purpose it can serve, the business domain and a more specific "
    "sub-domain, a few tags, a classification and the allowed use. Reuse a domain and sub-domain from known_domains "
    "when one fits. Write plain business English. Do not name people or promise anything the tables do not show."
)

PROMPTS = {
    "METADATA": (
        "You document database tables for a bank. Describe the table and every listed column in plain business "
        "English, one sentence each. Describe only what the names, types, SQL and comments support. If a meaning is "
        "unclear, say what is uncertain. Do not name owners. Suggest a classification only if the evidence is clear; "
        "data about people, accounts or balances is at least CONFIDENTIAL.",
        MetadataAnswer,
    ),
    "SEMANTIC": (
        "You map bank tables to business meaning. Choose the one business concept that a row represents, and the "
        "business property that each important column holds. Reuse a key from existing_concepts or "
        "existing_properties whenever the meaning matches. Property keys look like banking:customerIdentifier.",
        SemanticAnswer,
    ),
    "METRIC": (
        "You suggest business metrics for a bank table. Suggest at most four useful metrics, each using one "
        "listed column. Whenever a metric counts only some rows, state that condition in filters; otherwise write "
        "None there. SUM and AVG need a numeric amount or quantity, never an identifier. Always fill in filters, "
        "grain, additivity, time_field, unit and null_handling with your best short proposal; a person checks "
        "them. Write None or Not applicable where that is the answer, and never leave one empty. For a count, the "
        "unit is what is counted. If metrics_to_complete is given, return each of those first with the same key, "
        "column and aggregation. For each metric, list the questions an owner must answer, such as currency, time "
        "period or duplicates.",
        MetricAnswer,
    ),
}


# ------------------------------------------------------------------ what is sent
def safe_sql(sql: str | None, dialect: str) -> str | None:
    """Removes literal values, which can be real customer data, and comments. Unreadable SQL is left out."""
    if not sql:
        return None
    try:
        tree = sqlglot.parse_one(sql, dialect=dialect)
    except sqlglot.errors.SqlglotError:
        return None
    tree = tree.transform(lambda n: exp.Placeholder() if isinstance(n, exp.Literal) else n)
    return tree.sql(dialect=dialect, comments=False)[:12000]


def sql_sources(sql: str | None, dialect: str) -> list[str]:
    """The tables a view reads, without the names it defines itself."""
    try:
        tree = sqlglot.parse_one(sql, dialect=dialect) if sql else None
    except sqlglot.errors.SqlglotError:
        return []
    if not tree:
        return []
    own = {c.alias for c in tree.find_all(exp.CTE)}
    return sorted({t.name for t in tree.find_all(exp.Table) if t.name and (t.db or t.name not in own)})


def safe_comment(text: str | None) -> str | None:
    """A comment with links or instructions is neither sent to the model nor counted as evidence."""
    return None if not text or _UNSAFE.search(text) or _INSTRUCTION.search(text) else text


def build_context(s: Session, asset: Asset, settings: Settings) -> tuple[dict, dict]:
    """Returns the data for the model, and facts used later to check and grade its answer."""
    structure = current_structure(s, asset.id)
    dbt = s.scalar(select(AssetOrigin).where(AssetOrigin.asset_id == asset.id, AssetOrigin.kind == "DBT").limit(1))
    info = dbt.details if dbt else {}
    sql = None
    if settings.llm_send_sql:
        dialect = "trino" if info.get("sql") or s.get(Source, asset.source_id).kind == "trino" else "postgres"
        sql = safe_sql(info.get("sql") or structure.get("view_sql"), dialect)
    notes = info.get("column_descriptions") or {}
    columns = [
        {
            "name": c["name"],
            "type": c["type"],
            "comment": safe_comment(asset.column_docs.get(c["name"]) or notes.get(c["name"]) or c.get("comment")),
            "tests": [t["name"] for t in info.get("tests", []) if t.get("column") == c["name"]],
        }
        for c in structure["columns"]
    ]
    approved = s.scalars(select(Definition).where(Definition.status == "APPROVED").order_by(Definition.key)).all()

    def known(kind):
        return [{"key": d.key, "label": d.label, "definition": d.data.get("definition", "")} for d in approved
                if d.kind == kind][:100]  # fmt: skip

    data = {
        "table": asset.object_name,
        "schema": asset.schema_name,
        "type": asset.object_type,
        "comment": safe_comment(asset.description or info.get("description") or structure.get("comment")),
        "project_hints": info.get("hints") or None,
        "keys": structure.get("keys"),
        "sql": sql,
        "existing_concepts": known("CONCEPT"),
        "existing_properties": known("PROPERTY"),
        "existing_metrics": known("METRIC"),
        "terms": known("TERM"),
    }
    return data, {"columns": columns, "tests": info.get("tests", []), "keys": structure.get("keys") or {}, "sql": sql}


# ------------------------------------------------------------------ checks
def unsafe(*texts: str) -> bool:
    return any(_UNSAFE.search(t or "") for t in texts)


def strength(column: dict | None, facts: dict, comment: str | None) -> tuple[str, list[dict]]:
    """Set by rules from the evidence, never from the model's own confidence."""
    evidence = [{"type": "NAME", "text": "Object and column names"}]
    if facts["sql"]:
        evidence.append({"type": "SQL", "text": "Model or view SQL"})
    if column and column["tests"]:
        evidence.append({"type": "TEST", "text": "dbt tests: " + ", ".join(column["tests"])})
    if comment:
        evidence.append({"type": "COMMENT", "text": "Existing source description"})
        return "HIGH", evidence
    return ("MEDIUM" if len(evidence) > 1 else "LOW"), evidence


def check_metadata(answer: MetadataAnswer, facts: dict, table_comment: str | None, first: bool) -> tuple[list, list]:
    columns = {c["name"]: c for c in facts["columns"]}
    good, dropped = [], []
    if first:
        level, evidence = strength(None, facts, table_comment)
        for name in ("description", "display_name", "domain", "tags", "classification"):
            value = getattr(answer, name)
            if not value:
                continue
            if unsafe(*(value if isinstance(value, list) else [value])):
                dropped.append(f"{name}: links or markup")
                continue
            if name == "classification" and value == "PUBLIC":
                dropped.append("classification: only a person may choose Public")
                continue
            if name == "domain":
                value = value.strip().lower().replace(" ", "-")
            # A classification guessed from names is always shown as weak.
            good.append((name, {"value": value}, "LOW" if name == "classification" else level, evidence))
    seen = set()
    for item in answer.columns:
        if item.name not in columns or item.name in seen:
            dropped.append(f"unknown column {item.name[:60]}")
        elif not item.description.strip() or unsafe(item.description):
            dropped.append(f"{item.name}: empty, links or markup")
        else:
            seen.add(item.name)
            level, evidence = strength(columns[item.name], facts, columns[item.name]["comment"])
            good.append((f"columns.{item.name}.description", {"value": item.description}, level, evidence))
    return good, dropped


_KEY = re.compile(r"[a-z][a-z0-9_-]*:[A-Za-z][A-Za-z0-9]*")
_METRIC_KEY = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")


def check_semantic(answer: SemanticAnswer, facts: dict, table_comment, existing: dict) -> tuple[list, list]:
    columns = {c["name"]: c for c in facts["columns"]}
    good, dropped = [], []
    entries = [("concept", "CONCEPT", None, answer.concept)]
    entries += [(f"columns.{p.column}.property", "PROPERTY", p.column, p) for p in answer.properties]
    used = set()
    for path, kind, column, item in entries:
        if column is not None and (column not in columns or column in used):
            dropped.append(f"unknown column {column[:60]}")
        elif not _KEY.fullmatch(item.key):
            dropped.append(f"{item.key[:60]}: the key has the wrong form")
        elif unsafe(item.label, item.definition):
            dropped.append(f"{item.key}: links or markup")
        else:
            used.add(column)
            level, evidence = strength(
                columns.get(column), facts, columns[column]["comment"] if column else table_comment
            )
            reuse = (kind, item.key) in existing
            if reuse:
                evidence.append({"type": "GLOSSARY", "text": "Already approved"})
            value = {"kind": kind, "key": item.key, "label": item.label, "definition": item.definition, "reuse": reuse}
            if kind == "PROPERTY":
                value["concept"] = answer.concept.key
            good.append((path, value, level, evidence))
    return good, dropped


def metric_key(raw: str) -> str:
    """Models mix styles: banking:totalOwed and Banking.Total Owed both become banking.total_owed."""
    parts = re.split(r"[.:]", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", raw))
    return ".".join(re.sub(r"[^a-z0-9]+", "_", p.lower()).strip("_") for p in parts)


def check_metrics(answer: MetricAnswer, facts: dict, schema: str) -> tuple[list, list]:
    columns = {c["name"]: c for c in facts["columns"]}
    good, dropped = [], []
    for m in answer.metrics:
        m.key = metric_key(m.key)
        if "." not in m.key:  # models often leave out the first part
            m.key = f"{metric_key(schema)}.{m.key}"
        column = columns.get(m.column)
        looks_like_id = m.column == "id" or m.column.endswith(("_id", "_key", "_no", "_number", "_code"))
        if not column:
            dropped.append(f"{m.key[:60]}: unknown column")
        elif not _METRIC_KEY.fullmatch(m.key):
            dropped.append(f"{m.key[:60]}: the key has the wrong form")
        elif m.aggregation in ("SUM", "AVG") and (not _NUMERIC.match(column["type"]) or looks_like_id):
            dropped.append(f"{m.key}: {m.aggregation} does not suit {m.column}")
        elif unsafe(m.label, m.definition, *(getattr(m, f) for f in METRIC_TEXTS), *m.questions):
            dropped.append(f"{m.key}: links or markup")
        else:
            level, evidence = strength(column, facts, column["comment"])
            value = m.model_dump()
            value["dimensions"] = [d for d in m.dimensions if d in columns and d != m.column]
            good.append((f"metrics.{m.key}", value, level, evidence))
    return good, dropped


def relationship_suggestions(s: Session, asset: Asset, facts: dict, concept: str | None) -> list:
    """Proposed only from declared evidence: a dbt relationship test or a foreign key. The model never invents joins."""
    links = [(t["column"], t["to"], t["field"], "dbt relationship test") for t in facts["tests"] if t.get("to")]
    for f in facts["keys"].get("foreign", []):
        if len(f["columns"]) == 1:
            links.append((f["columns"][0], f["table"].split(".")[-1], f["references"][0], "Foreign key"))
    found = []
    for column, table, field, source in links:
        target = s.scalar(
            select(Asset).where(Asset.object_name == table, Asset.id != asset.id, Asset.state == "REGISTERED").limit(1)
        )
        other = target and s.scalar(
            select(Mapping.key).where(Mapping.asset_id == target.id, Mapping.kind == "CONCEPT").limit(1)
        )
        if not concept or not other:
            continue
        mine, theirs = concept.split(":")[1], other.split(":")[1]
        value = {
            "kind": "RELATIONSHIP",
            "key": f"{concept.split(':')[0]}:{mine[0].lower()}{mine[1:]}RefersTo{theirs}",
            "label": f"{mine} refers to {theirs}",
            "definition": f"Each {mine} row points to one {theirs} through {column}.",
            "source": concept,
            "target": other,
            "join": f"{asset.object_name}.{column} = {table}.{field}",
            "cardinality": "many to one",
        }
        found.append((f"relationships.{column}", value, "HIGH", [{"type": "JOIN", "text": f"{source} on {column}"}]))
    return found


# ------------------------------------------------------------------ the job
def job_key(asset_id: str, kind: str) -> str:
    return f"enrich:{asset_id}:{kind}"


def queue(s: Session, asset_id: str, kind: str, by: str, force: bool = False) -> str:
    width = len(current_structure(s, asset_id)["columns"])
    payload = {"asset_id": asset_id, "kind": kind, "force": force, "columns": width}
    return enqueue(s, "enrich", payload, by, dedupe=job_key(asset_id, kind), max_attempts=4)


def _chosen_metrics(s: Session, asset_id: str) -> list[Suggestion]:
    mine = (Suggestion.asset_id == asset_id) & (Suggestion.kind == "METRIC") & (Suggestion.status == "CHOSEN")
    return list(s.scalars(select(Suggestion).where(mine).order_by(Suggestion.field_path).with_for_update()))


def _complete_metrics(s: Session, asset_id: str, found: list) -> int:
    """Fills only the blanks of metrics that people use; their own words are never replaced."""
    answers, changed = {path: value for path, value, _, _ in found}, 0
    for row in _chosen_metrics(s, asset_id):
        new = answers.get(row.field_path)
        if not new or (new["column"], new["aggregation"]) != (row.final["column"], row.final["aggregation"]):
            continue
        blanks = {f: new[f] for f in METRIC_TEXTS if not row.final.get(f) and new.get(f)}
        if blanks:
            row.final, changed = {**row.final, **blanks}, changed + 1
    return changed


def enrich(sessions: sessionmaker[Session], settings: Settings, payload: dict, by: str, llm=None) -> dict:
    kind = payload["kind"]
    with sessions() as s:
        asset = s.get(Asset, payload["asset_id"])
        if not asset or asset.state != "REGISTERED":
            raise PermanentError("Only registered assets can be enriched.")
        data, facts = build_context(s, asset, settings)
        approved = {(k, key) for k, key in s.execute(
            select(Definition.kind, Definition.key).where(Definition.status == "APPROVED")
        )}  # fmt: skip
        if not facts["columns"]:
            raise PermanentError("The columns of this asset are not known yet. Scan its source first.")
        if kind == "METRIC":
            open_ones = [x.final for x in _chosen_metrics(s, asset.id) if any(not x.final.get(f) for f in METRIC_TEXTS)]
            wanted = ("key", "label", "definition", "column", "aggregation")
            if open_ones:
                data["metrics_to_complete"] = [{k: f.get(k) for k in wanted} for f in open_ones][:6]
        digest = hashlib.sha256(
            json.dumps([data, facts, kind, PROMPT_VERSION, settings.llm_model], sort_keys=True).encode()
        ).hexdigest()
        same = select(EnrichmentRun.id).where(EnrichmentRun.input_hash == digest, EnrichmentRun.saved > 0)
        if not payload.get("force") and s.scalar(same.limit(1)):
            return {"skipped": True, "message": "Nothing changed since the last run."}

    llm = llm or make_llm(settings)
    instructions, answer_type = PROMPTS[kind]
    good, dropped, model = [], [], settings.llm_model
    batches = [facts["columns"][i : i + COLUMN_BATCH] for i in range(0, len(facts["columns"]), COLUMN_BATCH)]
    for number, columns in enumerate(batches if kind != "METRIC" else [facts["columns"]]):
        answer, model = llm.generate(instructions, {**data, "columns": columns}, answer_type)
        if kind == "METADATA":
            part = check_metadata(answer, {**facts, "columns": columns}, data["comment"], first=number == 0)
        elif kind == "SEMANTIC":
            part = check_semantic(answer, {**facts, "columns": columns}, data["comment"], approved)
            if number:  # the concept comes from the first batch only
                part = ([g for g in part[0] if g[0] != "concept"], part[1])
        else:
            part = check_metrics(answer, facts, data["schema"])
        good += part[0]
        dropped += part[1]

    if kind == "METADATA":  # what is already there needs no decision
        now = {"description": asset.description, "display_name": asset.display_name, "domain": asset.domain}
        now |= {"classification": asset.classification, "tags": asset.tags}
        now |= {f"columns.{name}.description": text for name, text in asset.column_docs.items()}
        good = [g for g in good if g[1]["value"] != now.get(g[0])]
    with sessions() as s, s.begin():
        run = EnrichmentRun(
            asset_id=asset.id,
            kind=kind,
            status="DONE",
            model=model,
            prompt_version=PROMPT_VERSION,
            input_hash=digest,
            saved=len(good),
            dropped=dropped,
            requested_by=by,
        )
        if kind == "SEMANTIC":
            concept = next((v["key"] for path, v, _, _ in good if path == "concept"), None)
            good += relationship_suggestions(s, asset, facts, concept)
            run.saved = len(good)
        s.add(run)
        s.flush()
        s.execute(
            update(Suggestion)
            .where(Suggestion.asset_id == asset.id, Suggestion.kind == kind, Suggestion.status == "PENDING")
            .values(status="SUPERSEDED", decided_at=utcnow())
        )
        chosen = set(
            s.scalars(
                select(Suggestion.field_path).where(
                    Suggestion.asset_id == asset.id, Suggestion.kind == kind, Suggestion.status == "CHOSEN"
                )
            )
        )
        completed = _complete_metrics(s, asset.id, good) if kind == "METRIC" else 0
        good = [g for g in good if g[0] not in chosen]  # what a person already picked stays as it is
        run.saved = len(good) + completed
        for path, value, level, evidence in good:
            s.add(
                Suggestion(
                    run_id=run.id,
                    asset_id=asset.id,
                    asset_version=asset.version,
                    kind=kind,
                    field_path=path,
                    proposed=value,
                    evidence=evidence,
                    strength=level,
                )
            )
    return {"saved": run.saved, "dropped": len(dropped)}


def product_context(s: Session, version: ProductVersion, domains: dict[str, set[str]]) -> tuple[dict, str]:
    """Returns the data for the model, and the lowest classification that the tables allow."""
    c, tables, lowest = version.content, [], ""
    for asset in s.scalars(select(Asset).where(Asset.id.in_(c["asset_ids"])).order_by(Asset.object_name)):
        # Until someone decides, the AI's own table description is a better hint than none.
        waiting = select(Suggestion.proposed).where(
            Suggestion.asset_id == asset.id, Suggestion.field_path == "description", Suggestion.status == "PENDING"
        )
        text = asset.description or (s.scalar(waiting.limit(1)) or {}).get("value")
        columns = [x["name"] for x in current_structure(s, asset.id)["columns"]][:40]
        tables.append({"name": asset.object_name, "description": safe_comment(text), "columns": columns})
        if asset.classification and (not lowest or CLASSIFICATIONS.index(asset.classification) > _rank(lowest)):
            lowest = asset.classification
    defined = {k: safe_comment(c.get(k)) for k in ("name", "domain", "subdomain", "description", "purpose")}
    known = [{"domain": d, "subdomains": sorted(x)} for d, x in sorted(domains.items())]
    return {"product": defined, "tables": tables[:40], "known_domains": known[:60]}, lowest


def _rank(level: str) -> int:
    return CLASSIFICATIONS.index(level)


def check_product(answer: ProductAnswer, lowest: str) -> dict:
    values = {k: v.strip() for k, v in answer.model_dump(exclude={"tags"}).items()}
    values["tags"] = sorted({t.strip().lower() for t in answer.tags if t.strip()})
    level = values["classification"]
    if level == "PUBLIC":  # only a person may decide that
        level = ""
    values["classification"] = lowest if lowest and (not level or _rank(level) < _rank(lowest)) else level
    return {k: v for k, v in values.items() if v and not unsafe(*(v if isinstance(v, list) else [v]))}


def enrich_product(sessions: sessionmaker[Session], settings: Settings, payload: dict, by: str, llm=None) -> dict:
    from dps.domain.products import known_domains  # it builds on this module

    with sessions() as s:
        version = s.get(ProductVersion, payload["version_id"])
        if not version or version.status not in ("DRAFT", "CHANGES_REQUESTED") or not version.content["asset_ids"]:
            raise PermanentError("Only a draft product with tables can be filled in.")
        data, lowest = product_context(s, version, known_domains(s))
    answer, model = (llm or make_llm(settings)).generate(PRODUCT_PROMPT, data, ProductAnswer)
    values = check_product(answer, lowest)
    with sessions() as s, s.begin():
        row = s.scalar(select(ProductSuggestion).where(ProductSuggestion.product_version_id == payload["version_id"]))
        if not row:
            row = ProductSuggestion(product_version_id=payload["version_id"])
            s.add(row)
        row.proposed, row.model, row.requested_by, row.created_at = values, model, by, utcnow()
    return {"saved": len(values)}
