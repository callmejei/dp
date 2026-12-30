"""Products, contracts, readiness, versions and the approval workflow."""

import hashlib
import json
import re

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from dps.core.access import ADMIN, OWNER, STEWARD, Principal, audit, notify
from dps.core.db import utcnow
from dps.core.errors import ApiError
from dps.core.models import (
    ApprovalDecision,
    ApprovalRequest,
    Asset,
    AssetOrigin,
    LineageEdge,
    Mapping,
    Product,
    ProductAsset,
    ProductVersion,
    RoleMapping,
    WorkflowDefinition,
)
from dps.domain.assets import current_structure
from dps.domain.enrichment import CLASSIFICATIONS, sql_sources
from dps.domain.semantics import approve_chosen, approved, chosen, metric_data, missing_fields

EDITABLE = ("DRAFT", "CHANGES_REQUESTED")


class ContractColumn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    required: bool = False


class Placement(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_max_length=80)
    domain: str
    subdomain: str = ""


class Content(BaseModel):
    """Everything a product version says. It is saved, hashed and approved as one piece."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_max_length=4000)
    name: str = Field(min_length=3, max_length=120)
    domain: str = Field(default="", max_length=80)  # the main domain: it decides who may edit and approve
    subdomain: str = Field(default="", max_length=80)
    also_in: list[Placement] = Field(default_factory=list, max_length=10)  # other places in the marketplace
    description: str = ""
    purpose: str = ""
    tags: list[str] = Field(default_factory=list, max_length=20)
    business_owner: str = ""
    owner_delegate: str = ""  # acts for the owner when the owner prepared the version
    technical_owner: str = ""
    steward: str = ""
    support_contact: str = ""
    asset_ids: list[str] = Field(default_factory=list, max_length=100)
    metric_keys: list[str] = Field(default_factory=list, max_length=100)
    classification: str = ""
    allowed_use: str = ""
    access_level: str = "READ"
    visible_to_roles: list[str] = Field(default_factory=list)  # blank means everyone
    # asset id -> columns that consumers can rely on
    columns: dict[str, list[ContractColumn]] = Field(default_factory=dict)
    access_method: str = ""
    refresh: str = ""
    freshness: str = ""
    compatibility: str = "Breaking changes only in a new major version."
    deprecation: str = "Consumers are told before a version is withdrawn."
    quality_link: str = Field(default="", pattern=r"^(https://\S+)?$")


DEFAULTS = Content(name="...").model_dump()


def content_of(version: ProductVersion) -> dict:
    """Versions saved before a field existed show its default."""
    return {**DEFAULTS, **version.content}


def places(content: dict) -> list[tuple[str, str]]:
    others = [(p["domain"], p.get("subdomain") or "") for p in content.get("also_in") or []]
    return [(content["domain"], content.get("subdomain") or ""), *others]


def is_cross_domain(content: dict) -> bool:
    return len({d for d, _ in places(content)}) > 1


def known_domains(s: Session) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {d: set() for d in s.scalars(select(RoleMapping.domain).distinct()) if d}
    for content in s.scalars(select(ProductVersion.content).where(ProductVersion.status != "RETIRED")):
        for domain, sub in places(content):
            if domain:
                found.setdefault(domain, set()).update({sub} - {""})
    return found


def tidy_domains(s: Session, content: Content) -> None:
    """Lending and lending are one domain: the spelling already in use wins."""
    known = known_domains(s)
    names = {d.lower(): d for d in reversed(sorted(known))}

    def tidy(domain: str, sub: str) -> tuple[str, str]:
        domain, sub = " ".join(domain.split()), " ".join(sub.split())
        domain = names.get(domain.lower(), domain)
        subs = {x.lower(): x for x in known.get(domain, ())}
        return domain, subs.get(sub.lower(), sub) if domain else ""

    content.domain, content.subdomain = tidy(content.domain, content.subdomain)
    if content.domain:  # a new domain sets the spelling for the other places of this product
        names.setdefault(content.domain.lower(), content.domain)
        known.setdefault(content.domain, set()).update({content.subdomain} - {""})
    others = [tidy(p.domain, p.subdomain) for p in content.also_in]
    keep = [p for p in dict.fromkeys(others) if p[0] and p != (content.domain, content.subdomain)]
    content.also_in = [Placement(domain=d, subdomain=sub) for d, sub in keep]


def content_hash(content: dict) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:80]


# ------------------------------------------------------------------ editing
def create(
    s: Session,
    user: Principal,
    content: Content,
    permission: str = "product.edit",
    dbt_project_id: str | None = None,
    dbt_key: str | None = None,
) -> ProductVersion:
    tidy_domains(s, content)
    user.require(permission, content.domain)
    slug = slugify(content.name)
    if not slug or s.scalar(select(Product.id).where(Product.slug == slug)):
        raise ApiError(409, "name_taken", "A product with this name already exists.")
    product = Product(slug=slug, created_by=user.username, dbt_project_id=dbt_project_id, dbt_key=dbt_key)
    s.add(product)
    s.flush()
    version = ProductVersion(product_id=product.id, version="1.0.0", editors=[user.username], content={})
    use_assets(s, user, content.asset_ids)
    if not content.access_method:
        content.access_method = _systems(s, content.asset_ids)
    save_content(s, version, content)
    s.add(version)
    s.flush()
    _link_assets(s, version)
    audit(s, user, "product.created", "product", product.id, name=content.name)
    return version


def use_assets(s: Session, user: Principal, ids: list[str]) -> None:
    """Registers newly found tables that a product uses, and takes over the values their developers defined."""
    from dps.domain.projects import adopt  # it builds on this module

    for a in s.scalars(select(Asset).where(Asset.id.in_(ids)).with_for_update(of=Asset)):
        if a.state == "DISCOVERED":
            a.state = "REGISTERED"
            audit(s, user, "asset.registered", "asset", a.id, location=a.location)
        if a.state == "REGISTERED":
            adopt(s, a)


def _systems(s: Session, ids: list[str]) -> str:
    kinds = {a.source.kind for a in s.scalars(select(Asset).where(Asset.id.in_(ids)))}
    return ", ".join(sorted({"trino": "Trino", "postgres": "PostgreSQL"}[k] for k in kinds))


def add_assets(s: Session, user: Principal, version: ProductVersion, ids: list[str]) -> None:
    use_assets(s, user, ids)
    content = Content(**version.content)
    content.asset_ids += ids
    save_content(s, version, content)
    version.version = next_version(s, version)["version"]
    _link_assets(s, version)
    audit(s, user, "product.assets_added", "product", version.product_id, assets=ids)


def save_content(s: Session, version: ProductVersion, content: Content) -> None:
    ids = list(dict.fromkeys(content.asset_ids))
    found = set(s.scalars(select(Asset.id).where(Asset.id.in_(ids), Asset.state == "REGISTERED")))
    if set(ids) - found:
        raise ApiError(422, "unknown_asset", "Every asset must be registered first.")
    content.asset_ids = ids
    # A new table starts with all its columns in the contract; people take out what they do not promise.
    content.columns = {i: content.columns[i] if i in content.columns else _all_columns(s, i) for i in ids}
    version.content = content.model_dump()


def _all_columns(s: Session, asset_id: str) -> list[ContractColumn]:
    columns = current_structure(s, asset_id)["columns"]
    return [ContractColumn(name=c["name"], required=c.get("nullable") is False) for c in columns]


def _link_assets(s: Session, version: ProductVersion) -> None:
    s.execute(delete(ProductAsset).where(ProductAsset.product_version_id == version.id))
    s.add_all(ProductAsset(product_version_id=version.id, asset_id=a) for a in version.content["asset_ids"])


def is_owner(user: Principal, version: ProductVersion) -> bool:
    """The named owners, whoever created it, and the people who prepared this version."""
    c = version.content
    people = (c.get("business_owner"), c.get("technical_owner"), version.product.created_by, *version.editors)
    return user.username in people


def edit(s: Session, user: Principal, version: ProductVersion, content: Content, row_version: int) -> None:
    user.require("product.edit", version.content.get("domain"))
    tidy_domains(s, content)
    user.require("product.edit", content.domain)
    if version.status not in EDITABLE:
        raise ApiError(409, "locked", "This version cannot be edited in its current state.")
    if version.row_version != row_version:
        raise ApiError(409, "conflict", "Someone else changed this product. Reload it to see their changes.")
    use_assets(s, user, [i for i in content.asset_ids if i not in version.content["asset_ids"]])
    save_content(s, version, content)
    version.version = next_version(s, version)["version"]
    version.editors = sorted({*version.editors, user.username})
    _link_assets(s, version)
    s.flush()
    audit(s, user, "product.edited", "product", version.product_id, version=version.version)


def new_version(s: Session, user: Principal, product_id: str) -> ProductVersion:
    live = s.scalar(
        select(ProductVersion).where(ProductVersion.product_id == product_id, ProductVersion.status == "PUBLISHED")
    )
    if not live:
        raise ApiError(409, "wrong_state", "Only a published product can have a new version.")
    user.require("product.edit", live.content.get("domain"))
    if _open_version(s, product_id):
        raise ApiError(409, "wrong_state", "This product already has a version in progress.")
    version = ProductVersion(
        product_id=product_id, version=_bump(live.version, "patch"), editors=[user.username], content=live.content
    )
    # Assets that have gone since then cannot be carried forward.
    ids = live.content["asset_ids"]
    keep = set(s.scalars(select(Asset.id).where(Asset.id.in_(ids), Asset.state == "REGISTERED")))
    save_content(s, version, Content(**{**live.content, "asset_ids": [i for i in ids if i in keep]}))
    s.add(version)
    s.flush()
    version.version = next_version(s, version)["version"]
    _link_assets(s, version)
    audit(s, user, "product.version_created", "product", product_id, version=version.version)
    return version


def _open_version(s: Session, product_id: str) -> str | None:
    states = ("DRAFT", "IN_REVIEW", "CHANGES_REQUESTED", "APPROVED")
    return s.scalar(
        select(ProductVersion.id).where(ProductVersion.product_id == product_id, ProductVersion.status.in_(states))
    )


# ------------------------------------------------------------------ versions
def _bump(version: str, level: str) -> str:
    major, minor, patch = map(int, version.split("."))
    return {"major": f"{major + 1}.0.0", "minor": f"{major}.{minor + 1}.0", "patch": f"{major}.{minor}.{patch + 1}"}[
        level
    ]


def _promised(s: Session, content: dict) -> dict:
    promised = {}
    for asset_id, columns in content["columns"].items():
        types = {c["name"]: c["type"] for c in current_structure(s, asset_id)["columns"]}
        promised |= {(asset_id, c["name"]): (types.get(c["name"]), c["required"]) for c in columns}
    return promised


def next_version(s: Session, version: ProductVersion) -> dict:
    """The number follows from the changes, so a breaking change cannot be called minor."""
    live = s.scalar(
        select(ProductVersion).where(
            ProductVersion.product_id == version.product_id, ProductVersion.status == "PUBLISHED"
        )
    )
    if not live:
        return {"version": version.version, "level": "first", "reasons": []}
    old = {(a["id"], c["name"]): (c["type"], c["required"]) for a in live.snapshot["assets"] for c in a["columns"]}
    new = _promised(s, version.content)
    names = {a["id"]: a["name"] for a in live.snapshot["assets"]}
    breaking = [f"{names[a]}.{c} was removed" for a, c in sorted(old.keys() - new.keys())]
    for key in sorted(old.keys() & new.keys()):
        if old[key][0] != new[key][0]:
            breaking.append(f"{names[key[0]]}.{key[1]} changed type")
        elif old[key][1] and not new[key][1]:
            breaking.append(f"{names[key[0]]}.{key[1]} is no longer required")
    if live.content["classification"] != version.content["classification"]:
        breaking.append("the classification changed")
    added = new.keys() - old.keys() or set(version.content["metric_keys"]) - set(live.content["metric_keys"])
    level = "major" if breaking else "minor" if added else "patch"
    return {"version": _bump(live.version, level), "level": level, "reasons": breaking, "from": live.version}


# ------------------------------------------------------------------ readiness
def readiness(s: Session, version: ProductVersion) -> list[dict]:
    c = version.content
    checks = []

    def check(step: int, label: str, problems: list[str] | bool):
        problems = problems if isinstance(problems, list) else [] if problems else ["Missing"]
        checks.append({"step": step, "label": label, "ok": not problems, "problems": problems[:8]})

    assets = s.scalars(select(Asset).where(Asset.id.in_(c["asset_ids"]))).all()
    gone = [f"{a.object_name} is {a.state.lower()}" for a in assets if a.state != "REGISTERED"]
    check(1, "At least one table, all available", gone or bool(assets))
    needed = {"domain": "domain", "description": "description", "purpose": "purpose"}
    check(2, "Name, domain, description and purpose", [f"Add the {v}" for k, v in needed.items() if not c[k]])
    people = {
        "business_owner": "business owner",
        "technical_owner": "technical owner",
        "steward": "steward",
        "support_contact": "support contact",
    }
    check(2, "Owners and support contact", [f"Add the {v}" for k, v in people.items() if not c[k]])

    drift, undescribed = [], []
    for a in assets:
        columns = c["columns"].get(a.id) or []
        if not columns:
            drift.append(f"Choose the columns of {a.object_name}")
        actual = {x["name"] for x in current_structure(s, a.id)["columns"]}
        drift += [f"{a.object_name}.{x['name']} no longer exists" for x in columns if x["name"] not in actual]
        missing = [x["name"] for x in columns if x["name"] in actual and not a.column_docs.get(x["name"])]
        if missing:
            undescribed.append(f"{a.object_name}: {', '.join(missing[:6])}{'…' if len(missing) > 6 else ''}")
    check(3, "Contract columns match the live tables", drift)
    check(3, "A description for every contract column", undescribed)
    check(4, "Metrics are complete and approved", _metric_problems(s, version))
    governance = {
        "allowed_use": "allowed use",
        "access_method": "access method",
        "refresh": "refresh frequency",
        "compatibility": "compatibility policy",
        "deprecation": "deprecation policy",
    }
    problems = [f"Add the {v}" for k, v in governance.items() if not c[k]]
    if c["classification"] not in CLASSIFICATIONS:
        problems.append("Choose a classification")
    else:
        order = CLASSIFICATIONS.index
        higher = [a for a in assets if a.classification and order(a.classification) > order(c["classification"])]
        problems += [f"{a.object_name} is classified {a.classification.lower()}" for a in higher]
    check(2, "Classification and access rules", problems)
    check(6, "Every approval step can be completed", _workflow_problems(s, version))
    return checks


def _metric_problems(s: Session, version: ProductVersion) -> list[str]:
    """Metrics chosen from the AI count while a version is prepared, if a steward will see them in the approval."""
    c, problems, coming = version.content, [], set()
    if version.status in EDITABLE:
        workflow = active_workflow(s, c["classification"])
        steward = not workflow or any(step["rule"] == STEWARD for step in workflow.steps)
        for row in _chosen_metrics(s, c):
            final, old = row.final, approved(s, "METRIC", row.final["key"])
            coming.add(final["key"])
            missing = missing_fields("METRIC", metric_data(row))
            if missing:
                problems.append(f"Complete {final['label']}: {', '.join(missing)}")
            elif old and old.data.get("asset_id") != row.asset_id:
                problems.append(f"{final['label']} has the key of another approved metric")
            elif not steward:
                problems.append(f"A steward must accept {final['label']} first")
    problems += [f"{k} is not approved" for k in c["metric_keys"] if k not in coming and not approved(s, "METRIC", k)]
    return problems


def _chosen_metrics(s: Session, content: dict) -> list:
    return [x for x in chosen(s, content["asset_ids"]) if x.kind == "METRIC"]


def _without_new_metrics(s: Session, version: ProductVersion) -> None:
    """Back in draft, metrics that were only chosen follow the suggestions again, so they can still be taken out."""
    keys = [k for k in version.content["metric_keys"] if approved(s, "METRIC", k)]
    version.content = {**version.content, "metric_keys": keys}


def _workflow_problems(s: Session, version: ProductVersion) -> list[str]:
    c = version.content
    if c["classification"] not in CLASSIFICATIONS:
        return ["Choose a classification first"]
    workflow = active_workflow(s, c["classification"])
    if not workflow:
        return [f"No workflow is set up for {c['classification'].lower()} products"]
    problems = []
    for step in workflow.steps:
        if step["rule"] == "business_owner":
            if c["business_owner"] in version.editors and (
                not c["owner_delegate"] or c["owner_delegate"] in version.editors
            ):
                problems.append("The business owner edited this version. Name a delegate who did not")
        else:
            rows = s.scalars(select(RoleMapping).where(RoleMapping.role == step["rule"])).all()
            if not any(not r.domain or r.domain == c["domain"] for r in rows):
                problems.append(f"No group has the {step['rule']} role for this domain")
    return problems


def owner_approves(s: Session, classification: str | None = None) -> bool:
    """Whether an approval step names the business owner, for one classification or for any."""
    query = select(WorkflowDefinition.steps).where(WorkflowDefinition.active.is_(True))
    if classification is not None:
        query = query.where(WorkflowDefinition.classification == classification)
    return any(step["rule"] == "business_owner" for steps in s.scalars(query) for step in steps)


def active_workflow(s: Session, classification: str) -> WorkflowDefinition | None:
    return s.scalar(
        select(WorkflowDefinition).where(
            WorkflowDefinition.classification == classification, WorkflowDefinition.active.is_(True)
        )
    )


# ------------------------------------------------------------------ approval
def submit(s: Session, user: Principal, version: ProductVersion, note: str) -> ApprovalRequest:
    user.require("product.edit", version.content.get("domain"))
    if version.status not in EDITABLE:
        raise ApiError(409, "wrong_state", "This version was already submitted.")
    barred = sorted({*version.editors, user.username})
    version.editors = barred
    failed = [c["label"] for c in readiness(s, version) if not c["ok"]]
    if failed:
        raise ApiError(422, "not_ready", f"Complete these first: {'; '.join(failed)}.")
    metrics = [*version.content["metric_keys"], *(x.final["key"] for x in _chosen_metrics(s, version.content))]
    version.content = {**version.content, "metric_keys": list(dict.fromkeys(metrics))}
    version.version = next_version(s, version)["version"]
    workflow = active_workflow(s, version.content["classification"])
    request = ApprovalRequest(
        product_version_id=version.id,
        workflow_version=workflow.version,
        steps=workflow.steps,
        content_hash=content_hash(version.content),
        submitted_by=user.username,
        barred=barred,
        note=note,
    )
    s.add(request)
    version.status = "IN_REVIEW"
    s.flush()
    audit(s, user, "product.submitted", "product", version.product_id, version=version.version)
    _tell_next(s, request, version)
    return request


def _tell_next(s: Session, request: ApprovalRequest, version: ProductVersion) -> None:
    step = request.steps[request.current_step]
    c = version.content
    people = [c["business_owner"], c["owner_delegate"]] if step["rule"] == "business_owner" else []
    if step["rule"] == STEWARD:
        people = [c["steward"]]
    notify(
        s, set(people) - set(request.barred), f"{c['name']} is waiting for your approval.", "/data-products/approvals"
    )


def can_decide(user: Principal, request: ApprovalRequest, previous: list[str]) -> str | None:
    """Returns the reason a person may not decide, or None when they may."""
    if user.username in request.barred:
        return "You prepared this version, so someone else must approve it."
    if user.username in previous:
        return "You already approved an earlier step."
    if user.has_role(ADMIN):
        return None
    step = request.steps[request.current_step]
    c = request.product_version.content
    if step["rule"] == "business_owner":
        delegate = c["owner_delegate"] if c["business_owner"] in request.barred else None
        if user.username not in (c["business_owner"], delegate) or not user.has_role(OWNER, c["domain"]):
            return f"This step belongs to {delegate or c['business_owner']}."
    elif not user.has_role(step["rule"], c["domain"]):
        return f"This step needs the {step['rule']} role."
    if step.get("group") and step["group"] not in user.groups:
        return "This step belongs to another approval group."
    return None


def decide(s: Session, user: Principal, request_id: str, decision: str, comment: str) -> ApprovalRequest:
    user.require("approval.decide")
    request = s.scalar(select(ApprovalRequest).where(ApprovalRequest.id == request_id).with_for_update())
    if not request:
        raise ApiError(404, "not_found", "This approval does not exist.")
    if request.status != "OPEN":
        raise ApiError(409, "wrong_state", "This approval is already closed.")
    previous = s.scalars(select(ApprovalDecision.username).where(ApprovalDecision.request_id == request.id)).all()
    reason = can_decide(user, request, previous)
    if reason:
        audit_denied(s, user, request, reason)
        raise ApiError(403, "not_allowed", reason)
    version = request.product_version
    if content_hash(version.content) != request.content_hash:
        raise ApiError(409, "conflict", "The content changed after it was submitted. It must be submitted again.")
    if decision == "request_changes" and not comment.strip():
        raise ApiError(422, "comment_needed", "Say what needs to change.")
    s.add(
        ApprovalDecision(
            request_id=request.id,
            step=request.current_step,
            username=user.username,
            decision=decision,
            comment=comment.strip(),
        )
    )
    name = version.content["name"]
    if decision == "approve" and request.steps[request.current_step]["rule"] == STEWARD:
        approve_chosen(s, user, version.content["asset_ids"], request.created_at)
    if decision == "request_changes":
        request.status = version.status = "CHANGES_REQUESTED"
        _without_new_metrics(s, version)
        notify(s, [request.submitted_by], f"Changes were requested for {name}.", f"/data-products/catalog/{version.id}")
    elif request.current_step + 1 < len(request.steps):
        request.current_step += 1
        _tell_next(s, request, version)
    else:
        request.status = version.status = "APPROVED"
        version.approved_hash = request.content_hash
        notify(
            s,
            [request.submitted_by, version.content["business_owner"]],
            f"{name} is approved and can be published.",
            f"/data-products/catalog/{version.id}",
        )
    audit(
        s, user, f"approval.{decision}", "product", version.product_id, version=version.version, comment=comment[:500]
    )
    return request


def audit_denied(s: Session, user: Principal, request: ApprovalRequest, reason: str) -> None:
    """Saved separately, because the refused request itself is rolled back."""
    with Session(s.get_bind()) as other, other.begin():
        audit(other, user, "approval.denied", "product", request.product_version.product_id, reason=reason)


def withdraw(s: Session, user: Principal, version: ProductVersion) -> None:
    user.require("product.edit", version.content.get("domain"))
    if version.status not in ("IN_REVIEW", "APPROVED"):
        raise ApiError(409, "wrong_state", "There is nothing to withdraw.")
    request = s.scalar(
        select(ApprovalRequest)
        .where(ApprovalRequest.product_version_id == version.id, ApprovalRequest.status == "OPEN")
        .with_for_update()
    )
    if request:
        request.status = "WITHDRAWN"
    version.status, version.approved_hash = "DRAFT", None
    _without_new_metrics(s, version)
    audit(s, user, "product.withdrawn", "product", version.product_id, version=version.version)


# ------------------------------------------------------------------ publication
def publish(s: Session, user: Principal, version: ProductVersion) -> None:
    user.require("product.publish", version.content.get("domain"))
    if version.status != "APPROVED" or version.approved_hash != content_hash(version.content):
        raise ApiError(409, "wrong_state", "Only the approved content can be published.")
    failed = [c["label"] for c in readiness(s, version) if not c["ok"] and c["step"] < 6]
    if failed:
        raise ApiError(409, "not_ready", f"The data changed after approval: {'; '.join(failed)}.")
    number = next_version(s, version)["version"]
    if number != version.version:
        raise ApiError(
            409, "not_ready", f"The tables changed after approval, so this is now version {number}. Reopen it."
        )
    snapshot = build_snapshot(s, version)
    old = s.scalar(
        select(ProductVersion)
        .where(ProductVersion.product_id == version.product_id, ProductVersion.status == "PUBLISHED")
        .with_for_update()
    )
    if old:
        old.status = "SUPERSEDED"
        s.flush()
    version.snapshot, version.status, version.published_at = snapshot, "PUBLISHED", utcnow()
    s.flush()
    audit(s, user, "product.published", "product", version.product_id, version=version.version)


def build_snapshot(s: Session, version: ProductVersion, draft: bool = False) -> dict:
    """A frozen copy, so later glossary edits do not change what was published.

    A draft is the preview: it may be incomplete, and shows what people chose before a steward approved it.
    """
    c = version.content
    waiting = chosen(s, c["asset_ids"]) if draft else []
    assets, meanings, lineage = [], {}, set()
    for asset_id in c["asset_ids"]:
        a = s.get(Asset, asset_id)
        structure = current_structure(s, asset_id)
        types = {x["name"]: x for x in structure["columns"]}
        links = s.scalars(select(Mapping).where(Mapping.asset_id == asset_id)).all()
        by_column = {m.column_name: m.key for m in links}
        for m in links:
            d = approved(s, m.kind, m.key)
            if d:
                meanings[m.key] = {"kind": m.kind, "key": m.key, "label": d.label, "definition": d.data["definition"]}
        for x in waiting:
            if x.asset_id == asset_id and x.kind == "SEMANTIC":
                f = x.final
                if f["kind"] != "RELATIONSHIP":
                    by_column[x.field_path.split(".")[1] if f["kind"] == "PROPERTY" else ""] = f["key"]
                same = {"kind": f["kind"], "key": f["key"], "label": f["label"], "definition": f["definition"]}
                meanings.setdefault(f["key"], same | {"new": True})
        kinds = s.scalars(select(AssetOrigin.kind).where(AssetOrigin.asset_id == asset_id)).all()
        lineage |= _upstream(s, a, structure)
        assets.append(
            {
                "id": a.id,
                "name": a.object_name,
                "display_name": a.display_name,
                "description": a.description,
                "system": a.source.key,
                "system_kind": a.source.kind,
                "catalog": a.catalog,
                "schema": a.schema_name,
                "object_type": a.object_type,
                "origins": sorted(set(kinds)),
                "concept": by_column.get(""),
                "columns": [
                    {
                        "name": x["name"],
                        "type": types[x["name"]]["type"],
                        "required": x["required"],
                        "description": a.column_docs.get(x["name"]) if draft else a.column_docs[x["name"]],
                        "property": by_column.get(x["name"]),
                    }
                    for x in c["columns"].get(asset_id, [])
                    if x["name"] in types or not draft
                ],
            }
        )
    metrics = {}
    for key in c["metric_keys"]:
        d = approved(s, "METRIC", key)
        if d or not draft:
            metrics[key] = _metric(s, key, d.label, d.data) | {"version": d.version}
    for x in waiting:
        if x.kind == "METRIC":
            data = metric_data(x)
            new = {"new": True, "missing": missing_fields("METRIC", data)}
            metrics[x.final["key"]] = _metric(s, x.final["key"], x.final["label"], data) | new
    return {
        "assets": assets,
        "meanings": sorted(meanings.values(), key=lambda m: m["key"]),
        "metrics": list(metrics.values()),
        "lineage": [{"from": a, "to": b, "kind": k} for a, b, k in sorted(lineage)],
    }


def _metric(s: Session, key: str, label: str, data: dict) -> dict:
    shown = {k: v for k, v in data.items() if k not in ("asset_id", "questions")}
    return {"key": key, "label": label, "source": s.get(Asset, data["asset_id"]).location, **shown}


def _upstream(s: Session, asset: Asset, structure: dict) -> set[tuple[str, str, str]]:
    """Every step from the first source to this table: dbt and declared lineage, then the SQL of a view."""
    found, seen = set(), set()
    level = s.scalars(select(LineageEdge).where(LineageEdge.downstream_asset_id == asset.id)).all()
    while level:
        found |= {(e.upstream.split(".")[-1], e.downstream.split(".")[-1], e.kind) for e in level}
        names = {e.upstream for e in level} - seen
        seen |= names
        level = s.scalars(select(LineageEdge).where(LineageEdge.downstream.in_(names))).all()
    if not found:
        dialect = "trino" if asset.source.kind == "trino" else "postgres"
        reads = sql_sources(structure.get("view_sql"), dialect)
        found = {(name, asset.object_name, "view") for name in reads if name != asset.object_name}
    return found or {(asset.source.key, asset.object_name, "source")}


def retire(s: Session, user: Principal, version: ProductVersion, action: str) -> None:
    user.require("product.publish", version.content.get("domain"))
    steps = {"deprecate": (("PUBLISHED",), "DEPRECATED"), "retire": (("DEPRECATED", "SUPERSEDED"), "RETIRED")}
    allowed, target = steps[action]
    if version.status not in allowed:
        raise ApiError(409, "wrong_state", "This is not possible in the current state.")
    version.status = target
    audit(s, user, f"product.{action}d", "product", version.product_id, version=version.version)


DEFAULT_STEPS = [{"name": "Steward review", "rule": STEWARD, "group": ""}]


def install_defaults(s: Session) -> None:
    for classification in CLASSIFICATIONS:
        if not s.scalar(select(WorkflowDefinition.id).where(WorkflowDefinition.classification == classification)):
            s.add(WorkflowDefinition(classification=classification, version=1, steps=DEFAULT_STEPS))
