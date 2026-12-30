"""dbt ingestion, scanning, merging and change detection."""

import pytest
from dps.domain.assets import compare, type_change
from dps.domain.dbt import DbtFormatError, parse
from support import column, ingest, publish


def test_real_dbt_output_is_parsed(dbt_files):
    data = parse(*dbt_files)
    assert {a.object_name for a in data.assets} == {"dim_customer", "fct_loan"}  # staging has no table
    loan = next(a for a in data.assets if a.object_name == "fct_loan")
    assert (loan.catalog, loan.schema, loan.object_type) == ("lakehouse", "lending_mart", "TABLE")
    assert "outstanding_amount" in [c["name"] for c in loan.columns]
    relation = next(t for t in loan.details["tests"] if t["name"] == "relationships")
    assert relation == {"name": "relationships", "column": "customer_id", "to": "dim_customer", "field": "customer_id"}
    assert loan.details["hints"] == {"domain": "lending", "concept": "banking:Loan"}


def test_unknown_manifest_versions_are_refused(dbt_files):
    old = dbt_files[0].replace(b"manifest/v12.json", b"manifest/v10.json")
    with pytest.raises(DbtFormatError, match="v10 is not supported"):
        parse(old, None)
    with pytest.raises(DbtFormatError):
        parse(b"[]", None)


def test_missing_catalog_is_only_a_warning(dbt_files):
    data = parse(dbt_files[0], None)
    assert data.warnings and data.assets


def test_dbt_and_scan_make_one_asset(world, dbt_files):
    world.scan()
    publish(world, dbt_files)
    assert ingest(world)["done"] == 1
    world.scan()
    found = world.user("engineer").get("/assets?q=fct_loan")
    assert found["total"] == 1 and found["items"][0]["origins"] == ["DBT", "SCAN"]
    detail = world.user("engineer").get(f"/assets/{found['items'][0]['id']}")
    assert {u["name"] for u in detail["upstream"]} == {"dim_customer", "stg_loan"}
    assert detail["columns"][0]["type"] == "bigint"


def test_table_seen_through_trino_is_not_a_duplicate(world):
    world.scan("core-banking")
    world.sources.put("trino-main", "corepg", "core", "branch_master", [column("branch_id", "integer")])
    world.scan()
    found = world.user("engineer").get("/assets?q=branch_master")
    assert found["total"] == 1
    # The direct view knows more, so the weaker one does not replace it.
    detail = world.user("engineer").get(f"/assets/{found['items'][0]['id']}")
    assert len(detail["columns"]) == 2 and detail["changes"] == []


def test_runs_are_handled_safely(world, dbt_files):
    publish(world, dbt_files, "run-new", "2026-03-01T00:00:00+00:00")
    publish(world, dbt_files, "run-unfinished", success=False)
    assert ingest(world) == {"done": 1, "failed": 0, "skipped": 0}
    publish(world, dbt_files, "run-late", "2026-02-01T00:00:00+00:00")
    publish(world, dbt_files, "run-bad", "2026-04-01T00:00:00+00:00", files={"manifest.json": {"sha256": "0"}})
    publish(world, dbt_files, "run-wrong-source", "2026-04-02T00:00:00+00:00", source_key="nope")
    assert ingest(world) == {"done": 0, "failed": 2, "skipped": 1}
    assert ingest(world) == {"done": 0, "failed": 0, "skipped": 0}  # each run once


def test_first_live_scan_after_dbt_is_not_reported_as_a_change(world, dbt_files):
    publish(world, dbt_files)
    ingest(world)
    columns = [column(c["name"]) for c in next(a for a in parse(*dbt_files).assets if a.name == "fct_loan").columns]
    world.sources.put("trino-main", "lakehouse", "lending_mart", "fct_loan", columns)
    world.sources.put("trino-main", "lakehouse", "lending_mart", "dim_customer", [])
    world.scan()
    assert world.user("engineer").get(f"/assets/{world.ids()['fct_loan']}")["changes"] == []


def test_missing_table_comes_back(world):
    world.scan()
    asset = world.ids()["fct_loan"]
    world.user("engineer").post("/assets/register", {"ids": [asset]})
    kept = world.sources.tables.pop(("trino-main", "lakehouse", "lending_mart"))
    world.scan()
    assert world.user("engineer").get(f"/assets/{asset}")["state"] == "MISSING"
    world.sources.tables[("trino-main", "lakehouse", "lending_mart")] = kept
    world.scan()
    assert world.user("engineer").get(f"/assets/{asset}")["state"] == "REGISTERED"


def test_failed_scan_does_not_mark_tables_missing(world):
    world.scan()
    world.sources.broken = True
    with pytest.raises(Exception, match="ConnectionError"):
        world.scan()
    assert world.user("engineer").get(f"/assets/{world.ids()['fct_loan']}")["state"] == "DISCOVERED"


@pytest.mark.parametrize(
    "old, new, severity",
    [
        ("integer", "bigint", "POTENTIAL"),
        ("bigint", "integer", "BREAKING"),
        ("decimal(18,2)", "decimal(20,2)", "POTENTIAL"),
        ("decimal(18,2)", "decimal(18,4)", "BREAKING"),
        ("varchar(80)", "varchar", "POTENTIAL"),
        ("varchar", "varchar(80)", "BREAKING"),
        ("varchar(80)", "varchar(40)", "BREAKING"),
        ("date", "varchar", "BREAKING"),
    ],
)
def test_type_changes(old, new, severity):
    assert type_change(old, new) == severity


def test_column_changes():
    a = {"object_type": "TABLE", "columns": [column("x"), column("y", nullable=False)]}
    b = {"object_type": "TABLE", "columns": [column("y", nullable=True), column("z")]}
    assert [(c[0], c[1]) for c in compare(a, b)] == [
        ("COLUMN_ADDED", "NON_BREAKING"),
        ("COLUMN_REMOVED", "BREAKING"),
        ("NULLABLE", "POTENTIAL"),
    ]
    assert compare(a, a) == []
