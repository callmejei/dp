"""Roles and data sources for the local Docker environment. Refuses to run in the office."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from dps.core.models import CatalogMapping, RoleMapping, Source, SourceScope
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

if os.environ.get("DPS_ENV") != "local":
    sys.exit("This script is only for the local environment.")

ROLES = [
    ("dps-admins", "platform_admin", ""),
    ("dps-engineers", "data_engineer", ""),
    ("dps-owners", "product_owner", ""),
    ("dps-stewards", "steward", ""),
]
with Session(create_engine(os.environ["DPS_MIGRATION_DATABASE_URL"])) as s, s.begin():
    if s.scalar(select(Source.id).limit(1)) or s.scalar(select(RoleMapping.id).limit(1)):
        sys.exit(0)
    s.add_all(RoleMapping(group_name=g, role=r, domain=d) for g, r, d in ROLES)
    trino = Source(
        key="trino-main", kind="trino", host="trino", port=8443, username="svc-studio", password_env="DPS_SOURCE_TRINO"
    )
    # corepg shows the PostgreSQL source again, which must not create duplicates
    scopes = [("lakehouse", "lending_mart"), ("lakehouse", "analytics"), ("corepg", "core")]
    trino.scopes = [SourceScope(catalog=c, schema_name=n) for c, n in scopes]
    core = Source(
        key="core-banking",
        kind="postgres",
        host="source-db",
        port=5432,
        database="corebank",
        username="svc_studio",
        password_env="DPS_SOURCE_CORE",
    )
    core.scopes = [SourceScope(catalog="corebank", schema_name="core")]
    s.add_all([trino, core])
    s.flush()
    s.add(CatalogMapping(trino_source_id=trino.id, catalog="corepg", postgres_source_id=core.id))
print("Local roles and sources added.")
