# NEXUS Low-Level Technical Design

Read the [HLD](HLD.md) first. Scheduling mathematics are in the [scheduling design](../scheduling/scheduling-design.md); tables are in [schema.sql](../database/schema.sql).

## 1. Repository structure

This follows the blueprint's Part 19, adjusted for the modular monolith. Folders are created when first needed.

```text
nexus/
├── backend/
│   ├── src/nexus/
│   │   ├── gateway/        middleware: auth, rate limit, tenant, errors
│   │   ├── identity/  organization/  resource/  job/  queue/
│   │   ├── scheduler/      live adapter around nexus_sched
│   │   ├── execution/  training/  checkpoint/  recovery/
│   │   ├── autoscaler/  intelligence/  billing/
│   │   ├── monitoring/     reads the modules below it for one picture of the cluster (GET /metrics/cluster)
│   │   ├── platform/       database, migrations (Alembic, in SQL), outbox, events, storage, config, telemetry
│   │   └── main_api.py  main_scheduler.py  main_worker.py  main_migrate.py  main_admin.py  main_ca.py
│   └── tests/              unit tests; tests/database needs PostgreSQL
├── scheduler/src/nexus_sched/   pure library
│   ├── algorithms/  policies/  placement/  optimization/
│   └── simulator/
├── worker/src/nexus_agent/      identity, host, gpus, buffer, agent (connection), sim
├── operator/                    Go: api/v1alpha1, controllers
├── sdk/src/nexus_sdk/           metrics, checkpoints, launcher
├── ml/                          datasets, features, training, evaluation, registry
├── distributed-training/        ddp, fsdp, model-parallel, pipeline, examples
├── frontend/                    web console: src/api, src/ui, src/pages, nginx, e2e
├── contracts/                   openapi.yaml, worker.proto, event schemas
├── infrastructure/              docker, helm, terraform, monitoring
├── tests/                       integration, concurrency, distributed, gpu, ml,
│                                performance, security, chaos, e2e
├── docs/  scripts/  .github/
└── docker-compose.yml
```

Allocation (`allocation/` in the blueprint) lives in `backend/.../scheduler`, because it needs the database and `nexus_sched` must not. Migrations are part of the package, because the image that runs a version also brings its schema.

### Rules inside a module

Each module has `router.py` (HTTP only), `service.py` (use cases, the public interface), `domain.py` (rules, no I/O), `repository.py` (SQL) and `schemas.py`. A module may import another module's `service` and nothing else. `import-linter` checks this in CI.

The gateway checks every request under `/api/v1` before an endpoint runs: token and session, rate limit, temporary password. An endpoint is open only if it is listed in `PUBLIC` in `gateway/api.py`, so a new one is protected by default. Routers get the caller as `Caller` from `platform/http.py`. The WebSocket is the one exception, because a browser cannot send a token with it: `gateway/live.py` checks a ticket, and then the session and every topic, itself. A foreign website cannot use it, because it cannot get a ticket.

The api has a second database role, `nexus_system`, with its own connections. Three modules get it: identity, because login has to find a user before the organization is known, and organization, for Super Admins, for changing an organization and for accepting an invitation, where the caller is not a member yet, and resource, for node pools and for agents, which belong to no organization. Each of these uses checks the caller itself.

**Permissions.** Every endpoint names its permission with `needs(...)`. The gateway refuses the request if the caller has this permission nowhere, or if an endpoint names none. The service then checks with `caller.require(permission, team)` whether it covers the object it found. Roles are read from the database at every request. The matrix is in `nexus/platform/permissions.py`; tests compare it with the API guide and try every role at every endpoint.

## 2. Unit of work

```python
async with uow(actor) as tx:              # BEGIN; SET LOCAL nexus.org_id, nexus.user_id
    job = await jobs.create(tx, spec)     # domain change
    tx.emit(JobSubmitted(...), entity_id=job.id, entity_version=1)   # row in outbox_events
    tx.audit("job.submit", "job", job.id)                            # row in audit_logs
# COMMIT, or everything is rolled back
```

- No network call is made inside a transaction.
- Default isolation is READ COMMITTED with explicit row locks.
- `statement_timeout` is 5 s for the API and 15 s for the scheduler. `lock_timeout` is 2 s.
- Deadlock and serialization errors are retried up to three times with random delay. For this, the work is passed as a function: `uow.run(actor, work)`.
- Events and audit entries are written last, when the changed rows are locked. So the events of one entity get IDs in its order.
- A refused action is audited in a unit of work of its own.

### Lock order

All code takes locks in this order, and by ascending ID within a level. This prevents deadlocks.

`organization quota → team quota → queue quota → job → attempt → nodes → gpus → allocations`

## 3. Job state machine

```mermaid
stateDiagram-v2
  [*] --> SUBMITTED
  SUBMITTED --> VALIDATING
  VALIDATING --> QUEUED
  VALIDATING --> FAILED
  QUEUED --> SCHEDULED
  QUEUED --> FAILED
  SCHEDULED --> ALLOCATING
  SCHEDULED --> QUEUED
  ALLOCATING --> RUNNING
  ALLOCATING --> QUEUED
  ALLOCATING --> FAILED
  RUNNING --> COMPLETED
  RUNNING --> FAILED
  RUNNING --> RETRYING
  RUNNING --> RECOVERING
  RUNNING --> SUSPENDED
  RETRYING --> QUEUED
  RECOVERING --> QUEUED
  RECOVERING --> FAILED
  SUSPENDED --> QUEUED
  COMPLETED --> [*]
  FAILED --> [*]
  CANCELLED --> [*]
```

CANCELLED can be reached from every non-terminal state; those arrows are left out for clarity.

| From | To | Trigger | Guard and action |
|---|---|---|---|
| — | SUBMITTED | API request | Idempotency key stored |
| SUBMITTED | VALIDATING | Validator picks it up | |
| VALIDATING | QUEUED | All checks pass | Quota is large enough in principle; feature record stored |
| VALIDATING | FAILED | A check fails | Reason VALIDATION_FAILED with field errors |
| QUEUED | SCHEDULED | Allocation committed | Attempt created, fencing token + 1, lease of 120 s |
| QUEUED | FAILED | Waited longer than allowed | QUEUE_TIMEOUT |
| SCHEDULED | ALLOCATING | NexusJob created | Lease extended to the start limit (10 min) |
| SCHEDULED | QUEUED | Lease ended or node lost | Allocation released; no retry used |
| ALLOCATING | RUNNING | All ranks ready | GPU identity reconciled |
| ALLOCATING | QUEUED | Infrastructure start failure | Pods confirmed gone; node avoided for 10 min |
| ALLOCATING | FAILED | Permanent start failure | For example, image not found or policy refused |
| RUNNING | COMPLETED | All ranks exit with 0 | Release; collect artifacts |
| RUNNING | RETRYING | User-code failure and retries remain | Backoff 30 s × 2ⁿ, at most 15 min, with jitter |
| RUNNING | RECOVERING | Infrastructure failure | Uses the recovery budget, not the retry budget |
| RUNNING | FAILED | No retries left, or timeout | |
| RUNNING | SUSPENDED | Suspend or preemption finished | Checkpoint requested; containers confirmed stopped |
| RETRYING | QUEUED | Backoff ended | |
| RECOVERING | QUEUED | Old attempt stopped, checkpoint chosen | Without a checkpoint, starts from the beginning |
| RECOVERING | FAILED | Recovery budget used up (default 5) | |
| SUSPENDED | QUEUED | User resumes, or preempted job returns automatically | |
| any non-terminal | CANCELLED | `cancel_requested_at` is set and nothing is running | Immediate if no containers exist |

The allowed pairs are stored in `job_transitions`, and a trigger refuses all others.

### Failure classes

| Class | Examples | Response |
|---|---|---|
| USER_ERROR | Non-zero exit, exception | Retry policy |
| OOM_GPU | CUDA out of memory reported by the SDK. The SDK sets a memory limit at the start, because WSL2 otherwise moves the excess to RAM ([S-01](spike-results.md#pytorch-and-memory-beyond-the-card)) | No automatic retry with equal resources; recommend more memory |
| OOM_HOST | Container killed for memory | Same |
| IMAGE_ERROR | Not found, refused by policy | Fail at once |
| INFRA_ERROR | Node lost, GPU fault, storage unreachable | Recovery |
| TIMEOUT | Over the time limit | Fail; checkpoints kept |
| PREEMPTED | Scheduler decision | Suspended, then queued |

If the same failure signature (class, exit code, first stack frame) occurs three times in a row, the job fails and is put on the dead-letter list, even if retries remain.

## 4. Allocation protocol

This is the most important transaction in the system.

```text
commit_placement(job, plan):            # plan = [(node, cpu, mem, gpu_ids)], one entry per node
  BEGIN
  SELECT quota rows FOR UPDATE          # organization, team, queue
  SELECT job FOR UPDATE                 # must be QUEUED, not cancelled, version unchanged
  SELECT nodes FOR UPDATE ORDER BY id   # must be READY and not cordoned, with enough free capacity
  SELECT gpus FOR UPDATE ORDER BY id    # must be HEALTHY, matching, without active allocation
  if any check fails: ROLLBACK, return CONFLICT(reason)
  INSERT job_attempts (attempt_no + 1, fencing_token + 1)
  INSERT allocations (RESERVED, lease_expires_at)
  INSERT allocation_gpus                # exclusion constraint is the last barrier
  UPDATE nodes, quotas                  # check constraints are the last barrier
  UPDATE jobs SET state = SCHEDULED
  INSERT job_events, outbox_events, scheduling_decisions
  COMMIT
```

- A gang uses one transaction, so it is all or nothing.
- On CONFLICT the scheduler drops the plan, refreshes the snapshot and tries again in the next cycle.
- If the connection fails during COMMIT, the result is unknown. The scheduler reads the attempt by its unique ID before doing anything else.

### Allocation states

`RESERVED → ACTIVE → RELEASING → RELEASED`, or `RESERVED → RELEASED` when a lease ends.

Release requires proof that the containers are stopped: a confirmation from the operator, or fencing of the node. For a LOST node, the allocation is released with the reason NODE_LOST. That is safe because the node cannot receive work until its agent has reconnected, stopped every container the control plane does not expect, and reported its inventory.

### Reconciliation (every 30 s)

| Ledger | Cluster | Action |
|---|---|---|
| Active | Running | Compare GPU UUIDs and correct the ledger |
| Active | Missing | Classify as infrastructure failure, recover |
| Released | Running | Stop the container, open a CRITICAL incident |
| Reserved, lease ended | Not started | Release, queue again |
| Unknown | Running with a NEXUS label | Stop after 2 min |

## 5. Scheduler loop

```text
while leader:
  wait for notification or 5 s
  snapshot = read nodes, GPUs, active allocations, queued jobs, usage, policy
  for job in ordered(snapshot, policy), at most max_jobs_per_cycle (200):
     plan = nexus_sched.place(snapshot, job)
     if plan: commit; on success apply to snapshot; on conflict refresh
     else: record the reason; perhaps reserve and allow backfill
```

Decisions for a job that is still waiting are stored only when the reason changes or every 5 minutes. This keeps the table small.

The leader holds a session advisory lock on its own direct connection. If that connection fails, it stops at once. Standbys try every 5 s.

## 6. Queues and admission

**From a request to the queue.** The body is parsed (`job/parsing.py`), checked in itself (`job/rules.py`) and then against team, queue, data set and cluster. A request with a problem is refused with all its problems and stores nothing. Otherwise job, history, event, audit entry and the answer for the `Idempotency-Key` are saved in one transaction, and the answer is 202 with the state SUBMITTED. The worker process then takes the job through VALIDATING to QUEUED or FAILED. It repeats the checks, because the cluster can have changed; from generation 3 it also resolves the image, which takes too long for a request. An event that arrives twice changes nothing.

Every change of state goes through `change_state` in `job/service.py`, which checks the transition and writes history and event. The database refuses a wrong transition as well. If the check fails with an unexpected error six times, its event becomes a dead letter and the job stays SUBMITTED until the event is delivered again.

"Could run on an empty cluster" counts every node that is not removed, also lost ones, because they can come back. All GPUs of a job must be of one model. Until the ledger exists (G2-T05), every healthy GPU counts as free.

Admission happens in two steps. The limits on counts and quotas follow with G2-T06. At submission, limits on *counts* are checked: queued jobs per queue, team and organization. At allocation, limits on *resources in use* are checked. A job larger than its quota could ever allow is refused at validation.

| Limit reached | Response |
|---|---|
| Rate limit | 429 `RATE_LIMITED` with `Retry-After` |
| Queue full | 429 `QUEUE_FULL` with `Retry-After` |
| Quota in use | Accepted; waits with the reason QUOTA_EXCEEDED |
| Request larger than quota | 422 `EXCEEDS_QUOTA` |
| No existing node could ever run it | 422 `UNSATISFIABLE`, unless autoscaling offers a matching node type |

## 7. Execution operator

```yaml
apiVersion: nexus.dev/v1alpha1
kind: NexusJob
metadata:
  name: nxj-0197f0c2-a3            # job ID prefix and attempt number
  namespace: nexus-org-7f3a        # one namespace per organization
spec:
  jobId: 0197f0c2-7a10-7c3e-9b51-0a4f6e2d1c33
  attemptId: 0197f0c5-11d2-7b90-8c12-5b7a9e3f2d10
  fencingToken: 3
  desiredState: Running            # Running or Stopped
  image: registry.example/train@sha256:<digest>
  command: ["python", "train.py"]
  ranksPerNode: 2
  placement:
    - node: worker-1
      nodeRank: 0
      cpuMillis: 8000
      memoryBytes: 34359738368
      gpus: ["GPU-aaa", "GPU-bbb"]
    - node: worker-2
      nodeRank: 1
      cpuMillis: 8000
      memoryBytes: 34359738368
      gpus: ["GPU-ccc", "GPU-ddd"]
  terminationGraceSeconds: 60
  activeDeadlineSeconds: 86400
status:
  phase: Running                   # Pending, Starting, Running, Succeeded, Failed, Stopped
  observedGeneration: 1
  nodes:
    - node: worker-1
      podName: nxj-0197f0c2-a3-0
      state: Running
      exitCode: null
  conditions: []
```

**Pod model.** One pod per node, running `torchrun` with one process per GPU. A headless service gives node rank 0 a stable name for rendezvous. Pods use `restartPolicy: Never`; NEXUS, not Kubernetes, decides about retries.

**Reconcile rules**

1. Names derive from job and attempt, so creating again finds the existing object.
2. If any pod fails, the whole gang is stopped and `Failed` is reported with the first cause.
3. If not all pods are ready within the start limit, the gang is stopped and `Failed(StartTimeout)` is reported.
4. For `desiredState: Stopped`, send SIGTERM, wait for the grace period, then delete. `Stopped` is reported only when no pod remains.
5. A finalizer prevents removal of the resource while pods exist.
6. The operator holds no NEXUS database credentials.

**Simulated GPUs at T2.** The agent patches the node with the extended resource `nexus.dev/sim-gpu`. Assigned IDs are passed to the container as a variable.

## 8. Worker agent

| Item | Default |
|---|---|
| Heartbeat | every 5 s, with inventory version, free RAM, disk and GPU samples |
| SUSPECT / LOST | after 15 s / 45 s without a heartbeat, by the clock of the database (`NEXUS_NODE_SUSPECT_SECONDS`, `NEXUS_NODE_LOST_SECONDS`) |
| Full inventory | on connect and when hardware changes |
| Reconnect | exponential backoff 1–30 s with full jitter |
| Buffer when disconnected | 10,000 messages or 20 MiB; oldest metrics are dropped first, status messages never |
| Certificate | valid 24 h, renewed after 16 h |
| Bootstrap token | valid 1 h, one node; stays unused if the registration fails |
| Limits | 60 registrations per minute and address, 10 renewals per minute and node, messages up to 1 MiB |

If heartbeats stop for more than half of all nodes within one minute, the control plane assumes a fault on its own side. It suspends LOST transitions and raises an alert, since mass recovery would make things worse. The rule needs at least three silent nodes. When most nodes are back, the others get the full 45 s again, because they may still be on their way. The alert is an error in the log of the worker until incidents exist (G5).

A node returns to READY only after: certificate valid → inventory received → unexpected containers stopped → health checks passed. The health is judged for each GPU, so one bad GPU does not keep the node away.

**Storing what agents report.** The api stores everything that is waiting on a stream in one transaction and confirms it only after the commit. Of several heartbeats only the newest is stored, because they are buffered while the connection is away. The node row remembers the run of the agent (session) and the highest number stored, so reports that come again have no effect. It also remembers the newest connection: an older one that is still open can no longer report. A report that cannot be used is written to the log and confirmed, since sending it again would not help; an unusable sample of one GPU does not affect the others. If the database is away, the stream ends with UNAVAILABLE and the agent keeps its reports.

**GPUs of a node.** A GPU that is no longer in the inventory becomes MISSING and keeps its row. A GPU moves to another node only if its old node reported it missing, or is LOST or REMOVED. Otherwise the claim is refused and audited, because a node could take the GPUs of another one by naming their numbers. Capacity that jobs already hold is not reduced below what they hold.

**Noticing silent nodes.** The worker looks every second. READY becomes SUSPECT, and SUSPECT or DRAINING becomes LOST. The change is made only if no heartbeat came in the meantime, so several workers can run. If the rounds were interrupted for more than 10 s, for example by a restart, a database outage or sleep of the computer, all nodes get the full time again.

**Inside the agent.** Observing and the connection are two tasks. Observing never waits for the network: reports go into the buffer, which is in memory only, because after a restart the agent reports the current state anyway. Reports have ascending numbers and are sent again after a reconnection until the control plane confirms them. Hello and Inventory are not buffered, since each Hello brings the current inventory. NVML runs in a thread of its own; if the driver does not answer within 4 s, the heartbeats go on and report the GPUs as UNHEALTHY. If the driver fails as a whole, the GPUs known so far stay in the inventory.

**Identity on the node.** Key and certificate are in one file that is replaced as a whole. The key never leaves the machine. After a renewal the agent connects again at once, because the server ends a stream together with the certificate it began with. If the control plane refuses the node and there is no new token, the agent ends with exit code 2.

**Simulated nodes (T1).** One process runs the agent many times. Only the two sources of hardware data are replaced; registration, certificates, buffer and reconnection are the real ones, and the control plane has no code for this case. A cluster is a list of node shapes in JSON. `reference` has 20 equal nodes with together 80 GPUs, 500 cores and 2 TB; `mixed` has 20 nodes with 0, 3, 4 or 8 GPUs of three models. Nothing runs on such a node, so its GPUs report an idle card. The node says that it is simulated, its GPU UUIDs begin with `SIM-`, and its addresses are from 198.18.0.0/15, a range for tests. The server accepts simulated nodes only in a pool of the kind `SIMULATED`, and no others there. All nodes share the memory for waiting reports. A node that is refused does not stop the others, but the container then counts as unhealthy.

**GPU health.** Critical driver errors (Xid) are not observed yet: WSL2 does not report them, so they follow with the first Linux machine (T4). A hot GPU counts as healthy again 5 degrees below the limit. A GPU becomes UNHEALTHY on failed NVML queries, critical driver errors, uncorrectable ECC errors (where available) or a temperature above the limit. It is then excluded. One exception: if only the utilization fails with "unknown error", the value is not available and the GPU stays healthy. The driver of the reference laptop does this while the GPU saves power, so about every second idle sample there has no utilization. Running jobs are recovered only if they fail or the device disappears.

## 9. SDK in the workload container

```python
from nexus_sdk import run

ctx = run.init()                          # rank, world size, data and restore paths
state = ctx.checkpoint.restore(model, optimizer, scheduler, sampler)
for step, batch in enumerate(loader, start=state.step):
    loss = train_step(batch)
    ctx.log(step, loss=loss, lr=lr, samples=len(batch))
    if ctx.checkpoint.due(step):          # same answer on every rank
        ctx.checkpoint.save(step)
    if ctx.should_stop():                 # suspend, preempt or cancel
        ctx.checkpoint.save(step, wait=True)
        break
```

The SDK authenticates with an attempt token: signed, limited to one attempt, valid until the attempt closes, and carrying the fencing token. Jobs that do not use the SDK still run; they have no training metrics or managed checkpoints.

## 10. Checkpoint commit

1. Rank 0 asks for a checkpoint intent; the control plane creates a row in state UPLOADING and returns signed upload URLs.
2. All ranks agree on the step and take a copy of their state in host memory. Training continues.
3. Each rank uploads its shard and reports size and SHA-256.
4. Rank 0 uploads `manifest.json` and asks for the commit.
5. The control plane checks that the attempt is current, the number of shards equals the expected number, every shard has the same step, and object sizes match. It sets COMMITTED.
6. A background task reads the shards back and compares checksums, then sets `verified_at`.

Restore uses the newest COMMITTED checkpoint and verifies checksums while loading. If one is corrupt, it is marked CORRUPT and the previous one is used. Host memory needed for step 2 is included in the job's RAM check: a warning is given if RAM is less than twice the size of the model state.

## 11. Timers in the worker process

Each timer claims rows with `FOR UPDATE SKIP LOCKED`, so several replicas can run.

| Timer | Interval |
|---|---|
| Node liveness | 1 s |
| Lease expiry | 10 s |
| Retry backoff, queue timeout, run timeout | 10 s |
| Reconciliation | 30 s |
| Outbox relay | on notification, or 1 s |
| Stall detection | 60 s |
| Autoscaler | 30 s |
| Usage metering | 5 min |
| Retention, partition creation | hourly, in small steps |
| Orphan cleanup | daily |

## 12. Algorithms and data structures

| Need | Structure | Cost |
|---|---|---|
| Order of waiting jobs | Heap per queue, keyed by effective priority | O(log n) |
| Nodes that may fit | Nodes grouped by GPU model, then sorted by free GPU count | Skips most nodes |
| GPU topology | Weighted graph per node; choose the subset with the highest total link weight | All subsets for ≤ 8 GPUs (at most 70 for 4 of 8) |
| Backfill | Timeline of future releases, sorted by time | O(r) per check |
| Preemption | Victims sorted by priority, then lost work; greedy choice, then removal of unnecessary victims | O(v log v) |

## 13. Configuration and feature flags

All defaults named in this document are settings with a documented range. Flags that can be switched without a release: `backfill`, `preemption`, `ml_assist`, `autoscaler_apply`, `kafka_relay`. Turning one off returns to the simpler behaviour of an earlier generation.
