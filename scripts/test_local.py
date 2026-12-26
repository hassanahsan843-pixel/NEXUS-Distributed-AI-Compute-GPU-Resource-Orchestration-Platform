"""Unit tests of the local helper: task check runs them."""

import re
from pathlib import Path

import pytest
import yaml

import local


def docker_linux(available: int, swap_free: int, load: float = 1) -> str:
    return (
        f"{load} 1 1 1/100 7\n12\nMemTotal: 15969024 kB\nMemAvailable: {available * 1024} kB\n"
        f"SwapTotal: {4096 * 1024} kB\nSwapFree: {swap_free * 1024} kB\n"
    )


@pytest.mark.parametrize(
    ("available", "swap", "load", "profile", "running", "starts"),
    [
        (9000, 4000, 2, "observe", False, True),
        (
            3632,
            423,
            5,
            "observe",
            False,
            False,
        ),  # 2026-12-25: this state was called ready, and the start overloaded Docker
        (3632, 423, 5, "core", False, True),
        (1000, 4000, 2, "core", False, False),
        (1000, 0, 50, "observe", True, True),  # NEXUS is running already, so it needs nothing more
        (9000, 4000, 40, "core", False, False),
    ],
)
def test_memory_decision(available: int, swap: int, load: float, profile: str, running: bool, starts: bool) -> None:
    found = local.judge_memory(docker_linux(available, swap, load), profile, running)
    assert all(state != "FAIL" for state, _ in found) == starts


def test_download_messages_do_not_disturb_the_memory_check(monkeypatch: pytest.MonkeyPatch) -> None:
    noise = "Unable to find image 'postgres:18.7-alpine@sha256:8b91' locally\nDigest: sha256:8b91\nStatus: Downloaded\n"
    for output in (noise + docker_linux(9000, 4000), docker_linux(9000, 4000) + noise):
        monkeypatch.setattr(local, "run", lambda *_, output=output, **__: (0, output.strip()))
        assert local.memory("core", running=False) == [("ok", "9000 MiB available in Docker")]


def test_env_is_created_once_and_completed_without_changes(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    local.env(path)
    first = local.read_env(path)
    assert first.keys() == local.SECRETS.keys()
    assert all(re.fullmatch("[0-9a-f]{20,}", v) for v in first.values())
    local.env(path)
    assert local.read_env(path) == first
    path.write_text("# mine\nNEXUS_API_PORT=5\nNEXUS_REDIS_PASSWORD=\nNEXUS_POSTGRES_PASSWORD=keep", encoding="utf-8")
    local.env(path)
    text, second = path.read_text(encoding="utf-8"), local.read_env(path)
    assert text.startswith("# mine\n")
    assert (second["NEXUS_API_PORT"], second["NEXUS_POSTGRES_PASSWORD"]) == ("5", "keep")
    assert text.count("NEXUS_REDIS_PASSWORD") == 1
    assert second["NEXUS_REDIS_PASSWORD"]
    assert second["NEXUS_POSTGRES_PASSWORD"] != first["NEXUS_POSTGRES_PASSWORD"]


def test_compose_variables_ports_and_images() -> None:
    text = (local.ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert set(re.findall(r"\$\{(NEXUS_\w+)", text)) == local.SECRETS.keys() | local.PORTS.keys() | {
        "NEXUS_AGENT_BOOTSTRAP_TOKEN",  # these are set by local.agent and local.sim for one start
        "NEXUS_SIM_CLUSTER",
        "NEXUS_SIM_NODES",
    }
    for name, (default, _) in local.PORTS.items():
        assert set(re.findall(rf"\$\{{{name}:-(\d+)", text)) == {str(default)}
    own = [f"nexus-{image}:dev" for image in ("backend", "agent", "console")]
    for name, service in yaml.safe_load(text)["services"].items():
        assert "mem_limit" in service, name
        assert "@sha256:" in service["image"] or service["image"] in own, name
        assert all(str(port).startswith("127.0.0.1:") for port in service.get("ports", [])), name


def test_nodes_that_gave_up_are_not_counted_as_connected() -> None:
    log = """{"message": "process started", "level": "INFO"}
{"message": "connected", "level": "INFO", "hostname": "a"}
{"message": "connected", "level": "INFO", "hostname": "a"}
not JSON
{"message": "refused", "level": "ERROR", "hostname": "b"}"""
    assert local.judge_agents(log) == ({"a"}, {"b": "refused"})


def test_port_check_sees_a_used_port() -> None:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert not local.port_free(s.getsockname()[1])
