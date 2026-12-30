import os

from alembic import context
from dps.core.models import Base
from sqlalchemy import create_engine, text

engine = create_engine(os.environ["DPS_MIGRATION_DATABASE_URL"])
with engine.connect() as connection:
    connection.execute(text("CREATE SCHEMA IF NOT EXISTS dps"))
    connection.commit()
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        version_table_schema="dps",
        include_schemas=True,
        include_name=lambda name, kind, parents: name == "dps" if kind == "schema" else True,
    )
    with context.begin_transaction():
        context.run_migrations()
