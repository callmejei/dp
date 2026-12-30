"""Products, approvals, the marketplace and access requests."""

from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import Text, cast, select
from sqlalchemy.orm import Session

from dps.api.catalog import DB, get, like
from dps.core.access import Principal, audit, current_user, needs
from dps.core.errors import ApiError
from dps.core.jobs import enqueue, progress
from dps.core.models import (
    AccessRequest,
    AccessRequestItem,
    ApprovalDecision,
    ApprovalRequest,
    Asset,
    DbtArtifactRun,
    DbtProject,
    Product,
    ProductSuggestion,
    ProductVersion,
)
from dps.domain import enrichment, products, projects, requests, semantics

router = APIRouter()
User = Depends(current_user)


def version_row(v: ProductVersion) -> dict:
    c = products.content_of(v)
    return {
        "id": v.id,
        "product_id": v.product_id,
        "slug": v.product.slug,
        "name": c["name"],
        "version": v.version,
        "status": v.status,
        "domain": c["domain"],
        "subdomain": c["subdomain"],
        "also_in": c["also_in"],
        "cross_domain": products.is_cross_domain(c),
        "from_dbt": v.product.dbt_project_id is not None,
        "description": c["description"],
        "classification": c["classification"],
        "business_owner": c["business_owner"],
        "tags": c["tags"],
        "assets": len(c["asset_ids"]),
        "updated_at": v.updated_at,
        "published_at": v.published_at,
    }


@router.get("/products")
def list_products(s: Session = DB, user: Principal = Depends(needs("catalog.read"))):
    rows = s.scalars(
        select(ProductVersion)
        .where(ProductVersion.status.not_in(["SUPERSEDED", "RETIRED"]))
        .order_by(ProductVersion.updated_at.desc())
    ).all()
    items = []
    for v in rows:
        row = version_row(v)
        if v.status in products.EDITABLE:
            checks = products.readiness(s, v)
            row["ready"] = [sum(c["ok"] for c in checks), len(checks)]
        items.append(row | {"mine": products.is_owner(user, v)})
    return {"items": items}


class NewProduct(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    domain: str = Field(default="", max_length=80)
    subdomain: str = Field(default="", max_length=80)
    asset_ids: list[str] = Field(default=[], max_length=100)


@router.post("/products", status_code=201)
def create_product(body: NewProduct, s: Session = DB, user: Principal = User):
    return {"version_id": products.create(s, user, products.Content(**body.model_dump())).id}


@router.post("/products/{product_id}/versions", status_code=201)
def new_version(product_id: str, s: Session = DB, user: Principal = User):
    return {"version_id": products.new_version(s, user, product_id).id}


@router.get("/product-versions/{version_id}")
def product_version(version_id: str, s: Session = DB, user: Principal = Depends(needs("catalog.read"))):
    v = get(s, ProductVersion, version_id, "This product")
    history = s.scalars(
        select(ApprovalRequest)
        .where(ApprovalRequest.product_version_id == v.id)
        .order_by(ApprovalRequest.created_at.desc())
    ).all()
    editor = user.can("product.edit", v.content["domain"])
    versions = s.scalars(select(ProductVersion).where(ProductVersion.product_id == v.product_id)).all()
    return {
        **version_row(v),
        "row_version": v.row_version,
        "content": products.content_of(v),
        "snapshot": v.snapshot,
        "editors": v.editors,
        "readiness": products.readiness(s, v) if v.status in products.EDITABLE else [],
        "next_version": products.next_version(s, v) if v.status in products.EDITABLE else None,
        "history": [request_row(s, r, user) for r in history],
        "versions": [{"id": x.id, "version": x.version, "status": x.status} for x in versions],
        "dbt_project": v.product.dbt_project_id and s.get(DbtProject, v.product.dbt_project_id).name,
        "can_edit": editor and v.status in products.EDITABLE,
        "can_publish": user.can("product.publish", v.content["domain"]),
        "owner_approves": products.owner_approves(s, v.content["classification"]),
    }


@router.get("/product-versions/{version_id}/preview")
def preview(version_id: str, s: Session = DB, user: Principal = Depends(needs("catalog.read"))):
    v = get(s, ProductVersion, version_id, "This product")
    return v.snapshot or products.build_snapshot(s, v, draft=True)


class EditProduct(BaseModel):
    row_version: int
    content: products.Content


@router.put("/product-versions/{version_id}")
def edit_product(version_id: str, body: EditProduct, s: Session = DB, user: Principal = User):
    v = get(s, ProductVersion, version_id, "This product")
    products.edit(s, user, v, body.content, body.row_version)
    return {"row_version": v.row_version, "version": v.version}


# ------------------------------------------------------------------ AI
def _ai_keys(v: ProductVersion) -> list[str]:
    return [f"enrich_product:{v.id}", *(enrichment.job_key(a, "METADATA") for a in v.content["asset_ids"])]


@router.post("/product-versions/{version_id}/ai", status_code=202)
def start_ai(version_id: str, s: Session = DB, user: Principal = Depends(needs("enrichment.run"))):
    """Asks the AI to describe the product, its tables and their columns."""
    v = get(s, ProductVersion, version_id, "This product")
    if v.status not in products.EDITABLE or not v.content["asset_ids"]:
        raise ApiError(409, "wrong_state", "Only a draft product with tables can be filled in.")
    enqueue(s, "enrich_product", {"version_id": v.id}, user.username, dedupe=_ai_keys(v)[0], max_attempts=4)
    for a in v.content["asset_ids"]:
        enrichment.queue(s, a, "METADATA", user.username)
    audit(s, user, "enrichment.requested", "product", v.product_id, assets=len(v.content["asset_ids"]))
    return {"ok": True}


@router.get("/product-versions/{version_id}/ai")
def ai_state(version_id: str, s: Session = DB, user: Principal = Depends(needs("catalog.read"))):
    v = get(s, ProductVersion, version_id, "This product")
    meaning = [enrichment.job_key(a, kind) for a in v.content["asset_ids"] for kind in ("SEMANTIC", "METRIC")]
    found = s.scalar(select(ProductSuggestion).where(ProductSuggestion.product_version_id == v.id))
    return {
        **progress(s, _ai_keys(v)),
        "meaning": progress(s, meaning),
        "values": found.proposed if found else {},
        "at": found.created_at if found else None,
    }


@router.get("/domains")
def domains(s: Session = DB, user: Principal = Depends(needs("catalog.read"))):
    return {"items": [{"domain": d, "subdomains": sorted(x)} for d, x in sorted(products.known_domains(s).items())]}


# ------------------------------------------------------------------ dbt projects
@router.get("/dbt-projects")
def dbt_projects(s: Session = DB, user: Principal = Depends(needs("catalog.read"))):
    """Data products found in dbt projects, registered or not, and runs that could not be read."""
    linked = s.scalars(select(Product).where(Product.dbt_project_id.is_not(None)))
    made = {(p.dbt_project_id, p.dbt_key) for p in linked}
    items = []
    for project in s.scalars(select(DbtProject).order_by(DbtProject.name, DbtProject.environment)):
        for c in project.candidates:
            assets = s.scalars(select(Asset).where(Asset.id.in_(c["assets"])).order_by(Asset.object_name)).all()
            items.append(
                {
                    "project_id": project.id,
                    "project": project.name,
                    "environment": project.environment,
                    "generated_at": project.latest_generated_at,
                    "key": c["key"],
                    "name": c["name"],
                    "values": c["values"],
                    "tables": [{"id": a.id, "name": a.object_name, "location": a.location} for a in assets],
                    "registered": (project.id, c["key"]) in made,
                }
            )
    failed = s.scalars(
        select(DbtArtifactRun)
        .where(DbtArtifactRun.status == "failed")
        .order_by(DbtArtifactRun.processed_at.desc())
        .limit(5)
    )
    problems = [{"project": r.project, "run_id": r.run_id, "error": r.error, "at": r.processed_at} for r in failed]
    return {"items": items, "problems": problems, "can_register": user.can("asset.register")}


@router.post("/dbt-projects/check", status_code=202)
def check_dbt(s: Session = DB, user: Principal = User):
    user.require("asset.register")
    return {"job_id": enqueue(s, "ingest_artifacts", {}, user.username, dedupe="ingest_artifacts")}


class RegisterIn(BaseModel):
    key: str = ""
    name: str = Field(min_length=3, max_length=120)
    domain: str = Field(default="", max_length=80)
    subdomain: str = Field(default="", max_length=80)
    asset_ids: list[str] = Field(min_length=1, max_length=100)


@router.post("/dbt-projects/{project_id}/register", status_code=201)
def register_dbt(project_id: str, body: RegisterIn, s: Session = DB, user: Principal = User):
    project = get(s, DbtProject, project_id, "This dbt project")
    place = {"domain": body.domain, "subdomain": body.subdomain}
    return {"version_id": projects.register(s, user, project, body.key, body.name, place, body.asset_ids).id}


class Note(BaseModel):
    note: str = Field(default="", max_length=2000)


def _locked(s: Session, version_id: str) -> ProductVersion:
    get(s, ProductVersion, version_id, "This product")
    return s.scalar(
        select(ProductVersion)
        .where(ProductVersion.id == version_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


@router.post("/product-versions/{version_id}/submit")
def submit(version_id: str, body: Note, s: Session = DB, user: Principal = User):
    return {"approval_id": products.submit(s, user, _locked(s, version_id), body.note).id}


@router.post("/product-versions/{version_id}/{action}")
def act(
    version_id: str,
    action: Literal["withdraw", "publish", "deprecate", "retire"],
    s: Session = DB,
    user: Principal = User,
):
    v = _locked(s, version_id)
    if action == "withdraw":
        products.withdraw(s, user, v)
    elif action == "publish":
        products.publish(s, user, v)
    else:
        products.retire(s, user, v, action)
    return {"status": v.status}


# ------------------------------------------------------------------ approvals
def request_row(s: Session, r: ApprovalRequest, user: Principal) -> dict:
    decisions = s.scalars(
        select(ApprovalDecision).where(ApprovalDecision.request_id == r.id).order_by(ApprovalDecision.step)
    ).all()
    blocked = "Closed"
    if r.status == "OPEN":
        blocked = products.can_decide(user, r, [d.username for d in decisions])
    return {
        "id": r.id,
        "version_id": r.product_version_id,
        "name": r.product_version.content["name"],
        "version": r.product_version.version,
        "classification": r.product_version.content["classification"],
        "status": r.status,
        "steps": r.steps,
        "current_step": r.current_step,
        "submitted_by": r.submitted_by,
        "note": r.note,
        "created_at": r.created_at,
        "blocked": blocked,
        "decisions": [
            {
                "step": d.step,
                "username": d.username,
                "decision": d.decision,
                "comment": d.comment,
                "at": d.created_at,
            }
            for d in decisions
        ],
    }


@router.get("/approvals")
def approvals(s: Session = DB, user: Principal = Depends(needs("approval.decide"))):
    rows = s.scalars(
        select(ApprovalRequest).where(ApprovalRequest.status == "OPEN").order_by(ApprovalRequest.created_at)
    ).all()
    items = [request_row(s, r, user) | {"new_meanings": _new_meanings(s, r)} for r in rows]
    return {"items": sorted(items, key=lambda i: i["blocked"] is not None)}


def _new_meanings(s: Session, r: ApprovalRequest) -> list[dict]:
    """What the steward approves together with the product."""
    rows = semantics.chosen(s, r.product_version.content["asset_ids"], r.created_at)
    fields = ("label", "definition", "aggregation", "column", "filters", "unit")
    return [
        {"id": x.id, "table": x.asset.object_name, "field": x.field_path, "kind": x.kind}
        | {k: x.final.get(k) for k in fields}
        for x in rows
    ]


class Decision(BaseModel):
    decision: Literal["approve", "request_changes"]
    comment: str = Field(default="", max_length=2000)


@router.post("/approvals/{approval_id}/decision")
def decide(approval_id: str, body: Decision, s: Session = DB, user: Principal = User):
    get(s, ApprovalRequest, approval_id, "This approval")
    return {"status": products.decide(s, user, approval_id, body.decision, body.comment).status}


# ------------------------------------------------------------------ marketplace
@router.get("/marketplace/products")
def marketplace(
    q: str = "",
    domain: str = "",
    subdomain: str = "",
    cross_domain: bool = False,
    classification: str = "",
    s: Session = DB,
    user: Principal = User,
):
    query = select(ProductVersion).where(ProductVersion.status.in_(["PUBLISHED", "DEPRECATED"]))
    if q:
        text = cast(ProductVersion.content, Text).ilike(like(q))
        query = query.where(text | cast(ProductVersion.snapshot, Text).ilike(like(q)))
    rows = [v for v in s.scalars(query.order_by(ProductVersion.published_at.desc())) if requests.visible(user, v)]
    if classification:
        rows = [v for v in rows if v.content["classification"] == classification]
    # A product in several domains counts once in each of them, and once in the total.
    tree: dict[str, dict[str, set]] = {}
    for v in rows:
        for d, sub in products.places(v.content):
            tree.setdefault(d, {}).setdefault(sub, set()).add(v.id)
    totals = {"all": len(rows), "cross_domain": sum(products.is_cross_domain(v.content) for v in rows)}
    if cross_domain:
        rows = [v for v in rows if products.is_cross_domain(v.content)]
    if domain:
        wanted = [(d, x) for d in [domain] for x in ([subdomain] if subdomain else tree.get(domain, {}))]
        rows = [v for v in rows if set(wanted) & set(products.places(v.content))]
    return {
        "totals": totals,
        "domains": [
            {
                "domain": d,
                "count": len(set().union(*subs.values())),
                "subdomains": [{"name": x, "count": len(ids)} for x, ids in sorted(subs.items()) if x],
            }
            for d, subs in sorted(tree.items(), key=lambda t: t[0].lower())
        ],
        "items": [version_row(v) | {"metrics": [m["label"] for m in v.snapshot["metrics"]]} for v in rows],
    }


def _public(s: Session, user: Principal, slug: str) -> ProductVersion:
    v = s.scalar(
        select(ProductVersion)
        .where(ProductVersion.product.has(slug=slug), ProductVersion.status.in_(["PUBLISHED", "DEPRECATED"]))
        .order_by(ProductVersion.status.desc())
        .limit(1)
    )
    if not v or not requests.visible(user, v):
        raise ApiError(404, "not_found", "This product is not available.")
    return v


@router.get("/marketplace/products/{slug}")
def marketplace_product(slug: str, request: Request, s: Session = DB, user: Principal = User):
    v = _public(s, user, slug)
    hidden = {"asset_ids", "metric_keys", "columns", "visible_to_roles", "owner_delegate"}
    versions = s.scalars(
        select(ProductVersion).where(
            ProductVersion.product_id == v.product_id, ProductVersion.published_at.is_not(None)
        )
    ).all()
    settings = request.app.state.settings
    return {
        **version_row(v),
        "content": {k: x for k, x in products.content_of(v).items() if k not in hidden},
        "snapshot": v.snapshot,
        "versions": [{"version": x.version, "status": x.status, "published_at": x.published_at} for x in versions],
        "portal_help": settings.portal_help if settings.portal_mode == "manual" else "",
    }


@router.get("/marketplace/products/{slug}/contract")
def contract(slug: str, response: Response, s: Session = DB, user: Principal = User):
    v = _public(s, user, slug)
    c = v.content
    response.headers["Content-Disposition"] = f'attachment; filename="{slug}-{v.version}-contract.json"'
    fields = ("classification", "allowed_use", "access_method", "refresh", "freshness", "compatibility", "deprecation")
    return {
        "contract_format": "1.0",
        "product": slug,
        "version": v.version,
        "effective_date": v.published_at,
        "owner": c["business_owner"],
        "support_contact": c["support_contact"],
        **{f: c[f] for f in fields},
        "assets": v.snapshot["assets"],
    }


# ------------------------------------------------------------------ access requests
class AccessIn(BaseModel):
    version_id: str
    purpose: str = Field(min_length=10, max_length=2000)
    duration_days: int = Field(default=90, ge=1, le=365)
    asset_ids: list[str] = []


def access_row(r: AccessRequest) -> dict:
    granted = sum(i.status == "GRANTED" for i in r.items)
    return {
        "id": r.id,
        "product": r.product_version.content["name"],
        "slug": r.product_version.product.slug,
        "purpose": r.purpose,
        "duration_days": r.duration_days,
        "created_at": r.created_at,
        "summary": f"{granted} of {len(r.items)} assets granted",
        "items": [
            {
                "id": i.id,
                "asset": i.asset_name,
                "status": i.status,
                "reference": i.portal_reference,
                "message": i.message,
                "checked_at": i.checked_at,
            }
            for i in r.items
        ],
    }


@router.get("/access-requests")
def my_requests(limit: int = Query(100, ge=1, le=200), s: Session = DB, user: Principal = User):
    rows = s.scalars(
        select(AccessRequest)
        .where(AccessRequest.username == user.username)
        .order_by(AccessRequest.created_at.desc())
        .limit(limit)
    ).all()
    return {"items": [access_row(r) for r in rows]}


@router.post("/access-requests", status_code=201)
def request_access(
    body: AccessIn,
    request: Request,
    idempotency_key: str = Header(min_length=8, max_length=100),
    s: Session = DB,
    user: Principal = User,
):
    get(s, ProductVersion, body.version_id, "This product")
    made = requests.create(
        s,
        request.app.state.settings,
        user,
        body.version_id,
        body.purpose.strip(),
        body.duration_days,
        body.asset_ids,
        idempotency_key,
    )
    return access_row(made)


@router.post("/access-requests/items/{item_id}/retry")
def retry(item_id: str, s: Session = DB, user: Principal = User):
    item = get(s, AccessRequestItem, item_id, "This request")
    if s.get(AccessRequest, item.request_id).username != user.username:
        raise ApiError(404, "not_found", "This request does not exist.")
    requests.retry(s, user, item)
    return {"status": item.status}
