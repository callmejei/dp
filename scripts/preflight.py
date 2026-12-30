"""Checks every connection before the applications start. Never prints secrets.

Run it in CML with the same variables as the applications:
    backend/.venv/bin/python scripts/preflight.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from pydantic import BaseModel, ValidationError

failed = False


def report(level: str, name: str, text: str) -> None:
    global failed
    failed |= level == "FAIL"
    print(f"{level:<5} {name:<16} {text}")


def check(name: str, work, optional: bool = False) -> None:
    try:
        result = work()
        level, text = result if isinstance(result, tuple) else ("PASS", result)
        report(level, name, text)
    except Exception as exc:
        # Library messages can contain addresses or accounts, so only our own messages are shown in full.
        from dps.adapters.artifacts import ArtifactError
        from dps.adapters.llm import LLMError
        from dps.adapters.portal import PortalUnavailable
        from dps.core.jobs import PermanentError

        own = isinstance(exc, (ArtifactError, LLMError, PermanentError, PortalUnavailable, RuntimeError))
        text = str(exc) if own else type(exc).__name__
        report("WARN" if optional else "FAIL", name, text)


version = sys.version_info
report("PASS" if version[:2] == (3, 12) else "WARN", "Python", ".".join(map(str, version[:3])))
try:
    from dps.core.settings import Settings

    settings = Settings()
except ValidationError as exc:
    for e in exc.errors():
        report("FAIL", "Settings", f"DPS_{'_'.join(map(str, e['loc'])).upper()}: {e['msg']}")
    sys.exit(1)
report("PASS", "Settings", f"environment {settings.env}")

from dps.adapters.artifacts import make_store
from dps.adapters.llm import make_llm
from dps.adapters.portal import RestPortal
from dps.adapters.sources import connect
from dps.core.access import GroupDirectory
from dps.core.db import check_revision, make_sessions
from dps.core.models import Source
from sqlalchemy import select, text

sessions = make_sessions(settings.database_url.get_secret_value())


def registry():
    with sessions() as s:
        number = s.scalar(text("SHOW server_version"))
        check_revision(sessions)
        if s.scalar(text("SELECT has_table_privilege('dps.audit_events', 'DELETE')")):
            return "WARN", f"PostgreSQL {number}; this account can delete audit history"
    return f"PostgreSQL {number}, tables up to date"


def directory():
    if not settings.ldap_url:
        raise RuntimeError("DPS_LDAP_URL is not set")
    user = sys.argv[1] if len(sys.argv) > 1 else ""
    groups = GroupDirectory(settings).lookup(user or "preflight-check")
    if not user:
        return "connected. Add your user name to this command to list your groups"
    return ("PASS" if groups else "WARN"), f"{user} is in: {', '.join(sorted(groups)) or 'no groups found'}"


def artifacts():
    store = make_store(settings)
    counts = [f"{e}: {len(store.completed_runs(e))} completed runs" for e in settings.environments]
    return f"{settings.artifact_store}, {', '.join(counts)}"


class Echo(BaseModel):
    ok: bool


def llm():
    answer, model = make_llm(settings).generate("Set ok to true.", {"check": 1}, Echo)
    return f"{model} answered with valid JSON"


def portal():
    if settings.portal_mode == "manual":
        return "SKIP", "manual mode"
    RestPortal(settings).find("00000000-0000-0000-0000-000000000000")
    return "connected; no request was made"


check("Registry", registry)
check("AD groups", directory)
check("dbt artifacts", artifacts)
check("LLM", llm, optional=True)
check("Access portal", portal, optional=True)
try:
    with sessions() as s:
        rows = s.scalars(select(Source)).all()
    for source in rows:
        check(f"{source.key}"[:16], lambda source=source: connect(source, settings).test())
    if not rows:
        report("SKIP", "Data sources", "none yet; add them in Administration")
except Exception:
    report("SKIP", "Data sources", "the registry is not ready")
sys.exit(1 if failed else 0)
