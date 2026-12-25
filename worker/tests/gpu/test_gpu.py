"""TC-GPU-01 and TC-GPU-02 on a real GPU (tier T3): `task test:gpu`. nvidia-smi is the reference."""

import subprocess
import sys
import time
from pathlib import Path

import pytest

from nexus_agent import worker_pb2 as pb
from nexus_agent.gpus import HEALTHY, Gpus

MIB = 2**20
UNAVAILABLE = {"[N/A]", "[Not Supported]", "N/A"}


def reference(fields: str) -> list[list[str]]:
    command = ["nvidia-smi", f"--query-gpu={fields}", "--format=csv,noheader,nounits"]
    out = subprocess.run(command, capture_output=True, text=True, check=True).stdout
    return [[value.strip() for value in line.split(",")] for line in out.splitlines()]


def test_discovery_equals_nvidia_smi() -> None:
    found, _ = Gpus().discover()
    assert [
        [str(g.index), g.uuid, g.model, str(g.memory_total_bytes // MIB), g.driver_version] for g in found
    ] == (reference("index,uuid,name,memory.total,driver_version"))
    assert found
    header = subprocess.run(["nvidia-smi"], capture_output=True, text=True, check=True).stdout
    assert f"CUDA Version: {found[0].cuda_version} " in header


def test_an_idle_gpu_stays_healthy() -> None:
    """Some drivers fail single queries while the GPU saves power."""
    gpus = Gpus()
    uuid = gpus.discover()[0][0].uuid
    for _ in range(10):
        [reading] = gpus.read([uuid], 200)
        assert (reading.sample.health, reading.reason) == (HEALTHY, "")
        time.sleep(1)


def test_samples_follow_a_real_load() -> None:
    gpus = Gpus()
    uuid = gpus.discover()[0][0].uuid

    def compare() -> pb.GpuSample:
        """The mean of nvidia-smi before and after, because the values move."""
        fields = (
            "memory.used,utilization.gpu,temperature.gpu,power.draw,ecc.errors.uncorrected.volatile.total"
        )
        before, [reading], after = reference(fields)[0], gpus.read([uuid], 200), reference(fields)[0]
        sample = reading.sample
        names = (
            "memory_used_bytes",
            "utilization_pct",
            "temperature_c",
            "power_watts",
            "uncorrectable_ecc_errors",
        )
        for name, *values in zip(names, before, after, strict=True):
            assert sample.HasField(name) == (values[0] not in UNAVAILABLE), name
        assert abs(sample.memory_used_bytes / MIB - float(before[0])) <= 64
        assert abs(sample.temperature_c - float(before[2])) <= 4
        assert sample.health == HEALTHY
        print(f"\nagent: {sample.memory_used_bytes // MIB} MiB, {sample.utilization_pct:.0f}%,", end=" ")
        print(f"{sample.temperature_c:.0f} C, {sample.power_watts:.1f} W   nvidia-smi: {before} {after}")
        return sample

    idle = compare()
    load = subprocess.Popen(
        [sys.executable, Path(__file__).with_name("load.py"), "12", "1000"], stdout=subprocess.PIPE, text=True
    )
    assert load.stdout is not None
    try:
        assert load.stdout.readline() == "running\n"
        time.sleep(5)
        busy = compare()
    finally:
        assert load.wait(30) == 0
        load.stdout.close()
    assert busy.memory_used_bytes - idle.memory_used_bytes == pytest.approx(1000 * MIB, rel=0.25)
    assert busy.utilization_pct >= 70
    assert busy.power_watts > idle.power_watts
