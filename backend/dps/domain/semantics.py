"""Glossary terms, concepts, properties, relationships and metrics, and deciding on suggestions."""

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from dps.core.access import Principal, audit
from dps.core.db import utcnow
from dps.core.errors import ApiError
from dps.core.models import Asset, Definition, Mapping, Suggestion
from dps.domain.enrichment import CLASSIFICATIONS, METRIC_TEXTS

KINDS = ("TERM", "CONCEPT", "PROPERTY", "RELATIONSHIP", "METRIC")
METRIC_FIELDS = {
    "definition": "Business definition",
    "asset_id": "Source asset",
    "column": "Source column",
    "aggregation": "Aggregation",
    "grain": "Grain (what one row means)",
    "additivity": "Additivity",
    "filters": "Filters",
    "time_field": "Time field",
    "unit": "Unit",
    "null_handling": "How empty values are treated",
}
_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{1,99}")


def missing_fields(kind: str, data: dict) -> list[str]:
    """A metric needs every answer; 'not applicable' is a valid answer, blank is not."""
    required = METRIC_FIELDS if kind == "METRIC" else {"definition": "Definition"}
    if kind == "RELATIONSHIP":
        required = {**required, "source": "From concept", "target": "To concept"}
    return [label for name, label in required.items() if not str(data.get(name) or "").strip()]


def propose(s: Session, user: Principal, kind: str, key: str, label: str, domain: str | None, data: dict) -> Definition:
    """Creates a proposal, or updates the open one. Approved versions are never edited."""
    user.require("semantics.propose", domain)
    if kind not in KINDS or not _KEY.fullmatch(key) or not label.strip():
        raise ApiError(422, "invalid_definition", "Give a valid key and a label.")
    if kind == "METRIC" and data.get("asset_id") and not s.get(Asset, data["asset_id"]):
        raise ApiError(422, "invalid_definition", "The source asset does not exist.")
    same = (Definition.kind == kind) & (Definition.key == key)
    row = s.scalar(select(Definition).where(same, Definition.status == "PROPOSED").with_for_update())
    if not row:
        latest = s.scalar(select(func.max(Definition.version)).where(same)) or 0
        row = Definition(kind=kind, key=key, version=latest + 1, created_by=user.username, status="PROPOSED")
        s.add(row)
    row.label, row.domain, row.data = label.strip(), domain or None, data
    s.flush()
    audit(s, user, "definition.proposed", kind.lower(), key, version=row.version)
    return row


def decide_definition(s: Session, user: Principal, row: Definition, action: str) -> Definition:
    user.require("semantics.approve", row.domain)
    allowed = {"approve": "PROPOSED", "reject": "PROPOSED", "deprecate": "APPROVED"}
    if allowed.get(action) != row.status:
        raise ApiError(409, "wrong_state", "This item was already decided.")
    if action == "approve":
        missing = missing_fields(row.kind, row.data)
        if missing:
            raise ApiError(422, "incomplete", f"Complete these first: {', '.join(missing)}.")
        if row.kind == "RELATIONSHIP":
            for end in ("source", "target"):
                if not approved(s, "CONCEPT", row.data[end]):
                    raise ApiError(422, "incomplete", f"The concept {row.data[end]} is not approved.")
        old = approved(s, row.kind, row.key)
        if old:
            old.status = "REPLACED"
            s.flush()
    row.status = {"approve": "APPROVED", "reject": "REJECTED", "deprecate": "DEPRECATED"}[action]
    row.decided_by = user.username
    s.flush()
    audit(s, user, f"definition.{action}", row.kind.lower(), row.key, version=row.version)
    return row


def approved(s: Session, kind: str, key: str) -> Definition | None:
    return s.scalar(
        select(Definition).where(Definition.kind == kind, Definition.key == key, Definition.status == "APPROVED")
    )


def add_mapping(s: Session, user: Principal, kind: str, key: str, asset: Asset, column: str) -> None:
    user.require("semantics.approve", asset.domain)
    if not approved(s, kind, key):
        raise ApiError(422, "not_approved", "Only approved items can be mapped.")
    # A table or column has one meaning of each kind; choosing another replaces it.
    here = (Mapping.asset_id == asset.id) & (Mapping.column_name == column)
    for old in s.scalars(select(Mapping).where(here, Mapping.kind == kind)).all():
        if old.key == key:
            return
        s.delete(old)
    s.flush()
    s.add(Mapping(kind=kind, key=key, asset_id=asset.id, column_name=column, created_by=user.username))
    audit(s, user, "mapping.added", kind.lower(), key, asset=asset.location, column=column)


OPEN = ("PENDING", "CHOSEN")  # still to be decided


def reviewer(kind: str) -> str:
    return "metadata.review" if kind == "METADATA" else "semantics.approve"


def can_choose(user: Principal, row: Suggestion) -> bool:
    """People who prepare products pick and reword suggestions together."""
    return row.status in OPEN and user.can("semantics.propose", row.asset.domain)


def chosen(s: Session, asset_ids: list[str], before=None) -> list[Suggestion]:
    """Meanings and metrics that people use in their products and that a steward has not approved yet."""
    query = select(Suggestion).where(
        Suggestion.asset_id.in_(asset_ids), Suggestion.status == "CHOSEN", Suggestion.kind != "METADATA"
    )
    if before:
        query = query.where(Suggestion.decided_at <= before)
    order = ("concept", "columns", "relationships", "metrics")  # a relationship needs its concepts first
    return sorted(s.scalars(query), key=lambda x: (order.index(x.field_path.split(".")[0]), x.field_path))


def metric_data(row: Suggestion) -> dict:
    final = row.final or row.proposed
    fields = ("definition", "column", "aggregation", "dimensions", "questions", *METRIC_TEXTS)
    return {k: final.get(k) for k in fields} | {"asset_id": row.asset_id}


def approve_chosen(s: Session, user: Principal, asset_ids: list[str], before) -> None:
    """A steward who approves a product also approves the meanings it was submitted with."""
    for row in chosen(s, asset_ids, before):
        if user.can("semantics.approve", row.asset.domain):
            try:
                with s.begin_nested():
                    decide_suggestion(s, user, row.id, "accept", None)
            except ApiError:  # for example a relationship to a concept nobody approved; it stays open
                s.refresh(row)


def choose_suggestion(s: Session, user: Principal, row: Suggestion, action: str, edited: dict | None) -> Suggestion:
    """Records a wish. Nothing is used until a reviewer accepts it."""
    user.require("semantics.propose", row.asset.domain)
    if not can_choose(user, row):
        raise ApiError(409, "wrong_state", "This suggestion was already chosen or decided.")
    if action == "choose":
        edited = {k: v.strip() if isinstance(v, str) else v for k, v in (edited or {}).items()}
        allowed = {"METADATA": {"value"}, "METRIC": {"definition", *METRIC_TEXTS}}.get(row.kind, {"definition"})
        if set(edited) - allowed:
            raise ApiError(422, "invalid_value", "Only the text can be changed.")
        if edited and row.field_path in ("classification", "tags"):
            raise ApiError(422, "invalid_value", "Only a reviewer can change this value.")
        for name, value in edited.items():
            if not isinstance(value, str) or len(value) > 2000 or (not value and name not in METRIC_TEXTS):
                raise ApiError(422, "invalid_value", "Enter text of up to 2000 characters.")
        row.final = {**(row.final or row.proposed), **edited}
        row.status, row.decided_by, row.decided_at = "CHOSEN", user.username, utcnow()
    else:  # undo
        row.status, row.final, row.decided_by, row.decided_at = "PENDING", None, None, None
    audit(s, user, f"suggestion.{action}", "asset", row.asset_id, field=row.field_path, kind=row.kind)
    s.flush()
    return row


def decide_suggestion(s: Session, user: Principal, suggestion_id: str, action: str, edited: dict | None) -> Suggestion:
    row = s.scalar(select(Suggestion).where(Suggestion.id == suggestion_id).with_for_update())
    if not row:
        raise ApiError(404, "not_found", "This suggestion does not exist.")
    asset = row.asset
    if action in ("choose", "undo"):
        return choose_suggestion(s, user, row, action, edited)
    if not (action == "reject" and can_choose(user, row)):
        user.require(reviewer(row.kind), asset.domain)
    if row.status not in OPEN:
        raise ApiError(409, "wrong_state", "This suggestion was already decided.")
    final = {**(row.final or row.proposed), **(edited or {})}
    if action == "accept":
        _apply(s, user, row, asset, final)
        row.status, row.final = ("EDITED" if final != row.proposed else "ACCEPTED"), final
    else:
        row.status = "REJECTED"
    row.decided_by, row.decided_at = user.username, utcnow()
    audit(s, user, f"suggestion.{row.status.lower()}", "asset", asset.id, field=row.field_path, kind=row.kind)
    s.flush()
    return row


def _apply(s: Session, user: Principal, row: Suggestion, asset: Asset, final: dict) -> None:
    path = row.field_path
    if row.kind == "METADATA":
        set_asset_field(asset, path, final.get("value"))
    elif row.kind == "METRIC":
        # With an answer missing, this only starts the definition; a steward completes and approves it later.
        row.final = final
        data = metric_data(row)
        definition = propose(s, user, "METRIC", final["key"], final["label"], asset.domain, data)
        if not missing_fields("METRIC", data):
            decide_definition(s, user, definition, "approve")
    else:
        kind, key = final["kind"], final["key"]
        if not approved(s, kind, key):
            extra = {k: final[k] for k in ("concept", "source", "target", "join", "cardinality") if final.get(k)}
            data = {"definition": final["definition"], **extra}
            decide_definition(s, user, propose(s, user, kind, key, final["label"], asset.domain, data), "approve")
        if kind != "RELATIONSHIP":
            column = path.split(".")[1] if kind == "PROPERTY" else ""
            add_mapping(s, user, kind, key, asset, column)


def set_asset_field(asset: Asset, path: str, value) -> None:
    if path == "tags":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ApiError(422, "invalid_value", "Tags must be a list of words.")
        asset.tags = sorted({v.strip().lower() for v in value if v.strip()})
        return
    if not isinstance(value, str) or len(value) > 2000:
        raise ApiError(422, "invalid_value", "Enter text of up to 2000 characters.")
    value = value.strip()
    if path == "classification":
        if value and value not in CLASSIFICATIONS:
            raise ApiError(422, "invalid_value", "Choose one of the listed classifications.")
        asset.classification = value or None
    elif path in ("description", "display_name", "domain"):
        setattr(asset, path, value or None)
    elif path.startswith("columns.") and path.endswith(".description"):
        column = path.removeprefix("columns.").removesuffix(".description")
        docs = {k: v for k, v in asset.column_docs.items() if k != column}
        asset.column_docs = {**docs, column: value} if value else docs
    else:
        raise ApiError(422, "invalid_value", "This field cannot be changed.")
