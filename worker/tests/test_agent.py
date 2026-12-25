"""The whole agent against a control plane that speaks the real protocol with real certificates."""

import asyncio
import contextlib
import json
import logging
import os
import signal
import sys
import threading
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import grpc
import pynvml as nvml
import pytest
from nexus.resource.certificates import CertificateAuthority, Peer, create_authority, peer_of

from fakes import A2000, ControlPlane, FakeNvml
from nexus_agent import agent as module
from nexus_agent import worker_pb2 as pb
from nexus_agent.agent import Agent, Refused
from nexus_agent.config import Config
from nexus_agent.gpus import HEALTHY, MISSING, UNHEALTHY
from nexus_agent.identity import Identity, Store, new_request

UUID = str(A2000["UUID"])


@pytest.fixture
async def control() -> AsyncIterator[ControlPlane]:
    control = ControlPlane()
    await control.start()
    yield control
    await control.stop()


@pytest.fixture
def driver(monkeypatch: pytest.MonkeyPatch) -> FakeNvml:
    driver = FakeNvml(monkeypatch)
    driver.gpus = [dict(A2000)]
    monkeypatch.setattr(module, "LONGEST_WAIT", 0.5)
    return driver


@pytest.fixture
def config(control: ControlPlane, tmp_path: Path) -> Config:
    (tmp_path / "ca.crt").write_bytes(control.authority.bundle)
    state = tmp_path / "state"
    state.mkdir()
    a, b = control.ports
    return Config(f"localhost:{a}", f"localhost:{b}", tmp_path / "ca.crt", "node-1", state, token="good")


class Running:
    def __init__(self, config: Config) -> None:
        self.store = Store(config.state_dir)
        self.agent = Agent(config, self.store)
        self.task = asyncio.create_task(self.agent.run())

    async def __aenter__(self) -> "Running":
        return self

    async def __aexit__(self, *_: object) -> None:
        self.task.cancel()
        done = (await asyncio.wait({self.task}, timeout=10))[0]
        self.store.close()
        if not done:
            raise AssertionError(
                "the agent does not stop:\n" + "\n".join(map(waiting_at, asyncio.all_tasks()))
            )
        with contextlib.suppress(asyncio.CancelledError, Refused):
            self.task.result()


def waiting_at(task: asyncio.Task[object]) -> str:
    """The chain of awaits, down to the one that does not return."""
    lines, step = [f"{task.get_name()} cancelling={task.cancelling()}"], cast(Any, task.get_coro())
    while step is not None:
        frame = getattr(step, "cr_frame", None) or getattr(step, "ag_frame", None)
        if frame:
            lines.append(f"  {Path(frame.f_code.co_filename).name}:{frame.f_lineno} {frame.f_code.co_name}")
        step = getattr(step, "cr_await", None) or getattr(step, "ag_await", None)
    return "\n".join(lines)


async def test_a_new_node_registers_and_reports(
    control: ControlPlane, config: Config, driver: FakeNvml
) -> None:
    async with Running(config) as running:
        await control.until(lambda: len(control.bodies("heartbeat")) >= 3)
        [request] = control.registrations
        [hello] = control.hellos
        beat = control.bodies("heartbeat")[-1]
    inventory = hello.hello.inventory
    assert request.inventory == inventory
    # FR-RES-06: everything the blueprint lists. ID and time come from the certificate and the control plane.
    assert inventory.hostname == "node-1"
    assert min(inventory.cpu_total_millis, inventory.memory_total_bytes, inventory.disk_total_bytes) > 0
    assert [(g.uuid, g.memory_total_bytes) for g in inventory.gpus] == [(UUID, 4 * 2**30)]
    assert (hello.hello.protocol_version, hello.sequence, bool(hello.session_id)) == (1, 0, True)
    assert beat.inventory_version == inventory.version > 0
    assert min(beat.memory_available_bytes, beat.disk_free_bytes) > 0
    assert [(g.uuid, g.health, g.temperature_c) for g in beat.gpus] == [(UUID, HEALTHY, 56)]
    numbers = [m.sequence for m in control.received]
    assert numbers == list(range(1, len(numbers) + 1))
    assert (config.state_dir / "alive").exists()
    stored = config.state_dir / "node.pem"
    assert stored.stat().st_mode & 0o077 == 0
    assert not running.agent.stuck


async def test_a_restarted_agent_keeps_its_identity(
    control: ControlPlane, config: Config, driver: FakeNvml
) -> None:
    for _ in range(2):
        async with Running(config):
            control.received.clear()
            await control.until(lambda: control.received)
    first, second = control.hellos
    assert len(control.registrations) == 1
    assert control.serials[0] == control.serials[1]
    assert first.session_id != second.session_id
    assert second.hello.inventory.version > first.hello.inventory.version


async def test_reports_of_an_interruption_arrive_afterwards(
    control: ControlPlane, config: Config, driver: FakeNvml
) -> None:
    async with Running(config):
        await control.until(lambda: len(control.bodies("heartbeat")) >= 2)
        await control.stop()
        driver.gpus[0]["Temperature"] = 95  # happens while nobody listens
        await asyncio.sleep(3)
        driver.gpus[0]["Temperature"] = 50
        await asyncio.sleep(1.2)
        before = len(control.received)
        await control.start()
        await control.until(lambda: len(control.bodies("gpu_event")) >= 2)
        await control.until(lambda: len(control.received) >= before + 6)
    assert [e.health for e in control.bodies("gpu_event")] == [UNHEALTHY, HEALTHY]
    numbers = sorted({m.sequence for m in control.received})
    assert numbers == list(range(1, len(numbers) + 1))  # nothing is missing
    assert len({m.session_id for m in control.received}) == 1
    assert len(control.registrations) == 1


async def test_unconfirmed_reports_are_sent_again(
    control: ControlPlane, config: Config, driver: FakeNvml
) -> None:
    control.acknowledge = False
    async with Running(config) as running:
        await control.until(lambda: len(control.received) >= 3)
        control.outgoing.put_nowait(pb.ControlMessage(ack=pb.Ack(up_to_sequence=1)))
        control.outgoing.put_nowait(None)
        await control.until(lambda: len(control.hellos) == 2)
        await control.until(lambda: [m.sequence for m in control.received].count(3) == 2)
        numbers = [m.sequence for m in control.received]
        assert (numbers.count(1), numbers.count(2)) == (1, 2)
        control.outgoing.put_nowait(pb.ControlMessage(ack=pb.Ack(up_to_sequence=10_000)))
        await control.until(lambda: len(running.agent._buffer) <= 1)


async def test_the_certificate_is_renewed_in_time(
    control: ControlPlane, config: Config, driver: FakeNvml
) -> None:
    control.life = timedelta(seconds=-200)  # with 5 minutes before now, so a third of the life is 33 s
    async with Running(config) as running:
        with pytest.raises(Refused):  # it has expired at once, and the token is used
            await asyncio.wait_for(running.task, 10)
    control.tokens.add("good")
    control.life = timedelta(seconds=90)  # 390 s in total: due 40 s ago

    def stored() -> Peer:
        identity = running.store.load()
        assert identity is not None
        peer = peer_of(identity.chain)
        assert peer is not None
        return peer

    async with Running(config) as running:
        long = timedelta(hours=1)
        await control.until(lambda: stored().not_after - datetime.now(UTC) > long)
        await control.until(lambda: stored().serial in control.serials)
        await control.until(lambda: control.bodies("heartbeat"))
    assert control.renewals == 1
    assert len({h.session_id for h in control.hellos}) == 1


async def test_a_stop_during_the_change_of_the_certificate_counts(
    control: ControlPlane, config: Config, driver: FakeNvml, monkeypatch: pytest.MonkeyPatch
) -> None:
    closing = asyncio.Event()

    async def connect(self: Agent, identity: Identity) -> None:
        try:
            await asyncio.sleep(60)
        finally:
            closing.set()
            await asyncio.sleep(0.5)

    async def renew(self: Agent, identity: Identity, connection: asyncio.Task[object]) -> Identity:
        await asyncio.sleep(0.1)
        return identity

    monkeypatch.setattr(Agent, "_connect", connect)
    monkeypatch.setattr(Agent, "_renew_when_due", renew)
    async with Running(config):
        await asyncio.wait_for(closing.wait(), 10)  # and now it is stopped


async def test_a_failed_renewal_keeps_the_connection(
    control: ControlPlane, config: Config, driver: FakeNvml, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "RENEW_AGAIN_SECONDS", 1)
    control.life, control.refuse_renewal = timedelta(seconds=90), True
    async with Running(config):
        await control.until(lambda: control.renewals >= 3)
        assert len(control.hellos) == 1
        control.refuse_renewal = False
        await control.until(lambda: len(set(control.serials)) == 2)


async def test_registration_waits_for_the_control_plane(
    control: ControlPlane, config: Config, driver: FakeNvml
) -> None:
    control.refuse = [
        grpc.StatusCode.UNAVAILABLE,
        grpc.StatusCode.RESOURCE_EXHAUSTED,
        grpc.StatusCode.INTERNAL,
    ]
    async with Running(config):
        await control.until(lambda: control.hellos)
    assert len(control.registrations) == 4


@pytest.mark.parametrize("token", ["", "used"])
async def test_without_a_valid_token_the_process_ends(
    control: ControlPlane, config: Config, driver: FakeNvml, token: str
) -> None:
    async with Running(replace(config, token=token)) as running:
        with pytest.raises(Refused, match="token"):
            await asyncio.wait_for(running.task, 10)
    assert len(control.registrations) == (1 if token else 0)


async def test_a_removed_node_needs_a_new_token(
    control: ControlPlane, config: Config, driver: FakeNvml
) -> None:
    async with Running(config) as running:
        await control.until(lambda: control.bodies("heartbeat"))
        stored = running.store.load()
        assert stored is not None
        control.removed.add(stored.node_id)
        control.outgoing.put_nowait(None)
        with pytest.raises(Refused, match="refused"):
            await asyncio.wait_for(running.task, 10)
    control.tokens.add("new")
    async with Running(replace(config, token="new")) as running:
        await control.until(lambda: len(control.hellos) == 2)
        fresh = running.store.load()
        assert fresh is not None
        assert fresh.node_id != stored.node_id


async def test_a_wrong_control_plane_gets_no_token(
    control: ControlPlane, config: Config, driver: FakeNvml
) -> None:
    config.ca_file.write_bytes(CertificateAuthority(*create_authority()).bundle)
    async with Running(config):
        await asyncio.sleep(2)
    assert control.registrations == []


async def test_a_new_authority_reaches_the_agent_with_the_certificate(
    control: ControlPlane, config: Config, driver: FakeNvml
) -> None:
    """Deployment guide, change of the CA: the file on the node stays the old one."""
    (old, old_key), (new, new_key) = control.pair, create_authority()

    async def restart(authority: CertificateAuthority) -> None:
        await control.stop()
        control.authority = authority
        await control.start()

    await restart(CertificateAuthority(old + new, old_key))
    async with Running(config):
        await control.until(lambda: control.hellos)
        await restart(CertificateAuthority(new + old, new_key))
        await control.until(lambda: len(control.hellos) >= 2)


async def test_changed_hardware_is_reported(
    control: ControlPlane, config: Config, driver: FakeNvml, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "INVENTORY_SECONDS", 1)
    async with Running(config):
        await control.until(lambda: len(control.bodies("heartbeat")) >= 3)
        assert control.bodies("inventory") == []  # nothing has changed
        driver.gpus.append(A2000 | {"UUID": "GPU-new"})
        await control.until(lambda: control.bodies("inventory"))
        [inventory] = control.bodies("inventory")
        assert [g.uuid for g in inventory.gpus] == [UUID, "GPU-new"]
        assert inventory.version > control.hellos[0].hello.inventory.version
        driver.gpus.pop(0)
        await control.until(lambda: control.bodies("gpu_event"))
        event = control.bodies("gpu_event")[0]
        assert (event.uuid, event.health) == (UUID, MISSING)
        await control.until(lambda: len(control.bodies("inventory")) == 2)
        count = len(control.received)
        await control.until(lambda: len(control.received) > count)
        beat = control.bodies("heartbeat")[-1]
        assert {g.uuid: g.health for g in beat.gpus} == {UUID: MISSING, "GPU-new": HEALTHY}


async def test_a_failing_driver_does_not_remove_the_gpus(
    control: ControlPlane, config: Config, driver: FakeNvml, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "INVENTORY_SECONDS", 1)
    async with Running(config):
        await control.until(lambda: control.bodies("heartbeat"))
        driver.gpus[0]["fails"] = {"utilization": nvml.NVML_ERROR_UNKNOWN}
        await control.until(lambda: control.bodies("gpu_event"))
        driver.init_error = nvml.NVML_ERROR_UNKNOWN
        await asyncio.sleep(2.5)
        assert control.bodies("inventory") == []
        assert [g.health for g in control.bodies("heartbeat")[-1].gpus] == [UNHEALTHY]


async def test_a_hanging_driver_does_not_stop_the_heartbeats(
    control: ControlPlane, config: Config, driver: FakeNvml, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "GPU_SECONDS", 0.5)
    hanging = threading.Event()
    async with Running(config) as running:
        await control.until(lambda: control.bodies("heartbeat"))
        driver.wait = lambda: hanging.wait(20)
        await control.until(lambda: control.bodies("gpu_event"))
        count = len(control.bodies("heartbeat"))
        await control.until(lambda: len(control.bodies("heartbeat")) >= count + 2)
        last = control.bodies("heartbeat")[-1].gpus[0]
        assert (last.health, last.HasField("temperature_c"), running.agent.stuck) == (UNHEALTHY, False, True)
        assert "does not answer" in control.bodies("gpu_event")[0].reason
        hanging.set()
        await control.until(lambda: len(control.bodies("gpu_event")) == 2)
        assert control.bodies("gpu_event")[1].health == HEALTHY


async def test_messages_of_the_control_plane(control: ControlPlane, config: Config, driver: FakeNvml) -> None:
    async with Running(config):
        await control.until(lambda: control.hellos)
        control.outgoing.put_nowait(pb.ControlMessage(request_inventory=pb.RequestInventory()))
        stop = pb.StopContainers(command_id="c1", attempt_ids=["a"])
        control.outgoing.put_nowait(pb.ControlMessage(stop=stop))
        control.outgoing.put_nowait(pb.ControlMessage())  # of a newer version
        await control.until(lambda: control.bodies("inventory") and control.bodies("command_result"))
        [result] = control.bodies("command_result")
        assert (result.command_id, result.success) == ("c1", False)
        assert control.bodies("inventory")[0] == control.hellos[0].hello.inventory
        limit = pb.ControlMessage(settings=pb.Settings(gpu_temperature_limit_c=40))
        control.outgoing.put_nowait(limit)
        await control.until(lambda: control.bodies("gpu_event"))
        count = len(control.bodies("heartbeat"))
        await control.until(lambda: len(control.bodies("heartbeat")) >= count + 2)  # still every second


async def test_a_silent_control_plane_is_left(
    control: ControlPlane, config: Config, driver: FakeNvml, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "ANSWER_SECONDS", 1)
    seen: list[str] = []

    async def silent(
        messages: AsyncIterator[pb.AgentMessage], context: object
    ) -> AsyncIterator[pb.ControlMessage]:
        async for message in messages:
            seen.append(message.WhichOneof("body") or "")
        yield pb.ControlMessage()

    await control.stop()
    monkeypatch.setattr(control, "_connect", silent)
    await control.start()
    async with Running(config):
        await control.until(lambda: len(seen) >= 2)
    assert set(seen) == {"hello"}


def test_an_identity_is_stored_as_a_whole(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    from uuid import uuid4

    from nexus.resource.certificates import request_key

    authority = CertificateAuthority(*create_authority())
    store = Store(tmp_path)
    assert store.load() is None
    pairs = []
    for _ in range(2):
        key, csr = new_request()
        pairs.append((key, authority.node(uuid4(), request_key(csr)).chain))
        store.save(Identity.of(*pairs[-1]))
        assert store.load() == Identity.of(*pairs[-1])
    with pytest.raises(ValueError, match="another key"):
        Identity.of(pairs[0][0], pairs[1][1])
    with pytest.raises(ValueError, match="another agent"):
        Store(tmp_path)
    (tmp_path / "node.pem").write_bytes(pairs[0][0] + pairs[1][1])
    assert store.load() is None
    assert "PRIVATE" not in caplog.text
    store.close()


async def test_the_process_logs_json_and_ends_on_request(control: ControlPlane, config: Config) -> None:
    env = {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": os.environ["PYTHONPATH"],
        "GRPC_VERBOSITY": "NONE",
        "NEXUS_AGENT_CONTROL_ADDRESS": config.control_address,
        "NEXUS_AGENT_BOOTSTRAP_ADDRESS": config.bootstrap_address,
        "NEXUS_AGENT_CA_FILE": str(config.ca_file),
        "NEXUS_AGENT_STATE_DIR": str(config.state_dir),
        "NEXUS_AGENT_BOOTSTRAP_TOKEN": "good",
        "NEXUS_AGENT_HOSTNAME": "n1",
    }

    async def start(*more: str) -> asyncio.subprocess.Process:
        pipe = asyncio.subprocess.PIPE
        return await asyncio.create_subprocess_exec(
            sys.executable, "-m", "nexus_agent", *more, env=env, stdout=pipe, stderr=pipe
        )

    process = await start()
    await control.until(lambda: control.bodies("heartbeat"), 20)
    assert await asyncio.wait_for((await start("--alive")).wait(), 20) == 0
    process.send_signal(signal.SIGTERM)
    out, error = await asyncio.wait_for(process.communicate(), 10)
    lines = [json.loads(line) for line in out.splitlines()]
    assert (process.returncode, error) == (0, b"")
    assert [x["message"] for x in lines][-1] == "process stopped"
    assert {"process started", "inventory", "registered", "connected"} <= {x["message"] for x in lines}
    assert all(x.keys() >= {"time", "level", "service", "logger", "message"} for x in lines)
    assert b"good" not in out
    os.utime(config.state_dir / "alive", (0, 0))
    assert await asyncio.wait_for((await start("--alive")).wait(), 20) == 1
    # Started again with an identity that is refused, and the same token: the exit code shows it.
    stored = Store(config.state_dir)
    identity = stored.load()
    stored.close()
    assert identity is not None
    control.removed.add(identity.node_id)
    out, _ = await asyncio.wait_for((again := await start()).communicate(), 20)
    assert (again.returncode, b"registration was refused" in out) == (2, True)


def test_errors_are_logged_as_json(capsys: pytest.CaptureFixture[str]) -> None:
    from nexus_agent.logs import configure_logging

    root = logging.getLogger()
    before = root.handlers[:], root.level
    configure_logging("INFO")
    try:
        raise RuntimeError("no")
    except RuntimeError:
        logging.getLogger("x").exception("failed", extra={"path": Path("/a")})
    finally:
        root.handlers[:], root.level = before
    line = json.loads(capsys.readouterr().out)
    assert (line["message"], line["path"], "RuntimeError" in line["exception"]) == ("failed", "/a", True)
