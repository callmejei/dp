"""Read-only metadata connectors. They have no method that returns business rows."""

import os
from contextlib import contextmanager
from dataclasses import dataclass, field

import psycopg
import trino

from dps.core.jobs import PermanentError
from dps.core.models import Source
from dps.core.settings import Settings, split_list

NOT_EXPOSED = {"state": "not_exposed"}


@dataclass
class FoundAsset:
    catalog: str
    schema: str
    name: str
    object_type: str  # TABLE | VIEW
    columns: list[dict]  # name, type, nullable, comment
    comment: str | None = None
    keys: dict = field(default_factory=lambda: dict(NOT_EXPOSED))
    view_sql: str | None = None


def _password(source: Source) -> str:
    if not source.password_env.startswith("DPS_SOURCE_"):
        raise PermanentError("The password variable name must start with DPS_SOURCE_.")
    value = os.environ.get(source.password_env)
    if not value:
        raise PermanentError(f"The variable {source.password_env} is not set on this application.")
    return value


def _check_host(source: Source, settings: Settings) -> None:
    if source.host not in split_list(settings.allowed_hosts):
        raise PermanentError(f"The host of source {source.key} is not in DPS_ALLOWED_HOSTS.")


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class TrinoConnector:
    def __init__(self, source: Source, settings: Settings):
        _check_host(source, settings)
        self.source, self.settings = source, settings

    @contextmanager
    def _cursor(self):
        s = self.source
        verify = str(self.settings.ca_bundle) if self.settings.ca_bundle else True
        conn = trino.dbapi.connect(
            host=s.host,
            port=s.port,
            user=s.username,
            auth=trino.auth.BasicAuthentication(s.username, _password(s)),
            http_scheme="https",
            verify=verify,
            source="data-product-studio",
            request_timeout=60,
            session_properties={"query_max_run_time": "5m"},
        )
        try:
            yield conn.cursor()
        finally:
            conn.close()

    def _rows(self, cur, sql: str, params: list) -> list:
        cur.execute(sql, params)
        return cur.fetchall()

    def test(self) -> str:
        with self._cursor() as cur:
            return f"Trino {self._rows(cur, 'SELECT node_version FROM system.runtime.nodes LIMIT 1', [])[0][0]}"

    def scan(self, catalog: str, schema: str) -> list[FoundAsset]:
        info = f"{_ident(catalog)}.information_schema"
        with self._cursor() as cur:
            tables = self._rows(
                cur,
                f"SELECT table_name, table_type FROM {info}.tables WHERE table_schema = ?",
                [schema],
            )
            columns = self._rows(
                cur,
                f"SELECT table_name, column_name, data_type, is_nullable FROM {info}.columns "
                "WHERE table_schema = ? ORDER BY table_name, ordinal_position",
                [schema],
            )
            comments, views, column_comments = {}, {}, {}
            # Optional details: some connectors or permissions do not allow them.
            try:
                sql = "SELECT table_name, comment FROM system.metadata.table_comments"
                sql += " WHERE catalog_name = ? AND schema_name = ?"
                comments = dict(self._rows(cur, sql, [catalog, schema]))
            except trino.exceptions.TrinoUserError:
                pass
            try:
                sql = f"SELECT table_name, column_name, comment FROM {info}.columns"
                rows = self._rows(cur, sql + " WHERE table_schema = ? AND comment IS NOT NULL", [schema])
                column_comments = {(t, c): text for t, c, text in rows}
            except trino.exceptions.TrinoUserError:
                pass
            try:
                sql = f"SELECT table_name, view_definition FROM {info}.views WHERE table_schema = ?"
                views = dict(self._rows(cur, sql, [schema]))
            except trino.exceptions.TrinoUserError:
                pass
        by_table: dict[str, list] = {}
        for table, name, kind, nullable in columns:
            by_table.setdefault(table, []).append(
                {
                    "name": name,
                    "type": kind,
                    "nullable": nullable == "YES" if nullable else None,
                    "comment": column_comments.get((table, name)),
                }
            )
        return [
            FoundAsset(
                catalog=catalog,
                schema=schema,
                name=name,
                object_type="VIEW" if "VIEW" in kind else "TABLE",
                columns=by_table.get(name, []),
                comment=comments.get(name) or None,
                view_sql=views.get(name),
            )
            for name, kind in tables
        ]


class PostgresConnector:
    def __init__(self, source: Source, settings: Settings):
        _check_host(source, settings)
        self.source, self.settings = source, settings

    def _connect(self):
        s = self.source
        tls = {"sslmode": "disable"}
        if s.use_tls:
            tls = {"sslmode": "verify-full", "sslrootcert": str(self.settings.ca_bundle or "system")}
        elif self.settings.env == "office":
            raise PermanentError("Office sources must use TLS.")
        return psycopg.connect(
            host=s.host,
            port=s.port,
            dbname=s.database,
            user=s.username,
            password=_password(s),
            connect_timeout=10,
            application_name="data-product-studio",
            options="-c default_transaction_read_only=on -c statement_timeout=120000",
            **tls,
        )

    def test(self) -> str:
        with self._connect() as c:
            return "PostgreSQL " + c.execute("SHOW server_version").fetchone()[0]

    def scan(self, catalog: str, schema: str) -> list[FoundAsset]:
        with self._connect() as c:
            tables = c.execute(
                """SELECT c.oid, c.relname, c.relkind, obj_description(c.oid, 'pg_class'),
                          CASE WHEN c.relkind IN ('v','m') THEN pg_get_viewdef(c.oid) END
                   FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = %s AND c.relkind IN ('r','p','v','m','f') AND NOT c.relispartition
                     AND has_table_privilege(c.oid, 'SELECT')""",
                [schema],
            ).fetchall()
            oids = [t[0] for t in tables]
            columns = c.execute(
                """SELECT attrelid, attname, format_type(atttypid, atttypmod), NOT attnotnull,
                          col_description(attrelid, attnum)
                   FROM pg_attribute WHERE attrelid = ANY(%s) AND attnum > 0 AND NOT attisdropped
                   ORDER BY attrelid, attnum""",
                [oids],
            ).fetchall()
            keys = c.execute(
                """SELECT conrelid, contype::text,
                          ARRAY(SELECT a.attname::text FROM unnest(conkey) WITH ORDINALITY k(n, i)
                                JOIN pg_attribute a ON a.attrelid = conrelid AND a.attnum = k.n ORDER BY k.i),
                          confrelid::regclass::text,
                          ARRAY(SELECT a.attname::text FROM unnest(confkey) WITH ORDINALITY k(n, i)
                                JOIN pg_attribute a ON a.attrelid = confrelid AND a.attnum = k.n ORDER BY k.i)
                   FROM pg_constraint WHERE conrelid = ANY(%s) AND contype IN ('p','f')""",
                [oids],
            ).fetchall()
        found = []
        for oid, name, kind, comment, view_sql in tables:
            mine = [k for k in keys if k[0] == oid]
            found.append(
                FoundAsset(
                    catalog=catalog,
                    schema=schema,
                    name=name,
                    object_type="VIEW" if kind in ("v", "m") else "TABLE",
                    columns=[
                        {"name": n, "type": t, "nullable": null, "comment": text}
                        for o, n, t, null, text in columns
                        if o == oid
                    ],
                    comment=comment,
                    keys={
                        "state": "known",
                        "primary": next((k[2] for k in mine if k[1] == "p"), []),
                        "foreign": [{"columns": k[2], "table": k[3], "references": k[4]} for k in mine if k[1] == "f"],
                    },
                    view_sql=view_sql,
                )
            )
        return found


def connect(source: Source, settings: Settings):
    return {"trino": TrinoConnector, "postgres": PostgresConnector}[source.kind](source, settings)
