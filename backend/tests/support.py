"""Helpers and fixtures. Tests use a real PostgreSQL database, emptied for each test."""

import base64
import hashlib
import json
import os
import time

import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from dps.adapters.sources import FoundAsset
from dps.api.app import create_app
from dps.core.access import GroupDirectory
from dps.core.models import Asset, Base, CatalogMapping, RoleMapping, Source, SourceScope
from dps.core.settings import Settings
from dps.domain import assets, products
from dps.worker import handlers
from fastapi.testclient import TestClient
from ldap3.core.exceptions import LDAPSocketOpenError
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

URL = os.environ.get("DPS_TEST_DATABASE_URL", "postgresql+psycopg://postgres:test@test-db/test")
KEY = Ed25519PrivateKey.generate()
PUBLIC = "test:" + base64.b64encode(KEY.public_key().public_bytes_raw()).decode()
HUB = "hub-service"

GROUPS = {
    "admin": "admins",
    "engineer": "engineers",
    "owner": "owners",
    "boss": "owners",
    "retail": "retail-team",
    "steward": "stewards",
    "steward2": "stewards",
}
ROLES = [
    ("engineers", "data_engineer", ""),
    ("owners", "product_owner", ""),
    ("retail-team", "data_engineer", "retail"),
    ("retail-team", "product_owner", "retail"),
    ("stewards", "steward", ""),
]


def make_settings(**changes):
    values = {
        "env": "local",
        "database_url": URL,
        "hub_public_key": PUBLIC,
        "hub_service_user": HUB,
        "bootstrap_admin_group": "admins",
        "allowed_hosts": "trino.test,pg.test",
        "llm_base_url": "http://llm.test/v1",
        "llm_model": "test-model",
        "artifact_store": "local",
        "portal_mode": "rest",
        "portal_base_url": "http://portal.test",
        "portal_token": "x",
    }
    return Settings(**{**values, **changes})


def make_token(user="owner", key=KEY, algorithm="EdDSA", **changes):
    now = int(time.time())
    claims = {"iss": "hub-ui", "aud": "dps", "sub": user, "iat": now, "exp": now + 60, **changes}
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm=algorithm)


class FakeDirectory(GroupDirectory):
    down = False

    def lookup(self, username):
        if self.down:
            raise LDAPSocketOpenError("down")
        return frozenset({GROUPS[username]} if username in GROUPS else ())


class User:
    def __init__(self, client, name):
        self.client, self.name = client, name

    def __call__(self, method, path, expect=200, body=None, **headers):
        headers = {"REMOTE-USER": HUB, "X-Hub-Identity": make_token(self.name), **headers}
        reply = self.client.request(method, "/api/v1" + path, headers=headers, json=body)
        assert reply.status_code == expect, f"{method} {path} as {self.name}: {reply.status_code} {reply.text}"
        return reply.json()

    def get(self, path, expect=200):
        return self("GET", path, expect)

    def post(self, path, body=None, expect=None, **headers):
        if expect:
            return self("POST", path, expect, body or {}, **headers)
        headers = {"REMOTE-USER": HUB, "X-Hub-Identity": make_token(self.name), **headers}
        reply = self.client.post("/api/v1" + path, headers=headers, json=body or {})
        assert reply.status_code < 300, f"{path} as {self.name}: {reply.status_code} {reply.text}"
        return reply.json()


def column(name, kind="bigint", nullable=True, comment=None):
    return {"name": name, "type": kind, "nullable": nullable, "comment": comment}


class FakeSources:
    """What each source shows, by (source key, catalog, schema)."""

    def __init__(self):
        self.tables = {}
        self.broken = False

    def put(self, key, catalog, schema, name, columns, **more):
        self.tables.setdefault((key, catalog, schema), {})[name] = FoundAsset(
            catalog=catalog, schema=schema, name=name, object_type="TABLE", columns=columns, **more
        )

    def connect(self, source, settings):
        outer = self

        class Connector:
            def scan(self, catalog, schema):
                if outer.broken:
                    raise ConnectionError("no route")
                return list(outer.tables.get((source.key, catalog, schema), {}).values())

        return Connector()


@pytest.fixture(scope="session")
def database():
    os.environ["DPS_MIGRATION_DATABASE_URL"] = URL
    engine = create_engine(URL)
    with engine.begin() as c:
        c.execute(text("DROP SCHEMA IF EXISTS dps CASCADE"))
    command.upgrade(Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini")), "head")
    return engine


class World:
    def __init__(self, engine, monkeypatch, tmp_path):
        self.sessions = sessionmaker(engine, expire_on_commit=False)
        self.settings = make_settings(artifact_root=str(tmp_path))
        self.root = tmp_path
        self.directory = FakeDirectory(self.settings)
        self.client = TestClient(create_app(self.settings, self.directory))
        self.sources = FakeSources()
        monkeypatch.setattr(assets, "connect", self.sources.connect)

    def user(self, name):
        return User(self.client, name)

    def scan(self, key="trino-main"):
        with self.sessions() as s:
            source_id = s.scalar(select(Source.id).where(Source.key == key))
        return assets.scan_source(self.sessions, self.settings, source_id)

    def ids(self):
        with self.sessions() as s:
            return {a.object_name: a.id for a in s.scalars(select(Asset))}

    def handlers(self):
        return handlers(self.sessions, self.settings)


@pytest.fixture
def world(database, monkeypatch, tmp_path):
    tables = ", ".join(f"dps.{t.name}" for t in Base.metadata.sorted_tables)
    with database.begin() as c:
        c.execute(text("SET LOCAL lock_timeout = '10s'"))  # a session left open fails the test instead of hanging
        c.execute(text(f"TRUNCATE {tables} CASCADE"))
    w = World(database, monkeypatch, tmp_path)
    with w.sessions() as s, s.begin():
        products.install_defaults(s)
        s.add_all(RoleMapping(group_name=g, role=r, domain=d) for g, r, d in ROLES)
        common = {"port": 1, "username": "u", "password_env": "DPS_SOURCE_X"}
        trino = Source(key="trino-main", kind="trino", host="trino.test", **common)
        trino.scopes = [
            SourceScope(catalog="lakehouse", schema_name="lending_mart"),
            SourceScope(catalog="corepg", schema_name="core"),
        ]
        core = Source(key="core-banking", kind="postgres", host="pg.test", database="corebank", **common)
        core.scopes = [SourceScope(catalog="corebank", schema_name="core")]
        s.add_all([trino, core])
        s.flush()
        s.add(CatalogMapping(trino_source_id=trino.id, catalog="corepg", postgres_source_id=core.id))
    loan = [column("loan_id"), column("customer_id"), column("outstanding_amount", "decimal(18,2)")]
    w.sources.put("trino-main", "lakehouse", "lending_mart", "fct_loan", loan)
    branch = [
        column("branch_id", "integer", False, "Unique branch number"),
        column("branch_nm", "character varying(80)"),
    ]
    w.sources.put("core-banking", "corebank", "core", "branch_master", branch)
    return w


FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


@pytest.fixture
def dbt_files():
    def read(name):
        with open(os.path.join(FIXTURES, name), "rb") as f:
            return f.read()

    return read("manifest.json"), read("catalog.json")


def publish(world, raw_files, run_id="run-1", at="2026-01-02T00:00:00+00:00", success=True, **meta):
    folder = world.root / "prod" / "banking_customer" / run_id
    folder.mkdir(parents=True)
    names = dict(zip(("manifest.json", "catalog.json"), raw_files, strict=True))
    for name, raw in names.items():
        (folder / name).write_bytes(raw)
    body = {
        "project": "banking_customer",
        "environment": "prod",
        "run_id": run_id,
        "source_key": "trino-main",
        "generated_at": at,
        "files": {n: {"sha256": hashlib.sha256(r).hexdigest()} for n, r in names.items()},
        **meta,
    }
    (folder / "metadata.json").write_text(json.dumps(body))
    if success:
        (folder / "_SUCCESS").touch()


def ingest(world):
    return assets.ingest_artifacts(world.sessions, world.settings)


class FakeLLM:
    """Gives fixed answers in place of a model."""

    def __init__(self, answer):
        self.answer, self.seen = answer, []

    def generate(self, instructions, data, answer):
        self.seen.append(json.dumps(data))
        value = self.answer(data) if callable(self.answer) else self.answer
        return answer.model_validate(value), "test-model"
