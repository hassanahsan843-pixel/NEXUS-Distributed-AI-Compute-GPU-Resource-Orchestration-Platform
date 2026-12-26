"""TC-UNI-01 to TC-UNI-03 and the parsing part of TC-SEC-15: units, states, parsing and rules of jobs."""

import copy
import json
from datetime import UTC, datetime
from itertools import permutations
from typing import Any

import pytest
import yaml

from nexus.job.domain import FINAL, STATES, TRANSITIONS, check_transition, cpu_millis, memory_bytes
from nexus.job.parsing import parse
from nexus.job.rules import SpecificationRefused, advice, check, fingerprint, need_of, specification
from nexus.job.schemas import JobSpec
from nexus.platform.errors import InvalidState, MalformedRequest
from nexus.resource.domain import Machine, Need, judge_fit

NOW = datetime(2026, 12, 25, tzinfo=UTC)
GB = 2**30
EXAMPLE = """
name: image-classifier
type: TRAINING
queue: default
resources:            # per node
  cpu: 8
  memory: 32Gi
  gpu: 2
  gpu_memory: 16Gi    # minimum for each GPU
execution:
  framework: pytorch
  image: registry.example/vision/train:1.4
  command: [python, train.py]
data:
  dataset: cifar10@3
distributed:
  nodes: 1
  strategy: DDP
scheduling:
  priority: HIGH
recovery:
  retries: 3
  checkpointing: true
"""


def example(**changes: Any) -> Any:
    """The example of the API guide. `resources__gpu=1` changes one value, `...` removes it."""
    tree = copy.deepcopy(yaml.safe_load(EXAMPLE))
    for place, value in changes.items():
        *path, last = place.split("__")
        part = tree
        for name in path:
            part = part.setdefault(name, {})
        if value is ...:
            del part[last]
        else:
            part[last] = value
    return tree


# ---------------------------------------------------------------- TC-UNI-01
def test_only_the_documented_transitions_are_allowed() -> None:
    allowed = set()
    for before, after in permutations(STATES, 2):
        try:
            check_transition(before, after)
            allowed.add((before, after))
        except InvalidState:
            pass
    assert len(list(permutations(STATES, 2))) == 132
    assert allowed == TRANSITIONS
    assert not {before for before, _ in allowed} & FINAL
    for state in STATES:
        with pytest.raises(InvalidState):
            check_transition(state, state)


# ---------------------------------------------------------------- TC-UNI-03
def test_units_are_exact() -> None:
    assert [memory_bytes(t) for t in ("32Gi", "1.5Gi", "1Mi", "2Ti", "0.5Mi")] == [
        32 * GB, 3 * GB // 2, 2**20, 2**41, 2**19,
    ]  # fmt: skip
    assert [cpu_millis(c) for c in (0.5, 0.1, 8, 2.3, 1.001)] == [500, 100, 8000, 2300, 1001]


@pytest.mark.parametrize(
    "text",
    ["", "32", "32GB", "32gi", "-1Gi", "1e3Gi", " 1Gi", "1Gi\n", ".5Gi", "1.Gi", "0Gi", "0.0Ti", "٣Gi",
     "0.0000001Mi", "9000000Ti", "9" * 39 + "Gi", "1" * 50 + "Gi"],
)  # fmt: skip
def test_wrong_amounts_of_memory_are_refused(text: str) -> None:
    with pytest.raises(ValueError, match=r"^(write a number|this )"):
        memory_bytes(text)


@pytest.mark.parametrize("cores", [0.0001, 1.0005, 1e300, float("inf")])
def test_wrong_numbers_of_cores_are_refused(cores: float) -> None:
    with pytest.raises(ValueError, match=r"^this is "):
        cpu_millis(cores)


# ---------------------------------------------------------------- parsing
def test_json_and_yaml_give_the_same() -> None:
    values = {"a": [1, -2, 0.5, 1e-3, True, False, None, "yes", "no", "1:20", "2026-12-25", "0x1f", "", "ä"]}
    written = "a: [1, -2, 0.5, 1e-3, true, false, null, yes, no, 1:20, 2026-12-25, 0x1f, '', ä]"
    tree = parse(written.encode(), "application/yaml; charset=utf-8")
    assert tree == values == parse(json.dumps(values).encode(), "Application/JSON")
    assert [type(v) for v in tree["a"]] == [type(v) for v in values["a"]]
    assert parse(b"a:\nb: ~", "application/yaml") == {"a": None, "b": None}
    assert parse(EXAMPLE.encode(), "application/yaml") == example()


BOMB = "a: &a [x, x]\n" + "\n".join(
    f"{c}: &{c} [*{p}, *{p}]" for p, c in zip("abcdefgh", "bcdefghi", strict=True)
)


@pytest.mark.parametrize(
    ("body", "kind", "detail"),
    [
        (BOMB, "yaml", "aliases"),
        ("a: &x 1", "yaml", "aliases"),
        ("a: !!python/object/apply:os.system ['true']", "yaml", "Tags"),
        ("!!binary aGk=", "yaml", "Tags"),
        ("a: 1\na: 2", "yaml", "twice"),
        ('{"a": 1, "a": 2}', "json", "twice"),
        ("[" * 21 + "]" * 21, "yaml", "levels"),
        ("[" * 21 + "]" * 21, "json", "levels"),
        ("[" * 100_000, "json", "not valid"),
        ("[" * 100_000, "yaml", ""),
        ("a: [1", "yaml", "in line "),
        ("a: 1\n--- \nb: 2", "yaml", "not valid"),
        ("a: \x07", "yaml", "not valid"),
        ("1: 2", "yaml", "name of a field"),
        ('{"a": NaN}', "json", "finite"),
        ("a: .inf", "yaml", "finite"),
        ('{"a": 1e999}', "json", "finite"),
        ('{"a": "\\u0000"}', "json", "character"),
        ('{"\\ud800": 1}', "json", "character"),
        ('{"a": ' + "9" * 5000 + "}", "json", "not valid"),
        ("a: " + "9" * 5000, "yaml", "not valid"),
        ("{secret-word", "json", "not valid"),
        ("", "json", "not valid"),
        ('"' + "x" * 128 * 1024 + '"', "json", "128 KiB"),
    ],
)
def test_dangerous_or_wrong_documents_are_refused(body: str, kind: str, detail: str) -> None:
    with pytest.raises(MalformedRequest) as caught:
        parse(body.encode(), f"application/{kind}")
    assert detail in str(caught.value.detail)
    assert "secret-word" not in str(caught.value.detail)


@pytest.mark.parametrize("kind", ["", "text/plain", "text/yaml", "multipart/form-data"])
def test_other_forms_are_refused(kind: str) -> None:
    with pytest.raises(MalformedRequest):
        parse(b"{}", kind)
    with pytest.raises(MalformedRequest):
        parse(b"\xff", "application/yaml")


# ---------------------------------------------------------------- TC-UNI-02
def fields_of(tree: Any) -> list[str]:
    """The fields with an error, from either step."""
    try:
        found = check(specification(tree), NOW)
    except SpecificationRefused as error:
        found = list(error.errors)
    assert all(e.code == "VALIDATION_FAILED" and e.message for e in found)
    return [e.field for e in found]


@pytest.mark.parametrize(
    "changes",
    [
        {"type": "TRAINING"},
        {"type": "FINE_TUNING"},
        {"type": "EVALUATION", "distributed": {}},
        {"type": "INFERENCE", "resources__gpu": 0, "resources__gpu_memory": ..., "distributed": {}},
        {"type": "PREPROCESSING", "resources": {"cpu": 0.5, "memory": "1Gi"}, "distributed": {"nodes": 1}},
        {"type": "DISTRIBUTED_TRAINING", "distributed__nodes": 4, "distributed__backend": "nccl"},
        {"type": "BATCH", "resources": {"cpu": 1, "memory": "1Gi"}, "distributed": ...},
    ],
)
def test_one_example_of_each_type_is_valid(changes: dict[str, Any]) -> None:
    assert fields_of(example(**changes)) == []


HASH = "@sha256:" + "a" * 64
# field that is reported, the change that is refused, and a similar one that is accepted
ONE: dict[str, Any] = {"resources__gpu": 1, "distributed": {}}
RULES: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
    ("name", {"name": ""}, {"name": "x"}),
    ("name", {"name": "x" * 121}, {"name": "x" * 120}),
    ("name", {"name": "   "}, {"name": " x "}),
    ("name", {"name": "a\nb"}, {"name": "'; DROP TABLE jobs; -- <script>"}),
    ("name", {"name": ...}, {}),
    ("type", {"type": "training"}, {"type": "BATCH"}),
    ("team_id", {"team_id": "x"}, {"team_id": "0197f0c1-0000-7000-8000-000000000000"}),
    ("other", {"other": 1}, {}),
    ("resources.other", {"resources__other": 1}, {}),
    ("resources", {"resources": ...}, {}),
    ("resources.cpu", {"resources__cpu": 0.05}, {"resources__cpu": 0.1}),
    ("resources.cpu", {"resources__cpu": "8"}, {"resources__cpu": 8.5}),
    ("resources.cpu", {"resources__cpu": True}, {"resources__cpu": 1}),
    ("resources.cpu", {"resources__cpu": 0.1234567}, {"resources__cpu": 0.123}),
    ("resources.memory", {"resources__memory": "32GB"}, {"resources__memory": "32Gi"}),
    ("resources.memory", {"resources__memory": "0Gi"}, {"resources__memory": "0.5Gi"}),
    ("resources.gpu", {"resources__gpu": 17}, {"resources__gpu": 16}),
    ("resources.gpu", {"resources__gpu": -1}, {"resources__gpu": 2}),
    ("resources.gpu", {"resources__gpu": 1.5}, {}),
    ("resources.gpu_memory", {"resources__gpu_memory": "auto"}, {"resources__gpu_memory": ...}),
    ("resources.gpu_memory", {"resources__gpu_memory": "16"}, {"resources__gpu_memory": "16Gi"}),
    ("resources.gpu_memory", {"resources__gpu_memory": "9000000Ti"}, {}),
    ("resources.gpu_memory", {"resources__gpu": 0, "distributed": {}}, ONE),
    (
        "resources.gpu_type",
        {"resources": {"cpu": 1, "memory": "1Gi", "gpu_type": ["A100"]}, "distributed": {}},
        {"resources": {"cpu": 1, "memory": "1Gi", "gpu": 1, "gpu_type": ["A100"]}, "distributed": {}},
    ),
    ("execution.image", {"execution__image": "Not An Image"}, {"execution__image": "train"}),
    ("execution.image", {"execution__image": "a/b:"}, {"execution__image": "host:5000/a/b" + HASH}),
    ("execution.image", {"execution__image": "a@sha256:1"}, {"execution__image": "a:1" + HASH}),
    ("execution.image", {"execution__image": "a" * 513}, {"execution__image": "a" * 512}),
    ("execution.command", {"execution__command": []}, {"execution__command": ["x"]}),
    ("execution.command", {"execution__command": "python train.py"}, {}),
    ("execution.command", {"execution__command": ["", "x"]}, {"execution__command": ["x", ""]}),
    ("execution.env", {"execution__env": {"A-B": "1"}}, {"execution__env": {"A_B1": "x\ny"}}),
    ("execution.env", {"execution__env": {"1A": "1"}}, {"execution__env": {"_": "1"}}),
    ("execution.env.A", {"execution__env": {"A": 1}}, {"execution__env": {"A": "1"}}),
    ("execution.secrets", {"execution__secrets": ["token"]}, {"execution__secrets": []}),
    ("execution.timeout_seconds", {"execution__timeout_seconds": 59}, {"execution__timeout_seconds": 60}),
    (
        "execution.timeout_seconds",
        {"execution__timeout_seconds": 365 * 86400 + 1},
        {"execution__timeout_seconds": 365 * 86400},
    ),
    ("data.mount_path", {"data__mount_path": "data"}, {"data__mount_path": "/data/set-1"}),
    ("data.mount_path", {"data__mount_path": "/data/../etc"}, {"data__mount_path": "/data/..x"}),
    ("data.mount_path", {"data__mount_path": "/data\n"}, {}),
    ("data.dataset", {"data__dataset": "cifar10"}, {"data__dataset": ...}),
    ("data.dataset", {"data__dataset": "cifar10@0"}, {"data__dataset": "cifar10@12"}),
    ("distributed.nodes", {"distributed__nodes": 65}, {"distributed__nodes": 64}),
    ("distributed.strategy", {"distributed__strategy": "SINGLE", "distributed__nodes": 2}, {}),
    (
        "distributed.strategy",
        {"type": "DISTRIBUTED_TRAINING", "distributed": {}},
        {"type": "DISTRIBUTED_TRAINING"},
    ),
    ("distributed.strategy", {"resources__gpu": 1}, {"resources__gpu": 1, "distributed__nodes": 2}),
    (
        "distributed.backend",
        {"resources": {"cpu": 1, "memory": "1Gi"}, "distributed": {"backend": "nccl"}},
        {"resources": {"cpu": 1, "memory": "1Gi"}, "distributed": {"backend": "gloo"}},
    ),
    ("scheduling.priority", {"scheduling__priority": "URGENT"}, {"scheduling__priority": "CRITICAL"}),
    (
        "scheduling.preemptible",
        {"scheduling__preemptible": True, "recovery__checkpointing": False},
        {"scheduling__preemptible": True},
    ),
    (
        "scheduling.deadline_at",
        {"scheduling__deadline_at": "2026-12-25T00:00:00Z"},
        {"scheduling__deadline_at": "2026-12-25T00:00:01Z"},
    ),
    ("scheduling.deadline_at", {"scheduling__deadline_at": "2027-01-01T00:00:00"}, {}),
    (
        "scheduling.max_wait_seconds",
        {"scheduling__max_wait_seconds": 59},
        {"scheduling__max_wait_seconds": 60},
    ),
    ("scheduling.max_wait_seconds", {"scheduling__max_wait_seconds": 10**9}, {}),
    ("scheduling.affinity", {"scheduling__affinity": {"zone": "a"}}, {"scheduling__affinity": {}}),
    ("recovery.retries", {"recovery__retries": 11}, {"recovery__retries": 10}),
    ("recovery.max_recoveries", {"recovery__max_recoveries": 51}, {"recovery__max_recoveries": 50}),
    (
        "recovery.checkpoint_interval_seconds",
        {"recovery__checkpoint_interval_seconds": 29},
        {"recovery__checkpoint_interval_seconds": 30},
    ),
    ("recovery.keep_last", {"recovery__keep_last": 0}, {"recovery__keep_last": 20}),
]  # fmt: skip


@pytest.mark.parametrize(("field", "wrong", "right"), RULES)
def test_each_rule_refuses_and_accepts(field: str, wrong: dict[str, Any], right: dict[str, Any]) -> None:
    assert fields_of(example(**wrong)) == [field]
    assert fields_of(example(**right)) == []


def test_all_problems_are_reported_at_once() -> None:
    wrong = example(execution__image="!", scheduling__affinity={"a": 1}, data__mount_path="x")
    assert fields_of(wrong) == ["execution.image", "data.mount_path", "scheduling.affinity"]
    whole: tuple[Any, ...] = (None, [], "x", 1)
    for tree in whole:
        assert fields_of(tree) == ["body"]
    assert len(fields_of({f"f{n}": 1 for n in range(500)})) == 50


def test_advice_does_not_refuse() -> None:
    def fields(**changes: Any) -> list[str]:
        spec = specification(example(**changes))
        assert check(spec, NOW) == []
        return [w.field for w in advice(spec)]

    assert fields() == []
    assert fields(execution__image="host:5000/train") == ["execution.image"]
    assert fields(execution__image="train:latest") == ["execution.image"]
    assert fields(execution__image="train" + HASH) == []
    assert fields(distributed={}) == ["distributed.strategy"]


def test_every_value_is_kept() -> None:
    more = {
        "team_id": "0197f0c1-0000-7000-8000-000000000000",
        "training": {"experiment": "e", "hyperparameters": {"lr": 1e-3, "warmup": None},
                     "model_profile": {"p": 1}},
        "scheduling": {"priority": "LOW", "preemptible": True, "deadline_at": "2027-01-01T00:00:00Z",
                       "max_wait_seconds": 60},
    }  # fmt: skip
    tree = example(**more)
    kept = specification(tree).model_dump(mode="json", exclude_none=True)

    def within(small: Any, large: Any) -> bool:
        if isinstance(small, dict):
            return all(k in large and within(v, large[k]) for k, v in small.items())
        return bool(small == large)

    assert within(tree, kept)
    assert JobSpec.model_validate(kept) == specification(tree)


def test_equal_work_has_an_equal_fingerprint() -> None:
    def of(**changes: Any) -> bytes:
        return fingerprint(specification(example(**changes)))

    same: tuple[dict[str, Any], ...] = (
        {"name": "other"},
        {"execution__image": "registry.example/vision/train:2.0"},
        {"execution__command": ["python", "train.py", "--lr", "0.1"]},
        {"data__dataset": "cifar10@4"},
        {"scheduling__priority": "LOW"},
        {"training__hyperparameters": {"lr": 1}},
        {"resources__memory": "32768Mi"},
    )
    different: tuple[dict[str, Any], ...] = (
        {"type": "FINE_TUNING"},
        {"execution__image": "registry.example/vision/eval:1.4"},
        {"execution__command": ["python", "test.py"]},
        {"execution__command": ["python", "-m", "train"]},
        {"data__dataset": "imagenet@3"},
        {"resources__gpu": 4},
        {"distributed__nodes": 2},
        {"training__model_profile": {"parameters": 7}},
    )
    assert {of(**c) for c in same} == {of()}
    assert len({of(), *(of(**c) for c in different)}) == 1 + len(different)


# ---------------------------------------------------------------- does it fit?
def machine(*gpus: tuple[str, int, bool], **values: Any) -> Machine:
    row: dict[str, Any] = {"available": True, "cpu_millis": 8000, "cpu_free": 8000}
    row |= {"memory_bytes": 32 * GB, "memory_free": 32 * GB}
    return Machine(gpus=gpus, **(row | values))


A, OLD, BIG = ("A100", 40 * GB, True), ("K80", 12 * GB, True), ("A100", 80 * GB, True)


@pytest.mark.parametrize(
    ("need", "machines", "fit", "fields"),
    [
        ({}, [], "NEVER", ["resources"]),
        ({}, [machine()], "NOW", []),
        ({}, [machine(available=False)], "LATER", []),
        ({}, [machine(cpu_free=999)], "LATER", []),
        ({}, [machine(memory_free=0)], "LATER", []),
        ({"cpu_millis": 8001}, [machine()], "NEVER", ["resources.cpu"]),
        ({"memory_bytes": 33 * GB}, [machine()], "NEVER", ["resources.memory"]),
        ({"nodes": 2}, [machine()], "NEVER", ["distributed.nodes"]),
        ({"nodes": 2}, [machine(), machine()], "NOW", []),
        ({"nodes": 2, "cpu_millis": 8001}, [machine(), machine(cpu_millis=9000)], "NEVER", ["resources.cpu"]),
        ({"gpus": 1}, [machine()], "NEVER", ["resources.gpu"]),
        ({"gpus": 2}, [machine(A, A)], "NOW", []),
        ({"gpus": 2}, [machine(A, ("A100", 40 * GB, False))], "LATER", []),
        ({"gpus": 2}, [machine(A, OLD)], "NEVER", ["resources.gpu"]),
        ({"gpus": 1, "nodes": 2}, [machine(A), machine(OLD)], "NEVER", ["resources.gpu"]),
        ({"gpus": 1, "nodes": 2}, [machine(A, OLD), machine(OLD)], "NOW", []),
        ({"gpus": 1, "gpu_models": frozenset({"K80"})}, [machine(A)], "NEVER", ["resources.gpu"]),
        ({"gpus": 1, "gpu_models": frozenset({"K80", "A100"})}, [machine(A)], "NOW", []),
        ({"gpus": 1, "gpu_memory_bytes": 40 * GB}, [machine(A)], "NOW", []),
        ({"gpus": 2, "gpu_memory_bytes": 41 * GB}, [machine(A, BIG)], "NEVER", ["resources.gpu"]),
        ({"gpus": 1, "cpu_millis": 9000}, [machine(A), machine(cpu_millis=9000)], "NEVER", ["resources"]),
    ],
)
def test_fit(need: dict[str, Any], machines: list[Machine], fit: str, fields: list[str]) -> None:
    whole: dict[str, Any] = {"nodes": 1, "cpu_millis": 1000, "memory_bytes": GB, "gpus": 0} | need
    found, problems = judge_fit(Need(**whole), machines)
    assert (found, [field for field, _ in problems]) == (fit, fields)


def test_what_a_job_needs() -> None:
    need = need_of(specification(example(resources__gpu_type=["A100"], distributed__nodes=3)))
    assert need == Need(3, 8000, 32 * GB, 2, frozenset({"A100"}), 16 * GB)
