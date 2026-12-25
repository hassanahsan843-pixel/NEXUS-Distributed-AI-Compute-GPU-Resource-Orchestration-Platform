"""The rules for a specification (API guide, section 6) that one field alone cannot show.

Each function returns all problems it finds, so that a user can correct them at once.
"""

import hashlib
import json
import re
from collections.abc import Callable
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from nexus.job.domain import cpu_millis, memory_bytes
from nexus.job.schemas import JobSpec
from nexus.platform.errors import FieldError, NexusError
from nexus.resource.service import Need

LONGEST = 365 * 86400
_PATH = r"[a-z0-9]+(?:(?:\.|__?|-+)[a-z0-9]+)*"
IMAGE = re.compile(
    r"(?=.{1,512}$)(?P<name>(?:[A-Za-z0-9.-]+(?::[0-9]+)?/)?" + _PATH + "(?:/" + _PATH + ")*)"
    r"(?P<tag>:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?P<digest>@sha256:[0-9a-f]{64})?"
)
DATASET = re.compile(r"(?P<name>[A-Za-z0-9][A-Za-z0-9_.-]{0,119})@(?P<version>[1-9][0-9]{0,8})")


class SpecificationRefused(NexusError):
    status = 422
    code = "VALIDATION_FAILED"
    title = "The specification is not valid"

    def __init__(self, errors: list[FieldError]) -> None:
        super().__init__(errors=errors)
        if len(codes := {e.code for e in errors}) == 1:
            self.code = codes.pop()


def _problem(field: str, message: str, code: str = "VALIDATION_FAILED") -> FieldError:
    return FieldError(field, code, message)


def specification(tree: Any) -> JobSpec:
    """Strict: `gpu: "2"` or `cpu: true` is a mistake and not a number."""
    try:
        return JobSpec.model_validate_json(json.dumps(tree), strict=True)
    except ValidationError as error:
        found = error.errors(include_input=False, include_url=False, include_context=False)
        fields = [(".".join(map(str, e["loc"])) or "body", e["msg"]) for e in found[:50]]
        raise SpecificationRefused([_problem(f, m) for f, m in fields]) from None


def need_of(spec: JobSpec) -> Need:
    """Only for a specification that has passed `check`."""
    r = spec.resources
    return Need(
        nodes=spec.distributed.nodes,
        cpu_millis=cpu_millis(r.cpu),
        memory_bytes=memory_bytes(r.memory),
        gpus=r.gpu,
        gpu_models=frozenset(r.gpu_type),
        gpu_memory_bytes=memory_bytes(r.gpu_memory) if r.gpu_memory else None,
    )


def check(spec: JobSpec, now: datetime) -> list[FieldError]:
    """What can be said without the database."""
    found: list[FieldError] = []

    def refuse(wrong: object, field: str, message: str) -> None:
        if wrong:
            found.append(_problem(field, message))

    def exact(field: str, convert: Callable[[Any], int], value: Any) -> None:
        try:
            convert(value)
        except ValueError as error:
            refuse(True, field, str(error))

    r, e, d, s = spec.resources, spec.execution, spec.distributed, spec.scheduling
    refuse(re.search(r"[\x00-\x1f\x7f]", spec.name), "name", "control characters are not allowed")
    refuse(not spec.name.strip(), "name", "this must not be empty")
    exact("resources.cpu", cpu_millis, r.cpu)
    exact("resources.memory", memory_bytes, r.memory)
    if r.gpu_memory == "auto":
        refuse(True, "resources.gpu_memory", "auto is not available yet: give the memory, for example 16Gi")
    elif r.gpu_memory is not None:
        exact("resources.gpu_memory", memory_bytes, r.gpu_memory)
    refuse(r.gpu_memory and not r.gpu, "resources.gpu_memory", "this needs at least one GPU")
    refuse(r.gpu_type and not r.gpu, "resources.gpu_type", "this needs at least one GPU")

    refuse(not IMAGE.fullmatch(e.image), "execution.image", "this is not the name of an image")
    refuse(not e.command[0], "execution.command", "the first part must be a program")
    for name in e.env:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            refuse(True, "execution.env", "a name has letters, digits and _ and starts with no digit")
            break
    refuse(e.secrets, "execution.secrets", "secrets are not available yet")
    refuse(e.timeout_seconds > LONGEST, "execution.timeout_seconds", "at most 365 days")

    path = spec.data.mount_path
    parts = path.split("/")
    refuse(
        not re.fullmatch(r"(/[A-Za-z0-9_.-]+)+", path) or "." in parts or ".." in parts,
        "data.mount_path",
        "this must be a complete path such as /data",
    )
    if spec.data.dataset is not None:
        refuse(not DATASET.fullmatch(spec.data.dataset), "data.dataset", "write name@version: cifar10@3")

    processes = d.nodes * max(r.gpu, 1)
    if d.strategy == "SINGLE":
        refuse(d.nodes > 1, "distributed.strategy", "several nodes need another strategy than SINGLE")
        refuse(
            spec.type == "DISTRIBUTED_TRAINING",
            "distributed.strategy",
            "DISTRIBUTED_TRAINING needs another strategy than SINGLE",
        )
    else:
        refuse(processes < 2, "distributed.strategy", f"{d.strategy} needs at least two GPUs or nodes")
    refuse(d.backend == "nccl" and not r.gpu, "distributed.backend", "nccl needs GPUs: use gloo or auto")

    refuse(
        s.preemptible and not spec.recovery.checkpointing,
        "scheduling.preemptible",
        "this needs recovery.checkpointing, or the progress would be lost",
    )
    refuse(s.deadline_at and s.deadline_at <= now, "scheduling.deadline_at", "this is in the past")
    refuse((s.max_wait_seconds or 0) > LONGEST, "scheduling.max_wait_seconds", "at most 365 days")
    refuse(s.affinity, "scheduling.affinity", "affinity is not available yet")
    return found


def advice(spec: JobSpec) -> list[FieldError]:
    """Allowed, but probably not meant."""
    found = []
    image = IMAGE.fullmatch(spec.execution.image)
    if image and not image["digest"] and image["tag"] in (None, ":latest"):
        found.append(
            _problem("execution.image", "without a version, a repetition can use another image", "ADVICE")
        )
    if spec.resources.gpu > 1 and spec.distributed.strategy == "SINGLE":
        found.append(_problem("distributed.strategy", "SINGLE starts one process for all GPUs", "ADVICE"))
    return found


def hashed(value: Any) -> bytes:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).digest()


def fingerprint(spec: JobSpec) -> bytes:
    """Equal for runs of the same work: the program without its options, on equal resources."""
    image = IMAGE.fullmatch(spec.execution.image)
    program: list[str] = []
    for part in spec.execution.command:
        if part.startswith("-") and program and program[-1] != "python":
            break
        program.append(part)
    dataset = (spec.data.dataset or "").partition("@")[0]
    parts = [spec.type, image["name"] if image else "", program, dataset, spec.distributed.strategy]
    need = need_of(spec)
    parts += [need.nodes, need.cpu_millis, need.memory_bytes, need.gpus, sorted(need.gpu_models)]
    return hashed([*parts, spec.training.model_profile])
