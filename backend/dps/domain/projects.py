"""dbt projects as data products: registering them, and keeping them up to date with later runs."""

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from dps.core.access import SYSTEM, Principal, audit, notify
from dps.core.errors import ApiError
from dps.core.models import Asset, AssetOrigin, DbtProject, Product, ProductAsset, ProductVersion
from dps.domain import products
from dps.domain.assets import current_structure
from dps.domain.enrichment import CLASSIFICATIONS


def defined_values(s: Session, asset: Asset) -> tuple[dict, AssetOrigin | None]:
    """What the developer wrote in dbt, or else the comments in the database."""
    origin = s.scalar(select(AssetOrigin).where(AssetOrigin.asset_id == asset.id, AssetOrigin.kind == "DBT").limit(1))
    structure = current_structure(s, asset.id)
    comments = {c["name"]: c["comment"] for c in structure["columns"] if c.get("comment")}
    values = {"description": structure.get("comment")}
    if origin:
        d, hints = origin.details, origin.details.get("hints") or {}
        values["description"] = d.get("description") or values["description"]
        comments |= d.get("column_descriptions") or {}
        level = str(hints.get("classification") or "").upper()
        values |= {
            "domain": hints.get("domain") if isinstance(hints.get("domain"), str) else None,
            "tags": d.get("tags"),
            "classification": level if level in CLASSIFICATIONS else None,
        }
    values |= {f"columns.{k}": v for k, v in comments.items()}
    return {k: v for k, v in values.items() if v}, origin


def adopt(s: Session, asset: Asset) -> None:
    """Fills empty fields with the defined values. A later dbt text replaces the earlier one, never a person's edit."""
    values, origin = defined_values(s, asset)
    before = (origin.details.get("adopted") or {}) if origin else {}
    docs = dict(asset.column_docs)
    for path, value in values.items():
        column = path.removeprefix("columns.") if path.startswith("columns.") else None
        now = docs.get(column) if column else getattr(asset, path)
        if now and now != before.get(path):
            continue
        if column:
            docs[column] = value
        else:
            setattr(asset, path, value)
    asset.column_docs = docs
    if origin:
        origin.details["adopted"] = values
        flag_modified(origin, "details")


def _under_review(s: Session, asset_id: str) -> bool:
    waiting = (
        select(ProductVersion.id)
        .join(ProductAsset, ProductAsset.product_version_id == ProductVersion.id)
        .where(ProductAsset.asset_id == asset_id, ProductVersion.status.in_(["IN_REVIEW", "APPROVED"]))
    )
    return s.scalar(waiting.limit(1)) is not None


def sync(s: Session, project: DbtProject, found: list[dict], ids: dict[str, str]) -> None:
    """After a new run: remembers what can be registered, and adds new models to registered products."""
    before = {c["key"]: set(c["assets"]) for c in project.candidates or []}
    project.candidates = [
        {"key": c["key"], "name": c["name"], "values": c["values"], "assets": [ids[u] for u in c["models"]]}
        for c in found
    ]
    registered = {p.dbt_key: p for p in s.scalars(select(Product).where(Product.dbt_project_id == project.id)).all()}
    for candidate in project.candidates:
        product = registered.get(candidate["key"])
        if not product:
            continue
        used = set(
            s.scalars(
                select(ProductAsset.asset_id)
                .join(ProductVersion, ProductVersion.id == ProductAsset.product_version_id)
                .where(ProductVersion.product_id == product.id)
            )
        )
        for asset_id in used & set(ids.values()):
            if not _under_review(s, asset_id):  # what approvers read must not change under them
                adopt(s, s.get(Asset, asset_id))
        added = [a for a in candidate["assets"] if a not in before.get(candidate["key"], set()) and a not in used]
        if added:
            _add_models(s, product, added)


def _add_models(s: Session, product: Product, added: list[str]) -> None:
    versions = s.scalars(
        select(ProductVersion).where(ProductVersion.product_id == product.id).order_by(ProductVersion.created_at.desc())
    ).all()
    latest = versions[0]
    names = ", ".join(s.scalars(select(Asset.object_name).where(Asset.id.in_(added)).order_by(Asset.object_name)))
    message = f"New dbt models for {latest.content['name']}: {names}. Make a new version to include them."
    if latest.status in products.EDITABLE:
        products.add_assets(s, SYSTEM, latest, added)
        message = f"New dbt models were added to {latest.content['name']}: {names}."
    people = [latest.content.get("business_owner"), latest.content.get("technical_owner"), product.created_by]
    notify(s, people, message, f"/data-products/catalog/{latest.id}")


def register(
    s: Session, user: Principal, project: DbtProject, key: str, name: str, place: dict, asset_ids: list[str]
) -> ProductVersion:
    candidate = next((c for c in project.candidates if c["key"] == key), None)
    if not candidate:
        raise ApiError(404, "not_found", "This data product is not in the latest dbt run.")
    if s.scalar(select(Product.id).where(Product.dbt_project_id == project.id, Product.dbt_key == key)):
        raise ApiError(409, "already_registered", "This data product is already registered.")
    if not asset_ids or set(asset_ids) - set(candidate["assets"]):
        raise ApiError(422, "unknown_asset", "Choose tables from this dbt project.")
    values = {**candidate["values"], **place, "name": name, "asset_ids": asset_ids}
    level = str(values.get("classification") or "").upper()
    values["classification"] = level if level in CLASSIFICATIONS else ""
    try:
        content = products.Content(**values)
    except ValidationError as exc:
        fields = ", ".join(sorted({str(e["loc"][0]) for e in exc.errors()}))
        raise ApiError(422, "invalid_values", f"These values in the dbt project are not valid: {fields}.") from exc
    version = products.create(s, user, content, "asset.register", project.id, key)
    audit(
        s, user, "dbt.registered", "product", version.product_id, project=project.name, environment=project.environment
    )
    return version
