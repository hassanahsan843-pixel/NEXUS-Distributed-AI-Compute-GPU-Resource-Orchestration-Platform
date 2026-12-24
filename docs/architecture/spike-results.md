# Results of the generation 0 spikes

Run on 2026-12-24 on the development laptop: Windows 11, Docker Desktop on WSL2, RTX A2000 Laptop GPU (4 GB), driver 580.92. The scripts are in [`spikes/`](../../spikes/). They are throwaway code, not part of the platform.

| Spike | Question | Answer |
|---|---|---|
| S-01 | Is GPU telemetry usable on WSL2? | **Yes, except per process.** Too large GPU allocations do not fail on WSL2, so the SDK must set a limit |
| S-02 | Does the GPU work in kind on WSL2? | **Yes**, with one extra mounted file. The `DockerExecutor` is not needed |
| S-03 | Does kind enforce network policies? | **Yes.** Calico or Cilium is not needed |
| S-04 | Do all parts fit in memory? | **Partly answered.** The cluster needs less than planned. Everything together was not measured |
| S-05 | Does SeaweedFS do what NEXUS needs? | **Yes**, 14 of 14 checks, if signature version 4 is set |

## S-01: GPU telemetry

An agent container sampled NVML once per second while a different container ran a compute kernel for 20 s with 1,500 MiB allocated. `nvidia-smi` on Windows was the reference.

| Metric | Idle | Under load | Host under load | Usable |
|---|---|---|---|---|
| Memory used (MiB) | 445 | 2,026 | 1,893 | Yes, see below |
| GPU utilization (%) | 18–27 | 86–98 | 87–99 | Yes |
| Temperature (°C) | 60–61 | 74–80 | 75–80 | Yes |
| Power (W) | 8.7–8.9 | 70.2–73.1 | 70.3–73.0 | Yes |
| SM clock (MHz) | 210 | 1,905–1,912 | not compared | Yes |
| Energy, throttle reasons, PCIe traffic | returned | returned | not compared | Plausible, not verified |
| Compute processes | none | PID 1, no memory value | hidden | **No** |
| ECC errors, retired pages, CPU affinity | not supported | not supported | – | No |
| Event types (Xid) | 0x0 | 0x0 | – | No |

One sample of all values took 51 ms.

Consequences:

- **Usage cannot be assigned to a job through NVML processes.** The PID is the one inside the other container, and memory is empty. The agent assigns a GPU's usage to a job through the allocation ledger. That is exact because GPUs are never shared ([ADR-0008](adr/ADR-0008-whole-gpu-allocation.md)). Peak memory of a training process comes from the SDK.
- NVML in the container reported 133 MiB more than the host. The cause was not investigated; NVML's older memory query includes memory reserved by the driver, which is a possible explanation. The agent should use the newer query, and TC-GPU-02 should compare it.
- The laptop's GPU also drives Windows, so an idle GPU is not at 0% or 0 MiB. Idle detection needs a threshold for this node.
- GPU errors (Xid, ECC) cannot be seen on WSL2. Detection of unhealthy GPUs can be tested only with the simulator and at T4.

### PyTorch, and memory beyond the card

Python 3.13.11 with PyTorch 2.16.0 (CUDA 13.2 build, 5.5 GB installed) trains on this driver with mixed precision. After a restart from a checkpoint, the next 20 losses were identical to the uninterrupted run. NCCL and Gloo are both included; NCCL was not run.

| Allocation | Result |
|---|---|
| 1 GiB | 26.2 GiB/s |
| **5 GiB on the 4 GB card** | **Succeeds.** Contents correct, 6.4 GiB/s, NVML shows 3,952 MiB |
| 3.5 GiB with PyTorch's own limit at 80% | `OutOfMemoryError`, as intended |

Under WSL2, GPU memory beyond the card is placed in the computer's RAM. **A job that is too large therefore does not fail. It becomes slow and takes RAM from Windows.** On native Linux it fails.

Consequence: the SDK sets PyTorch's limit (`set_per_process_memory_fraction`) from the memory that is free at the start. Out-of-memory detection, the advice after it, and the measured peaks for the prediction models depend on this at T3. Programs that do not use the SDK are not covered.

## S-02: GPU in Kubernetes

NVIDIA device plugin 0.20.2, Kubernetes 1.37.0 in kind, containerd 2.3.4. NVIDIA does not officially support this combination.

| Check | Result |
|---|---|
| Node advertises `nvidia.com/gpu: 1` | Yes |
| Pod computes on the GPU: 256 MiB filled, read back and compared | Correct |
| GPU UUID in the pod equals the UUID on Windows | Yes |
| The pod runs under the `restricted` profile: not root, no capabilities, read-only root | Yes |
| A second pod asks for the GPU while the first has it | Stays Pending, runs afterwards |
| A pod without a request sets `NVIDIA_VISIBLE_DEVICES=all` | No GPU device, no driver library |

What it needs:

1. `/usr/lib/wsl` mounted into the kind worker.
2. The program `nvidia-cdi-hook` on the worker. Without it the pod fails with `StartError`. Docker Desktop's VM contains it, so it is mounted as a file.
3. The device plugin with the strategy `cdi-cri`. Kubernetes and the pods need no NVIDIA runtime class.

`bash spikes/s02_run.sh` repeats this from nothing.

Limits: one GPU, so choosing between several GPUs was not tested. All GPUs on WSL2 share the device `/dev/dxg`, so isolation between GPUs of one machine must be tested at T4. A Docker Desktop update can move or remove the mounted files.

## S-03: network policies

kind's built-in network plug-in, with the planned rules: deny everything, allow DNS, allow pods of the same attempt.

| From a workload pod to | Before | After |
|---|---|---|
| Pod of the same attempt, other node | open | open |
| DNS | open | open |
| Another job of the same organization | open | **blocked** |
| Pod of another organization with the same label | open | **blocked** |
| Kubernetes API | open | **blocked** |
| Kubelet on its own node and on another node | open | **blocked** |
| Internet | open | **blocked** |

The test tried TCP connections and DNS over UDP, with rules applied to running pods. It did not check the first moments of a new pod, before rules take effect. TC-SEC-07 in generation 3 must include that.

## S-04: memory

| Part | Needed (MiB) | With file cache (MiB) |
|---|---|---|
| Control plane node | 564 | 955 |
| Three worker nodes | 331 | 663 |
| **Cluster, idle** | **895** | **1,618** |

| Service, idle or nearly idle | Used (MiB) | Limit then (MiB) |
|---|---|---|
| Kafka | 306 | 1,024 |
| Grafana | 253 | 307 |
| SeaweedFS (316 after storing a 512 MiB object) | 69 | 512 |
| PostgreSQL | 56 | 1,024 |
| Prometheus | 39 | 512 |
| Loki | 37 | 307 |
| Redis | 7 | 134 |

- The plan assumed 3.5 GiB for the cluster. 2 GiB is a better budget.
- Grafana used 82% of its limit without any work. Its limit rises to 0.4 GiB, and Prometheus gets 0.4 GiB.
- **Not measured:** all parts together, services under load, Tempo, Alloy, and NEXUS's own processes, which do not exist yet.

The combined test was started once and stopped. Docker had about 5 GiB available and almost full swap, because other projects were running and one was starting its own cluster. The load average reached 191, and memory pressure 82%. No container was killed for lack of memory. The script now refuses to start with less than 9,000 MiB available, and `task doctor` should check swap and load as well as free memory.

Another finding: **every kind node reports the whole machine** (12 CPUs and 15.2 GiB each). Four nodes promise four times what exists. The scheduler would believe them, so the T2 configuration must reserve the difference (`system-reserved` in the kubelet settings).

## S-05: object storage

SeaweedFS 4.59, 512 MiB memory limit, 14 of 14 checks passed:

- put, get, head, metadata, range read, list with pages, delete many
- multipart upload through signed URLs: 512 MiB, hash equal, invisible until complete; an aborted upload leaves nothing
- refused with 403: expired URL, altered signature, URL used for another key, request without signature, signed GET used for writing
- conditional create (`If-None-Match`), which NEXUS does not depend on

The first run failed on one point: signed part uploads returned 403. They work with `signature_version="s3v4"`, which every client must therefore set. Speeds were 88 MiB/s up and 275 MiB/s down, on a busy machine and in one run, so they are not benchmark figures.

`bash spikes/s05_run.sh` repeats the test. It is the starting point for the contract test of the storage interface.

## Other findings

| Finding | Response |
|---|---|
| Docker's DNS failed or took 5 s per lookup for several minutes, while Windows had no problem | Images are pulled before tests, and tests do not use the internet |
| `kind load docker-image` fails for images of several platforms | `spikes/kind_load.sh` imports one platform |

## Versions

This set was used together in the spikes and is the starting set for generation 1.

| Component | Version | Used in |
|---|---|---|
| Python | 3.13.11 | S-01 |
| PyTorch | 2.16.0, CUDA 13.2 build | S-01 |
| NVIDIA driver | 580.92 (CUDA 13.0) | S-01, S-02 |
| Kubernetes in kind | 1.37.0 | S-02 to S-04 |
| NVIDIA device plugin | 0.20.2 | S-02 |
| NVIDIA CDI hook (from Docker Desktop) | 1.20.1 | S-02 |
| SeaweedFS | 4.59 | S-04, S-05 |
| PostgreSQL | 18.7 | S-04, schema checks |
| Kafka | 4.4.0 | S-04, start only |
| Redis | 8.12.2 | S-04, start only |
| Prometheus, Loki, Grafana | 3.17.0, 3.7.11, 13.4.1 | S-04, start only |

Not tried yet: Tempo, Alloy, Envoy Gateway, Go and Node.js versions. Digests are in the Dockerfile and `docker-compose.yml`, Python packages in `backend/uv.lock`.
