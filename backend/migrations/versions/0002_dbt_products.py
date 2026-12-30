"""dbt projects as data products, and AI suggestions for a product"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None
JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    # The product screens moved, and older messages still link to them.
    op.execute(
        "UPDATE dps.notifications SET link = replace(link, '/data-products/products', '/data-products/catalog') "
        "WHERE link LIKE '/data-products/products%'"
    )
    op.add_column("dbt_projects", sa.Column("candidates", JSON, nullable=False, server_default="[]"), schema="dps")
    op.add_column("products", sa.Column("dbt_project_id", sa.Uuid(as_uuid=False), nullable=True), schema="dps")
    op.add_column("products", sa.Column("dbt_key", sa.Text(), nullable=True), schema="dps")
    op.create_foreign_key(
        "fk_products_dbt_project_id",
        "products",
        "dbt_projects",
        ["dbt_project_id"],
        ["id"],
        source_schema="dps",
        referent_schema="dps",
    )
    op.create_index("ix_products_dbt_project_id", "products", ["dbt_project_id"], schema="dps")
    op.create_unique_constraint(
        "uq_products_dbt_project_id_dbt_key", "products", ["dbt_project_id", "dbt_key"], schema="dps"
    )
    op.create_table(
        "product_suggestions",
        sa.Column("id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("product_version_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("proposed", JSON, nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("requested_by", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["product_version_id"], ["dps.product_versions.id"], name="fk_product_suggestions_product_version_id"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_product_suggestions"),
        schema="dps",
    )
    op.create_index(
        "ix_product_suggestions_product_version_id",
        "product_suggestions",
        ["product_version_id"],
        unique=True,
        schema="dps",
    )


def downgrade() -> None:
    raise RuntimeError("Restore the backup instead.")
