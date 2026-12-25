"""TC-INT-05, the agent's part: a whole cluster through the same protocol, marked as simulated."""

import asyncio
import json
import os
import signal
import sys
from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest

from fakes import ControlPlane
from nexus_agent import sim
from nexus_agent import worker_pb2 as pb
from nexus_agent.agent import Agent
from nexus_agent.config import Config
from nexus_agent.gpus import HEALTHY, UNHEALTHY
from nexus_agent.identity import Store

CONFIG = Config("", "", Path(), "", Path("/state"), token="t1, t2")
GOOD = {"nodes": 1, "cpus": 4, "memory_bytes": 2**33, "disk_bytes": 2**40, "network_mbps": 1000}
CARD = {"model": "M", "architecture": "A", "memory_bytes": 2**33, "idle_watts": 9}


def cluster(name: str, wanted: str = "") -> list[sim.Node]:
    env = {"NEXUS_AGENT_SIMULATED_CLUSTER": name, "NEXUS_AGENT_SIMULATED_NODES": wanted}
    return sim.nodes(env, CONFIG)


def inventories(nodes: list[sim.Node]) -> list[pb.Inventory]:
    found = []
    for node in nodes:
        inventory = node.machine.inventory(node.config)
        inventory.gpus.extend(node.gpus.discover()[0])
        found.append(inventory)
    return found


def test_the_reference_cluster_has_the_size_of_the_requirements() -> None:
    found = inventories(cluster("reference"))
    assert (len(found), sum(len(n.gpus) for n in found)) == (20, 80)
    assert sum(n.cpu_total_millis for n in found) == 500_000
    assert sum(n.memory_total_bytes for n in found) == 2 * 10**12
    assert all(n.simulated for n in found)
    assert all(g.uuid.startswith("SIM-") for n in found for g in n.gpus)
    # Reserved for the operating system, as on a real node.
    assert {n.cpu_allocatable_millis for n in found} == {24_000}
    assert {n.memory_total_bytes - n.memory_allocatable_bytes for n in found} == {2**31}
    assert found[0].networks[0].address == "198.18.0.1"


def test_the_mixed_cluster_has_different_nodes() -> None:
    found = inventories(cluster("mixed"))
    assert (len(found), sum(len(n.gpus) for n in found)) == (20, 80)
    assert Counter(len(n.gpus) for n in found) == {8: 4, 4: 6, 3: 8, 0: 2}
    assert len({g.memory_total_bytes for n in found for g in n.gpus}) == 3


def test_nodes_keep_their_names_and_gpus_and_are_all_different() -> None:
    first, second = inventories(cluster("reference", "45")), inventories(cluster("reference", "45"))
    assert first == second
    assert len({n.hostname for n in first}) == 45
    assert len({g.uuid for n in first for g in n.gpus}) == 45 * 4
    assert len({n.networks[0].address for n in first}) == 45
    assert inventories(cluster("reference", "3")) == first[:3]
    others = {g.uuid for n in inventories(cluster("mixed")) for g in n.gpus}
    assert not others & {g.uuid for n in first for g in n.gpus}


def test_each_node_has_its_own_folder_and_token() -> None:
    nodes = cluster("reference", "3")
    assert [n.config.token for n in nodes] == ["t1", "t2", ""]
    assert {n.config.most_reports for n in nodes} == {10_000}
    assert {n.config.most_reports for n in cluster("reference", "100")} == {1000}  # they share the memory
    assert [str(n.config.state_dir) for n in nodes] == [f"/state/reference-0{i}" for i in (1, 2, 3)]


async def test_an_agent_keeps_no_more_reports_than_its_share(tmp_path: Path) -> None:
    [node] = cluster("reference", "1")
    store = Store(tmp_path)
    agent = Agent(replace(node.config, most_reports=2), store, node.machine, node.gpus)
    for _ in range(5):
        await agent._heartbeat()
    store.close()
    assert len(agent._buffer) == 2


def test_gpus_are_linked_and_report_an_idle_card() -> None:
    [node] = cluster("reference", "1")
    gpus, links = node.gpus.discover()
    assert {(link.gpu_a, link.gpu_b) for link in links} == {(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)}
    assert {link.kind for link in links} == {pb.GpuLink.KIND_NVLINK}
    for reading in node.gpus.read([g.uuid for g in gpus], 90):
        sample = reading.sample
        assert (sample.health, reading.reason) == (HEALTHY, "")
        assert (sample.HasField("utilization_pct"), sample.utilization_pct) == (True, 0)
        assert 30 <= sample.temperature_c <= 34
        assert 50 < sample.power_watts < 60
    [hot, *_] = node.gpus.read([gpus[0].uuid], 20)
    assert (hot.sample.health, "the limit is 20" in hot.reason) == (UNHEALTHY, True)


def test_without_a_cluster_the_agent_is_a_real_one() -> None:
    assert cluster("") == []


def test_a_file_describes_any_other_cluster(tmp_path: Path) -> None:
    file = tmp_path / "own.json"
    file.write_text(json.dumps([GOOD | {"nodes": 2, "gpus": 1, "gpu": CARD}]))
    found = inventories(cluster(str(file)))
    assert [(n.hostname, [g.model for g in n.gpus]) for n in found] == [("own-01", ["M"]), ("own-02", ["M"])]


@pytest.mark.parametrize(
    "rows",
    [
        [],
        {},
        [1],
        [{}],
        [GOOD | {"cpus": 0}],
        [GOOD | {"gpus": 2}],
        [GOOD | {"gpu": CARD}],
        [GOOD | {"gpus": -1, "gpu": CARD}],
        [GOOD | {"link": "CABLE"}],
        [GOOD | {"colour": "red"}],
    ],
)
def test_a_wrong_cluster_is_refused(rows: object, tmp_path: Path) -> None:
    file = tmp_path / "own.json"
    file.write_text(json.dumps(rows))
    with pytest.raises(ValueError, match="NEXUS_AGENT_SIMULATED_CLUSTER"):
        cluster(str(file))


@pytest.mark.parametrize("wanted", ["0", "-1", "many", "1001"])
def test_a_wrong_number_of_nodes_is_refused(wanted: str) -> None:
    with pytest.raises(ValueError, match="NEXUS_AGENT_SIMULATED_NODES"):
        cluster("reference", wanted)
    with pytest.raises(ValueError, match="NEXUS_AGENT_SIMULATED_CLUSTER"):
        cluster("unknown")


@pytest.fixture
async def control() -> AsyncIterator[ControlPlane]:
    control = ControlPlane()
    control.acknowledge = False  # it has one queue of answers for all nodes
    await control.start()
    yield control
    await control.stop()


async def test_the_process_is_a_whole_cluster(control: ControlPlane, tmp_path: Path) -> None:
    (tmp_path / "ca.crt").write_bytes(control.authority.bundle)
    names = [f"reference-{i:02}" for i in range(1, 21)]
    control.tokens = {f"nxb_{name}" for name in names[1:]}  # the first node is refused
    env = {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": os.environ["PYTHONPATH"],
        "GRPC_VERBOSITY": "NONE",
        "NEXUS_AGENT_CONTROL_ADDRESS": f"localhost:{control.ports[0]}",
        "NEXUS_AGENT_BOOTSTRAP_ADDRESS": f"localhost:{control.ports[1]}",
        "NEXUS_AGENT_CA_FILE": str(tmp_path / "ca.crt"),
        "NEXUS_AGENT_STATE_DIR": str(tmp_path),
        "NEXUS_AGENT_BOOTSTRAP_TOKEN": ",".join(f"nxb_{name}" for name in names),
        "NEXUS_AGENT_SIMULATED_CLUSTER": "reference",
    }

    async def start(*more: str) -> asyncio.subprocess.Process:
        pipe = asyncio.subprocess.PIPE
        return await asyncio.create_subprocess_exec(
            sys.executable, "-m", "nexus_agent", *more, env=env, stdout=pipe, stderr=pipe
        )

    async def alive() -> bool:
        return await asyncio.wait_for((await start("--alive")).wait(), 20) == 0

    async def stop(process: asyncio.subprocess.Process) -> list[dict[str, str]]:
        process.send_signal(signal.SIGTERM)
        out, error = await asyncio.wait_for(process.communicate(), 15)
        assert error == b""
        assert b"nxb_" not in out
        return [json.loads(line) for line in out.splitlines()]

    def reporting() -> set[str]:
        """Sessions with a heartbeat that has four GPU samples."""
        beats = [m for m in control.received if m.WhichOneof("body") == "heartbeat"]
        return {m.session_id for m in beats if len(m.heartbeat.gpus) == 4}

    process = await start()
    await control.until(lambda: len(reporting()) == 19, 30)
    found = [h.hello.inventory for h in control.hellos]
    assert {n.hostname for n in found} == set(names[1:])
    assert all(n.simulated for n in found)
    assert len({g.uuid for n in found for g in n.gpus}) == 19 * 4
    assert len({r.certificate_signing_request for r in control.registrations}) == 20
    assert not await alive()  # one node does not work
    lines = await stop(process)
    assert process.returncode == 2
    assert [x["hostname"] for x in lines if x["level"] == "ERROR"] == [names[0]]
    assert {x["hostname"] for x in lines if x["message"] == "connected"} == set(names[1:])

    # Again with a token for the first: the others keep their identity.
    control.tokens = {f"nxb_{names[0]}"}
    control.registrations.clear()
    control.received.clear()
    process = await start()
    await control.until(lambda: len(reporting()) == 20, 30)
    assert [r.inventory.hostname for r in control.registrations] == [names[0]]
    assert await alive()
    await stop(process)
    assert process.returncode == 0
