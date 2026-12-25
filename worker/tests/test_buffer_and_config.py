import subprocess
import sys
from pathlib import Path

import pytest

from nexus_agent import worker_pb2 as pb
from nexus_agent.agent import Backoff
from nexus_agent.buffer import Buffer
from nexus_agent.config import Config


def measure(buffer: Buffer, times: int = 1) -> None:
    for _ in range(times):
        buffer.add(lambda n: pb.AgentMessage(sequence=n, heartbeat=pb.Heartbeat(inventory_version=1)))


def event(buffer: Buffer) -> None:
    buffer.add(lambda n: pb.AgentMessage(sequence=n, gpu_event=pb.GpuEvent(uuid="g")))


def numbers(buffer: Buffer, after: int = 0) -> list[int]:
    found = buffer.after(after)
    assert all(number == message.sequence for number, message in found)
    return [number for number, _ in found]


def test_a_full_buffer_drops_the_oldest_measurements_but_no_status() -> None:
    buffer = Buffer(most=4)
    measure(buffer)
    event(buffer)
    measure(buffer, 5)
    assert (numbers(buffer), buffer.dropped) == ([2, 5, 6, 7], 3)
    for _ in range(4):
        event(buffer)
    assert numbers(buffer) == [2, 8, 9, 10, 11]  # over the limit rather than losing one
    measure(buffer)
    assert numbers(buffer) == [2, 8, 9, 10, 11]


def test_the_buffer_is_limited_in_bytes() -> None:
    size = pb.AgentMessage(sequence=1, heartbeat=pb.Heartbeat(inventory_version=1)).ByteSize()
    buffer = Buffer(most_bytes=size * 3)
    measure(buffer, 10)
    assert numbers(buffer) == [8, 9, 10]
    buffer.confirm(10)
    measure(buffer, 3)
    assert numbers(buffer) == [11, 12, 13]


def test_only_unconfirmed_messages_stay() -> None:
    buffer = Buffer()
    measure(buffer, 5)
    assert numbers(buffer, after=3) == [4, 5]
    buffer.confirm(3)
    buffer.confirm(2)  # late
    assert numbers(buffer) == [4, 5]
    buffer.confirm(99)
    assert (numbers(buffer), len(buffer)) == ([], 0)


def test_waiting_grows_and_is_random() -> None:
    backoff = Backoff()
    waits = [backoff.next() for _ in range(300)]
    assert all(wait <= most for wait, most in zip(waits, [1, 2, 4, 8, 16, 30, 30], strict=False))
    assert max(waits) <= 30
    assert min(waits[10:]) < 5 < 25 < max(waits[10:])


GOOD = {
    "NEXUS_AGENT_CONTROL_ADDRESS": "api:8002",
    "NEXUS_AGENT_BOOTSTRAP_ADDRESS": "[::1]:8003",
    "NEXUS_AGENT_CA_FILE": "/ca.crt",
}


def test_settings() -> None:
    config = Config.load(GOOD | {"NEXUS_AGENT_LABELS": "zone=a, rack=", "NEXUS_KUBERNETES_NODE_NAME": "k1"})
    assert (config.hostname, config.kubernetes_node_name, config.labels) == (
        "k1",
        "k1",
        {"zone": "a", "rack": ""},
    )
    assert config.state_dir == Path("/var/lib/nexus-agent")
    config = Config.load(GOOD | {"NEXUS_AGENT_HOSTNAME": "n1", "NEXUS_AGENT_BOOTSTRAP_TOKEN": "nxb_secret"})
    assert (config.hostname, config.token, "nxb_secret" in repr(config)) == ("n1", "nxb_secret", False)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("NEXUS_AGENT_CONTROL_ADDRESS", ""),
        ("NEXUS_AGENT_CONTROL_ADDRESS", "https://api:8002"),
        ("NEXUS_AGENT_BOOTSTRAP_ADDRESS", "api"),
        ("NEXUS_AGENT_CA_FILE", ""),
        ("NEXUS_AGENT_LABELS", "zone"),
        ("NEXUS_AGENT_RESERVED_CPU_MILLIS", "-1"),
        ("NEXUS_AGENT_RESERVED_MEMORY_MIB", "2G"),
        ("NEXUS_LOG_LEVEL", "LOUD"),
    ],
)
def test_wrong_settings_are_named(name: str, value: str) -> None:
    with pytest.raises(ValueError, match=name):
        Config.load(GOOD | {name: value})


def test_the_process_does_not_start_with_wrong_settings(tmp_path: Path) -> None:
    def start(**more: str) -> tuple[int, str]:
        env = GOOD | {"PYTHONPATH": ":".join(sys.path), "NEXUS_AGENT_STATE_DIR": str(tmp_path)} | more
        done = subprocess.run(
            [sys.executable, "-m", "nexus_agent"], env=env, capture_output=True, text=True, timeout=30
        )
        return done.returncode, done.stderr.strip()

    assert start() == (2, "configuration error: NEXUS_AGENT_CA_FILE: /ca.crt does not exist")
    code, text = start(NEXUS_AGENT_CA_FILE=__file__, NEXUS_AGENT_STATE_DIR="/none")
    assert (code, "Traceback" in text, "/none" in text) == (2, False, True)
