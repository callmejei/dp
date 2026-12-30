"""Access requests. The bank's portal decides; the Studio submits and shows its status."""

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from dps.adapters.portal import PortalStatus, PortalUnavailable, RestPortal
from dps.core.access import Principal, audit, notify
from dps.core.db import utcnow
from dps.core.errors import ApiError
from dps.core.jobs import PermanentError, enqueue
from dps.core.models import AccessRequest, AccessRequestItem, Job, ProductVersion
from dps.core.settings import Settings

WAITING = ("SUBMITTED", "APPROVED", "GRANTED")


def visible(user: Principal, version: ProductVersion) -> bool:
    limit = version.content.get("visible_to_roles") or []
    return (
        not limit
        or user.can("admin")
        or bool(user.roles & set(limit))
        or user.username == version.content.get("business_owner")
    )


def create(
    s: Session,
    settings: Settings,
    user: Principal,
    version_id: str,
    purpose: str,
    days: int,
    asset_ids: list[str],
    client_key: str,
) -> AccessRequest:
    same = select(AccessRequest).where(AccessRequest.username == user.username, AccessRequest.client_key == client_key)
    if found := s.scalar(same):
        return found
    version = s.get(ProductVersion, version_id)
    if not version or version.status != "PUBLISHED" or not visible(user, version):
        raise ApiError(404, "not_found", "This product is not available.")
    assets = [a for a in version.snapshot["assets"] if not asset_ids or a["id"] in asset_ids]
    if not assets or len(assets) != len(set(asset_ids) or assets):
        raise ApiError(422, "unknown_asset", "Choose assets from this product.")
    request = AccessRequest(
        product_version_id=version.id,
        username=user.username,
        client_key=client_key,
        purpose=purpose,
        duration_days=days,
    )
    s.add(request)
    s.flush()
    for a in assets:
        item = AccessRequestItem(
            request_id=request.id,
            asset_id=a["id"],
            asset_name=a["name"],
            status="MANUAL" if settings.portal_mode == "manual" else "SUBMITTING",
            message=settings.portal_help if settings.portal_mode == "manual" else "",
            payload={
                "requested_for": user.username,
                "product": {"id": version.product.slug, "version": version.version},
                "asset": {
                    "system": a["system"],
                    "catalog": a["catalog"],
                    "schema": a["schema"],
                    "object": a["name"],
                },
                "access_level": version.content["access_level"],
                "purpose": purpose,
                "duration_days": days,
            },
        )
        s.add(item)
        s.flush()
        if settings.portal_mode == "rest":
            enqueue(s, "portal_submit", {"item_id": item.id}, user.username, max_attempts=8)
    audit(s, user, "access.requested", "product", version.product_id, assets=[a["name"] for a in assets])
    s.refresh(request)
    return request


def retry(s: Session, user: Principal, item: AccessRequestItem) -> None:
    if item.status != "FAILED":
        raise ApiError(409, "wrong_state", "Only a failed request can be sent again.")
    item.status, item.message = "SUBMITTING", ""
    enqueue(s, "portal_submit", {"item_id": item.id}, user.username, max_attempts=8)


def _store(s: Session, item: AccessRequestItem, found: PortalStatus) -> None:
    changed = item.status != found.status
    item.portal_reference, item.status, item.message = found.reference, found.status, found.message[:500]
    item.checked_at = utcnow()
    if changed and found.status not in ("SUBMITTED",):
        request = s.get(AccessRequest, item.request_id)
        word = found.status.lower()
        notify(s, [request.username], f"Access to {item.asset_name}: the portal says {word}.", "/data-products/access")


def submit_item(sessions: sessionmaker[Session], settings: Settings, payload: dict, job: Job, portal=None) -> dict:
    portal = portal or RestPortal(settings)
    with sessions() as s:
        item = s.get(AccessRequestItem, payload["item_id"])
        if item.status != "SUBMITTING":
            return {"skipped": True}
        body = {"client_request_id": item.id, **item.payload}
    try:
        # A timeout does not say whether the portal saved the request, so always look first.
        found = portal.find(item.id) or portal.submit(body)
    except (PortalUnavailable, PermanentError) as exc:
        final = isinstance(exc, PermanentError) or job.attempts >= job.max_attempts
        with sessions() as s, s.begin():
            row = s.get(AccessRequestItem, item.id, with_for_update=True)
            row.message = str(exc) if final else f"{exc} Trying again."
            if final:
                row.status = "FAILED"
        raise
    with sessions() as s, s.begin():
        _store(s, s.get(AccessRequestItem, item.id, with_for_update=True), found)
    return {"reference": found.reference}


def poll(sessions: sessionmaker[Session], settings: Settings, portal=None) -> dict:
    if settings.portal_mode != "rest":
        return {"skipped": True}
    portal = portal or RestPortal(settings)
    with sessions() as s:
        rows = s.execute(
            select(AccessRequestItem.id, AccessRequestItem.portal_reference).where(
                AccessRequestItem.status.in_(WAITING), AccessRequestItem.portal_reference.is_not(None)
            )
        ).all()
    checked = failed = 0
    for item_id, reference in rows:
        try:
            found = portal.status(reference)
        except PermanentError:
            failed += 1
            continue
        if found:
            with sessions() as s, s.begin():
                _store(s, s.get(AccessRequestItem, item_id, with_for_update=True), found)
            checked += 1
    return {"checked": checked, "failed": failed}
