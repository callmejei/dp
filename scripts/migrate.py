"""Create or upgrade the registry tables. Run as a deployment step, with the migration account.

Needs DPS_MIGRATION_DATABASE_URL. Set DPS_DATABASE_APP_ROLE to the application's database user, so it gets
access to the tables but cannot change or delete audit history.
"""

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from alembic import command
from alembic.config import Config
from dps.domain.products import install_defaults
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

url = os.environ.get("DPS_MIGRATION_DATABASE_URL")
if not url:
    sys.exit("Set DPS_MIGRATION_DATABASE_URL first.")
command.upgrade(Config(str(ROOT / "backend" / "alembic.ini")), "head")
engine = create_engine(url)
with Session(engine) as s, s.begin():
    install_defaults(s)
    role = os.environ.get("DPS_DATABASE_APP_ROLE", "")
    if role:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", role):
            sys.exit("DPS_DATABASE_APP_ROLE is not a valid role name.")
        for sql in (
            f'GRANT USAGE ON SCHEMA dps TO "{role}"',
            f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA dps TO "{role}"',
            f'REVOKE UPDATE, DELETE ON dps.audit_events FROM "{role}"',
            f'REVOKE INSERT, UPDATE, DELETE ON dps.alembic_version FROM "{role}"',
        ):
            s.execute(text(sql))
    else:
        print("WARN  DPS_DATABASE_APP_ROLE is not set, so the database does not protect audit history.")
print("The registry is up to date.")
