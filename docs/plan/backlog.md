# NEXUS Backlog

Each row becomes one GitHub issue. The [master plan](master-plan.md) explains order, exit criteria and risks.

- **Size** is relative: S = small and clear; M = several parts; L = large, split it into smaller issues when it starts. Sizes are not durations.
- **Depends on** lists tasks that must be finished. Tasks without a mutual dependency can run in parallel.
- **Covers** lists requirements of the [SRS](../requirements/SRS.md). A task is done when its tests in the [test plan](../testing/test-plan.md) pass, documents are updated and CI is green.

## Generation 0. Preparation and spikes

A spike answers one question with throwaway code. Its result is a short note and, if needed, a changed ADR.

**Status 2026-12-24:** G0-T03, G0-T04, G0-T05 and G0-T07 are done. G0-T06 is partly done: the combined test needs a machine without other projects running. G0-T08 is done: version table, Python 3.13 and `backend/uv.lock`. G0-T02 is partly done: the licence and the protection of `main` are open, and G0-T01 waits for approval of the documents. See the [spike results](../architecture/spike-results.md).

| ID | Task | Depends on | Covers | Size | Result |
|---|---|---|---|---|---|
| G0-T01 | Approve the documents, answer OD-1 to OD-5, set ADRs to Accepted | — | — | S | Baseline 1.0 |
| G0-T02 | Create the Git repository with licence, `.gitignore`, `.editorconfig`, line endings, branch rules, issue templates | G0-T01 | — | S | Protected `main` |
| G0-T03 | Spike S-01: GPU telemetry in a container under load on WSL2. Which NVML values are right, including processes? | — | — | S | Table of available metrics |
| G0-T04 | Spike S-02: GPU in kind on WSL2 with the device plugin; else k3s in WSL2; else plan the `DockerExecutor` | — | — | M | Decision for T3 |
| G0-T05 | Spike S-03: does the network plug-in in kind enforce policies? Else choose Calico or Cilium | — | — | S | Decision |
| G0-T06 | Spike S-04: memory of kind with 4 nodes, plus all profiles | — | — | S | Measured budget |
| G0-T07 | Spike S-05: S3 operations with SeaweedFS: multipart, signed URLs, large files | — | — | S | Contract test, confirms ADR-0009 |
| G0-T08 | Fix all versions after the spikes; `uv` lock, Python 3.13, PyTorch image | G0-T03, G0-T04, G0-T05, G0-T06, G0-T07 | — | S | Version table |

## Generation 1. Foundation

**Status 2026-12-26:** G1-T01 to G1-T16 are done. G1-T16: changes of jobs, nodes and GPUs reach the console over a WebSocket; TC-INT-08 passes in a real browser and TC-SEC-21 against a real server. Without a connection the console asks every 10 s and says so. G1-T15: Overview, Nodes, the details of a node and of a job, submission by form and YAML, Organizations, Users, Settings and joining by an invitation link. `GET /metrics/cluster` was in the contract but not built; it is now, for the Overview. TC-E2E-02 and TC-E2E-03 pass in a real browser, and axe finds no violation on any page in both themes. These tests found and corrected: a dialog that lost the keyboard focus, buttons that voice control could not name, and a new job that was missing in the list for up to 10 s. Actions without an API are not shown; the [design](../architecture/frontend-design.md#2-pages) says with which generation they follow. G1-T14: login, change of a temporary password, choice of the organization, GPU Explorer and Jobs, in a light and a dark theme. In a real browser, login, reloads, several tabs, logout and keyboard work, axe finds no violation on these screens, and TC-SEC-16 passes for job names (logs: G3-T13). The browser test also showed that a page reloaded twice lost its login, because the api took the second request for theft; this is corrected with migration `0006`. Not included: live updates (G1-T16; until then the pages ask every 10 s). G1-T13: jobs are accepted as JSON or YAML, checked and QUEUED, and can be listed with their history and reason; `GET /queues` shows depth and waiting time. TC-UNI-01 to TC-UNI-03, TC-INT-06, TC-CON-01, TC-CON-02 and TC-SEC-15 (for the endpoints that exist) pass. Nothing starts a job yet (G2). Not included: quotas and full queues (G2-T06), images checked against their registry (G3), secrets of a job (G3), affinity (G6), and data sets, which cannot be created before G4, so a job that names one is refused. G1-T12: inventory, GPUs and samples are stored and can be read over the API; TC-INT-03, TC-INT-04 and TC-INT-05 pass on the running platform, with the real times and the RTX A2000. Nodes that stop together become SUSPECT but not LOST. The check with the real GPU also showed that the agent called an idle, healthy GPU broken; this is corrected. So is a crash of the api since G1-T09, when an agent disappeared exactly during an answer. Not included: showing which job uses a GPU (needs the ledger, G2-T05), the check of containers before a node is ready again (G3-T04; the agent says there are none), drain and removal (G3), and incidents (G5). G1-T11: `task sim` adds 20 simulated nodes with 80 GPUs, 500 cores and 2 TB, without any change of the control plane. G1-T10: `task agent` makes this computer a node; its RTX A2000 is found and equals `nvidia-smi`, idle and under full load (TC-GPU-01, TC-GPU-02). Not included: driver errors (Xid, needs Linux, T4), the Prometheus endpoint (G5-T08) and containers (G3-T04). G1-T09: registration, mutual TLS and renewal work; node pools and bootstrap tokens can be created over the API. Open for TC-SEC-12 (generation 3): connections that TLS itself refuses are not audited, because gRPC does not report them to the api. G1-T08: API keys with scopes and expiry work, and TC-SEC-05 passes. G1-T07: every role was tried at every endpoint, and IDs of another organization return 404 (TC-SEC-01, for the endpoints that exist). The search of the audit log and a limit of 1 MiB for request bodies are included. Invitations are not sent by e-mail yet: the administrator passes the token on. G1-T06: login, sessions and limits work over the API. G1-T05: a process killed at four different points loses no event and repeats no effect; consumers are added by the modules. G1-T04 closed a gap in the design: the API role could read the audit log of every organization through its monthly partitions. TC-SEC-02 passes. G1-T03 runs on GitHub: [the correct change is green](https://github.com/hassanahsan843-pixel/NEXUS-Distributed-AI-Compute-GPU-Resource-Orchestration-Platform/actions/runs/51665143414), and in [a deliberately faulty pull request](https://github.com/hassanahsan843-pixel/NEXUS-Distributed-AI-Compute-GPU-Resource-Orchestration-Platform/pull/2) the [six faulty stages were red, each for its planted fault](https://github.com/hassanahsan843-pixel/NEXUS-Distributed-AI-Compute-GPU-Resource-Orchestration-Platform/actions/runs/51665371395). Since then `main` accepts changes only through a pull request with a green "CI passed" check, also from administrators; GitHub [refused to merge a faulty pull request](https://github.com/hassanahsan843-pixel/NEXUS-Distributed-AI-Compute-GPU-Resource-Orchestration-Platform/pull/3), so TC-E2E-04 passes.

| ID | Task | Depends on | Covers | Size | Result |
|---|---|---|---|---|---|
| G1-T01 | Backend skeleton: processes, configuration, errors, logs, health | G0-T02, G0-T08 | FR-OBS-05, NFR-MNT-02 | M | Starts in Compose |
| G1-T02 | Compose, Taskfile, `doctor`, `.env` generation, seed data | G1-T01 | FR-DEP-01, NFR-POR-01 | M | `task up` works |
| G1-T03 | CI stages 1 to 6 | G1-T01 | FR-DEP-02 | M | Faulty change is blocked |
| G1-T04 | Migrations for generation 1, database roles, row-level security, check of all tables | G1-T01 | FR-IAM-06, NFR-SEC-02 | L | Isolation tests pass |
| G1-T05 | Unit of work, outbox, in-process events, audit, idempotency | G1-T04 | FR-EVT-01, FR-EVT-02, FR-IAM-07 | M | Crash test passes |
| G1-T06 | Login, sessions, tokens, lockout, rate limits | G1-T05 | FR-IAM-01, FR-SEC-06 | L | |
| G1-T07 | Organizations, teams, members, invitations, permission check | G1-T06 | FR-IAM-02..04 | L | Matrix test passes |
| G1-T08 | API keys with scopes | G1-T07 | FR-IAM-05 | S | |
| G1-T09 | gRPC server, private CA, bootstrap, certificate renewal | G1-T05 | FR-RES-01 | L | Token works once |
| G1-T10 | Agent: discovery, samples, heartbeat, buffer, reconnection | G1-T09, G0-T03 | FR-RES-02..04, FR-RES-06 | L | Real node with A2000 visible |
| G1-T11 | Simulated agent and reference profile | G1-T10 | FR-RES-09 | M | 20 nodes, 80 GPUs |
| G1-T12 | Inventory, liveness, state of nodes, protection against mass loss | G1-T09 | FR-RES-05, FR-RES-07 | M | |
| G1-T13 | Job specification, validation, submission, queries, state machine | G1-T07 | FR-JOB-01..06 | L | Jobs are accepted and QUEUED |
| G1-T14 | Console: basis, design system, login, generated API client | G1-T06 | FR-UI-01 | L | Design agreed on three screens |
| G1-T15 | Console pages: Overview, GPU Explorer, Nodes, Jobs, Organizations, Users, Settings | G1-T14, G1-T12, G1-T13 | FR-UI-01, FR-UI-10 | L | |
| G1-T16 | WebSocket with tickets | G1-T14, G1-T05 | FR-UI-09 | M | |
| G1-T17 | Exit: tests, security review, report, demonstration | G1-T02, G1-T03, G1-T08, G1-T11, G1-T15, G1-T16 | — | S | Tag `v0.1.0` |

## Generation 2. Scheduling

| ID | Task | Depends on | Covers | Size | Result |
|---|---|---|---|---|---|
| G2-T01 | `nexus_sched`: snapshot, constraints, explanation of refusals | G1-T13 | FR-SCH-01 | M | |
| G2-T02 | Seven basic policies, aging, protection of large jobs | G2-T01 | FR-SCH-02, FR-QUE-03, FR-QUE-05 | L | |
| G2-T03 | Score with weights, fragmentation term, versions of policies | G2-T01 | FR-SCH-03 | M | Worked example passes |
| G2-T04 | Simulator, trace generators, invariant checks | G2-T02, G2-T03 | FR-OPT-04 | L | Same seed, same result |
| G2-T05 | Allocation ledger, commit transaction, leases, release | G1-T13, G1-T12 | FR-SCH-04, NFR-REL-02 | L | Contention tests pass |
| G2-T06 | Queues, quotas, admission, backpressure, waiting-time limit | G2-T05 | FR-IAM-08, FR-QUE-01, FR-QUE-02, FR-QUE-04, FR-QUE-06 | L | |
| G2-T07 | Scheduler process: leadership, loop, recovery | G2-T02, G2-T03, G2-T05 | FR-SCH-06, NFR-REL-06 | L | Kill tests pass |
| G2-T08 | Record decisions, API, partitions | G2-T07 | FR-SCH-05 | M | |
| G2-T09 | Simulated executor in the agent, so that jobs run and end; cancellation | G2-T07, G1-T11 | FR-JOB-07 | M | Full lifecycle at T1 |
| G2-T10 | Console: Queues, Scheduler, decision detail | G2-T08, G2-T06 | FR-UI-02 | L | |
| G2-T11 | Coverage and mutation tests for the core | G2-T07 | NFR-MNT-01 | M | |
| G2-T12 | Exit, with first comparison of policies and Demo 1 | G2-T04, G2-T09, G2-T10, G2-T11 | — | S | Tag `v0.2.0` |

## Generation 3. Distributed execution

| ID | Task | Depends on | Covers | Size | Result |
|---|---|---|---|---|---|
| G3-T01 | kind cluster, Helm chart, migration hook, smoke test, rollback | G2-T12, G0-T05 | FR-DEP-03, NFR-MNT-03 | L | |
| G3-T02 | `NexusJob` definition and operator with tests | G2-T12 | FR-EXE-01, FR-EXE-05, FR-EXE-09 | L | |
| G3-T03 | Execution manager: launch, status, release, failure classes | G3-T02 | FR-EXE-06, FR-EXE-08 | L | |
| G3-T04 | Reconciliation between ledger and cluster | G3-T03 | FR-EXE-02 | L | |
| G3-T05 | Agent as DaemonSet, observes containers, GPU identity | G3-T01, G3-T03 | FR-EXE-03, NFR-PER-06 | M | |
| G3-T06 | Jobs on several nodes, rendezvous service | G3-T03 | FR-EXE-07 | M | |
| G3-T07 | Kafka, relay, consumers, de-duplication, dead-letter list | G2-T12 | FR-EVT-03, FR-EVT-04 | L | |
| G3-T08 | Timeouts, retries, new job from old, dead-letter jobs | G3-T03 | FR-JOB-08, FR-JOB-09, FR-QUE-07 | M | |
| G3-T09 | Cordon, drain, remove | G3-T04 | FR-RES-08 | M | |
| G3-T10 | Isolation of workloads: pod security, network policy, namespaces | G3-T02, G0-T05 | FR-SEC-03, FR-SEC-04 | L | Escape tests fail to break out |
| G3-T11 | Image rules, digest, scan | G3-T03 | FR-SEC-05 | M | |
| G3-T12 | Secrets; encryption between all services | G3-T01 | FR-SEC-01, FR-SEC-02 | L | |
| G3-T13 | Logs (Alloy, Loki), traces (Tempo), Logs page | G3-T03 | FR-EXE-04, FR-OBS-04, FR-UI-03 | L | |
| G3-T14 | Exit: tests, security review, report | G3-T04, G3-T05, G3-T06, G3-T07, G3-T08, G3-T09, G3-T10, G3-T11, G3-T12, G3-T13 | — | S | Tag `v0.3.0` |

## Generation 4. AI training

| ID | Task | Depends on | Covers | Size | Result |
|---|---|---|---|---|---|
| G4-T01 | W0: network in NumPy with gradient tests; short written explanation | G0-T08 | — | M | Learning goal of blueprint Part 4 |
| G4-T02 | Object storage, uploads, signed URLs | G3-T14, G0-T07 | FR-MOD-03 | M | |
| G4-T03 | Data sets, versions, preprocessing with lineage | G4-T02 | FR-TRN-01, FR-TRN-02 | M | |
| G4-T04 | SDK: start, metrics, timing; workload API; attempt token | G3-T14 | FR-TRN-04 | L | |
| G4-T05 | Runs, experiments, comparison, record of environment | G4-T04 | FR-TRN-03, FR-TRN-06 | M | |
| G4-T06 | W1 to W3 on the A2000 through NEXUS | G4-T03, G4-T04, G0-T04 | FR-TRN-05 | L | T3 evidence |
| G4-T07 | DDP: configuration, Gloo tests, gradient comparison | G4-T04, G3-T06 | FR-DST-02, FR-DST-07 | L | T2 evidence |
| G4-T08 | Terraform and scripts for T4 | G3-T01 | FR-DEP-04 | L | Creates and removes completely |
| G4-T09 | **T4 session 1:** GPU Operator, DCGM, DDP with NCCL, scaling | G4-T06, G4-T07, G4-T08 | FR-DST-01 | M | T4 evidence |
| G4-T10 | Model registry with lineage | G4-T05 | FR-MOD-01 | M | |
| G4-T11 | Record features and results of each attempt | G4-T04 | FR-INT-01 | S | Data collection starts |
| G4-T12 | Console: Training, Models | G4-T05, G4-T10 | FR-UI-04 | L | |
| G4-T13 | Exit with Demo 2 | G4-T01, G4-T09, G4-T11, G4-T12 | — | S | Tag `v0.4.0` |

## Generation 5. Reliability

| ID | Task | Depends on | Covers | Size | Result |
|---|---|---|---|---|---|
| G5-T01 | Checkpoint service: intent, manifest, commit, fencing | G4-T13 | FR-CKP-03..05, FR-CKP-10 | L | |
| G5-T02 | SDK: complete state, asynchronous upload, restore | G5-T01 | FR-CKP-01, FR-CKP-02, FR-CKP-06 | L | Resume test passes |
| G5-T03 | Distributed checkpoints | G5-T02 | FR-CKP-05 | L | |
| G5-T04 | Recovery workflow for node, process and GPU failure | G5-T01 | FR-CKP-08, NFR-REL-03..05 | L | |
| G5-T05 | Measure recovery by part; lost steps | G5-T04 | FR-CKP-09 | S | |
| G5-T06 | Suspend, resume | G5-T02 | FR-JOB-10 | M | |
| G5-T07 | Retention, verification, orphan cleanup | G5-T01 | FR-CKP-07 | M | |
| G5-T08 | Metrics, alerts, runbooks, stall detection | G4-T13 | FR-OBS-01, FR-OBS-03, FR-TRN-07 | L | |
| G5-T09 | Incidents | G5-T04, G5-T08 | FR-OBS-06 | M | |
| G5-T10 | Fault hooks, network faults, chaos tests, nightly run | G5-T04 | NFR-REL-01 | L | |
| G5-T11 | Console: Checkpoints, Incidents | G5-T09, G5-T07 | FR-UI-05 | L | |
| G5-T12 | **T4 session 2:** recovery on two real GPUs | G5-T03, G5-T05 | FR-CKP-08 | M | T4 evidence |
| G5-T13 | Exit with Demo 3 | G5-T06, G5-T10, G5-T11, G5-T12 | — | S | Tag `v0.5.0`: **Level 1 complete** |

## Generation 6. Advanced optimization

| ID | Task | Depends on | Covers | Size | Result |
|---|---|---|---|---|---|
| G6-T01 | Gang scheduling | G5-T13 | FR-SCH-07 | L | |
| G6-T02 | Reservation, backfilling, time windows | G6-T01 | FR-SCH-08, FR-SCH-15 | L | |
| G6-T03 | Fair share with history | G5-T13 | FR-SCH-09 | M | |
| G6-T04 | Preemption | G6-T01, G6-T03 | FR-SCH-10 | L | |
| G6-T05 | Affinity, topology, network distance, deadlines | G6-T01 | FR-SCH-11..14 | L | |
| G6-T06 | Exact GPU binding with Dynamic Resource Allocation | G6-T05 | FR-SCH-12 | L | Else documented as not reached |
| G6-T07 | Fragmentation, objective J, tuning of weights | G6-T02, G6-T03 | FR-OPT-01, FR-OPT-02 | L | |
| G6-T08 | Consolidation proposals, bottleneck detection | G6-T07 | FR-OPT-03, FR-OPT-06 | M | |
| G6-T09 | Autoscaler with simulated provider | G6-T01 | FR-ASC-01..05 | L | |
| G6-T10 | Benchmarks B-01 to B-03 and load test | G6-T04, G6-T05, G6-T07 | FR-OPT-05, NFR-PER-03, NFR-PER-04, NFR-SCL-01, NFR-REP-01 | L | Reports |
| G6-T11 | Examples: FSDP, model parallel, pipeline, tensor parallel | G5-T13 | FR-DST-04..06 | L | |
| G6-T12 | **T4 session 3:** two machines | G6-T06, G6-T11 | FR-DST-03 | L | T4 evidence |
| G6-T13 | Console: Analytics | G6-T10, G6-T08 | FR-UI-06 | M | |
| G6-T14 | Exit with Demo 4 | G6-T09, G6-T12, G6-T13 | — | S | Tag `v0.6.0` |

## Generation 7. Predictive intelligence

| ID | Task | Depends on | Covers | Size | Result |
|---|---|---|---|---|---|
| G7-T01 | Profiling sweep on the A2000, plus data from T4 | G4-T11, G4-T09 | — | L | About 600 records; can start after Gen 4 |
| G7-T02 | Features, data checks, splits | G7-T01 | — | M | Leakage test passes |
| G7-T03 | GPU memory: analytic formula, models, uncertainty | G7-T02 | FR-INT-02 | L | |
| G7-T04 | Duration, failure | G7-T02 | FR-INT-03, FR-INT-04 | L | |
| G7-T05 | Anomalies, demand, clusters | G7-T02 | FR-INT-05, FR-INT-06 | L | |
| G7-T06 | Registry, gate, shadow mode, rollback; stages of user models | G7-T03, G6-T14 | FR-INT-07, FR-MOD-02 | M | |
| G7-T07 | Recommendation, limits, fallback, extreme-value test | G7-T06 | FR-INT-08 | M | |
| G7-T08 | Monitoring of error and drift | G7-T06 | FR-INT-09 | M | |
| G7-T09 | Scaling with forecast | G7-T05, G6-T09 | FR-ASC-06 | M | |
| G7-T10 | Benchmarks B-08, B-10 | G7-T07, G7-T09, G7-T04 | FR-INT-10 | L | Reports |
| G7-T11 | Console: Intelligence | G7-T07, G7-T08 | FR-UI-07 | M | |
| G7-T12 | Exit with Demo 5 | G7-T10, G7-T11 | — | S | Tag `v0.7.0` |

## Generation 8. Enterprise readiness

| ID | Task | Depends on | Covers | Size | Result |
|---|---|---|---|---|---|
| G8-T01 | OIDC login | G7-T12 | FR-IAM-09 | M | |
| G8-T02 | Metering, rates, reports, budgets | G7-T12 | FR-BIL-01..04 | L | |
| G8-T03 | Console: Cost | G8-T02 | FR-UI-08 | M | |
| G8-T04 | Backup, restore, drill | G7-T12 | FR-DEP-05, NFR-REL-07 | L | |
| G8-T05 | Signatures, SBOM, admission check | G7-T12 | FR-SEC-07 | M | |
| G8-T06 | Complete security review, repair | G8-T01, G8-T05 | NFR-SEC-01 | L | |
| G8-T07 | Load tests, tuning, two API replicas | G7-T12 | NFR-PER-01, NFR-PER-02, NFR-PER-05, NFR-AVL-01 | L | |
| G8-T08 | Twelve dashboards | G8-T02 | FR-OBS-02 | M | |
| G8-T09 | Accessibility and finish of the console | G8-T03 | NFR-USA-01 | M | |
| G8-T10 | Final benchmark report | G8-T07 | — | L | All measures of blueprint Part 21 |
| G8-T11 | Documents brought in line with the code; recordings of five demos | G8-T04, G8-T06, G8-T08, G8-T09, G8-T10 | — | L | |
| G8-T12 | Final acceptance from a clean clone | G8-T11 | — | M | Tag `v1.0.0` |
