"""Form of the events (FR-EVT-02) and agreement with contracts/events and the catalogue."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from events_for_tests import TeamRenamed
from pydantic import ValidationError

import nexus.main_api
import nexus.main_scheduler
import nexus.main_worker  # noqa: F401  importing the processes registers all events
from nexus.platform.events import EVENTS, Envelope, EventData, schemas

ROOT = Path(__file__).parents[2]
GOOD: dict[str, Any] = {
    "id": "0197f0c2-7a10-7c3e-9b51-0a4f6e2d1c33",
    "type": "job.state_changed.v1",
    "occurred_at": "2027-01-15T10:22:31.120Z",
    "org_id": "0197a001-0000-7000-8000-000000000001",
    "entity_id": "0197f0c1-52aa-7d01-a3c4-9e8b7f6a5d4c",
    "entity_version": 7,
    "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
    "data": {"from_state": "QUEUED", "to_state": "SCHEDULED", "reason": None, "attempt_no": 1},
}


def test_the_example_of_the_catalogue_is_valid() -> None:
    text = (ROOT / "docs/api/events.md").read_text(encoding="utf-8")
    example = re.search(r"```json\n(.*?)```", text, re.S)
    assert example
    assert json.loads(example[1]) == GOOD
    assert Envelope.model_validate(GOOD).entity_version == 7
    assert Envelope.model_validate(GOOD | {"added_later": 1, "org_id": None, "trace_id": None})


@pytest.mark.parametrize(
    "change",
    [
        {"type": "job.state_changed"},
        {"type": "Job.changed.v1"},
        {"id": "7"},
        {"entity_version": 0},
        {"occurred_at": "2027-01-15T10:22:31"},
        {"trace_id": "xyz"},
    ],
)
def test_a_wrong_envelope_is_refused(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Envelope.model_validate(GOOD | change)


@pytest.mark.parametrize("name", [n for n in GOOD if n != "data"])
def test_every_field_is_required(name: str) -> None:
    with pytest.raises(ValidationError):
        Envelope.model_validate({k: v for k, v in GOOD.items() if k != name})


def test_event_types_are_checked_when_they_are_defined() -> None:
    assert (TeamRenamed.type, TeamRenamed.topic) == ("test.renamed.v1", "nexus.platform")
    with pytest.raises(TypeError, match=r"must look like job\.submitted\.v1"):
        type("X", (EventData,), {}, type="job.submitted", topic="nexus.jobs")
    with pytest.raises(TypeError, match="twice"):
        type("X", (EventData,), {}, type="test.renamed.v1", topic="nexus.jobs")
    with pytest.raises(ValidationError):
        TeamRenamed(name="x", other=1)  # type: ignore[call-arg]


def test_contract_files_and_catalogue_agree_with_the_code() -> None:
    folder = ROOT / "contracts/events"
    own = {name: schema for name, schema in schemas().items() if not name.startswith("test.")}
    files = {f.name: json.loads(f.read_text(encoding="utf-8")) for f in folder.glob("*.json")}
    assert files == own, "run `task events` and check whether the change needs a new version"
    catalogue = (ROOT / "docs/api/events.md").read_text(encoding="utf-8")
    assert [t for t in EVENTS if not t.startswith("test.") and f"`{t}`" not in catalogue] == []
