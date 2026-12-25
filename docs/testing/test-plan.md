# NEXUS Test Plan

## 1. Strategy

| Category | Question it answers | Tool | When |
|---|---|---|---|
| Unit (UNI) | Is the logic right? | pytest, Hypothesis, Vitest, Go test | Each pull request |
| Integration (INT) | Do the parts work together? | pytest with real services in containers | Each pull request |
| Concurrency (CON) | Is it right under simultaneous access? | pytest with real PostgreSQL, pgbench | Each pull request; long version nightly |
| Distributed (DIS) | Is it right with lost, late and repeated messages? | Fault proxy, fault hooks | Nightly |
| GPU | Does it work on real hardware? | T3, T4 | Before each generation's exit |
| ML | Is training and prediction right? | pytest, PyTorch | Pull request on CPU; T3, T4 |
| Performance (PER) | Is it fast enough? | k6, simulator | Nightly; release |
| Security (SEC) | Can it be abused? | pytest, Semgrep, Trivy | Pull request; release |
| Chaos (CHA) | Does it survive failures? | Scripts on T1, T2 | Nightly from Gen 5 |
| End to end (E2E) | Can users reach their goals? | Playwright | Each pull request |

The blueprint names Locust or k6. k6 is used because it is already installed.

### Rules

1. Databases and message brokers are never replaced by mocks in integration tests. Only Kubernetes (in unit tests), cloud providers and email are.
2. A test that depends on time uses a clock that the test controls. Fixed waiting times are forbidden; wait for a condition with a limit.
3. Every fixed bug first gets a test that fails.
4. A test that sometimes fails is a defect. It is repaired within a week or its feature is considered untested.
5. A skipped test is reported as skipped with its reason, never as passed.
6. For the main invariants, a deliberate fault is inserted to show that the test finds it (mutation testing for `nexus_sched` and the state machine; target ≥ 80% of mutants found).

"Tier" is the evidence tier of [ADR-0016](../architecture/adr/ADR-0016-evidence-tiers.md); "Gen" is when the test must pass for the first time. It stays in the suite afterwards.

## 2. Unit tests

| ID | Scenario | Expected result | Covers | Tier | Gen |
|---|---|---|---|---|---|
| TC-UNI-01 | All 132 pairs of different job states, in Python and in the database | Only the listed transitions succeed; both lists are equal | FR-JOB-05 | T1 | 1 |
| TC-UNI-02 | Each validation rule with a valid and an invalid example; one example for each job type | Exact error code and field | FR-JOB-01, FR-JOB-02, FR-JOB-04 | T1 | 1 |
| TC-UNI-03 | Units: `32Gi`, `0.5` cores, overflow, negative, wrong suffix | Exact integers or refusal | FR-JOB-01 | T1 | 1 |
| TC-UNI-04 | Discovery with recorded NVML output: no GPU, one, eight, unsupported queries | Unsupported values are missing, not zero | FR-RES-02, FR-RES-03, FR-RES-04, FR-RES-06 | T1 | 1 |
| TC-UNI-05 | Permission matrix: each role with each operation | Same as the API guide | FR-IAM-04 | T1 | 1 |
| TC-UNI-06 | Module boundaries and log format | No forbidden import; required fields present | NFR-MNT-02, FR-OBS-05 | T1 | 1 |
| TC-UNI-07 | Hard constraints H1 to H12, each at, below and above its limit | Right refusal code | FR-SCH-01 | T0 | 2 |
| TC-UNI-08 | Worked example of the scheduling design | C with 0.6335, A 0.5367, B 0.3216; D and E refused | FR-SCH-03 | T0 | 2 |
| TC-UNI-09 | Each of the seven basic policies on a hand-made case | Expected order and node | FR-SCH-02 | T0 | 2 |
| TC-UNI-10 | Property test: random clusters and jobs, every policy, 10,000 cases | Invariants 1 to 7 hold | FR-SCH-01, FR-OPT-04 | T0 | 2 |
| TC-UNI-11 | Aging under constant HIGH load | LOW reaches the first place within the bound | FR-QUE-05 | T0 | 2 |
| TC-UNI-12 | Coverage report | ≥ 80% lines; ≥ 95% branches in scheduling, allocation, state machine | NFR-MNT-01 | T1 | 2 |
| TC-UNI-13 | Backoff, failure classes, repeated signature | Delays within limits; third equal failure is dead-lettered | FR-JOB-09, FR-QUE-07, FR-EXE-08 | T1 | 3 |
| TC-UNI-14 | Checkpoint validation: missing file, wrong hash, mixed steps | Each refused with its reason | FR-CKP-04, FR-CKP-05 | T1 | 5 |
| TC-UNI-15 | Retention with pinned, final, newest valid checkpoint | Never deletes a needed one | FR-CKP-07 | T1 | 5 |
| TC-UNI-16 | Fragmentation on hand-made nodes | Values of the scheduling design | FR-OPT-01, FR-OPT-02 | T0 | 6 |
| TC-UNI-17 | Topology choice for 2 and 4 of 8 GPUs; required and preferred affinity | Highest link weight; rules respected | FR-SCH-11, FR-SCH-12 | T0 | 6 |
| TC-UNI-18 | Backfill example of the scheduling design; reservation window | Y starts, Z does not; window kept free | FR-SCH-08, FR-SCH-15 | T0 | 6 |
| TC-UNI-19 | Autoscaler: 30-job example, limits, budget, schedule, stabilization | 2 and 8 nodes; no limit passed | FR-ASC-01, FR-ASC-03, FR-ASC-04 | T0 | 6 |
| TC-UNI-20 | Bottleneck rules on recorded profiles | Right diagnosis | FR-OPT-06 | T1 | 6 |
| TC-UNI-21 | Cost: change of rate in the middle of a run, rounding, sums | Exact to one millionth | FR-BIL-01, FR-BIL-02, FR-BIL-03 | T1 | 8 |

## 3. Integration tests

| ID | Scenario | Expected result | Covers | Tier | Gen |
|---|---|---|---|---|---|
| TC-INT-01 | Register, log in, refresh, log out, expired and reused refresh token | As specified; reuse ends the session | FR-IAM-01 | T1 | 1 |
| TC-INT-02 | Create organization and team, invite, accept, accept again, expired | Works once | FR-IAM-02, FR-IAM-03 | T1 | 1 |
| TC-INT-03 | Agent registers, sends inventory and heartbeats; token reused | Node READY with all fields; reuse refused | FR-RES-01, FR-RES-06 | T1 | 1 |
| TC-INT-04 | Heartbeats stop, then return | SUSPECT at 15 s, LOST at 45 s, READY only after the check of containers | FR-RES-05 | T1 | 1 |
| TC-INT-05 | Reference cluster with 20 simulated agents | 20 nodes, 80 GPUs, all marked as simulated | FR-RES-09, FR-RES-07 | T1 | 1 |
| TC-INT-06 | Submit, list, filter, page, view | Correct results and reasons | FR-JOB-06 | T1 | 1 |
| TC-INT-07 | Change, event and audit in one transaction; abort before commit | All or nothing | FR-EVT-01, FR-EVT-02, FR-IAM-07 | T1 | 1 |
| TC-INT-08 | WebSocket: subscribe, change, disconnect, change, reconnect | Final state is right | FR-UI-09 | T1 | 1 |
| TC-INT-09 | Submission → queue → allocation; reading the decision | Ledger and decision agree; score recomputed | FR-SCH-05, FR-SCH-03 | T1 | 2 |
| TC-INT-10 | Quota of organization, team, queue; queue full; waiting time exceeded | Right code; waiting reason visible | FR-IAM-08, FR-QUE-01, FR-QUE-04, FR-QUE-06 | T1 | 2 |
| TC-INT-11 | Large job first, small job after it | Small job starts | FR-QUE-03 | T1 | 2 |
| TC-INT-12 | Cancel in each state | CANCELLED; resources free only after stop | FR-JOB-07 | T1 | 2 |
| TC-INT-13 | Job through NexusJob on three nodes; two-node job exchanges data | COMPLETED; two pods on the chosen nodes | FR-EXE-01, FR-EXE-03, FR-EXE-07 | T2 | 3 |
| TC-INT-14 | Delete a pod by hand; start a foreign pod with a NEXUS label | Recovery; foreign pod stopped, incident | FR-EXE-02 | T2 | 3 |
| TC-INT-15 | Container ignores SIGTERM; duplicate launch; duplicate release | Stopped after the limit; one set of pods; one release | FR-EXE-05, FR-EXE-06, FR-EXE-09 | T2 | 3 |
| TC-INT-16 | Logs live and later; one trace from request to pod | Lines within 5 s; complete trace | FR-EXE-04, FR-OBS-04 | T2 | 3 |
| TC-INT-17 | Cordon, drain in the three modes, remove | As specified | FR-RES-08 | T2 | 3 |
| TC-INT-18 | Timeout; retry of a finished job | TIMEOUT; new linked job, old one unchanged | FR-JOB-09, FR-JOB-08 | T2 | 3 |
| TC-INT-19 | Helm install, upgrade, faulty upgrade; new schema with old version | Automatic rollback; old version works | FR-DEP-03, NFR-MNT-03 | T2 | 3 |
| TC-INT-20 | Data set versions, preprocessing job, lineage, signed URLs incl. expired | As specified | FR-TRN-01, FR-TRN-02, FR-MOD-03 | T2 | 4 |
| TC-INT-21 | Training run with metrics; two runs compared; model registered | All metrics present; lineage complete | FR-TRN-03, FR-TRN-04, FR-TRN-06, FR-MOD-01, FR-INT-01 | T2 | 4 |
| TC-INT-22 | Terraform plan, apply, destroy with a list of resources before and after | Nothing left | FR-DEP-04 | T4 | 4 |
| TC-INT-23 | Suspend, resume, checkpoint on request | Continues from the committed step | FR-JOB-10, FR-CKP-02 | T2 | 5 |
| TC-INT-24 | Each metric of blueprint 10.1; each of the eight alerts triggered | Present; fires, has a runbook | FR-OBS-01, FR-OBS-03 | T2 | 5 |
| TC-INT-25 | Node with five jobs is lost | One incident with five jobs | FR-OBS-06 | T1 | 5 |
| TC-INT-26 | Preemption with checkpoint, limit, return | As specified | FR-SCH-10 | T2 | 6 |
| TC-INT-27 | Gang with too little space; one pod does not start | Nothing reserved; all released | FR-SCH-07 | T2 | 6 |
| TC-INT-28 | Autoscaler with simulated provider: up, down, job arrives during drain | No job lost; same logic for both providers | FR-ASC-02, FR-ASC-05 | T1 | 6 |
| TC-INT-29 | Consolidation proposal | Only allowed moves; the node would be empty | FR-OPT-03 | T1 | 6 |
| TC-INT-30 | Predictor: gate failed, activation, shadow mode, rollback; model stages | As specified | FR-INT-07, FR-MOD-02 | T1 | 7 |
| TC-INT-31 | OIDC login with test provider; role mapping; unknown user | As specified | FR-IAM-09 | T1 | 8 |
| TC-INT-32 | Budget: warning, stop | New jobs refused; running jobs continue | FR-BIL-04 | T1 | 8 |
| TC-INT-33 | Twelve dashboards opened with data | No panel with an error | FR-OBS-02 | T2 | 8 |

## 4. Concurrency tests

| ID | Scenario | Expected result | Covers | Tier | Gen |
|---|---|---|---|---|---|
| TC-CON-01 | 100 simultaneous submissions with different keys | 100 stored jobs | FR-JOB-03 | T1 | 1 |
| TC-CON-02 | 50 simultaneous submissions with the same key; same key with other content | One job; 409 | FR-JOB-03 | T1 | 1 |
| TC-CON-03 | 10,000 attempts by 32 connections on 8 GPUs, without the application's checks | No GPU held twice; counters equal the ledger | FR-SCH-04, NFR-REL-02 | T1 | 2 |
| TC-CON-04 | Two schedulers active at once, by switching the leader guard off | No double allocation, no lost job | FR-SCH-04, NFR-REL-02 | T1 | 2 |
| TC-CON-05 | Simultaneous allocation at the quota limit | Limit never exceeded | FR-QUE-02 | T1 | 2 |
| TC-CON-06 | Cancel while the scheduler commits, in both orders | CANCELLED, nothing reserved | FR-JOB-07 | T1 | 2 |
| TC-CON-07 | Two attempts write a checkpoint for the same step | Only the current one is committed | FR-CKP-10 | T1 | 5 |

TC-CON-03 has already been run against the schema: see the [database design](../database/ERD.md#4-protection-against-double-allocation).

## 5. Distributed system tests

| ID | Scenario | Expected result | Covers | Tier | Gen |
|---|---|---|---|---|---|
| TC-DIS-01 | Leader is killed: before, during and after commit | Standby within 30 s; no loss, no leak | FR-SCH-06, NFR-REL-06 | T1 | 2 |
| TC-DIS-02 | Events twice, late, in random order | Same final state as in order | FR-EVT-03 | T1 | 3 |
| TC-DIS-03 | Event that cannot be processed | In the dead-letter list; others continue; replay works | FR-EVT-04 | T1 | 3 |
| TC-DIS-04 | Process stopped at each crash point of the failure analysis | Continues; invariants hold | NFR-REL-01, FR-EXE-09 | T2 | 5 |
| TC-DIS-05 | Network between agent and control plane cut for 10 s, 30 s, 5 min | Nothing; SUSPECT; recovery, old worker refused | FR-CKP-10, NFR-REL-03 | T1 | 5 |
| TC-DIS-06 | More than half of the nodes stop reporting | No mass recovery; alert | NFR-REL-01 | T1 | 5 |

## 6. GPU tests

| ID | Scenario | Expected result | Covers | Tier | Gen |
|---|---|---|---|---|---|
| TC-GPU-01 | Discovery compared with `nvidia-smi` | Equal | FR-RES-03 | T3 | 1 |
| TC-GPU-02 | Telemetry idle and under load | Memory and utilization change plausibly, or are marked as unavailable | FR-RES-04 | T3 | 1 |
| TC-GPU-03 | Container sees exactly its GPU; UUID equals the ledger | Equal | FR-EXE-03 | T3 | 3 |
| TC-GPU-04 | W2 trains; accuracy target set in a pilot run beforehand | Target reached | FR-TRN-05 | T3 | 4 |
| TC-GPU-05 | Job uses more than 4 GB, with the SDK's memory limit | OOM_GPU, advice, GPU free afterwards | FR-EXE-08, FR-INT-01 | T3 | 4 |
| TC-GPU-06 | W2 with DDP and NCCL on two GPUs | Completed; both GPUs in use; efficiency measured | FR-DST-01, FR-DST-07 | T4 | 4 |
| TC-GPU-07 | Two machines with two GPUs each | Completed; efficiency measured | FR-DST-03 | T4 | 6 |
| TC-GPU-08 | DCGM values compared with the agent's | Within 5% on average | FR-RES-04 | T4 | 4 |
| TC-GPU-09 | Binding to exact GPUs by UUID | Container has the chosen pair | FR-SCH-12 | T4 | 6 |

## 7. ML tests

| ID | Scenario | Expected result | Covers | Tier | Gen |
|---|---|---|---|---|---|
| TC-ML-01 | Gradients of W0 against numerical estimate and autograd | Relative error < 1e-6 and < 1e-10 | FR-TRN-05 | T1 | 4 |
| TC-ML-02 | Small data set is learned; loss falls | Accuracy > 99% on 100 samples | FR-TRN-05 | T1 | 4 |
| TC-ML-03 | DDP gradients against one process; control test without synchronization | < 1e-10 (64-bit); control test fails | FR-DST-02 | T1, T4 | 4 |
| TC-ML-04 | Same run twice with the same seed | Equal on CPU | FR-TRN-03 | T1 | 4 |
| TC-ML-05 | Uninterrupted against resumed; each part of the state left out | Equal; without a part, not equal | FR-CKP-01 | T1, T3 | 5 |
| TC-ML-06 | Model parallel and pipeline against the unsplit model; tensor parallel matrix example | Within 1e-5 | FR-DST-04, FR-DST-06 | T4 | 6 |
| TC-ML-07 | FSDP against DDP: memory and loss | Less memory; similar loss | FR-DST-05 | T4 | 6 |
| TC-ML-08 | Data checks: duplicates, impossible values, features from the future | Refused | FR-INT-02, FR-INT-03 | T1 | 7 |
| TC-ML-09 | Evaluation of each predictor against its baseline with confidence interval | Gate decided; report created | FR-INT-02, FR-INT-03, FR-INT-04, FR-INT-05, FR-INT-06 | T1 | 7 |
| TC-ML-10 | Predictor returns 0, negative, infinite, NaN, a huge number, or nothing | No invariant broken; fallback used | FR-INT-08 | T1 | 7 |
| TC-ML-11 | Shifted input data | Drift alert; baseline takes over | FR-INT-09 | T1 | 7 |

## 8. Performance tests

The methods are in the [benchmark specification](../benchmarks/benchmark-spec.md).

| ID | Scenario | Expected result | Covers | Tier | Gen |
|---|---|---|---|---|---|
| TC-PER-01 | Memory of the `core` to `observe` profiles; duration of the first start | ≤ 6 GiB | NFR-POR-01 | T1 | 1 |
| TC-PER-02 | Agent on an idle node for 10 minutes | ≤ 1% of a core, ≤ 150 MiB | NFR-PER-06 | T2 | 3 |
| TC-PER-03 | B-03: decision time by nodes and queue length | Targets met | NFR-PER-03, NFR-PER-04 | T0, T1 | 6 |
| TC-PER-04 | Reference cluster, 1,000 waiting and 100 running jobs, for 1 hour | Stable; memory does not grow | NFR-SCL-01 | T1 | 6 |
| TC-PER-05 | B-01 repeated with the same seed | Equal files | NFR-REP-01, FR-OPT-04 | T0 | 6 |
| TC-PER-06 | B-01: all algorithms compared; network, deadline and fair-share experiments | Report with confidence intervals | FR-OPT-05, FR-SCH-09, FR-SCH-13, FR-SCH-14 | T0 | 6 |
| TC-PER-07 | B-08 and B-10: with and without prediction | Report, whatever the result | FR-INT-10, FR-ASC-06 | T0 | 7 |
| TC-PER-08 | B-04: reading, submitting, live updates | Targets met | NFR-PER-01, NFR-PER-02, NFR-PER-05 | T1 | 8 |
| TC-PER-09 | B-09: step time with and without checkpoints | Overhead reported | FR-CKP-06 | T3 | 5 |

## 9. Security tests

| ID | Scenario | Expected result | Covers | Tier | Gen |
|---|---|---|---|---|---|
| TC-SEC-01 | Organization A calls every endpoint that has an ID with IDs of organization B; list generated from OpenAPI | 404 everywhere; no data | FR-IAM-06 | T1 | 1 |
| TC-SEC-02 | Database: tenant filter removed; no tenant set; every tenant table has policies | No foreign rows; complete | FR-IAM-06, NFR-SEC-02 | T1 | 1 |
| TC-SEC-03 | Raise own role, act for another team, permission removed during session | Refused, within 30 s | FR-IAM-04 | T1 | 1 |
| TC-SEC-04 | Password guessing; altered, expired, foreign tokens | Lockout; 401 | FR-IAM-01, FR-SEC-06 | T1 | 1 |
| TC-SEC-05 | API keys: scope, expiry, revoked; search for clear text in the database | Refused; none found | FR-IAM-05 | T1 | 1 |
| TC-SEC-06 | Workload tries: root, mount, host path, privileged syscall, host processes | All fail | FR-SEC-03 | T2 | 3 |
| TC-SEC-07 | Workload tries: API of the control plane, database, other organization, metadata address, Kubernetes API | All blocked; allowed targets work | FR-SEC-04 | T2 | 3 |
| TC-SEC-08 | Image: foreign registry, critical finding, changed tag | Refused; digest unchanged | FR-SEC-05 | T2 | 3 |
| TC-SEC-09 | Workload sets `NVIDIA_VISIBLE_DEVICES=all` | Refused when submitted | FR-SEC-03 | T3 | 3 |
| TC-SEC-10 | Many processes, full disk, too much memory; many jobs | Only the workload suffers; 429 | FR-SEC-03, FR-SEC-06 | T2 | 3 |
| TC-SEC-11 | Known secret is used in a job; search in logs, events, API, database | Not found | FR-SEC-02 | T2 | 3 |
| TC-SEC-12 | Agent: no certificate, expired, revoked; reports for another node | Refused, audited | FR-SEC-01 | T1 | 3 |
| TC-SEC-13 | Old attempt sends metrics, checkpoint, status | 403, nothing changed | FR-CKP-10 | T1 | 5 |
| TC-SEC-14 | Data set address points to internal targets | Refused | FR-SEC-04 | T1 | 4 |
| TC-SEC-15 | Injection in all text fields; YAML bomb; very large body | No effect; 400 | FR-JOB-04 | T1 | 1 |
| TC-SEC-16 | Script in job name and log; foreign origin | Shown as text; refused | FR-UI-01 | T1 | 1 |
| TC-SEC-17 | Change and delete audit entries with each database role | Refused | FR-IAM-07 | T1 | 1 |
| TC-SEC-18 | Unsigned image; image with changed content | Deployment refused | FR-SEC-07 | T2 | 8 |
| TC-SEC-19 | Checkpoint with code in a pickle file | Not executed | FR-CKP-04 | T1 | 5 |
| TC-SEC-20 | Next job searches scratch disk and GPU memory for a marker | Not found, or documented as a remaining risk | FR-SEC-03 | T2, T4 | 4 |
| TC-SEC-21 | WebSocket: foreign topic, used ticket, permission removed | Refused, closed | FR-UI-09 | T1 | 1 |
| TC-SEC-22 | Semgrep and Trivy for code, images, configuration; review for release | No open critical finding | NFR-SEC-01 | T1 | 8 |

## 10. Chaos tests

Each runs with 50 active simulated jobs. The invariants are checked for 5 minutes afterwards. Commands affect only containers of the `nexus` project.

| ID | Scenario | Expected result | Covers | Tier | Gen |
|---|---|---|---|---|---|
| TC-CHA-01 | Kill a worker node while training runs | Detection ≤ 45 s; resumed ≤ 5 min; loss ≤ interval + upload | FR-CKP-08, FR-CKP-09, NFR-REL-03, NFR-REL-04, NFR-REL-05 | T2 | 5 |
| TC-CHA-02 | Kafka stopped for 10 minutes | Jobs run on; all events arrive later | NFR-REL-01, FR-EVT-03 | T1 | 5 |
| TC-CHA-03 | PostgreSQL restarted; then unavailable for 2 minutes | 503, no confirmed job lost; no node wrongly LOST | NFR-REL-01 | T1 | 5 |
| TC-CHA-04 | Redis emptied and stopped | Correct, but slower | NFR-REL-01 | T1 | 5 |
| TC-CHA-05 | Kill one training process | Whole gang restarted from the checkpoint; first cause shown | FR-CKP-08 | T2, T4 | 5 |
| TC-CHA-06 | Upload interrupted at 10 random points | Never a partial checkpoint in use | FR-CKP-03 | T1 | 5 |
| TC-CHA-07 | Training stops making progress | Alert within the limit | FR-TRN-07 | T2 | 5 |
| TC-CHA-08 | GPU memory exhausted by a foreign process | Job fails with cause; GPU excluded or free | FR-EXE-08 | T3 | 5 |
| TC-CHA-09 | Random failures for 8 hours (nightly) | Invariants hold | NFR-REL-01, NFR-REL-02 | T1 | 5 |
| TC-CHA-10 | One API replica stopped under load | Only requests in progress fail | NFR-AVL-01 | T2 | 8 |
| TC-CHA-11 | Restore from backup with jobs running | Data loss ≤ 15 min, duration ≤ 60 min, no double allocation | FR-DEP-05, NFR-REL-07 | T2 | 8 |

## 11. End-to-end tests

| ID | Scenario | Expected result | Covers | Tier | Gen |
|---|---|---|---|---|---|
| TC-E2E-01 | From a clean clone to the first login, by the guide | Works without extra knowledge | FR-DEP-01 | T1 | 1 |
| TC-E2E-02 | Admin invites engineer; engineer submits a job by form and by YAML | Job visible with its reason | FR-UI-01, FR-JOB-06 | T1 | 1 |
| TC-E2E-03 | Mark for simulated resources on all pages with resources | Present | FR-UI-10 | T1 | 1 |
| TC-E2E-04 | A faulty change is proposed in a test pull request | CI blocks it | FR-DEP-02 | T1 | 1 |
| TC-E2E-05 | See why a job waits; compare nodes in a decision | Correct | FR-UI-02 | T1 | 2 |
| TC-E2E-06 | Live log and search | Correct | FR-UI-03 | T2 | 3 |
| TC-E2E-07 | Follow training, compare runs, see model lineage | Correct | FR-UI-04 | T2 | 4 |
| TC-E2E-08 | Follow a recovery in Incidents and Checkpoints | Complete timeline | FR-UI-05 | T2 | 5 |
| TC-E2E-09 | Compare policies on the Analytics page | Same values as the report | FR-UI-06 | T1 | 6 |
| TC-E2E-10 | Memory recommendation when submitting; quality page | Source and version visible | FR-UI-07 | T1 | 7 |
| TC-E2E-11 | Cost by team; set a budget | Same as the API | FR-UI-08 | T1 | 8 |
| TC-E2E-12 | All pages with axe and by keyboard | No serious violation | NFR-USA-01 | T1 | 8 |

## 12. Final acceptance (blueprint Part 21)

| Blueprint test | Criterion | Shown by |
|---|---|---|
| 100 job submissions | All have durable records | TC-CON-01 |
| Duplicate submission | No unintended duplicates | TC-CON-02 |
| Concurrent allocation | No double allocation | TC-CON-03, TC-CON-04 |
| Insufficient resources | Waits or is refused by policy | TC-INT-10, TC-INT-11 |
| Worker failure | Jobs are reconciled | TC-CHA-01, TC-INT-14 |
| Scheduler restart | State recovers | TC-DIS-01 |
| Training interruption | Checkpoint recovery works | TC-CHA-01, TC-CHA-05, TC-ML-05 |
| Unauthorized access | Refused | TC-SEC-01, TC-SEC-02, TC-SEC-03 |
| GPU exhaustion | Detected and isolated | TC-GPU-05, TC-CHA-08 |
| Kafka interruption | No silent loss | TC-CHA-02 |
| Distributed training | Gradients are synchronized | TC-ML-03, TC-GPU-06 |
| Resource optimization | Measured improvement over the baseline | TC-PER-06 |

## 13. Reporting

Each run produces a JUnit file and a summary with commit, tier, hardware, passed, failed, skipped and reasons. Each generation ends with a report in `docs/testing/reports/`. A generation is complete only if all tests up to that generation pass at their stated tier. An exception needs a written reason and a new date.
