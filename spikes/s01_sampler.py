"""Spike S-01: which NVML queries work from an agent container on WSL2, idle and under load in ANOTHER container."""
import json, sys, time
import pynvml as N
N.nvmlInit(); h = N.nvmlDeviceGetHandleByIndex(0)
Q = {
    "uuid": lambda: N.nvmlDeviceGetUUID(h), "name": lambda: N.nvmlDeviceGetName(h),
    "driver": N.nvmlSystemGetDriverVersion, "cuda": N.nvmlSystemGetCudaDriverVersion_v2,
    "architecture": lambda: N.nvmlDeviceGetArchitecture(h),
    "mem_total_mib": lambda: N.nvmlDeviceGetMemoryInfo(h).total >> 20, "mem_used_mib": lambda: N.nvmlDeviceGetMemoryInfo(h).used >> 20,
    "util_gpu": lambda: N.nvmlDeviceGetUtilizationRates(h).gpu, "util_mem": lambda: N.nvmlDeviceGetUtilizationRates(h).memory,
    "temperature_c": lambda: N.nvmlDeviceGetTemperature(h, N.NVML_TEMPERATURE_GPU), "power_w": lambda: N.nvmlDeviceGetPowerUsage(h) / 1000,
    "energy_mj": lambda: N.nvmlDeviceGetTotalEnergyConsumption(h), "clock_sm": lambda: N.nvmlDeviceGetClockInfo(h, N.NVML_CLOCK_SM),
    "throttle_reasons": lambda: hex(N.nvmlDeviceGetCurrentClocksThrottleReasons(h)),
    "pcie_rx_kbps": lambda: N.nvmlDeviceGetPcieThroughput(h, N.NVML_PCIE_UTIL_RX_BYTES),
    "ecc_uncorrected": lambda: N.nvmlDeviceGetTotalEccErrors(h, N.NVML_MEMORY_ERROR_TYPE_UNCORRECTED, N.NVML_VOLATILE_ECC),
    "retired_pages": lambda: len(N.nvmlDeviceGetRetiredPages(h, 0)),
    "processes": lambda: [(p.pid, p.usedGpuMemory) for p in N.nvmlDeviceGetComputeRunningProcesses(h)],
    "process_util": lambda: len(N.nvmlDeviceGetProcessUtilization(h, 0)),
    "event_types": lambda: hex(N.nvmlDeviceGetSupportedEventTypes(h)), "topology_cpu": lambda: list(N.nvmlDeviceGetCpuAffinity(h, 1)),
}
def one():
    out = {}
    for k, f in Q.items():
        try: out[k] = f()
        except N.NVMLError as e: out[k] = "UNAVAILABLE: " + str(e)
        except Exception as e: out[k] = f"UNAVAILABLE: {type(e).__name__} {e}"
    return out
t0 = time.time(); cost = []
while time.time() - t0 < float(sys.argv[1]):
    a = time.perf_counter(); s = one(); cost.append(time.perf_counter() - a); s["t"] = round(time.time(), 1); print(json.dumps(s), flush=True); time.sleep(1)
print(json.dumps({"ms_per_sample": round(1000 * sum(cost) / len(cost), 1)}))
