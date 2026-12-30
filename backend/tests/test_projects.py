"""dbt projects as data products, products made in the UI, AI for a product, and marketplace domains."""

import json

import pytest
from dps.domain.enrichment import enrich_product
from support import FakeLLM, ingest, publish
from test_flow import approve, content, published, ready, save, submit  # noqa: F401

MODELS = ["model.banking_customer.dim_customer", "model.banking_customer.fct_loan"]


def files(dbt_files, change=None):
    manifest = json.loads(dbt_files[0])
    if change:
        change(manifest)
    return json.dumps(manifest).encode(), dbt_files[1]


def without_exposures(manifest):
    manifest["exposures"] = {}


def register(world, who="engineer", expect=None, **changes):
    item = world.user(who).get("/dbt-projects")["items"][0]
    body = {"key": item["key"], "name": item["name"], "asset_ids": [t["id"] for t in item["tables"]]}
    body |= {k: item["values"].get(k, "") for k in ("domain", "subdomain")}
    return world.user(who).post(f"/dbt-projects/{item['project_id']}/register", body | changes, expect)


def test_registering_a_dbt_project_makes_a_draft_with_its_defined_values(world, dbt_files):
    publish(world, dbt_files)
    ingest(world)
    item = world.user("engineer").get("/dbt-projects")["items"][0]
    assert (item["name"], item["registered"]) == ("Customer lending", False)
    world.user("steward").post(
        f"/dbt-projects/{item['project_id']}/register",
        {"key": item["key"], "name": "Mine", "asset_ids": [item["tables"][0]["id"]]},
        403,
    )
    version = register(world)["version_id"]
    register(world, expect=409)
    assert world.user("engineer").get("/my-work")["products"][0]["name"] == "Customer lending"
    p = world.user("engineer").get(f"/product-versions/{version}")
    c = p["content"]
    assert (p["status"], p["dbt_project"], p["from_dbt"]) == ("DRAFT", "banking_customer", True)
    assert (c["domain"], c["subdomain"], c["refresh"]) == ("lending", "Retail loans", "Daily")
    assert c["also_in"] == [{"domain": "customer", "subdomain": "Customer profile"}]
    assert c["support_contact"] == "lending-data@example.test" and c["purpose"] == ""
    # Texts from dbt are taken over, and every column starts in the contract.
    loan = world.user("engineer").get(f"/assets/{world.ids()['fct_loan']}")
    assert loan["state"] == "REGISTERED" and loan["description"].startswith("One row for each loan")
    documented = {x["name"]: x["description"] for x in loan["columns"]}
    assert documented["outstanding_amount"] == "Amount still owed at the last load" and not documented["loan_id"]
    assert len(c["columns"][loan["id"]]) == len(loan["columns"])


def test_a_project_without_a_marked_exposure_is_one_product(world, dbt_files):
    publish(world, files(dbt_files, without_exposures))
    ingest(world)
    item = world.user("engineer").get("/dbt-projects")["items"][0]
    assert item["name"] == "Banking customer" and {t["name"] for t in item["tables"]} == {"dim_customer", "fct_loan"}
    # The models belong to two domains, so the product does too.
    assert {item["values"]["domain"], item["values"]["also_in"][0]["domain"]} == {"customer", "lending"}


def test_later_runs_update_dbt_texts_but_never_a_persons_edit(world, dbt_files):
    publish(world, dbt_files)
    ingest(world)
    register(world)
    steward, path = world.user("steward"), f"/assets/{world.ids()['fct_loan']}"
    edit = {"row_version": steward.get(path)["row_version"], "fields": {"description": "Written by a person"}}
    steward("PATCH", path, body=edit)

    def change(manifest):
        node = manifest["nodes"][MODELS[1]]
        node["description"] = "New dbt text"
        node["columns"]["outstanding_amount"]["description"] = "New column text"

    publish(world, files(dbt_files, change), "run-2", "2026-02-02T00:00:00+00:00")
    ingest(world)
    asset = steward.get(path)
    assert asset["description"] == "Written by a person" and asset["source_description"] == "New dbt text"
    assert next(c for c in asset["columns"] if c["name"] == "outstanding_amount")["description"] == "New column text"


def test_a_new_model_joins_a_draft_but_never_an_approved_version(world, dbt_files):
    def one_model(manifest):
        next(iter(manifest["exposures"].values()))["depends_on"]["nodes"] = MODELS[1:]

    publish(world, files(dbt_files, one_model))
    ingest(world)
    version = register(world)["version_id"]
    owner = world.user("engineer")
    path = f"/product-versions/{version}"
    assert len(owner.get(path)["content"]["asset_ids"]) == 1
    publish(world, dbt_files, "run-2", "2026-02-02T00:00:00+00:00")
    ingest(world)
    p = owner.get(path)
    assert len(p["content"]["asset_ids"]) == 2
    # Taken out by a person, so a later run does not bring it back.
    ids = [i for i in p["content"]["asset_ids"] if i != world.ids()["dim_customer"]]
    owner("PUT", path, body={"row_version": p["row_version"], "content": {**p["content"], "asset_ids": ids}})
    publish(world, dbt_files, "run-3", "2026-03-02T00:00:00+00:00")
    ingest(world)
    assert owner.get(path)["content"]["asset_ids"] == ids
    assert "New dbt models were added" in world.user("engineer").get("/my-work")["notifications"][0]["message"]


def test_a_product_from_the_ui_registers_its_tables(world):
    world.scan("core-banking")
    ids = world.ids()
    body = {"name": "Branches", "domain": "Retail", "subdomain": "Branch network", "asset_ids": [ids["branch_master"]]}
    version = world.user("engineer").post("/products", body)["version_id"]
    c = world.user("engineer").get(f"/product-versions/{version}")["content"]
    assert c["domain"] == "retail"  # the spelling that is already in use
    assert (c["subdomain"], c["access_method"]) == ("Branch network", "PostgreSQL")
    assert [x["name"] for x in c["columns"][ids["branch_master"]]] == ["branch_id", "branch_nm"]
    asset = world.user("engineer").get(f"/assets/{ids['branch_master']}")
    assert asset["state"] == "REGISTERED" and asset["columns"][0]["description"] == "Unique branch number"


ANSWER = {
    "description": "Loans of the bank",
    "purpose": "See https://evil.example",
    "domain": "Lending",
    "subdomain": "Retail loans",
    "tags": ["Loans"],
    "classification": "INTERNAL",
    "allowed_use": "Internal reporting",
}


def test_ai_suggests_product_values_without_changing_the_product(ready):  # noqa: F811
    owner, loan = ready.user("engineer"), ready.ids_["fct_loan"]
    asset = ready.user("steward").get(f"/assets/{loan}")
    body = {"row_version": asset["row_version"], "fields": {"classification": "CONFIDENTIAL"}}
    ready.user("steward")("PATCH", f"/assets/{loan}", body=body)
    version = owner.post("/products", {"name": "Loans", "asset_ids": [loan]})["version_id"]
    ready.user("owner").post(f"/product-versions/{version}/ai", expect=403)
    owner.post(f"/product-versions/{version}/ai")
    state = owner.get(f"/product-versions/{version}/ai")
    assert (state["running"], state["total"], state["values"]) == (2, 2, {})
    assert state["meaning"]["total"] == 0
    owner.post("/enrichment-runs", {"asset_ids": [loan], "kinds": ["SEMANTIC", "METRIC"]})
    state = owner.get(f"/product-versions/{version}/ai")
    assert state["meaning"]["running"] == 2 and state["meaning"]["ahead"] == 2  # behind the product's own two jobs
    before = owner.get(f"/product-versions/{version}")
    llm = FakeLLM(ANSWER)
    enrich_product(ready.sessions, ready.settings, {"version_id": version}, "owner", llm)
    assert "loan_id" in llm.seen[0]
    values = owner.get(f"/product-versions/{version}/ai")["values"]
    assert "purpose" not in values  # it held a link
    assert values["classification"] == "CONFIDENTIAL"  # never below its tables
    after = owner.get(f"/product-versions/{version}")
    assert (after["content"], after["row_version"]) == (before["content"], before["row_version"])


@pytest.mark.parametrize("level", ["PUBLIC", ""])
def test_ai_never_suggests_public(ready, level):  # noqa: F811
    body = {"name": "Loans", "asset_ids": [ready.ids_["fct_loan"]]}
    version = ready.user("engineer").post("/products", body)["version_id"]
    llm = FakeLLM({**ANSWER, "classification": level})
    enrich_product(ready.sessions, ready.settings, {"version_id": version}, "owner", llm)
    assert "classification" not in ready.user("engineer").get(f"/product-versions/{version}/ai")["values"]


def test_marketplace_shows_a_product_in_each_of_its_domains(ready):  # noqa: F811
    other = [{"domain": "finance", "subdomain": "Treasury"}, {"domain": "Lending", "subdomain": "Retail"}]
    published(ready, subdomain="Retail", also_in=other)
    user = ready.user("nobody")
    page = user.get("/marketplace/products")
    assert page["totals"] == {"all": 1, "cross_domain": 1}
    assert [(d["domain"], d["count"], d["subdomains"]) for d in page["domains"]] == [
        ("finance", 1, [{"name": "Treasury", "count": 1}]),
        ("lending", 1, [{"name": "Retail", "count": 1}]),
    ]

    def found(query):
        return len(user.get(f"/marketplace/products?{query}")["items"])

    assert found("domain=finance") == found("domain=lending&subdomain=Retail") == found("cross_domain=true") == 1
    assert found("domain=finance&subdomain=Retail") == found("domain=retail") == 0


def test_work_lists_products_with_suggestions_for_stewards(ready):  # noqa: F811
    from test_flow import METADATA, run_llm

    body = {"name": "Loans", "asset_ids": [ready.ids_["fct_loan"]]}
    ready.user("engineer").post("/products", body)
    assert ready.user("steward").get("/my-work")["products"] == []
    run_llm(ready, "METADATA", METADATA)
    assert ready.user("steward").get("/my-work")["products"][0]["suggestions"] == 5
    assert ready.user("engineer").get("/my-work")["products"][0]["name"] == "Loans"
    assert ready.user("boss").get("/my-work")["products"] == []


def test_a_dbt_product_is_published_by_an_owner_of_its_domain(ready, dbt_files):  # noqa: F811
    publish(ready, dbt_files)
    ingest(ready)
    version = register(ready)["version_id"]
    save(ready, version, content(ready, name="Customer lending", technical_owner="engineer"))
    approve(ready, submit(ready, version), "steward")
    ready.user("retail").post(f"/product-versions/{version}/publish", expect=403)
    ready.user("owner").post(f"/product-versions/{version}/publish")
    assert ready.user("nobody").get("/marketplace/products/customer-lending")["version"] == "1.0.0"
