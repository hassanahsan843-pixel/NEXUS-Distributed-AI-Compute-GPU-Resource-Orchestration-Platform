# NEXUS Infrastructure and DevOps Specification

How to install and operate the platform is in the [deployment guide](deployment-guide.md).

## 1. Environments

| Environment | Tier | Where | Created by | Data |
|---|---|---|---|---|
| Local | T1 | Compose on the laptop | `task up` | Seed data |
| Development | T2 | kind, in CI or locally | CI for each pull request | Seed data, thrown away |
| Staging | T2 + T3 | kind on the laptop with production settings | Tag `v*-rc*` | Kept between releases |
| Production simulation | T1 at reference size, and T4 | Laptop; rented machines | By hand | Benchmarks |

## 2. Local resources

Docker has 15.2 GiB, shared with other projects. Memory limits are therefore part of the design.

| Profile | Components | Limit (GiB) | Total |
|---|---|---|---|
| `core` | PostgreSQL 1.0, Redis 0.13, api 0.5, scheduler 0.4, worker 0.4, console 0.06, simulated agents 0.5 | 3.0 | 3.0 |
| `events` | Kafka 1.0 | 1.0 | 4.0 |
| `storage` | SeaweedFS 0.5 | 0.5 | 4.5 |
| `observe` | Prometheus 0.4, Grafana 0.4, Loki 0.3, Tempo 0.3, Alloy 0.1 | 1.5 | 6.0 |
| kind | Four nodes, without workloads. Measured idle: 0.9, with file cache 1.6 | 2.0 | 8.0 |

- `core` to `observe` fit the 6 GiB limit (NFR-POR-01). Measured without load on 2026-12-25: the limits of the eleven services that existed add up to 5.33 GiB, and they used 1.1 GiB. The console adds a limit of 0.06 GiB and uses 5 MiB. Simulated agents add a limit of 0.5 GiB; 20 nodes used 38 MiB, and about 230 MiB if the control plane is away for hours. Alloy is still missing.
- With kind and a training container, everything needs about 11 GiB. Other projects must then be stopped; `task doctor` checks free memory, swap and load, and says so.
- Each kind node reports the memory and CPUs of the whole machine. The kind configuration must reserve the difference (`system-reserved`), or the scheduler sees four times the real capacity.
- All profiles together have not been measured yet ([S-04](../architecture/spike-results.md#s-04-memory)).

### Ports

Bound to 127.0.0.1 only.

| Port | Service | Port | Service |
|---|---|---|---|
| 41000 | Console | 41333 | S3 |
| 41001 | API | 41090 | Prometheus |
| 41002 | Agent gRPC, mutual TLS | 41030 | Grafana |
| 41432 | PostgreSQL | 41643 | kind Kubernetes API |
| 41379 | Redis | 41080 | kind gateway |
| 41092 | Kafka | 41003 | Agent registration |

## 3. Images

| Image | Base | Notes |
|---|---|---|
| `nexus-backend` | Python 3.13 slim | One image, three commands |
| `nexus-console` | nginx, unprivileged | Static files and the way to the api. Writes only to `/tmp`. Limit 0.06 GiB |
| `nexus-agent` | Python 3.13 slim | NVML comes from the host through the container toolkit. Not root, no added rights. Limit 0.25 GiB, measured 43 MiB |
| `nexus-operator` | Distroless static | |
| `nexus-train-cpu`, `nexus-train-cuda` | Python slim; official PyTorch CUDA image | Includes the SDK |

Rules: multi-stage build, digest-pinned base, non-root user, read-only root file system, no build tools in the final image, health check, version labels. Tags are the version and commit; `latest` is not used. Deployment is by digest.

## 4. Kubernetes

| Namespace | Contents | Pod security |
|---|---|---|
| `nexus-system` | api, scheduler, worker, console, operator | restricted |
| `nexus-agents` | Agent DaemonSet | privileged only as far as GPU access requires; a documented exception |
| `nexus-data` | PostgreSQL, Redis, Kafka, SeaweedFS | baseline |
| `nexus-observability` | Prometheus and others | baseline |
| `nexus-org-<id>` | Workloads of one organization | restricted, quota, default-deny network |

| Workload | Kind | Replicas | Probes, protection |
|---|---|---|---|
| api | Deployment | 2, autoscaled to 6 by CPU | Ready only if the database answers; disruption budget 1 |
| scheduler | Deployment | 2 (one active) | Live if the loop ran in the last 60 s |
| worker | Deployment | 2 | Same |
| operator | Deployment | 2, leader election | Standard |
| agent | DaemonSet | One per worker node | |
| PostgreSQL | StatefulSet, one instance; an operator such as CloudNativePG is evaluated in Gen 8 | 1 | Volume, backup |

Worker nodes have the label `nexus.dev/worker=true` and the taint `nexus.dev/workload=true:NoSchedule`.

**Service accounts.** The worker process may create, read, change and delete `NexusJob` only. The operator may manage pods, services and network policies in `nexus-org-*`. The API has no Kubernetes rights. Workload pods get no token (`automountServiceAccountToken: false`).

Kubernetes gives RBAC by namespace, and `nexus-org-*` is not a pattern it knows. So the worker process creates the namespace together with a RoleBinding to a fixed ClusterRole. It may bind only that ClusterRole.

## 5. GPU setup

| Tier | Setup |
|---|---|
| T3, container | Docker Desktop with the NVIDIA runtime. **Checked 2026-12-24:** `--gpus all` works; UUID, memory, utilization, temperature and power can be read; the query for processes gives no usable result ([S-01](../architecture/spike-results.md#s-01-gpu-telemetry)) |
| T3, kind | **Checked 2026-12-24:** works with device plugin 0.20.2 when `/usr/lib/wsl` and `nvidia-cdi-hook` are mounted into the worker ([S-02](../architecture/spike-results.md#s-02-gpu-in-kubernetes)). Not officially supported by NVIDIA |
| T4 | Ubuntu LTS, NVIDIA driver, container toolkit, k3s, GPU Operator with device plugin and DCGM exporter; DRA driver for exact binding in generation 6 |

Driver, CUDA and PyTorch versions are recorded together as one tested set. The local driver is 580.92 and reports CUDA 13.0.

## 6. CI/CD

### On each pull request

| Stage | Jobs, in parallel | Blocks merging |
|---|---|---|
| 1. Fast | Ruff, mypy, import rules, ESLint, tsc, `go vet`, golangci-lint; commit secrets scan | Yes |
| 2. Unit | pytest (backend, scheduler, agent, SDK), Vitest, `go test -race` | Yes |
| 3. Contract | OpenAPI and protobuf compatibility, event schemas, migrations up and down, schema guarantees, document check | Yes |
| 4. Integration | PostgreSQL, Redis, Kafka, S3 in containers; concurrency tests | Yes |
| 5. Security | Semgrep, Trivy (packages, images, configuration), dependency licences | High and critical findings for which a fix exists; licences rated high or critical |
| 6. Build | Images, SBOM | Yes |
| 7. Cluster | kind, Helm install, end-to-end tests with Playwright | Yes, from Gen 3 |

Goal: stages 1 to 3 finish within 5 minutes, all within 20.

Each stage is a task in `Taskfile.yml`, and `.github/workflows/ci.yml` only calls these tasks, so every stage also runs locally. `main` is protected: changes need a pull request with a green "CI passed" check, also from administrators; approvals are not required while one person works on the project. Tools for Go join with the first code that needs them. Comparison with the previous API version starts with `v0.1.0`; before that the contract may change freely.

### Later

| Trigger | Action |
|---|---|
| Merge to `main` | Push images, sign them, deploy to a fresh kind cluster, smoke test |
| Nightly | Full concurrency, chaos and property tests (long), scheduler benchmark compared with the stored baseline |
| Release tag | Everything, benchmark, release notes, Helm chart, SBOM |
| By hand | T3 and T4 GPU tests. GitHub's standard runners have no GPU, so evidence is uploaded with a manifest of hardware and commit |

A self-hosted runner on the laptop is not connected to a public repository, because a foreign pull request could then run code on it.

### Release and rollback

1. Migrations run first as a Helm hook, in the expand step only. The owner of the tables must be allowed to create a role with `BYPASSRLS`; where a hosted PostgreSQL forbids that, an administrator creates `nexus_api` and `nexus_system` beforehand. The old version must work with the new schema.
2. Rolling update. New pods must pass their readiness check.
3. The smoke test submits a job and waits for completion.
4. On failure, `helm upgrade` with automatic rollback returns to the previous revision. The database is not rolled back; the contract step comes one release later, for this reason.

## 7. Terraform

```text
infrastructure/terraform/
├── modules/network  modules/node  modules/k3s
└── environments/gpu-test        # T4
```

Remote, encrypted, locked state. No secrets in variables files. Security groups allow SSH only from the developer's address. All resources have an `expires-at` tag. A shutdown timer on each machine ends it after 6 hours, in case `destroy` is forgotten; whether a stopped machine still costs money depends on the provider, so `destroy` remains mandatory. The provider is chosen under OD-1 for: two GPUs in one machine, hourly billing, a Terraform provider, private networking.

## 8. Autoscaler

Every 30 s:

```text
unmet  = queued jobs that waited > 60 s and could not be placed, in scheduling order
nodes  = 0
while unmet jobs do not fit on (free capacity + nodes new empty nodes) and nodes < limit:
    nodes += 1                          # uses nexus_sched.place
want   = nodes needed such that expected wait <= target (default 10 min)
limit  = min(pool maximum, budget left / hourly price, 5 per step)
```

- Expected waiting time uses remaining time limits, or predicted durations from generation 7.
- **Scale up** after two equal results in a row.
- **Scale down** when a node has been empty for 15 minutes and removing it would not make a queued job wait. Cordon, check again, remove.
- 5 minutes pause after scaling up, 15 after scaling down.
- Minimum, maximum and budget are applied last and always win.
- Modes: RECOMMEND (default) and APPLY.

**Example.** Four workers with 4 GPUs each are full. 30 jobs of 1 GPU arrive, each about 20 minutes long, and running jobs end in about 60 minutes. One new node completes 4 jobs per 20 minutes. If the last job should start within 60 minutes, each node starts 4 × 4 = 16 jobs (at 0, 20, 40 and 60 minutes), so 2 nodes suffice. For a start within 10 minutes, each GPU serves one job, so 8 nodes are needed, subject to budget. The 30-job test uses both cases.

## 9. Observability

### Metrics

| Category | Metric names | Source |
|---|---|---|
| CPU, RAM | `nexus_node_cpu_utilization_ratio`, `nexus_node_cpu_allocated_millis`, `nexus_node_memory_{total,available,allocated}_bytes` | Agent, API |
| GPU | `nexus_gpu_{utilization_ratio,memory_used_bytes,temperature_celsius,power_watts,health}`, `nexus_gpu_metric_available` | Agent; DCGM at T4 |
| Network | `nexus_node_network_{receive,transmit}_bytes_total`, `nexus_node_network_{receive,transmit}_errors_total`, `nexus_node_rtt_seconds`, `nexus_node_probe_loss_ratio` | Agent |
| Storage | `nexus_node_disk_{free,read,written}_bytes` | Agent |
| Scheduler | `nexus_scheduler_{cycle,decision}_seconds`, `nexus_scheduler_outcomes_total`, `nexus_scheduler_conflicts_total`, `nexus_scheduler_leader` | Scheduler |
| Queue | `nexus_queue_depth`, `nexus_queue_wait_seconds`, `nexus_queue_oldest_seconds` | Worker |
| Training | `nexus_training_{throughput,last_step_age_seconds}`; loss and accuracy are in PostgreSQL | API |
| Recovery | `nexus_recovery_seconds`, `nexus_recovery_lost_steps`, `nexus_job_retries_total` | Worker |
| Platform | `nexus_http_request_seconds`, `nexus_outbox_oldest_seconds`, `nexus_reconcile_drift_total` | All |

Labels never contain job, user or run IDs, since that would create too many series.

### Dashboards

Cluster overview; GPU inventory; CPU and RAM; worker health; jobs; queues; training; scheduling decisions; optimization; cost; failures; logs. Each is a JSON file in the repository.

### Alerts

| Alert | Condition | Severity | Runbook |
|---|---|---|---|
| WorkerUnavailable | Node LOST | Critical | [F-01](../reliability/failure-analysis.md#f-01-worker-node-lost) |
| GpuUnhealthy | Health not HEALTHY for 1 min | Critical | [F-03](../reliability/failure-analysis.md#f-03-gpu-fault) |
| GpuMemoryExhausted | Attempt failed with OOM_GPU, or memory > 98% for 5 min | Warning | [F-04](../reliability/failure-analysis.md#f-04-gpu-memory-exhausted) |
| QueueBacklog | Oldest job waiting > 30 min, or depth > 80% of the maximum | Warning | [F-12](../reliability/failure-analysis.md#f-12-queue-overload) |
| TrainingStalled | No step within the limit | Warning | [F-05](../reliability/failure-analysis.md#f-05-training-stalled) |
| CheckpointFailed | Two failures in a row for one job | Critical | [F-06](../reliability/failure-analysis.md#f-06-checkpoint-upload-interrupted) |
| NodeDisconnected | No heartbeat for 15 s (SUSPECT) for more than 1 min in total within 10 min | Warning | [F-02](../reliability/failure-analysis.md#f-02-network-partition) |
| ApiErrorRate | 5xx share > 2% for 5 min | Critical | [F-07](../reliability/failure-analysis.md#f-07-postgresql-unavailable) |
| OutboxDelayed | Oldest unpublished event > 60 s | Warning | [F-08](../reliability/failure-analysis.md#f-08-kafka-unavailable) |
| NoSchedulerLeader | No leader for 60 s | Critical | [F-10](../reliability/failure-analysis.md#f-10-scheduler-crash) |
| LedgerDrift | A container runs without allocation | Critical | [F-11](../reliability/failure-analysis.md#f-11-ledger-and-cluster-differ) |

### Traces and logs

Traces: request → validation → decision → commit → NexusJob → pod start. The trace ID is stored with the job, so work done minutes later joins the same trace. Logs are JSON with `ts, level, msg, service, org_id, job_id, attempt_no, trace_id`. Known secret patterns are masked before sending. Retention locally: logs 7 days, traces 2 days, metrics 15 days.

## 10. Cost calculation

$$cost=\sum_{allocations}\Bigl(gpu\cdot r_{gpu}+cores\cdot r_{cpu}+GiB\cdot r_{mem}\Bigr)\cdot hours$$

Usage counts from `reserved_at` to `released_at`, because reserved hardware is not available to others. Capacity lost to failures of the platform is recorded with its own reason and can be excluded from a team's cost. Idle cost is total capacity cost minus allocated cost. Rates are set by the administrator. NEXUS ships no price list.
