"""Roles, audit, jobs, HDFS reads, the LLM client and portal client."""

import importlib.util
import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from dps.adapters.artifacts import HdfsCliStore
from dps.adapters.llm import LLMError, OpenAICloudLLM, OpenAIStyleLLM, extract_json, make_llm
from dps.adapters.portal import RestPortal
from dps.core import jobs
from dps.core.access import PERMISSIONS, GroupDirectory
from dps.core.db import utcnow
from dps.core.jobs import PermanentError, claim, enqueue, progress, run_job, run_schedules
from dps.core.models import (
    ApprovalRequest,
    AuditEvent,
    Job,
    Product,
    ProductVersion,
    RoleMapping,
    WorkflowDefinition,
)
from pydantic import BaseModel
from sqlalchemy import func, select


# ---------------------------------------------------------------- roles
def test_menu_permissions_follow_groups(world):
    assert world.user("steward").get("/me")["roles"] == ["consumer", "steward"]
    assert "admin" in world.user("admin").get("/me")["permissions"]
    assert world.user("nobody").get("/me")["permissions"] == []
    can = {name: world.user(name).get("/me")["permissions"] for name in ("admin", "engineer", "steward", "owner")}
    assert set(can["admin"]) == set(PERMISSIONS)
    assert "product.edit" in can["engineer"] and "product.publish" not in can["engineer"]
    assert "approval.decide" in can["steward"] and "product.edit" not in can["steward"]
    assert can["owner"] == ["catalog.read", "product.publish"]


@pytest.mark.parametrize(
    "who, method, path",
    [
        ("nobody", "GET", "/assets"),
        ("nobody", "GET", "/products"),
        ("owner", "GET", "/admin/sources"),
        ("owner", "GET", "/audit-events"),
        ("steward", "POST", "/dbt-projects/check"),
        ("owner", "POST", "/assets/register"),
        ("engineer", "GET", "/admin/roles"),
    ],
)
def test_roles_are_enforced(world, who, method, path):
    world.user(who)(method, path, 403, {"ids": ["x"]} if method == "POST" else None)


def test_directory_failure_removes_privileges_after_the_cache_expires(world):
    owner = world.user("owner")
    owner.get("/products")
    world.directory.down = True
    owner.get("/products")  # still cached
    world.settings.role_cache_seconds = 0
    owner.get("/products", 403)
    me = owner.get("/me")
    assert me["roles"] == ["consumer"] and me["roles_verified"] is False
    owner.get("/marketplace/products")  # browsing still works


def test_ldap_filter_input_is_escaped(world, monkeypatch):
    seen = []

    class Fake:
        response = []

        def __init__(self, *a, **k): ...
        def __enter__(self):
            return self

        def __exit__(self, *a): ...
        def search(self, base, query, **k):
            seen.append(query)

    monkeypatch.setattr("dps.core.access.Connection", Fake)
    world.settings.ldap_url = "ldap://x"
    assert GroupDirectory(world.settings).lookup("a)(uid=*") == frozenset()
    assert seen == ["(sAMAccountName=a\\29\\28uid=\\2a)"]


# ---------------------------------------------------------------- jobs
def count(world, status):
    with world.sessions() as s:
        return s.scalar(select(func.count()).where(Job.status == status))


def test_same_work_is_queued_once(world):
    with world.sessions() as s, s.begin():
        assert enqueue(s, "a", {"x": 1}, "u") == enqueue(s, "a", {"x": 1}, "u")
        assert enqueue(s, "a", {"x": 2}, "u") != enqueue(s, "a", {"x": 1}, "u")


def test_job_from_a_dead_worker_is_taken_over_once(world):
    with world.sessions() as s, s.begin():
        enqueue(s, "a", {}, "u")
    first = claim(world.sessions)
    assert claim(world.sessions) is None
    with world.sessions() as s, s.begin():
        s.get(Job, first.id).lease_until = utcnow() - timedelta(seconds=1)
    second = claim(world.sessions)
    assert (second.id, second.attempts) == (first.id, 2)
    run_job(world.sessions, {"a": lambda p, j: {"by": 2}}, second)
    run_job(world.sessions, {"a": lambda p, j: {"by": 1}}, first)  # the first worker wakes up too late
    with world.sessions() as s:
        assert s.get(Job, first.id).result == {"by": 2}


def test_ai_work_leaves_room_for_the_rest(world):
    with world.sessions() as s, s.begin():
        enqueue(s, "enrich", {"columns": 97}, "u", dedupe="wide")
        enqueue(s, "enrich", {"columns": 5}, "u", dedupe="small")
        enqueue(s, "portal_poll", {}, "u", dedupe="poll")
    with world.sessions() as s:
        assert progress(s, ["small"])["ahead"] == 1
    assert claim(world.sessions, 0).dedupe_key == "poll"
    assert claim(world.sessions, 0) is None  # never AI
    assert claim(world.sessions, 1).dedupe_key == "small"
    assert claim(world.sessions, 1) is None  # never a wide table
    assert claim(world.sessions, 2).dedupe_key == "wide"


def test_failures_retry_and_permanent_failures_do_not(world):
    def broken(payload, job):
        raise payload["kind"] == "final" and PermanentError("no") or ValueError("again")

    with world.sessions() as s, s.begin():
        enqueue(s, "a", {"kind": "final"}, "u")
    run_job(world.sessions, {"a": broken}, claim(world.sessions))
    assert count(world, "FAILED") == 1
    with world.sessions() as s, s.begin():
        enqueue(s, "a", {"kind": "retry"}, "u")
    run_job(world.sessions, {"a": broken}, claim(world.sessions))
    assert count(world, "QUEUED") == 1
    assert claim(world.sessions) is None  # waits before the next try


def test_old_finished_jobs_are_removed(world):
    old = utcnow() - timedelta(days=20)
    with world.sessions() as s, s.begin():
        for status in ("DONE", "FAILED"):
            s.add(Job(kind="a", dedupe_key=status, status=status, created_by="u", finished_at=old))
    assert jobs.remove_old(world.sessions) == {"removed": 1}
    assert count(world, "FAILED") == 1


def test_schedules_run_once_per_period(world):
    for _ in range(3):
        run_schedules(world.sessions, {"scan_all": 3600})
    assert count(world, "QUEUED") == 1


# ---------------------------------------------------------------- HDFS command line
def test_hdfs_log_lines_do_not_damage_files(world, tmp_path, monkeypatch):
    script = tmp_path / "hdfs"
    script.write_text(
        "#!/bin/sh\necho '2026 WARN noise 99'\n"
        'case "$2" in\n -ls) echo "/r/prod/shop/run-1/_SUCCESS"; echo "/r/prod/bad name/run/_SUCCESS";;\n'
        ' -stat) echo 3;;\n -get) printf abc > "$4";;\nesac\n'
    )
    script.chmod(0o755)
    store = HdfsCliStore(world.settings.model_copy(update={"hdfs_command": str(script), "artifact_root": "/r"}))
    assert store.completed_runs("prod") == [("shop", "run-1")]
    assert store.read("prod", "shop", "run-1", "manifest.json") == b"abc"


# ---------------------------------------------------------------- LLM
class Answer(BaseModel):
    ok: bool


def llm(settings, *answers):
    queue, seen = list(answers), []

    def reply(request):
        seen.append(json.loads(request.content))
        item = queue.pop(0)
        if isinstance(item, int):
            return httpx.Response(item)
        return httpx.Response(200, json={"choices": [{"message": {"content": item}}]})

    return OpenAIStyleLLM(settings, httpx.MockTransport(reply)), seen


@pytest.mark.parametrize(
    "text",
    ['{"ok": true}', '<think>{"ok": false}</think>\n{"ok": true}', 'hmm</think>```json\n{"ok": true}\n```'],
)
def test_reasoning_and_fences_are_removed(text):
    assert extract_json(text) == '{"ok": true}'


def test_the_office_gateway_format(world):
    """The reasoning comes in its own field, and the answer starts with blank lines."""
    seen, finish = [], "stop"

    def reply(request):
        seen.append(request)
        message = {"content": '\n\n{"ok": true}', "role": "assistant", "reasoning_content": "Is {ok} false?\n"}
        choice = {"finish_reason": finish, "index": 0, "message": message, "provider_specific_fields": {}}
        return httpx.Response(200, json={"id": "chatcmpl-1", "model": "model-FP16", "choices": [choice]})

    settings = world.settings.model_copy(update={"llm_base_url": "https://llm.example.test/v1"})
    client = OpenAIStyleLLM(settings, httpx.MockTransport(reply))
    assert client.generate("x", {}, Answer)[0].ok
    assert str(seen[0].url) == "https://llm.example.test/v1/chat/completions"
    finish = "length"
    with pytest.raises(PermanentError, match="DPS_LLM_MAX_TOKENS"):
        client.generate("x", {}, Answer)


def test_invalid_answer_gets_one_repair(world):
    client, seen = llm(world.settings, "nonsense", '{"ok": true}')
    assert client.generate("x", {}, Answer)[0].ok and len(seen) == 2
    client, _ = llm(world.settings, "nonsense", "{}")
    with pytest.raises(PermanentError):
        client.generate("x", {}, Answer)


def test_fallback_model_is_used_when_the_first_is_down(world):
    client, seen = llm(world.settings.model_copy(update={"llm_fallback_model": "second"}), 503, '{"ok": true}')
    assert client.generate("x", {}, Answer)[1] == "second"
    client, _ = llm(world.settings, 503)
    with pytest.raises(LLMError):
        client.generate("x", {}, Answer)


def test_openai_cloud_uses_its_own_options(world):
    assert type(make_llm(world.settings)) is OpenAIStyleLLM
    settings = world.settings.model_copy(update={"llm_api": "openai_cloud"})
    assert isinstance(make_llm(settings), OpenAICloudLLM)
    bodies = []

    def reply(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}]})

    for kind in (OpenAIStyleLLM, OpenAICloudLLM):
        assert kind(settings, httpx.MockTransport(reply)).generate("x", {}, Answer)[0].ok
    assert "max_tokens" in bodies[0] and bodies[0]["temperature"] == 0
    assert "max_completion_tokens" in bodies[1] and not {"max_tokens", "temperature"} & set(bodies[1])


# ---------------------------------------------------------------- portal
def test_unknown_portal_status_is_refused(world):
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"reference": "R", "status": "MAYBE"}))
    with pytest.raises(PermanentError):
        RestPortal(world.settings, transport).status("R")


def test_audit_has_no_update_route_and_records_the_request(world):
    world.scan()
    world.user("engineer").post("/assets/register", {"ids": [world.ids()["fct_loan"]]})
    with world.sessions() as s:
        event = s.scalar(select(AuditEvent).where(AuditEvent.action == "asset.registered"))
    assert event.username == "engineer" and event.request_id
    assert world.user("admin").get("/audit-events")["total"] == 1
    with world.sessions() as s:
        assert jobs.queue_summary(s)["counts"] == {}


def test_the_change_to_four_roles_keeps_custom_steps_and_open_reviews(world):
    """Runs the migration's statements against data from before it."""
    path = Path(__file__).parents[1] / "migrations" / "versions" / "0003_four_roles.py"
    spec = importlib.util.spec_from_file_location("four_roles", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    step = lambda rule, name="Step": {"name": name, "rule": rule, "group": ""}  # noqa: E731
    old = [step("steward", "Business steward"), step("business_owner", "Business owner")]
    before = {"PUBLIC": old, "CONFIDENTIAL": [*old, step("approver")], "INTERNAL": [step("steward", "Ours")]}
    with world.sessions() as s, s.begin():
        s.add(RoleMapping(group_name="gov", role="approver", domain=""))
        for w in s.scalars(select(WorkflowDefinition)):
            w.steps = before.get(w.classification, w.steps)
        for slug, at in (("one", 0), ("two", 2)):
            product = Product(slug=slug, created_by="engineer")
            s.add(product)
            s.flush()
            v = ProductVersion(product_id=product.id, version="1.0.0", editors=[], content={}, status="IN_REVIEW")
            s.add(v)
            s.flush()
            kept = {"steps": before["CONFIDENTIAL"], "current_step": at, "content_hash": "", "barred": []}
            s.add(ApprovalRequest(product_version_id=v.id, workflow_version=1, submitted_by="engineer", **kept))
    with world.sessions() as s, s.begin(), Operations.context(MigrationContext.configure(s.connection())):
        module.upgrade()
    with world.sessions() as s:
        active = select(WorkflowDefinition).where(WorkflowDefinition.active.is_(True))
        names = {w.classification: [x["name"] for x in w.steps] for w in s.scalars(active)}
        assert names["PUBLIC"] == names["CONFIDENTIAL"] == ["Steward review"] and names["INTERNAL"] == ["Ours"]
        assert s.scalar(select(func.count()).where(RoleMapping.role == "approver")) == 0
        rows = s.scalars(select(ApprovalRequest).order_by(ApprovalRequest.current_step)).all()
        rules = [[x["rule"] for x in r.steps] for r in rows]
        assert rules == [["steward", "business_owner"], ["steward", "business_owner", "steward"]]
