"""Registry tables. Business rows are never stored here, only metadata."""

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, MetaData, Text, UniqueConstraint, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from dps.core.db import utcnow


class Base(DeclarativeBase):
    metadata = MetaData(
        schema="dps",
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        },
    )
    type_annotation_map = {
        str: Text,
        datetime: DateTime(timezone=True),
        dict: JSON().with_variant(JSONB, "postgresql"),
        list: JSON().with_variant(JSONB, "postgresql"),
    }


def pk() -> Mapped[str]:
    return mapped_column(Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4()))


def fk(target: str, **kw) -> Mapped[str]:
    return mapped_column(Uuid(as_uuid=False), ForeignKey(f"dps.{target}.id"), index=True, **kw)


# ------------------------------------------------------------------ sources
class Source(Base):
    __tablename__ = "sources"
    id: Mapped[str] = pk()
    key: Mapped[str] = mapped_column(unique=True)
    kind: Mapped[str]  # trino | postgres
    host: Mapped[str]
    port: Mapped[int]
    database: Mapped[str] = mapped_column(default="")
    username: Mapped[str]
    # Name of the environment variable that holds the password. Never the password.
    password_env: Mapped[str]
    use_tls: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    scopes: Mapped[list["SourceScope"]] = relationship(cascade="all, delete-orphan")


class SourceScope(Base):
    __tablename__ = "source_scopes"
    __table_args__ = (UniqueConstraint("source_id", "catalog", "schema_name"),)
    id: Mapped[str] = pk()
    source_id: Mapped[str] = fk("sources")
    catalog: Mapped[str]
    schema_name: Mapped[str]


class CatalogMapping(Base):
    """Says that a Trino catalog shows the same tables as a PostgreSQL source."""

    __tablename__ = "catalog_mappings"
    __table_args__ = (UniqueConstraint("trino_source_id", "catalog"),)
    id: Mapped[str] = pk()
    trino_source_id: Mapped[str] = fk("sources")
    catalog: Mapped[str]
    postgres_source_id: Mapped[str] = fk("sources")


class SourceScan(Base):
    __tablename__ = "source_scans"
    id: Mapped[str] = pk()
    source_id: Mapped[str] = fk("sources")
    status: Mapped[str]
    counts: Mapped[dict] = mapped_column(default=dict)
    error: Mapped[str | None]
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]


# ------------------------------------------------------------------ dbt
class DbtProject(Base):
    __tablename__ = "dbt_projects"
    __table_args__ = (UniqueConstraint("name", "environment"),)
    id: Mapped[str] = pk()
    name: Mapped[str]
    environment: Mapped[str]
    source_id: Mapped[str] = fk("sources")
    latest_generated_at: Mapped[datetime | None]
    # Data products that the latest run describes: [{key, name, values, assets}]
    candidates: Mapped[list] = mapped_column(default=list, server_default="[]")


class DbtArtifactRun(Base):
    __tablename__ = "dbt_artifact_runs"
    __table_args__ = (UniqueConstraint("environment", "project", "run_id"),)
    id: Mapped[str] = pk()
    environment: Mapped[str]
    project: Mapped[str]
    run_id: Mapped[str]
    status: Mapped[str]  # done | failed | skipped
    error: Mapped[str | None]
    details: Mapped[dict] = mapped_column(default=dict)
    generated_at: Mapped[datetime | None]
    processed_at: Mapped[datetime] = mapped_column(default=utcnow)


# ------------------------------------------------------------------ assets
class Asset(Base):
    """One physical table or view, however it was found."""

    __tablename__ = "assets"
    __table_args__ = (UniqueConstraint("source_id", "catalog", "schema_name", "object_name"),)
    id: Mapped[str] = pk()
    source_id: Mapped[str] = fk("sources")
    catalog: Mapped[str]
    schema_name: Mapped[str]
    object_name: Mapped[str] = mapped_column(index=True)
    object_type: Mapped[str]
    state: Mapped[str] = mapped_column(default="DISCOVERED", index=True)
    # Approved values. Source values stay in versions and origins.
    display_name: Mapped[str | None]
    description: Mapped[str | None]
    domain: Mapped[str | None]
    classification: Mapped[str | None]
    tags: Mapped[list] = mapped_column(default=list)
    column_docs: Mapped[dict] = mapped_column(default=dict)  # column -> approved description
    search_text: Mapped[str] = mapped_column(default="")
    version: Mapped[int] = mapped_column(default=0)
    row_version: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    source: Mapped[Source] = relationship()
    origins: Mapped[list["AssetOrigin"]] = relationship(cascade="all, delete-orphan")

    __mapper_args__ = {"version_id_col": row_version}

    @property
    def location(self) -> str:
        return f"{self.catalog}.{self.schema_name}.{self.object_name}"


class AssetOrigin(Base):
    __tablename__ = "asset_origins"
    __table_args__ = (UniqueConstraint("asset_id", "kind", "ref"),)
    id: Mapped[str] = pk()
    asset_id: Mapped[str] = fk("assets")
    kind: Mapped[str]  # DBT | SCAN
    ref: Mapped[str]  # dbt unique id with project, or the path that was scanned
    details: Mapped[dict] = mapped_column(default=dict)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)


class AssetVersion(Base):
    __tablename__ = "asset_versions"
    __table_args__ = (UniqueConstraint("asset_id", "number"),)
    id: Mapped[str] = pk()
    asset_id: Mapped[str] = fk("assets")
    number: Mapped[int]
    authority: Mapped[int]  # 3 live source, 2 through a mapped catalog, 1 dbt files
    structure: Mapped[dict]
    structure_hash: Mapped[str]
    observed_at: Mapped[datetime] = mapped_column(default=utcnow)


class LineageEdge(Base):
    __tablename__ = "lineage_edges"
    __table_args__ = (UniqueConstraint("owner_ref", "upstream", "downstream"),)
    id: Mapped[str] = pk()
    owner_ref: Mapped[str] = mapped_column(index=True)  # what replaces these edges, such as a dbt project
    kind: Mapped[str]  # dbt | declared
    upstream: Mapped[str]
    upstream_asset_id: Mapped[str | None] = fk("assets")
    downstream: Mapped[str]
    downstream_asset_id: Mapped[str | None] = fk("assets")


class ChangeEvent(Base):
    __tablename__ = "change_events"
    id: Mapped[str] = pk()
    asset_id: Mapped[str] = fk("assets")
    kind: Mapped[str]
    severity: Mapped[str]  # BREAKING | POTENTIAL | NON_BREAKING
    column_name: Mapped[str | None]
    detail: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


# ------------------------------------------------------------------ enrichment
class EnrichmentRun(Base):
    __tablename__ = "enrichment_runs"
    id: Mapped[str] = pk()
    asset_id: Mapped[str] = fk("assets")
    kind: Mapped[str]
    status: Mapped[str]
    model: Mapped[str]
    prompt_version: Mapped[str]
    input_hash: Mapped[str] = mapped_column(index=True)
    saved: Mapped[int] = mapped_column(default=0)
    dropped: Mapped[list] = mapped_column(default=list)
    error: Mapped[str | None]
    requested_by: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Suggestion(Base):
    __tablename__ = "suggestions"
    __table_args__ = (Index("ix_suggestions_queue", "status", "kind"),)
    id: Mapped[str] = pk()
    run_id: Mapped[str] = fk("enrichment_runs")
    asset_id: Mapped[str] = fk("assets")
    asset_version: Mapped[int]
    kind: Mapped[str]  # METADATA | SEMANTIC | METRIC
    field_path: Mapped[str]
    proposed: Mapped[dict]
    evidence: Mapped[list]
    strength: Mapped[str]
    # PENDING | CHOSEN (someone wants it, a reviewer decides) | ACCEPTED | EDITED | REJECTED | SUPERSEDED
    status: Mapped[str] = mapped_column(default="PENDING")
    final: Mapped[dict | None]
    decided_by: Mapped[str | None]
    decided_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    asset: Mapped[Asset] = relationship()


# ------------------------------------------------------------------ semantics
class Definition(Base):
    """Terms, concepts, properties, relationships and metrics: stable key, immutable approved versions."""

    __tablename__ = "definitions"
    __table_args__ = (
        UniqueConstraint("kind", "key", "version"),
        Index("uq_definitions_approved", "kind", "key", unique=True, postgresql_where=text("status = 'APPROVED'")),
        Index("uq_definitions_proposed", "kind", "key", unique=True, postgresql_where=text("status = 'PROPOSED'")),
    )
    id: Mapped[str] = pk()
    kind: Mapped[str]
    key: Mapped[str]
    version: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(default="PROPOSED")  # PROPOSED|APPROVED|REPLACED|DEPRECATED|REJECTED
    label: Mapped[str]
    domain: Mapped[str | None]
    data: Mapped[dict] = mapped_column(default=dict)
    created_by: Mapped[str]
    decided_by: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Mapping(Base):
    """Links approved meaning to an asset or one of its columns."""

    __tablename__ = "mappings"
    __table_args__ = (UniqueConstraint("kind", "key", "asset_id", "column_name"),)
    id: Mapped[str] = pk()
    kind: Mapped[str]
    key: Mapped[str] = mapped_column(index=True)
    asset_id: Mapped[str] = fk("assets")
    column_name: Mapped[str] = mapped_column(default="")
    created_by: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    asset: Mapped[Asset] = relationship()


# ------------------------------------------------------------------ products
class Product(Base):
    __tablename__ = "products"
    __table_args__ = (UniqueConstraint("dbt_project_id", "dbt_key"),)
    id: Mapped[str] = pk()
    dbt_project_id: Mapped[str | None] = fk("dbt_projects")  # blank when it was made in the UI
    dbt_key: Mapped[str | None]
    slug: Mapped[str] = mapped_column(unique=True)
    created_by: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ProductVersion(Base):
    __tablename__ = "product_versions"
    __table_args__ = (
        UniqueConstraint("product_id", "version"),
        Index("uq_product_versions_live", "product_id", unique=True, postgresql_where=text("status = 'PUBLISHED'")),
        Index(
            "uq_product_versions_open",
            "product_id",
            unique=True,
            postgresql_where=text("status IN ('DRAFT','IN_REVIEW','CHANGES_REQUESTED','APPROVED')"),
        ),
    )
    id: Mapped[str] = pk()
    product_id: Mapped[str] = fk("products")
    version: Mapped[str]
    status: Mapped[str] = mapped_column(default="DRAFT", index=True)
    content: Mapped[dict]
    editors: Mapped[list] = mapped_column(default=list)
    approved_hash: Mapped[str | None]
    snapshot: Mapped[dict | None]  # frozen at publication
    published_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    row_version: Mapped[int] = mapped_column(default=1)
    product: Mapped[Product] = relationship()

    __mapper_args__ = {"version_id_col": row_version}


class ProductSuggestion(Base):
    """The latest AI suggestions for a product's own fields. Kept apart, so a running AI never blocks an editor."""

    __tablename__ = "product_suggestions"
    id: Mapped[str] = pk()
    product_version_id: Mapped[str] = fk("product_versions", unique=True)
    proposed: Mapped[dict]
    model: Mapped[str]
    requested_by: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ProductAsset(Base):
    __tablename__ = "product_assets"
    __table_args__ = (UniqueConstraint("product_version_id", "asset_id"),)
    id: Mapped[str] = pk()
    product_version_id: Mapped[str] = fk("product_versions")
    asset_id: Mapped[str] = fk("assets")


# ------------------------------------------------------------------ governance
class RoleMapping(Base):
    __tablename__ = "role_mappings"
    __table_args__ = (UniqueConstraint("group_name", "role", "domain"),)
    id: Mapped[str] = pk()
    group_name: Mapped[str]
    role: Mapped[str]
    domain: Mapped[str] = mapped_column(default="")  # blank means every domain


class WorkflowDefinition(Base):
    __tablename__ = "workflow_definitions"
    __table_args__ = (
        UniqueConstraint("classification", "version"),
        Index("uq_workflow_active", "classification", unique=True, postgresql_where=text("active")),
    )
    id: Mapped[str] = pk()
    classification: Mapped[str]
    version: Mapped[int]
    active: Mapped[bool] = mapped_column(default=True)
    steps: Mapped[list]


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"
    __table_args__ = (
        Index("uq_approval_requests_open", "product_version_id", unique=True, postgresql_where=text("status = 'OPEN'")),
    )
    id: Mapped[str] = pk()
    product_version_id: Mapped[str] = fk("product_versions")
    workflow_version: Mapped[int]
    steps: Mapped[list]  # copied, so later workflow edits do not change it
    current_step: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(default="OPEN")  # OPEN|APPROVED|CHANGES_REQUESTED|WITHDRAWN
    content_hash: Mapped[str]
    submitted_by: Mapped[str]
    barred: Mapped[list]  # submitter and editors
    note: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    product_version: Mapped[ProductVersion] = relationship()


class ApprovalDecision(Base):
    __tablename__ = "approval_decisions"
    __table_args__ = (UniqueConstraint("request_id", "username"), UniqueConstraint("request_id", "step"))
    id: Mapped[str] = pk()
    request_id: Mapped[str] = fk("approval_requests")
    step: Mapped[int]
    username: Mapped[str]
    decision: Mapped[str]
    comment: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_object", "object_type", "object_id"),)
    id: Mapped[str] = pk()
    at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    username: Mapped[str] = mapped_column(index=True)
    roles: Mapped[list] = mapped_column(default=list)
    action: Mapped[str]
    object_type: Mapped[str]
    object_id: Mapped[str] = mapped_column(default="")
    request_id: Mapped[str] = mapped_column(default="")
    summary: Mapped[dict] = mapped_column(default=dict)


# ------------------------------------------------------------------ access
class AccessRequest(Base):
    __tablename__ = "access_requests"
    __table_args__ = (UniqueConstraint("username", "client_key"),)
    id: Mapped[str] = pk()
    product_version_id: Mapped[str] = fk("product_versions")
    username: Mapped[str] = mapped_column(index=True)
    client_key: Mapped[str]
    purpose: Mapped[str]
    duration_days: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    items: Mapped[list["AccessRequestItem"]] = relationship(order_by="AccessRequestItem.asset_name")
    product_version: Mapped[ProductVersion] = relationship()


class AccessRequestItem(Base):
    __tablename__ = "access_request_items"
    id: Mapped[str] = pk()  # also the unique id sent to the portal
    request_id: Mapped[str] = fk("access_requests")
    asset_id: Mapped[str] = fk("assets")
    asset_name: Mapped[str]
    payload: Mapped[dict]
    status: Mapped[str] = mapped_column(index=True)
    portal_reference: Mapped[str | None]
    message: Mapped[str] = mapped_column(default="")
    checked_at: Mapped[datetime | None]


# ------------------------------------------------------------------ operations
class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("uq_jobs_active", "dedupe_key", unique=True, postgresql_where=text("status IN ('QUEUED','RUNNING')")),
        Index("ix_jobs_claim", "status", "run_after"),
    )
    id: Mapped[str] = pk()
    kind: Mapped[str]
    payload: Mapped[dict] = mapped_column(default=dict)
    dedupe_key: Mapped[str]
    status: Mapped[str] = mapped_column(default="QUEUED")  # QUEUED|RUNNING|DONE|FAILED
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=5)
    run_after: Mapped[datetime] = mapped_column(default=utcnow)
    lease_until: Mapped[datetime | None]
    result: Mapped[dict] = mapped_column(default=dict)
    error: Mapped[str | None]
    created_by: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]


class Schedule(Base):
    """Last run of each recurring task, and the worker's sign of life."""

    __tablename__ = "schedules"
    name: Mapped[str] = mapped_column(primary_key=True)
    last_run_at: Mapped[datetime]


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[str] = pk()
    username: Mapped[str] = mapped_column(index=True)
    message: Mapped[str]
    link: Mapped[str] = mapped_column(default="")
    read: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
