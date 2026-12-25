"""TC-UNI-04: discovery and samples with recorded NVML answers. What is unsupported is missing, not zero."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pynvml as nvml
import pytest

from fakes import A2000, H100, FakeNvml
from nexus_agent import host
from nexus_agent import worker_pb2 as pb
from nexus_agent.config import Config
from nexus_agent.gpus import HEALTHY, MISSING, UNHEALTHY, Gpus


@pytest.fixture
def driver(monkeypatch: pytest.MonkeyPatch) -> FakeNvml:
    return FakeNvml(monkeypatch)


def read(gpus: Gpus, uuid: Any = A2000["UUID"], limit: float = 90) -> tuple[pb.GpuSample, str]:
    [reading] = gpus.read([uuid], limit)
    return reading.sample, reading.reason


@pytest.mark.parametrize("error", [nvml.NVML_ERROR_LIBRARY_NOT_FOUND, nvml.NVML_ERROR_DRIVER_NOT_LOADED])
def test_a_machine_without_driver_has_no_gpus(driver: FakeNvml, error: int) -> None:
    driver.init_error = error
    assert Gpus().discover() == ([], [])


def test_a_failing_driver_is_not_a_machine_without_gpus(driver: FakeNvml) -> None:
    driver.init_error = nvml.NVML_ERROR_UNKNOWN
    with pytest.raises(nvml.NVMLError):
        Gpus().discover()


def test_the_reference_gpu(driver: FakeNvml) -> None:
    driver.gpus = [A2000]
    gpus = Gpus()
    [gpu], links = gpus.discover()
    assert links == []
    assert gpu == pb.Gpu(
        uuid="GPU-f3a00c7e-2ef8-deea-8791-a328d8125dd0",
        index=0,
        model="NVIDIA RTX A2000 Laptop GPU",
        architecture="Ampere",
        memory_total_bytes=4096 * 2**20,
        driver_version="580.92",
        cuda_version="13.0",
    )
    sample, reason = read(gpus)
    assert (sample.health, reason) == (HEALTHY, "")
    # Zero is a value here. What the driver does not know is not set.
    for name, value in (("memory_used_bytes", 0), ("utilization_pct", 0), ("temperature_c", 56)):
        assert (sample.HasField(name), getattr(sample, name)) == (True, value)
    assert sample.power_watts == pytest.approx(20.318)
    assert not sample.HasField("uncorrectable_ecc_errors")


def test_every_unsupported_value_stays_unset(driver: FakeNvml) -> None:
    names = ("used", "utilization", "Temperature", "PowerUsage", "TotalEccErrors")
    driver.gpus = [A2000 | {"fails": dict.fromkeys(names, nvml.NVML_ERROR_NOT_SUPPORTED)}]
    sample, _ = read(Gpus())
    assert sample == pb.GpuSample(uuid=str(A2000["UUID"]), health=HEALTHY)


def test_without_libcuda_the_gpu_is_found(driver: FakeNvml, monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen in a container that had only the capability "utility"."""

    def fail() -> int:
        raise nvml.NVMLError(nvml.NVML_ERROR_NOT_FOUND)

    monkeypatch.setattr(nvml, "nvmlSystemGetCudaDriverVersion_v2", fail)
    driver.gpus = [A2000]
    [gpu], _ = Gpus().discover()
    assert (gpu.uuid, gpu.cuda_version) == (A2000["UUID"], "")


def test_an_old_driver_still_gives_the_memory(driver: FakeNvml) -> None:
    driver.gpus, driver.old_driver = [A2000], True
    gpus = Gpus()
    assert gpus.discover()[0][0].memory_total_bytes == A2000["total"]
    assert read(gpus)[0].memory_used_bytes == 140509184  # with what the driver reserves


def test_eight_gpus_and_their_connections(driver: FakeNvml) -> None:
    driver.gpus = [H100 | {"UUID": f"GPU-{i}"} for i in range(8)]
    driver.nvlinks = {(0, 1)}
    driver.links = {
        (0, 1): nvml.NVML_TOPOLOGY_SYSTEM,  # NVLink counts more
        (0, 2): nvml.NVML_TOPOLOGY_SINGLE,
        (0, 3): nvml.NVML_TOPOLOGY_NODE,
        (0, 4): nvml.NVML_TOPOLOGY_SYSTEM,
    }
    gpus = Gpus()
    found, links = gpus.discover()
    assert [(g.index, g.uuid) for g in found] == [(i, f"GPU-{i}") for i in range(8)]
    kind = pb.GpuLink
    assert [(x.gpu_a, x.gpu_b, x.kind) for x in links] == [
        (0, 1, kind.KIND_NVLINK),
        (0, 2, kind.KIND_SAME_SWITCH),
        (0, 3, kind.KIND_SAME_CPU),
        (0, 4, kind.KIND_CROSS_CPU),
    ]
    samples = [r.sample for r in gpus.read([g.uuid for g in found], 90)]
    assert {(s.utilization_pct, s.uncorrectable_ecc_errors, s.health) for s in samples} == {(97, 0, HEALTHY)}


def test_a_broken_gpu_does_not_hide_the_others(driver: FakeNvml) -> None:
    driver.gpus = [H100 | {"UUID": f"GPU-{i}"} for i in range(3)]
    driver.gpus[1]["fails"] = {"UUID": nvml.NVML_ERROR_GPU_IS_LOST}
    gpus = Gpus()
    assert [g.index for g in gpus.discover()[0]] == [0, 2]
    assert [r.sample.health for r in gpus.read([f"GPU-{i}" for i in range(3)], 90)] == [
        HEALTHY,
        MISSING,
        HEALTHY,
    ]


def test_health(driver: FakeNvml) -> None:
    gpu: dict[str, Any] = dict(A2000)
    driver.gpus = [gpu]
    gpus = Gpus()
    healths = []
    for temperature in (90, 91, 86, 85, 90):  # hot above 90, healthy again from 85 on
        gpu["Temperature"] = temperature
        healths.append(read(gpus)[0].health)
    assert healths == [HEALTHY, UNHEALTHY, UNHEALTHY, HEALTHY, HEALTHY]
    assert driver.starts == 1

    gpu["TotalEccErrors"] = 2
    sample, reason = read(gpus)
    assert (sample.health, "2 memory errors" in reason) == (UNHEALTHY, True)
    gpu["TotalEccErrors"] = 0

    gpu["fails"] = {"Temperature": nvml.NVML_ERROR_UNKNOWN}
    sample, reason = read(gpus)
    assert (sample.health, sample.HasField("temperature_c"), bool(reason)) == (UNHEALTHY, False, True)
    del gpu["fails"]
    starts = driver.starts
    assert read(gpus)[0].health == HEALTHY
    assert driver.starts == starts + 1  # NVML was started anew

    gpu["fails"] = {"utilization": nvml.NVML_ERROR_GPU_IS_LOST}
    assert read(gpus)[0].health == MISSING
    driver.gpus = []
    assert read(gpus)[0].health == MISSING
    driver.init_error = nvml.NVML_ERROR_DRIVER_NOT_LOADED
    assert read(gpus) == (pb.GpuSample(uuid=str(A2000["UUID"]), health=UNHEALTHY), "the driver is gone")


def test_a_gpu_that_saves_power_is_healthy(driver: FakeNvml) -> None:
    """Seen with the RTX A2000 Laptop: NVML gives the utilization only once after a start."""
    driver.gpus, driver.saves_power = [A2000 | {"utilization": 7}], True
    gpus = Gpus()
    given = []
    for _ in range(4):
        sample, reason = read(gpus)
        assert (sample.health, sample.temperature_c, reason) == (HEALTHY, 56, "")
        given.append(sample.utilization_pct if sample.HasField("utilization_pct") else None)
    assert given == [7, None, 7, None]
    assert driver.starts == 2


def test_the_host_agrees_with_the_operating_system(tmp_path: Path) -> None:
    """FR-RES-02: within 1%, compared with what other sources than psutil say."""
    config = Config(
        "", "", Path(), "node-1", state_dir=tmp_path, labels={"zone": "a"}, reserved_memory_mib=100
    )
    found = host.inventory(config)
    assert found.cpu_total_millis == (os.cpu_count() or 0) * 1000
    memory = int(Path("/proc/meminfo").read_text().split()[1]) * 1024
    assert found.memory_total_bytes == pytest.approx(memory, rel=0.01)
    disk = subprocess.run(
        ["df", "-B1", "--output=size", tmp_path], capture_output=True, text=True, check=True
    )
    assert found.disk_total_bytes == pytest.approx(int(disk.stdout.split()[1]), rel=0.01)
    assert found.cpu_allocatable_millis == found.cpu_total_millis - 1000
    assert found.memory_allocatable_bytes == found.memory_total_bytes - 100 * 2**20
    assert (found.hostname, dict(found.labels), found.simulated) == ("node-1", {"zone": "a"}, False)
    now = host.sample(config)
    assert 0 < now.memory_available_bytes < found.memory_total_bytes
    assert 0 < now.disk_free_bytes < found.disk_total_bytes


def test_only_useful_networks_are_reported(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def address(*values: str) -> list[Any]:
        return [SimpleNamespace(family=10 if ":" in v else 2, address=v) for v in values]

    addresses = {
        "lo": address("127.0.0.1", "::1"),
        "eth0": address("fe80::1%eth0", "2001:db8::5", "10.0.0.5"),
        "ib0": address("10.1.0.5"),
        "veth12": address("fe80::2%veth12"),
        "down0": address("10.2.0.5"),
    }
    states = {n: SimpleNamespace(isup=n != "down0", speed=0 if n == "ib0" else 10000) for n in addresses}
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: addresses)
    monkeypatch.setattr(psutil, "net_if_stats", lambda: states)
    (tmp_path / "ib0/device/infiniband").mkdir(parents=True)
    ethernet, infiniband = host.networks(tmp_path)
    assert ethernet == pb.NetworkInterface(name="eth0", address="10.0.0.5", speed_mbps=10000)
    assert (infiniband.name, infiniband.rdma, infiniband.HasField("speed_mbps")) == ("ib0", True, False)


def test_show_prints_the_machine() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "nexus_agent", "--show"], capture_output=True, text=True, timeout=30
    )
    first, _ = json.JSONDecoder().raw_decode(done.stdout)
    assert (done.returncode, first["hostname"]) == (0, "this machine")
