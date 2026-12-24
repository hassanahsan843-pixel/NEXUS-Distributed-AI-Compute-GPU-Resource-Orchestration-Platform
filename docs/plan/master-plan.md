# NEXUS Implementation Master Plan

| Field | Value |
|---|---|
| Status | Draft for approval |
| Detail | [Backlog](backlog.md): 115 tasks with dependencies |
| Scope | [SRS](../requirements/SRS.md) |

## 1. How the work is organized

Nine generations, 0 to 8. Each ends with working software, passed tests, a report and a version tag. The next generation starts only when the previous one has met its exit criteria.

```mermaid
flowchart LR
  G0["Gen 0<br/>Decisions, spikes"] --> G1["Gen 1<br/>Foundation"]
  G1 --> G2["Gen 2<br/>Scheduling"]
  G2 --> G3["Gen 3<br/>Execution"]
  G3 --> G4["Gen 4<br/>AI training"]
  G4 --> G5["Gen 5<br/>Reliability"]
  G5 --> L1{{"Level 1<br/>complete"}}
  L1 --> G6["Gen 6<br/>Optimization"]
  G6 --> G7["Gen 7<br/>Intelligence"]
  G7 --> G8["Gen 8<br/>Enterprise"]
  G4 -. "profiling can start" .-> G7
```

No calendar dates are given. They depend on the available hours per week and a deadline, which are open (OD-4, OD-5). After generation 1, the measured speed gives a basis for dates.

### Principles

1. **Riskiest first.** Unknowns are tested in generation 0. The allocation ledger comes before Kubernetes.
2. **A thin line through the whole system, then more width.** At the end of generation 2 a simulated job already passes through every state.
3. **Technology only when needed:** Kafka in 3, object storage in 4, Terraform in 4.
4. **Evidence, not claims.** Every result states its tier.
5. **Security and tests are part of each task,** not a later phase.

## 2. Generations

### Generation 0. Preparation

**Goal:** remove the uncertainties that could change the design. **Exit:** open decisions answered; five spikes have a written result; versions fixed.

### Generation 1. Foundation

**Goal:** the platform discovers resources and accepts jobs. **Includes:** accounts, organizations, permissions, tenant isolation, agents (real and simulated), inventory, job submission, seven console pages, CI. **Exit:** the real GPU and 80 simulated GPUs are visible and clearly distinguished; 100 simultaneous submissions are stored; the isolation test over all endpoints passes. **Limit:** jobs stop at QUEUED.

### Generation 2. Scheduling

**Goal:** jobs are assigned to suitable resources. **Includes:** scheduling library, simulator, ledger, queues, quotas, decision records, simulated execution. **Exit:** no double allocation with 10,000 attempts and with two active schedulers; the scheduler survives a kill at any point; a user sees the reason for each refused node. **Demo 1.**

### Generation 3. Distributed execution

**Goal:** containers run on several nodes. **Includes:** operator, reconciliation, Kafka, isolation of workloads, secrets, logs, traces, Helm. **Exit:** jobs run on three nodes in kind; ledger and cluster agree after every test; escape and network tests are blocked; a faulty release rolls back.

### Generation 4. AI training

**Goal:** real models train through NEXUS. **Includes:** data sets, SDK, metrics, reference workloads, DDP, model registry, first rented GPU session. **Exit:** W2 trained on the A2000 (T3) **and** with NCCL on two physical GPUs (T4); gradients proven equal. **Demo 2.**

### Generation 5. Reliability

**Goal:** training survives failures. **Includes:** checkpoints, recovery, incidents, alerts, chaos tests. **Exit:** 20 of 20 node failures recover without help; an interrupted upload never gives a usable partial checkpoint; the nightly chaos run finds no broken invariant. **Demo 3. Level 1 of the blueprint is complete here. This is the first version worth presenting.**

### Generation 6. Advanced optimization

**Goal:** measurably better use of resources. **Includes:** gangs, backfilling, fair share, preemption, topology, autoscaler, benchmarks, FSDP and other strategies. **Exit:** benchmark B-01 published with confidence intervals. The blueprint expects a measurable improvement; if there is none, the analysis explains why, and the policy is revised once before the generation closes. **Demo 4.**

### Generation 7. Predictive intelligence

**Goal:** learn from past workloads. **Includes:** profiling, five kinds of prediction, model gate, comparison. **Exit:** each predictor has been measured against its baseline; only those that are better are active; extreme predictions break nothing. **Demo 5.**

### Generation 8. Enterprise readiness

**Goal:** a complete platform that others can reproduce. **Includes:** OIDC, cost, backup, security review, load tests, final reports. **Exit:** a restore drill meets its targets; no open critical finding; all five demos run from a clean clone.

## 3. Definition of ready, definition of done

**Ready:** requirement and test IDs are named; dependencies are finished; open questions are answered.

**Done:**

- [ ] Code reviewed, or self-reviewed with a checklist if there is only one developer
- [ ] Tests from the test plan pass at the required tier
- [ ] No new lint, type or security finding
- [ ] Migration tested up and down
- [ ] Metrics, logs and error codes added
- [ ] Contract and documents updated; an ADR if a decision changed
- [ ] Works from `task up` with an empty database

**Exit of a generation:** all tests up to this generation pass; security review; benchmark if planned; report; demo recorded; risks updated; tag.

## 4. Way of working

| Topic | Rule |
|---|---|
| Branches | Short-lived from `main`: `feat/g2-t05-allocation-ledger` |
| Commits | Conventional Commits |
| Pull requests | One task or part of it, up to about 400 changed lines; name task and requirement IDs |
| Issues | One per backlog row; labels `gen:2`, `area:scheduler`, `level:1`; one milestone per generation |
| Versions | `0.<generation>.<patch>`, then 1.0.0 |
| Review of architecture | At the end of each generation: is every ADR still right? |

## 5. Critical path

`G0 spikes → database and isolation (G1-T04) → job model (G1-T13) → ledger (G2-T05) → scheduler (G2-T07) → operator (G3-T02) → reconciliation (G3-T04) → SDK (G4-T04) → T4 session 1 (G4-T09) → checkpoints (G5-T01) → recovery (G5-T04) → gangs (G6-T01) → benchmarks (G6-T10) → model gate (G7-T06) → final acceptance (G8-T12)`

**With several people,** three tracks are possible from generation 1: (A) control plane and database, (B) agent, operator and infrastructure, (C) console. Machine learning (G4-T01, G7-T01 to T05) forms a fourth. They meet at the contracts in `contracts/`, which are changed first.

## 6. Risks

| ID | Risk | Probability | Effect | Response | Sign |
|---|---|---|---|---|---|
| R-01 | The scope is too large | High | Unfinished project | Every generation is presentable; cut L3, then L2; Level 1 ends with Gen 5 | A generation takes more than twice its estimate |
| R-02 | No access to several GPUs | Medium | No proof for DDP | Decide OD-1 early; three prepared sessions; cost alert | Not decided when Gen 3 ends |
| R-03 | An update of Docker Desktop, the driver or the device plugin breaks the GPU in kind on WSL2. It works today (S-02) | Low | T3 not through Kubernetes | Fixed versions; rerun `spikes/s02_run.sh` after updates; `DockerExecutor` as fallback | Node no longer reports a GPU |
| R-04 | Memory of the laptop | High | Unstable tests | Profiles, `doctor`, stop other projects, full tests in CI. Happened once in S-04 | Exit code 137; swap full; load above the number of CPUs |
| R-05 | Subtle errors in allocation or recovery | Medium | Double allocation, lost work | Database rules, property tests, fault hooks, chaos tests | Drift metric above 0 |
| R-06 | NEXUS policy is not better than simple ones | Medium | Weak Demo 4 | Honest method, ablation, mixed clusters, one revision | First comparison in Gen 2 |
| R-07 | Too little data for prediction | High | Weak models | Profiling sweep, analytic fallback, gates; a negative result is valid | Fewer than 300 records |
| R-08 | Costs of the cloud environment | Low | Unexpected bill | Budget alert, timer, `destroy` check | Machines without `expires-at` |
| R-09 | Changes in dependencies | Medium | Broken builds | Lock files, digests, storage and provider interfaces | Weekly update job fails |
| R-10 | Simulation differs from reality | Medium | Wrong conclusions | Calibrate with measured times; name the tier; state limits | Deviation above 20% |
| R-11 | Becomes a dashboard over existing tools | Low | Misses the goal | The seven contributions in section 7 are checked at each exit | Work mainly on the console |

## 7. The seven original contributions

The blueprint says that NEXUS must not become a dashboard over existing tools. These parts are written for the project:

| # | Contribution | Main tasks | Evidence |
|---|---|---|---|
| 1 | Resource-aware scheduling engine | G2-T01..T04, G6-T01..T05 | Property tests, B-01 |
| 2 | Reliable allocation system | G2-T05 | Contention tests, B-02 |
| 3 | Worker coordination and execution | G1-T09..T12, G3-T02..T05 | Reconciliation tests |
| 4 | Recovery from checkpoints | G5-T01..T05 | Demo 3, B-07 |
| 5 | Orchestration of distributed training | G4-T07, G4-T09, G6-T11 | Demo 2, B-05, B-06 |
| 6 | Optimization engine | G6-T02..T08 | Demo 4, B-01 |
| 7 | Predictive intelligence | G7-T01..T10 | Demo 5, B-08 |

## 8. The five demonstrations

| Demo | Steps | Shows | Tier |
|---|---|---|---|
| 1. Scheduling | Start the reference cluster; submit 20 prepared jobs from two organizations; open a decision; explain a refusal; stop the scheduler and show that it continues | Constraints, score, priority, explanation, recovery | T1 |
| 2. Distributed training | Submit W2 on two GPUs; show both GPUs in use; show equal parameters; switch synchronization off in the test and show that it fails | Real DDP with NCCL | T4, recorded; Gloo live at T2 |
| 3. Fault tolerance | Training runs; kill the node; follow the incident; training resumes; show time by part and lost steps | Detection, fencing, checkpoint | T2 live, T4 recorded |
| 4. Optimization | Run B-01 with a small trace live; show the complete report; show what each feature contributes | Method and result | T0 |
| 5. Intelligence | Submit a job with `gpu_memory: auto`; compare estimate and actual peak; load a faulty predictor and show that nothing breaks | Benefit and safety | T3, T0 |

Each demo has a script, a reset command and a recording as reserve.

## 9. Next steps

1. Read the SRS, especially section 10, and the 22 decision records.
2. Answer OD-1 to OD-5. Defaults apply where there is no answer.
3. Finish generation 0. The [spike results](../architecture/spike-results.md) are recorded; open are the combined memory test of S-04, the approval of the documents (G0-T01), and the licence and branch protection (G0-T02).
4. Continue generation 1: protect `main` (rest of G1-T03), then G1-T04. G1-T01 and G1-T02 are done.
