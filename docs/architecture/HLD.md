# NEXUS System Architecture (High-Level Design)

This document explains how the system is divided and why. Diagrams are in [C4 diagrams](c4-diagrams.md), component detail in the [LLD](LLD.md), and each major choice in the [decision records](adr/README.md).

## 1. Architecture drivers

The design is shaped by five needs, in this order:

1. **Allocation is correct.** A GPU is never given to two jobs, whatever fails.
2. **Accepted work is never lost.** Once the API confirms a job, it survives any single component failure.
3. **Tenants are isolated.** Data, workloads and capacity.
4. **Decisions can be explained and measured.** Every placement is recorded with its reasons and can be replayed.
5. **It can be built and tested on one laptop**, then moved to real GPU nodes without changing control-plane code.

When these conflict, the earlier one wins. For example, GPUs of an unreachable node stay reserved (1) although this lowers utilization.

## 2. Overview

```mermaid
flowchart TB
  UI["Web console<br/>React, TypeScript"] --> API
  CLI["CLI and SDK"] --> API
  subgraph CP["Control plane (Python)"]
    API["api process<br/>REST, WebSocket, agent gRPC"]
    SCH["scheduler process<br/>one active, one standby"]
    WRK["worker process<br/>outbox relay, consumers, timers"]
  end
  subgraph DATA["Data"]
    PG[("PostgreSQL<br/>source of truth")]
    RD[("Redis<br/>disposable")]
    KF[["Kafka<br/>from Gen 3"]]
    S3[("S3 storage<br/>SeaweedFS")]
  end
  subgraph EP["Execution plane"]
    OP["nexus-operator (Go)"]
    K8S["Kubernetes API"]
    subgraph N["Worker node, one of many"]
      AG["worker agent (Python)"]
      POD["training container<br/>PyTorch and NEXUS SDK"]
    end
  end
  OBS["Prometheus, Loki, Tempo, Grafana"]
  API --> PG
  API --> RD
  SCH --> PG
  WRK --> PG
  WRK --> KF
  WRK -->|"creates NexusJob"| K8S
  OP <-->|"watches, reconciles"| K8S
  K8S --> POD
  AG -->|"gRPC over mTLS, outbound"| API
  POD -->|"signed URLs"| S3
  POD -->|"metrics, checkpoint intent"| API
  CP -.-> OBS
  EP -.-> OBS
```

### 2.1 Control plane and execution plane

The control plane decides; the execution plane computes. No training or data processing runs in the control plane. Three rules keep them apart:

- The execution plane has no database access. It reaches the control plane only through the agent and workload APIs.
- If the control plane stops, running containers continue. Agents and the SDK buffer reports and reconnect.
- If a node stops, only its jobs are affected.

## 3. Mapping of blueprint subsystems

| Blueprint subsystem | Package | Process |
|---|---|---|
| API gateway | `nexus.gateway` (middleware) | api |
| Identity Manager | `nexus.identity` | api |
| Organization Service | `nexus.organization` | api |
| Resource Manager | `nexus.resource` | api, worker (liveness timer) |
| Job Manager | `nexus.job` | api |
| Queue Manager, Policy Engine | `nexus.queue` | api, scheduler |
| Scheduling Engine | `nexus.scheduler` and the pure library `nexus_sched` | scheduler |
| Execution Manager, Workflow Controller | `nexus.execution` | worker, with the Go operator |
| Training Service | `nexus.training` | api |
| Checkpoint Service | `nexus.checkpoint` | api, worker |
| Failure Manager | `nexus.recovery` | worker |
| Autoscaler | `nexus.autoscaler` | worker |
| Intelligence Service | `nexus.intelligence` | worker, training as NEXUS jobs |
| Monitoring Service | `nexus.monitoring` | all |
| Cost Manager, Billing Service | `nexus.billing` | worker |

`nexus_sched` is a library with no input or output: it takes a snapshot and returns a decision. The live scheduler, the simulator and the autoscaler all call the same code, so simulated results apply to the code that runs in production.

## 4. Main flows

### 4.1 Submission to completion

```mermaid
sequenceDiagram
  autonumber
  participant U as User
  participant A as api
  participant P as PostgreSQL
  participant S as scheduler
  participant W as worker
  participant O as operator and Kubernetes
  participant G as agent
  U->>A: POST /jobs with Idempotency-Key
  A->>P: insert job, event, outbox (one transaction)
  A-->>U: 202 with job ID
  A->>P: validate, admit, set QUEUED
  P-->>S: notify "queue changed"
  S->>P: read snapshot
  S->>S: filter, score, choose
  S->>P: lock, re-check, insert allocation, set SCHEDULED
  W->>O: create NexusJob
  W->>P: set ALLOCATING
  O->>O: create pods
  G->>A: container started, actual GPU UUIDs
  A->>P: reconcile GPU identity
  O-->>W: all ranks ready
  W->>P: set RUNNING
  O-->>W: all ranks succeeded
  W->>P: release allocation, set COMPLETED
```

If the process stops after any step, the next one can be repeated safely. Steps 9 to 12 use names derived from the attempt, so repeating them creates nothing new.

### 4.2 Worker failure and recovery

```mermaid
sequenceDiagram
  autonumber
  participant G as agent (node 2)
  participant W as worker process
  participant P as PostgreSQL
  participant O as operator
  participant S as scheduler
  G--xW: heartbeats stop
  W->>P: 15 s: node SUSPECT, no new placements
  W->>P: 45 s: node LOST, incident opened
  W->>P: job RECOVERING, attempt closed
  W->>O: stop remaining ranks on healthy nodes
  O-->>W: healthy ranks confirmed stopped
  W->>P: release allocations, choose last COMMITTED checkpoint
  W->>P: new attempt with higher fencing token, QUEUED
  S->>P: place full gang on healthy nodes
  O->>O: start ranks with restore location
  Note over G: If node 2 returns, its agent must stop<br/>old containers before the node is READY again
```

## 5. Consistency model

| Data | Guarantee | How |
|---|---|---|
| Allocation, quota, job state | Strongly consistent | Transactions in PostgreSQL |
| Scheduler snapshot | May be old | Checked again under lock when committing |
| Events to consumers | At least once, ordered per job | Outbox, Kafka key = job ID, de-duplication |
| Node resource reports | Latest known, with age | Heartbeat every 5 s |
| Kubernetes state | Eventually matches | Reconciliation every 30 s and on change |
| Console | Eventually consistent | WebSocket hint, then fetch from the API |
| Metrics and logs | Best effort | May have gaps; never used for correctness |

## 6. System boundaries

| Area | NEXUS is responsible for | External component is responsible for |
|---|---|---|
| GPU | Discovery and allocation | NVIDIA driver: device access |
| Training | Coordination, configuration, recovery | PyTorch: tensor computation and gradients |
| GPU communication | Rank, address and interface settings | NCCL: collective operations |
| Containers | Workload definition and lifecycle | Container runtime: process isolation |
| Orchestration | Policy, placement, gangs, quotas | Kubernetes: pod execution, networking |
| Database | Model, transactions, retention | PostgreSQL: storage and locking |
| Messaging | Event design, de-duplication, replay | Kafka: durable transport |
| Storage | Artifact lifecycle, integrity | S3 store: object durability |
| Monitoring | Instrumentation, alerts, dashboards | Prometheus and Loki: storage and query |

## 7. Deployment views

| Tier ([ADR-0016](adr/ADR-0016-evidence-tiers.md)) | Contents | Purpose |
|---|---|---|
| T0 | Simulator process only | Scheduling research, benchmarks |
| T1 | Control plane in Compose, simulated agents | Development, control-plane load tests |
| T2 | kind: one control-plane node, three workers, CPU containers, simulated GPUs | Operator, networking, chaos |
| T3 | T2 or a container on the RTX A2000 | Real GPU training and telemetry |
| T4 | Rented Linux machines, k3s, NVIDIA GPU Operator | DDP, FSDP, multi-node, DCGM, topology |

The environments in blueprint Part 16 map as follows: Local = T1; Development = T2, created by CI; Staging = T2 with production settings, plus T3; Production simulation = T1 at reference-cluster size, plus T4.

## 8. Cross-cutting design

- **Security.** Four trust zones: public clients, control plane, agents, workloads. Workloads are treated as hostile. See the [threat model](../security/threat-model.md).
- **Failure handling.** Each component's failure and response is listed in the [failure analysis](../reliability/failure-analysis.md).
- **Observability.** One trace ID follows a job from the request to container start. All logs carry tenant, job and attempt.
- **Configuration.** Environment variables for the process, database rows with versions for policies. Policy changes are audited and can be rolled back.
- **Time.** Durations use monotonic clocks. Node liveness uses the control plane's receive time and never the node's clock.

## 9. Technology choices

| Technology | Why it was chosen | Trade-off accepted | Introduced |
|---|---|---|---|
| FastAPI | Typed contracts, async, same language as ML | Slower than Go per core | Gen 1 |
| PostgreSQL | Transactions, row security, exclusion constraints, partitions | One primary limits write scale | Gen 1 |
| Redis | Simple counters and fan-out | One more service, kept disposable | Gen 1 |
| React, TanStack Query, Recharts, React Flow | Fits data-heavy operations screens | Client-side only; no server rendering needed | Gen 1 |
| Kafka | Ordered, replayable event log | Heavy for the current volume; a deliberate learning and portfolio choice | Gen 3 |
| Kubernetes, Go operator | Standard execution platform | Complex; tested mostly in kind | Gen 3 |
| PyTorch | Standard for distributed training | Large images | Gen 4 |
| SeaweedFS | Maintained S3-compatible store | Less known than MinIO | Gen 4 |
| Prometheus, Grafana, Loki, Tempo | Common open standards | Memory use; optional locally | Gen 3–5 |
| scikit-learn, XGBoost | Strong on small tabular data | Weak outside the training range, hence the safety rules | Gen 7 |
| Terraform, Helm | Reproducible environments | Two more tools | Gen 3, 4 |

## 10. Main risks in the architecture

| Risk | Response |
|---|---|
| GPU access from kind on WSL2 works ([S-02](spike-results.md#s-02-gpu-in-kubernetes)), but NVIDIA does not officially support it, so an update can break it | The spike script is the regression check. Fallback: a small `DockerExecutor` for T3 |
| Kubelet assigns a different GPU from the ledger | [ADR-0005](adr/ADR-0005-gpu-identity.md) |
| Simulator differs from reality | Calibrate with measured start-up times, and report the difference |
| Too much scope for the available people | Generations deliver working software; L3 is cut first |
