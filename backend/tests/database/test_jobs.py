"""TC-UNI-01 in the database, TC-INT-06, TC-CON-01, TC-CON-02 and TC-SEC-15: from a specification to QUEUED."""

import asyncio
import json
from collections import Counter
from itertools import permutations
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
import yaml
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.job.domain import STATES, TRANSITIONS
from nexus.main_worker import CONSUMERS
from nexus.platform.relay import Relay

from .conftest import A, B, Person

SPEC = {
    "name": "train",
    "type": "TRAINING",
    "resources": {"cpu": 2, "memory": "4Gi"},
    "execution": {"image": "train:1", "command": ["python", "train.py"]},
}


@pytest.fixture
async def cluster(api_engine: AsyncEngine, owner: asyncpg.Connection) -> None:
    """The nodes of the fixtures become large enough: 8 cores, 16 GiB, one GPU."""
    await owner.execute("""
        UPDATE nexus.nodes SET state = 'READY', cpu_total_millis = 8000, cpu_allocatable_millis = 8000,
          mem_total_bytes = 16 * 1024^3::bigint, mem_allocatable_bytes = 16 * 1024^3::bigint;
        UPDATE nexus.gpus SET health = 'HEALTHY', mem_total_bytes = 8 * 1024^3::bigint;
        DELETE FROM nexus.job_events; DELETE FROM nexus.jobs;""")


async def submit(client: httpx.AsyncClient, key: str = "", **changes: Any) -> httpx.Response:
    headers = {"Idempotency-Key": key or str(uuid4())}
    return await client.post("/jobs", json=SPEC | changes, headers=headers)


async def count(owner: asyncpg.Connection, table: str = "jobs") -> int:
    return int(await owner.fetchval(f"SELECT count(*) FROM nexus.{table}"))


def problem(response: httpx.Response) -> tuple[int, str, list[str]]:
    body = response.json()
    return response.status_code, body["code"], [e["field"] for e in body.get("errors", [])]


async def test_the_database_has_the_same_transitions(cluster: None, owner: asyncpg.Connection) -> None:
    """TC-UNI-01: tries all 132 pairs on a real job, and compares the lists."""
    rows = await owner.fetch("SELECT from_state::text, to_state::text FROM nexus.job_transitions")
    assert {tuple(r) for r in rows} == TRANSITIONS
    job = await owner.fetchval(
        "INSERT INTO nexus.jobs (org_id, team_id, queue_id, submitted_by, name, type, spec, spec_hash,"
        " fingerprint, cpu_millis, mem_bytes) SELECT q.org_id, t.id, q.id, m.user_id, 'x', 'BATCH', '{}', '', '',"
        " 1, 1 FROM nexus.queues q JOIN nexus.teams t USING (org_id) JOIN nexus.memberships m USING (org_id)"
        " LIMIT 1 RETURNING id"
    )
    change = "UPDATE nexus.jobs SET state = $2::text::nexus.job_state WHERE id = $1"
    allowed = set()
    for before, after in permutations(STATES, 2):
        await owner.execute("SET session_replication_role = replica")  # without the trigger
        await owner.execute(change, job, before)
        await owner.execute("SET session_replication_role = origin")
        try:
            await owner.execute(change, job, after)
            allowed.add((before, after))
        except asyncpg.CheckViolationError:
            pass
    assert allowed == TRANSITIONS


async def test_from_submission_to_the_queue(
    cluster: None, person: Person, owner: asyncpg.Connection, worker_engine: AsyncEngine, team: UUID
) -> None:
    engineer = await person("e@example.test", "ML_ENGINEER", team=team)
    whole = SPEC | {
        "resources": SPEC["resources"] | {"gpu": 1, "gpu_memory": "8Gi", "gpu_type": ["m"]},  # type: ignore[operator]
        "training": {"experiment": "e", "hyperparameters": {"lr": 0.001, "warmup": None}},
        "scheduling": {"priority": "HIGH", "max_wait_seconds": 60, "deadline_at": "2100-01-01T00:00:00Z"},
        "recovery": {"retries": 2, "checkpointing": True},
    }
    answer = await engineer.post("/jobs", json=whole, headers={"Idempotency-Key": "a-first-key"})
    assert answer.status_code == 202, answer.text
    job = answer.json()
    assert (job["state"], job["reason"], job["version"]) == ("SUBMITTED", "WAITING_FOR_VALIDATION", 1)
    assert (job["team_id"], job["current_attempt"], job["simulated"]) == (str(team), 0, False)
    assert job["spec"]["training"]["hyperparameters"] == {"lr": 0.001, "warmup": None}
    assert job["spec"]["execution"]["timeout_seconds"] == 86400  # a default
    row = await owner.fetchrow("SELECT * FROM nexus.jobs")
    assert row
    assert (row["cpu_millis"], row["mem_bytes"], row["gpus_per_node"]) == (2000, 4 * 2**30, 1)
    assert (row["gpu_models"], row["gpu_mem_bytes"], row["max_retries"]) == (["m"], 8 * 2**30, 2)
    assert (row["checkpointing"], row["priority"], row["timeout"].days) == (True, "HIGH", 1)
    assert row["deadline_at"].year == 2100
    assert (row["fingerprint"], row["spec_hash"]) != (b"", b"")

    relay = Relay(worker_engine, CONSUMERS)
    assert await relay.round() == 3  # the submission and the two changes that follow from it
    shown = (await engineer.get(f"/jobs/{job['id']}")).json()
    assert (shown["state"], shown["reason"], shown["version"]) == ("QUEUED", "WAITING_FOR_SCHEDULER", 3)
    assert shown["reason_text"]
    assert shown["queue_position"] == 1
    assert "finished_at" not in shown
    history = (await engineer.get(f"/jobs/{job['id']}/events")).json()["items"]
    assert [(e.get("from_state"), e["to_state"]) for e in history] == [
        (None, "SUBMITTED"), ("SUBMITTED", "VALIDATING"), ("VALIDATING", "QUEUED"),
    ]  # fmt: skip
    assert [e["actor"].split(":")[0] for e in history] == ["USER", "SYSTEM", "SYSTEM"]
    events = await owner.fetch("SELECT type, partition_key, payload FROM nexus.outbox_events ORDER BY id")
    assert [(e["type"], json.loads(e["payload"])["entity_version"]) for e in events] == [
        ("job.submitted.v1", 1), ("job.state_changed.v1", 2), ("job.state_changed.v1", 3),
    ]  # fmt: skip
    assert {e["partition_key"] for e in events} == {job["id"]}
    assert await owner.fetchval("SELECT count(*) FROM nexus.audit_logs WHERE action = 'job.submit'") == 1

    # The same event again does nothing, also under another name.
    await owner.execute(
        "UPDATE nexus.outbox_events SET published_at = NULL; DELETE FROM nexus.processed_events"
    )
    assert await relay.round() == 3
    assert (await engineer.get(f"/jobs/{job['id']}")).json()["version"] == 3


async def test_a_job_that_became_impossible_fails_with_the_reason(
    cluster: None, person: Person, owner: asyncpg.Connection, worker_engine: AsyncEngine
) -> None:
    admin = await person("o@example.test", "ORG_ADMIN")
    job = (await submit(admin)).json()["id"]
    await owner.execute("UPDATE nexus.nodes SET state = 'REMOVED' WHERE org_id = $1", UUID(A))
    await Relay(worker_engine, CONSUMERS).round()  # the node of organization B must not count
    shown = (await admin.get(f"/jobs/{job}")).json()
    assert (shown["state"], shown["reason"]) == ("FAILED", "VALIDATION_FAILED")
    assert "resources: The cluster has 0 nodes" in shown["reason_text"]
    assert shown["finished_at"]
    assert "queue_position" not in shown


async def test_yaml_is_the_same_as_json(cluster: None, person: Person, owner: asyncpg.Connection) -> None:
    admin = await person("o@example.test", "ORG_ADMIN")
    first = await submit(admin, "same-key-1")
    headers = {"Idempotency-Key": "same-key-1", "Content-Type": "application/yaml"}
    second = await admin.post("/jobs", content=yaml.safe_dump(SPEC), headers=headers)
    assert (second.status_code, second.json()) == (202, first.json())
    assert await count(owner) == 1


async def test_what_cannot_be_submitted(
    cluster: None, person: Person, owner: asyncpg.Connection, team: UUID
) -> None:
    admin = await person("o@example.test", "ORG_ADMIN")
    cases: list[tuple[dict[str, Any], str, str]] = [
        ({"name": ""}, "VALIDATION_FAILED", "name"),
        ({"queue": "missing"}, "VALIDATION_FAILED", "queue"),
        ({"scheduling": {"priority": "CRITICAL"}}, "PRIORITY_NOT_ALLOWED", "scheduling.priority"),
        ({"data": {"dataset": "d@2"}}, "VALIDATION_FAILED", "data.dataset"),
        ({"resources": {"cpu": 9, "memory": "4Gi"}}, "UNSATISFIABLE", "resources.cpu"),
        ({"team_id": str(uuid4())}, "VALIDATION_FAILED", "team_id"),
        ({"resources": {"cpu": 1, "memory": "9000000Ti"}}, "VALIDATION_FAILED", "resources.memory"),
    ]
    for changes, code, field in cases:
        assert problem(await submit(admin, **changes)) == (422, code, [field])
        report = (await admin.post("/jobs/validate", json=SPEC | changes)).json()
        assert (report["valid"], [e["field"] for e in report["errors"]]) == (False, [field])
        assert report["errors"][0]["code"] == code
    both = await submit(admin, queue="missing", scheduling={"affinity": {"x": 1}})
    assert problem(both) == (422, "VALIDATION_FAILED", ["scheduling.affinity", "queue"])
    for headers in ({}, {"Idempotency-Key": "short"}, {"Idempotency-Key": "x" * 129}):
        assert problem(await admin.post("/jobs", json=SPEC, headers=headers))[0] == 422
    assert [await count(owner, t) for t in ("jobs", "job_events", "outbox_events", "idempotency_keys")] == [
        0
    ] * 4
    assert (await submit(admin, data={"dataset": "d@1"})).status_code == 202
    assert await owner.fetchval("SELECT dataset_version_id FROM nexus.jobs")


async def test_a_check_stores_nothing(cluster: None, person: Person, owner: asyncpg.Connection) -> None:
    admin = await person("o@example.test", "ORG_ADMIN")
    report = await admin.post("/jobs/validate", json=SPEC)
    assert report.json() == {"valid": True, "errors": [], "warnings": [], "fit": "NOW", "quota_remaining": {}}
    await owner.execute("UPDATE nexus.nodes SET cordoned = true")
    changed = SPEC | {"execution": {"image": "train", "command": ["x"]}}
    body = (await admin.post("/jobs/validate", json=changed)).json()
    assert (body["valid"], body["fit"], body["warnings"][0]["field"]) == (True, "LATER", "execution.image")
    assert await count(owner) == 0


async def test_the_team_and_its_queues(
    cluster: None, person: Person, owner: asyncpg.Connection, team: UUID
) -> None:
    other = await owner.fetchval(
        "INSERT INTO nexus.teams (org_id, name) VALUES ($1, 'x') RETURNING id", UUID(A)
    )
    foreign = await owner.fetchval("SELECT id FROM nexus.teams WHERE org_id = $1", UUID(B))
    ids = {}
    for name, owned in (("mine", team), ("theirs", other)):
        ids[name] = await owner.fetchval(
            "INSERT INTO nexus.queues (org_id, team_id, name) VALUES ($1, $2, $3) RETURNING id",
            UUID(A),
            owned,
            name,
        )
    engineer = await person("e@example.test", "ML_ENGINEER", team=team)
    admin = await person("o@example.test", "ORG_ADMIN")
    assert (await submit(engineer, queue="mine")).json()["queue_id"] == str(ids["mine"])
    assert problem(await submit(engineer, queue="theirs")) == (422, "VALIDATION_FAILED", ["queue"])
    assert (await submit(engineer, team_id=str(other))).status_code == 403
    assert problem(await submit(admin)) == (422, "VALIDATION_FAILED", ["team_id"])  # two are possible
    assert problem(await submit(admin, team_id=str(foreign))) == (422, "VALIDATION_FAILED", ["team_id"])
    shared = await owner.fetchval(
        "SELECT id FROM nexus.queues WHERE org_id = $1 AND team_id IS NULL", UUID(A)
    )
    assert (await submit(admin, team_id=str(other))).json()["queue_id"] == str(shared)
    # Without a queue of this name, `default` means the queue of the team.
    await owner.execute("UPDATE nexus.queues SET name = 'shared' WHERE id = $1", shared)
    assert (await submit(admin, team_id=str(other))).json()["queue_id"] == str(ids["theirs"])
    assert (await submit(engineer)).json()["queue_id"] == str(ids["mine"])


async def test_lists_filters_and_pages(
    cluster: None, person: Person, owner: asyncpg.Connection, worker_engine: AsyncEngine, team: UUID
) -> None:
    other = await owner.fetchval(
        "INSERT INTO nexus.teams (org_id, name) VALUES ($1, 'x') RETURNING id", UUID(A)
    )
    admin = await person("o@example.test", "ORG_ADMIN")
    engineer = await person("e@example.test", "ML_ENGINEER", team=team)
    mine = [(await submit(engineer, name=f"job {n}")).json() for n in range(3)]
    await Relay(worker_engine, CONSUMERS).round()
    batch = (await submit(admin, type="BATCH", team_id=str(other))).json()

    async def ids(client: httpx.AsyncClient, **query: Any) -> list[str]:
        answer = await client.get("/jobs", params=query)
        assert answer.status_code == 200, answer.text
        return [j["id"] for j in answer.json()["items"]]

    expected = [j["id"] for j in reversed(mine)]
    assert await ids(admin) == [batch["id"], *expected]
    assert await ids(engineer) == expected  # only the own team
    assert (await engineer.get(f"/jobs/{batch['id']}")).status_code == 403
    assert (await engineer.get(f"/jobs/{batch['id']}/events")).status_code == 403
    assert await ids(engineer, team_id=other) == []
    assert await ids(admin, team_id=team) == expected
    assert await ids(admin, state="SUBMITTED") == await ids(admin, type="BATCH") == [batch["id"]]
    assert await ids(admin, submitted_by=mine[0]["submitted_by"], state="QUEUED") == expected
    assert await ids(admin, queue_id=uuid4()) == []
    middle = mine[1]["submitted_at"]
    assert await ids(engineer, **{"from": middle}) == expected[:2]
    assert await ids(engineer, to=middle) == expected[2:]
    first = (await admin.get("/jobs", params={"limit": 3})).json()
    second = (await admin.get("/jobs", params={"limit": 3, "cursor": first["next_cursor"]})).json()
    assert [j["id"] for j in first["items"] + second["items"]] == [batch["id"], *expected]
    assert "next_cursor" not in second
    for wrong in ({"state": "DONE"}, {"from": "yesterday"}, {"limit": 0}, {"team_id": "1' OR '1'='1"}):
        assert (await admin.get("/jobs", params=wrong)).status_code == 400
    positions = [(await admin.get(f"/jobs/{j['id']}")).json()["queue_position"] for j in mine]
    assert positions == [1, 2, 3]
    await owner.execute("UPDATE nexus.jobs SET priority = 'HIGH' WHERE id = $1", UUID(mine[2]["id"]))
    assert (await admin.get(f"/jobs/{mine[2]['id']}")).json()["queue_position"] == 1
    assert (await admin.get(f"/jobs/{mine[0]['id']}")).json()["queue_position"] == 2

    await owner.execute(
        "UPDATE nexus.jobs SET queued_at = now() - interval '90 s' WHERE id = $1", UUID(mine[1]["id"])
    )
    page = (await engineer.get("/queues")).json()
    (queue,) = page["items"]
    assert (queue["name"], queue["depth"], queue["max_priority"]) == ("default", 3, "HIGH")
    assert 90 <= queue["oldest_wait_seconds"] < 120
    assert "max_wait_seconds" not in queue


async def test_a_hundred_submissions_at_once(
    cluster: None, person: Person, owner: asyncpg.Connection
) -> None:
    """TC-CON-01, and the limit of the organization: at most 100 at once."""
    admin = await person("o@example.test", "ORG_ADMIN")
    answers = await asyncio.gather(*(submit(admin, name=f"job {n}") for n in range(100)))
    assert Counter(a.status_code for a in answers) == {202: 100}
    assert (
        len({a.json()["id"] for a in answers})
        == await count(owner)
        == await count(owner, "job_events")
        == 100
    )
    second = await person("p@example.test", "ORG_ADMIN")
    codes = Counter([(await submit(second)).status_code for _ in range(60)])
    assert codes[429] > 0
    assert await count(owner) == 100 + codes[202]
    foreign = await person("q@example.test", "ORG_ADMIN", org=B)
    assert (await submit(foreign)).status_code == 202


async def test_fifty_times_the_same_key(cluster: None, person: Person, owner: asyncpg.Connection) -> None:
    """TC-CON-02."""
    admin = await person("o@example.test", "ORG_ADMIN")
    answers = await asyncio.gather(*(submit(admin, "the-same-key") for _ in range(50)))
    done = [a.json() for a in answers if a.status_code == 202]
    assert {a.status_code for a in answers} <= {202, 409}
    assert len({j["id"] for j in done}) == await count(owner) == 1
    assert (await submit(admin, "the-same-key")).json() == done[0]
    assert problem(await submit(admin, "the-same-key", name="other"))[:2] == (409, "IDEMPOTENCY_MISMATCH")
    assert await count(owner) == 1


async def test_texts_stay_texts(cluster: None, person: Person, owner: asyncpg.Connection) -> None:
    """TC-SEC-15."""
    admin = await person("o@example.test", "ORG_ADMIN")
    evil = "'); DROP TABLE nexus.jobs; -- ${jndi:x} {{7*7}} <script>alert(1)</script> :org %s \\"
    values: dict[str, Any] = {
        "name": evil,
        "execution": {"image": "train:1", "command": [evil, "$(reboot)"], "env": {"A": evil}},
        "training": {"experiment": evil, "hyperparameters": {evil: evil}},
    }
    job = (await submit(admin, **values)).json()
    shown = (await admin.get(f"/jobs/{job['id']}")).json()
    assert shown["name"] == evil == shown["spec"]["execution"]["command"][0]
    assert shown["spec"]["training"]["hyperparameters"] == {evil: evil}
    for changes in ({"queue": evil}, {"team_id": evil}, {"type": evil}, {"data": {"dataset": evil}}):
        answer = await submit(admin, **changes)
        assert answer.status_code == 422
        assert "DROP TABLE" not in answer.text
    before = await count(owner)
    bomb = "a: &a [x]\nb: &b [*a, *a]\nc: [*b, *b]"
    for body, kind in (
        (bomb, "yaml"),
        ("!!python/object/apply:os.system [reboot]", "yaml"),
        ("[" * 50_000, "json"),
        (json.dumps(SPEC | {"name": "x\x00"}), "json"),
        ("x" * 200_000, "yaml"),
    ):
        for path in ("/jobs", "/jobs/validate"):
            headers = {"Content-Type": f"application/{kind}", "Idempotency-Key": "12345678"}
            answer = await admin.post(path, content=body, headers=headers)
            assert problem(answer)[:2] == (400, "MALFORMED_REQUEST")
    assert await count(owner) == before
