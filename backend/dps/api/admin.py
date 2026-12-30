"""The signed-in user, notifications, audit history and administration."""

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from dps.api.catalog import DB, get, like, page
from dps.core.access import ADMIN, PERMISSIONS, ROLES, STEWARD, Principal, audit, current_user, needs
from dps.core.errors import ApiError
from dps.core.jobs import enqueue, queue_summary
from dps.core.models import (
    ApprovalDecision,
    ApprovalRequest,
    Asset,
    AuditEvent,
    CatalogMapping,
    Job,
    Notification,
    ProductVersion,
    RoleMapping,
    Source,
    SourceScan,
    SourceScope,
    Suggestion,
    WorkflowDefinition,
)
from dps.core.settings import split_list
from dps.domain import products
from dps.domain.enrichment import CLASSIFICATIONS
from dps.domain.semantics import OPEN

router = APIRouter()
Admin = Depends(needs("admin"))
User = Depends(current_user)


@router.get("/me")
def me(s: Session = DB, user: Principal = User):
    permissions = {p for p in PERMISSIONS if user.can(p)}
    if not user.roles & {ADMIN, STEWARD} and not products.owner_approves(s):
        permissions.discard("approval.decide")  # no step would ever wait for an owner
    return {
        "username": user.username,
        "roles": sorted(user.roles),
        "permissions": sorted(permissions),
        "roles_verified": user.roles_verified,
    }


@router.get("/my-work")
def my_work(s: Session = DB, user: Principal = User):
    work = {"approvals": 0, "products": [], "notifications": []}
    if user.can("approval.decide"):
        for r in s.scalars(select(ApprovalRequest).where(ApprovalRequest.status == "OPEN")):
            done = s.scalars(select(ApprovalDecision.username).where(ApprovalDecision.request_id == r.id)).all()
            work["approvals"] += products.can_decide(user, r, done) is None
    if any(user.can(p) for p in ("product.edit", "product.publish", "semantics.approve")):
        kinds = ["METADATA"] * user.can("metadata.review") + ["SEMANTIC", "METRIC"] * user.can("semantics.approve")
        for v in s.scalars(
            select(ProductVersion).where(ProductVersion.status.in_(["DRAFT", "CHANGES_REQUESTED", "APPROVED"]))
        ):
            waiting = 0
            if v.status in products.EDITABLE:
                waiting = s.scalar(
                    select(func.count()).where(
                        Suggestion.status.in_(OPEN),
                        Suggestion.kind.in_(kinds),
                        Suggestion.asset_id.in_(v.content["asset_ids"]),
                    )
                )
            # Registered from dbt, and no owner was named yet: any engineer of the domain can take it.
            unowned = v.product.dbt_project_id and not v.content["business_owner"]
            domain = v.content["domain"]
            if v.status == "APPROVED":
                mine = user.can("product.publish", domain)
            else:
                mine = user.can("product.edit", domain) and (products.is_owner(user, v) or bool(unowned))
            # Stewards help with every product that has something for them to decide.
            if mine or (waiting and user.can("semantics.approve")):
                row = {"id": v.id, "name": v.content["name"], "version": v.version, "status": v.status}
                work["products"].append(row | {"suggestions": waiting})
    rows = s.scalars(
        select(Notification)
        .where(Notification.username == user.username, Notification.read.is_(False))
        .order_by(Notification.created_at.desc())
        .limit(20)
    )
    work["notifications"] = [{"id": n.id, "message": n.message, "link": n.link, "at": n.created_at} for n in rows]
    return work


@router.post("/notifications/read")
def read_notifications(s: Session = DB, user: Principal = User):
    s.execute(update(Notification).where(Notification.username == user.username).values(read=True))
    return {"ok": True}


@router.get("/jobs/{job_id}")
def job(job_id: str, s: Session = DB, user: Principal = User):
    j = get(s, Job, job_id, "This job")
    shared = j.kind == "ingest_artifacts"  # a check may join one that is already running
    if j.created_by != user.username and not shared and not user.can("admin"):
        raise ApiError(404, "not_found", "This job does not exist.")
    return {"id": j.id, "kind": j.kind, "status": j.status, "result": j.result, "error": j.error}


@router.get("/audit-events")
def audit_events(
    q: str = "",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    s: Session = DB,
    user: Principal = Depends(needs("audit.read")),
):
    query = select(AuditEvent)
    if q:
        fields = (AuditEvent.username, AuditEvent.action, AuditEvent.object_type, AuditEvent.object_id)
        query = query.where(or_(*(f.ilike(like(q)) for f in fields)))
    total, rows = page(s, query, (AuditEvent.at.desc(), AuditEvent.id), limit, offset)
    fields = ("id", "at", "username", "roles", "action", "object_type", "object_id", "request_id", "summary")
    return {"total": total, "items": [{f: getattr(e, f) for f in fields} for e in rows]}


# ------------------------------------------------------------------ sources
class ScopeIn(BaseModel):
    catalog: str = Field(min_length=1)
    schema_name: str = Field(min_length=1)


class SourceIn(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9-]{1,40}$")
    kind: Literal["trino", "postgres"]
    host: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    database: str = ""
    username: str = Field(min_length=1)
    password_env: str = Field(pattern=r"^DPS_SOURCE_[A-Z0-9_]+$")
    use_tls: bool = True
    scopes: list[ScopeIn] = Field(min_length=1, max_length=200)

    @field_validator("scopes")
    @classmethod
    def _unique(cls, value):
        if len({(x.catalog, x.schema_name) for x in value}) != len(value):
            raise ValueError("a scope is listed twice")
        return value


def source_row(s: Session, x: Source) -> dict:
    scan = s.scalar(
        select(SourceScan).where(SourceScan.source_id == x.id).order_by(SourceScan.started_at.desc()).limit(1)
    )
    fields = ("id", "key", "kind", "host", "port", "database", "username", "password_env", "use_tls")
    return {
        **{f: getattr(x, f) for f in fields},
        "scopes": [{"catalog": c.catalog, "schema_name": c.schema_name} for c in x.scopes],
        "assets": s.scalar(select(func.count()).where(Asset.source_id == x.id)),
        "last_scan": scan
        and {"status": scan.status, "counts": scan.counts, "error": scan.error, "at": scan.started_at},
    }


@router.get("/admin/sources")
def sources(request: Request, s: Session = DB, user: Principal = Admin):
    names = {x.id: x.key for x in s.scalars(select(Source))}
    return {
        "items": [source_row(s, x) for x in s.scalars(select(Source).order_by(Source.key))],
        "mappings": [
            {
                "id": m.id,
                "trino": names[m.trino_source_id],
                "catalog": m.catalog,
                "postgres": names[m.postgres_source_id],
            }
            for m in s.scalars(select(CatalogMapping))
        ],
        "allowed_hosts": split_list(request.app.state.settings.allowed_hosts),
    }


@router.put("/admin/sources")
def save_source(body: SourceIn, request: Request, s: Session = DB, user: Principal = Admin):
    if body.host not in split_list(request.app.state.settings.allowed_hosts):
        raise ApiError(422, "host_not_allowed", "This host is not in DPS_ALLOWED_HOSTS.")
    if body.kind == "postgres" and (not body.database or any(x.catalog != body.database for x in body.scopes)):
        raise ApiError(422, "invalid_value", "For PostgreSQL, the scope catalog must be the database name.")
    row = s.scalar(select(Source).where(Source.key == body.key).with_for_update())
    if row and (row.kind != body.kind or row.database != body.database):
        raise ApiError(409, "conflict", "The kind and database of an existing source cannot change.")
    row = row or Source(key=body.key)
    for name in ("kind", "host", "port", "database", "username", "password_env", "use_tls"):
        setattr(row, name, getattr(body, name))
    s.add(row)
    row.scopes.clear()
    s.flush()
    row.scopes = [SourceScope(catalog=x.catalog, schema_name=x.schema_name) for x in body.scopes]
    s.flush()
    audit(s, user, "source.saved", "source", row.id, key=row.key, host=row.host, scopes=len(body.scopes))
    return source_row(s, row)


@router.post("/admin/sources/{source_id}/scan", status_code=202)
def scan(source_id: str, s: Session = DB, user: Principal = Admin):
    x = get(s, Source, source_id, "This source")
    audit(s, user, "source.scan_requested", "source", x.id)
    return {"job_id": enqueue(s, "scan_source", {"source_id": x.id}, user.username, max_attempts=2)}


class CatalogMappingIn(BaseModel):
    trino: str
    catalog: str = Field(min_length=1)
    postgres: str


@router.post("/admin/catalog-mappings", status_code=201)
def map_catalog(body: CatalogMappingIn, s: Session = DB, user: Principal = Admin):
    trino = s.scalar(select(Source).where(Source.key == body.trino, Source.kind == "trino"))
    postgres = s.scalar(select(Source).where(Source.key == body.postgres, Source.kind == "postgres"))
    if not trino or not postgres:
        raise ApiError(422, "invalid_value", "Choose one Trino source and one PostgreSQL source.")
    catalog = body.catalog.lower()
    # Assets found earlier under the Trino name would become duplicates.
    if s.scalar(select(Asset.id).where(Asset.source_id == trino.id, Asset.catalog == catalog).limit(1)):
        raise ApiError(409, "conflict", "Assets from this catalog already exist. Map a catalog before scanning it.")
    s.add(CatalogMapping(trino_source_id=trino.id, catalog=catalog, postgres_source_id=postgres.id))
    audit(s, user, "catalog.mapped", "source", trino.id, catalog=catalog, postgres=postgres.key)
    return {"ok": True}


# ------------------------------------------------------------------ roles and workflows
class RoleIn(BaseModel):
    group_name: str = Field(min_length=1, max_length=200)
    role: Literal[ROLES]
    domain: str = ""


@router.get("/admin/roles")
def roles(s: Session = DB, user: Principal = Admin):
    rows = s.scalars(select(RoleMapping).order_by(RoleMapping.group_name, RoleMapping.role))
    return {
        "roles": ROLES,
        "items": [{"id": r.id, "group_name": r.group_name, "role": r.role, "domain": r.domain} for r in rows],
    }


@router.post("/admin/roles", status_code=201)
def add_role(body: RoleIn, s: Session = DB, user: Principal = Admin):
    s.add(RoleMapping(**body.model_dump()))
    s.flush()
    audit(s, user, "role.mapped", "role", body.role, group=body.group_name, domain=body.domain)
    return {"ok": True}


@router.delete("/admin/roles/{role_id}")
def remove_role(role_id: str, s: Session = DB, user: Principal = Admin):
    r = get(s, RoleMapping, role_id, "This role")
    audit(s, user, "role.removed", "role", r.role, group=r.group_name, domain=r.domain)
    s.delete(r)
    return {"ok": True}


class StepIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    rule: Literal["steward", "business_owner"]
    group: str = ""


class WorkflowIn(BaseModel):
    classification: Literal[CLASSIFICATIONS]
    steps: list[StepIn] = Field(min_length=1, max_length=8)


@router.get("/admin/workflows")
def workflows(s: Session = DB, user: Principal = Admin):
    rows = s.scalars(select(WorkflowDefinition).where(WorkflowDefinition.active.is_(True))).all()
    order = {c: i for i, c in enumerate(CLASSIFICATIONS)}
    return {
        "items": [
            {"classification": w.classification, "version": w.version, "steps": w.steps}
            for w in sorted(rows, key=lambda w: order[w.classification])
        ]
    }


@router.put("/admin/workflows")
def save_workflow(body: WorkflowIn, s: Session = DB, user: Principal = Admin):
    """Adds a new version. Reviews already in progress keep the steps they started with."""
    old = s.scalar(
        select(WorkflowDefinition)
        .where(WorkflowDefinition.classification == body.classification, WorkflowDefinition.active.is_(True))
        .with_for_update()
    )
    if old:
        old.active = False
        s.flush()
    version = (old.version if old else 0) + 1
    steps = [x.model_dump() for x in body.steps]
    s.add(WorkflowDefinition(classification=body.classification, version=version, steps=steps))
    audit(s, user, "workflow.saved", "workflow", body.classification, version=version, steps=steps)
    return {"version": version}


# ------------------------------------------------------------------ operations
@router.get("/admin/jobs")
def jobs(status: str = "", s: Session = DB, user: Principal = Admin):
    query = select(Job).order_by(Job.created_at.desc()).limit(100)
    if status:
        query = query.where(Job.status == status)
    fields = ("id", "kind", "status", "attempts", "error", "result", "created_by", "created_at", "finished_at")
    return {"items": [{f: getattr(j, f) for f in fields} for j in s.scalars(query)]}


@router.post("/admin/jobs/{job_id}/retry")
def retry_job(job_id: str, s: Session = DB, user: Principal = Admin):
    j = get(s, Job, job_id, "This job")
    if j.status != "FAILED":
        raise ApiError(409, "wrong_state", "Only failed jobs can run again.")
    audit(s, user, "job.retried", "job", j.id, kind=j.kind)
    return {"job_id": enqueue(s, j.kind, j.payload, user.username, dedupe=j.dedupe_key)}


@router.get("/admin/health")
def health(request: Request, s: Session = DB, user: Principal = Admin):
    x = request.app.state.settings
    return {
        **queue_summary(s),
        "settings": {
            "Environment": x.env,
            "Artifact store": f"{x.artifact_store}: {x.artifact_root}",
            "LLM model": x.llm_model or "not configured",
            "Send SQL to the LLM": "yes" if x.llm_send_sql else "no",
            "Access portal": x.portal_mode,
            "Role directory": "reachable" if user.roles_verified else "not reachable",
        },
    }
