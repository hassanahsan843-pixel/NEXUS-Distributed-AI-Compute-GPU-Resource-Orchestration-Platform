# NEXUS Software Requirements Specification

| Field | Value |
|---|---|
| Status | Draft for approval (baseline 1.0 once the open decisions in section 10 are answered) |
| Source | NEXUS master blueprint, Parts 1–27 |
| Change rule | A requirement ID is never reused. Changes go through a pull request that also updates the test plan and backlog. |

## 1. Purpose and scope

NEXUS is a multi-tenant platform that discovers CPU and GPU resources, accepts AI workloads, decides where and when they run, executes them on Kubernetes, coordinates distributed PyTorch training, recovers from failures through checkpoints, and learns from past workloads to improve its resource decisions.

NEXUS owns orchestration, scheduling, allocation, coordination, recovery and prediction. It does not replace GPU drivers, CUDA, NCCL, PyTorch, Kubernetes, PostgreSQL, Kafka or Prometheus.

### 1.1 Terms

| Term | Meaning |
|---|---|
| Job | A user's request to run a workload. Has one specification and one lifecycle. |
| Attempt | One execution of a job. A job that is retried or recovered has several attempts. |
| Rank | One training process of a distributed job. |
| Gang | The set of ranks that must all be placed together or not at all. |
| Allocation | A durable reservation of node CPU, memory and specific GPUs for one attempt on one node. |
| Lease | The time limit on a reservation that has not started yet. |
| Fencing token | A number that increases with each attempt. Writes that carry an old number are refused. |
| Hard constraint | A condition a placement must meet. Never traded against score. |
| Reference cluster | 20 nodes, 80 GPUs, 500 CPU cores, 2 TB RAM. The blueprint's example company, used as a simulated benchmark profile. |

### 1.2 Requirement levels

| Level | Meaning |
|---|---|
| L1 | Mandatory. The platform is not complete without it. |
| L2 | Advanced. Production-oriented engineering. |
| L3 | Differentiation. Original engineering and research. |

"Gen" is the development generation (1–8) in which the requirement is delivered. See the [master plan](../plan/master-plan.md).

## 2. Users and permissions

| Role | Scope | Can do |
|---|---|---|
| Super Admin | Platform | Everything, including nodes, policies, all organizations. Every cross-tenant access is audited. |
| Organization Admin | One organization | Manage its teams, users, quotas within the organization limit, API keys, budgets |
| Team Manager | One team | Manage members, team queues and team jobs |
| ML Engineer | One team | Submit and manage own jobs, view team jobs, manage datasets, models and checkpoints of the team |
| Viewer | One team or organization | Read only |

The full permission matrix is in the [API guide](../api/api-guide.md#3-permission-matrix).

## 3. Functional requirements

The blueprint calls for 16 modules and details the first seven. The remaining nine are derived from its Parts 5–17. Cross-cutting requirements follow the modules.

### Module 1. Identity and multi-tenancy

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-IAM-01 | Users can register, log in, refresh a session, and log out | L1 | 1 | A revoked or expired session is refused on the next request |
| FR-IAM-02 | Super Admins create organizations; Organization Admins create teams | L1 | 1 | Names are unique within their parent; creation is audited |
| FR-IAM-03 | Admins invite users by email with a role; invitations expire and work once | L1 | 1 | A second use, or use after expiry, returns an error and creates no membership |
| FR-IAM-04 | The five roles in section 2 are enforced on every endpoint | L1 | 1 | The permission matrix test passes for every role and endpoint |
| FR-IAM-05 | API keys can be created with scopes and expiry, listed, and revoked; the secret is shown once and stored hashed | L1 | 1 | A database dump contains no usable key |
| FR-IAM-06 | Tenant data is isolated in both the application and the database (row-level security) | L1 | 1 | With the application filter removed in a test, the database still returns no foreign rows |
| FR-IAM-07 | Security-relevant and administrative actions are written to an append-only audit log | L1 | 1 | The application role cannot update or delete audit rows |
| FR-IAM-08 | Organization and team resource limits exist and are used at admission | L1 | 2 | A job that would exceed a limit is not allocated |
| FR-IAM-09 | Login through an external OpenID Connect provider | L2 | 8 | A user signs in through the test provider and gets mapped roles |

### Module 2. Hardware and resource discovery

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-RES-01 | A worker agent registers its node with a single-use bootstrap token and receives its own identity | L1 | 1 | A replayed token is refused |
| FR-RES-02 | The agent discovers CPU, RAM, storage and network interfaces | L1 | 1 | Values match the operating system within 1% |
| FR-RES-03 | The agent discovers each GPU's model, UUID, total memory, driver and CUDA version | L1 | 1 | Values match `nvidia-smi` on the reference machine |
| FR-RES-04 | The agent reports GPU utilization, memory use, temperature, power and health where the platform exposes them | L1 | 1 | A metric the platform cannot provide is reported as unavailable, never as zero |
| FR-RES-05 | Nodes send heartbeats; the control plane marks a node SUSPECT, then LOST, when they stop | L1 | 1 | State changes occur within the configured windows |
| FR-RES-06 | Each node report contains all fields the blueprint lists: ID, hostname, CPU cores, RAM total and available, GPU count, model, UUID, memory and utilization, network, status, last heartbeat | L1 | 1 | Contract test on the report message |
| FR-RES-07 | Utilization, memory use and allocatable capacity are stored and shown as separate measurements; allocation never uses utilization alone | L1 | 1 | An idle but reserved GPU is not offered to another job |
| FR-RES-08 | Admins can cordon, drain and remove nodes | L1 | 3 | A drained node receives no new work, and its jobs finish or are recovered |
| FR-RES-09 | A simulated agent can present any hardware profile through the same protocol | L1 | 1 | The reference cluster runs with simulated agents and unchanged control-plane code |

### Module 3. Job submission and management

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-JOB-01 | Users submit jobs as JSON or YAML with all fields of the job specification | L1 | 1 | Every blueprint parameter is accepted, stored and returned |
| FR-JOB-02 | Supported types: training, fine-tuning, evaluation, inference, preprocessing, distributed training, batch | L1 | 1 | Each type has a validated example that is accepted |
| FR-JOB-03 | Submission is idempotent by client-supplied key | L1 | 1 | Repeating a request returns the same job; the same key with a different body is refused |
| FR-JOB-04 | Invalid or impossible specifications are refused with field-level reasons | L1 | 1 | Every validation rule has a test and a documented error code |
| FR-JOB-05 | Job state follows a formal state machine; invalid transitions are refused by code and by the database | L1 | 1 | Every pair of states is tested; only listed transitions succeed |
| FR-JOB-06 | Users list, filter and view jobs with attempts, events and the reason for the current state | L1 | 1 | A waiting job shows why it is waiting |
| FR-JOB-07 | Users cancel jobs in any non-terminal state | L1 | 2 | Resources are released only after the containers are confirmed stopped |
| FR-JOB-08 | Users retry a finished job; this creates a new job linked to the original | L1 | 3 | The original record does not change |
| FR-JOB-09 | Jobs have an execution timeout and a retry policy with backoff | L1 | 3 | A job over its limit is stopped and labelled TIMEOUT |
| FR-JOB-10 | Users suspend and resume checkpointable jobs | L2 | 5 | A resumed job continues from its last committed step |

### Module 4. Scheduling engine

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-SCH-01 | Hard constraints are evaluated before scoring: CPU, RAM, GPU count, model and memory, node health, quota, topology, affinity | L1 | 2 | Property test: no placement ever breaks a hard constraint |
| FR-SCH-02 | FIFO, priority, round robin, first fit, best fit, bin packing and least loaded policies are available | L1 | 2 | Each has a hand-worked example and a passing test |
| FR-SCH-03 | Candidate nodes are ranked by the weighted score S(n,j) with configurable, versioned weights | L1 | 2 | The stored score can be recomputed from the stored inputs |
| FR-SCH-04 | Allocation is atomic; a GPU cannot be reserved twice | L1 | 2 | 10,000 concurrent attempts produce zero conflicts in the ledger |
| FR-SCH-05 | Every decision, including "not scheduled", is recorded with candidates, scores and reasons | L1 | 2 | A user can see why each node was rejected |
| FR-SCH-06 | The scheduler recovers its state from the database after a restart | L1 | 2 | A kill during any phase leaves no lost job and no leaked reservation |
| FR-SCH-07 | Gang scheduling: all ranks are placed or none | L2 | 6 | No partial gang is ever committed |
| FR-SCH-08 | Backfilling uses idle capacity without delaying the reserved start of the blocked job, given correct duration limits | L2 | 6 | The simulator confirms the reserved start is met |
| FR-SCH-09 | Fair share distributes capacity between tenants by weighted dominant share | L2 | 6 | Long-run shares fall within 5 percentage points of the weights under saturation |
| FR-SCH-10 | Higher-priority jobs may preempt eligible lower-priority jobs after a checkpoint opportunity | L2 | 6 | A preempted job resumes; the preemption limit is respected |
| FR-SCH-11 | Affinity and anti-affinity to nodes, labels and other jobs | L2 | 6 | Required rules act as constraints; preferred rules as score |
| FR-SCH-12 | GPU topology-aware placement within a node | L2 | 6 | A connected GPU pair is chosen over an unconnected one when both are free |
| FR-SCH-13 | Network-aware placement across nodes | L3 | 6 | Gangs prefer fewer and closer nodes; the effect is measured |
| FR-SCH-14 | Deadline-aware ordering | L3 | 6 | Deadline misses fall compared with the same trace without it, or the result is reported as negative |
| FR-SCH-15 | Resource reservations for a time window | L2 | 6 | Reserved capacity is not given to others during the window |

### Module 5. Queue and admission

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-QUE-01 | Several queues per organization, with weight, capacity and priority ceiling | L1 | 2 | A full queue refuses new jobs with a clear error |
| FR-QUE-02 | Admission checks organization, team and queue quotas in a transaction | L1 | 2 | Concurrent submissions cannot exceed a quota |
| FR-QUE-03 | Head-of-line blocking is avoided | L1 | 2 | A small eligible job runs while a large one waits |
| FR-QUE-04 | Backpressure: submissions are slowed or refused when limits are reached | L1 | 2 | The API returns 429 with a retry time and stays within its latency target |
| FR-QUE-05 | Starvation prevention through aging | L1 | 2 | A low-priority job runs within the computed bound under constant high-priority load |
| FR-QUE-06 | Maximum waiting time per queue or job | L1 | 2 | An expired job fails with QUEUE_TIMEOUT |
| FR-QUE-07 | Jobs that repeatedly fail for the same reason are moved to a dead-letter list that admins can inspect and requeue | L1 | 3 | A poison job stops consuming resources |

### Module 6. Distributed execution

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-EXE-01 | An operator translates an attempt into Kubernetes objects through a `NexusJob` custom resource | L1 | 3 | A job runs to completion on a three-worker cluster |
| FR-EXE-02 | Actual state is reconciled with desired state continuously | L1 | 3 | A manually deleted pod is detected and handled by policy |
| FR-EXE-03 | Containers run on the node, and with the GPUs, that NEXUS allocated | L1 | 3 | The device UUIDs seen in the container match the ledger after reconciliation |
| FR-EXE-04 | Logs are collected per rank and available live and afterwards | L1 | 3 | Lines appear in the console within 5 seconds |
| FR-EXE-05 | Termination is graceful, then forced after a time limit | L1 | 3 | No container survives past the limit |
| FR-EXE-06 | Resources are released exactly once, after termination is confirmed | L1 | 3 | Ledger and cluster agree after every test |
| FR-EXE-07 | A job can run containers on several nodes | L1 | 3 | A two-node job exchanges data between ranks |
| FR-EXE-08 | Containers are health-checked and exit causes are classified | L1 | 3 | Out-of-memory, image, user and infrastructure errors are told apart |
| FR-EXE-09 | Launching the same attempt twice has no additional effect | L1 | 3 | Duplicate launch commands create one set of pods |

### Module 7. Training infrastructure

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-TRN-01 | Datasets are registered with immutable versions, size and checksum | L1 | 4 | A changed file produces a new version |
| FR-TRN-02 | Preprocessing jobs create derived dataset versions with lineage | L1 | 4 | The source version is visible from the derived one |
| FR-TRN-03 | Training configuration and hyperparameters are stored with every run | L1 | 4 | A run can be reproduced from its record |
| FR-TRN-04 | An SDK reports loss, accuracy, epoch time, batch time, data-loading time, compute time and throughput | L1 | 4 | All blueprint training metrics appear for the reference run |
| FR-TRN-05 | Training runs through NEXUS on a real GPU | L1 | 4 | The reference model converges on the RTX A2000 |
| FR-TRN-06 | Runs can be compared as experiments | L1 | 4 | Two runs are shown side by side with parameters and curves |
| FR-TRN-07 | Stalled training is detected | L1 | 5 | An alert is raised when no step completes in the configured window |

### Module 8. Distributed training

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-DST-01 | Single-node multi-GPU data parallel training with DDP and `torchrun` | L1 | 4 | Runs on at least two physical GPUs |
| FR-DST-02 | Gradients are synchronized correctly | L1 | 4 | Averaged DDP gradients match a single-process full batch within tolerance |
| FR-DST-03 | Multi-node DDP | L2 | 6 | Runs on two physical GPU nodes |
| FR-DST-04 | Model parallel example across GPUs | L2 | 6 | A model split across two GPUs trains |
| FR-DST-05 | FSDP example with measured memory reduction | L2 | 6 | Per-GPU memory is lower than DDP for the same model |
| FR-DST-06 | Pipeline parallel example; tensor parallelism studied and documented | L3 | 6 | Pipeline output matches the unsplit model within tolerance |
| FR-DST-07 | Rendezvous, rank and backend configuration are generated by NEXUS | L1 | 4 | The user supplies only a training script and a GPU count |

### Module 9. Checkpointing and recovery

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-CKP-01 | A checkpoint holds model, optimizer, scheduler, epoch, step, random state, data position and distributed state | L1 | 5 | Resumed and uninterrupted runs match within the defined tolerance |
| FR-CKP-02 | Checkpoints are taken periodically and on request | L1 | 5 | The interval can be set in steps or minutes |
| FR-CKP-03 | Publication is atomic: a checkpoint is either committed and complete, or invisible to recovery | L1 | 5 | Interrupting an upload at any point never yields a usable partial checkpoint |
| FR-CKP-04 | Checkpoints are validated by checksum before commit and before restore | L1 | 5 | A corrupted shard is detected and the previous checkpoint is used |
| FR-CKP-05 | Distributed checkpoints represent the same step on all ranks | L1 | 5 | A mixed-step set is refused |
| FR-CKP-06 | Upload runs asynchronously to training | L2 | 5 | Step-time overhead is measured and reported |
| FR-CKP-07 | Versions are kept according to a retention policy | L1 | 5 | The latest valid checkpoint is never deleted while its job can resume |
| FR-CKP-08 | Worker failure is detected, the worker isolated, replacement resources allocated and training resumed | L1 | 5 | Demo 3 passes unattended |
| FR-CKP-09 | Recovery time and lost progress are measured for every recovery | L1 | 5 | Both values are stored on the attempt |
| FR-CKP-10 | A stale worker from an earlier attempt cannot publish checkpoints or status | L1 | 5 | Writes with an old fencing token are refused |

### Module 10. Resource optimization

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-OPT-01 | Fragmentation is measured per node and for the cluster | L2 | 6 | The value matches hand-worked examples |
| FR-OPT-02 | The optimizer minimizes J = αI + βF + γW + δC under hard constraints | L2 | 6 | J is computed for every benchmark run |
| FR-OPT-03 | Consolidation recommends moves that free whole nodes | L2 | 6 | Recommendations respect preemption rules |
| FR-OPT-04 | A deterministic simulator replays the same workload against any policy | L1 | 2 | The same seed gives identical results |
| FR-OPT-05 | All ten blueprint algorithms are compared by repeatable experiment | L2 | 6 | A report with confidence intervals is generated |
| FR-OPT-06 | Bottlenecks (GPU, CPU, memory, data loading, network) are flagged for a job | L2 | 6 | Seeded bottlenecks are identified correctly |

### Module 11. Predictive intelligence

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-INT-01 | Workload features and outcomes are recorded for every attempt | L1 | 4 | Records exist from the first real training job |
| FR-INT-02 | Predict peak GPU memory | L3 | 7 | Beats the analytic baseline on held-out model families, or is not enabled |
| FR-INT-03 | Predict execution time | L3 | 7 | Same rule against the median-by-fingerprint baseline |
| FR-INT-04 | Predict failure probability, calibrated | L3 | 7 | Calibration error is reported |
| FR-INT-05 | Detect anomalous workloads | L3 | 7 | Injected anomalies are found at the reported precision and recall |
| FR-INT-06 | Forecast demand and cluster workloads into groups | L3 | 7 | Beats the seasonal-naive forecast, or is not enabled |
| FR-INT-07 | Models are versioned, evaluated against a gate, deployed and rolled back | L2 | 7 | A model that fails the gate cannot be activated |
| FR-INT-08 | Predictions only recommend. They never override hardware limits, quotas or safety policy | L2 | 7 | With a model returning extreme values, no allocation invariant breaks |
| FR-INT-09 | Prediction quality and drift are monitored after deployment | L3 | 7 | An alert is raised when error passes its threshold, and the baseline takes over |
| FR-INT-10 | ML-assisted scheduling is compared with the non-ML baseline | L3 | 7 | The result is published whether or not it is an improvement |

### Module 12. Autoscaling

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-ASC-01 | Scale-up is recommended from unsatisfied demand, queue age, priorities and durations | L2 | 6 | The 30-job burst scenario produces the expected node count |
| FR-ASC-02 | Scale-down drains idle nodes after a stabilization period | L2 | 6 | No running job is lost |
| FR-ASC-03 | Minimum, maximum and budget limits always apply | L2 | 6 | No recommendation passes a limit |
| FR-ASC-04 | Scheduled scaling rules | L2 | 6 | Capacity changes at the set time |
| FR-ASC-05 | Provisioning goes through an interface with a simulated provider first | L2 | 6 | The same decision logic works with both providers |
| FR-ASC-06 | Scaling can use the demand forecast | L3 | 7 | Compared with reactive scaling by experiment |

### Module 13. Monitoring and observability

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-OBS-01 | All metric categories in blueprint 10.1 are collected | L1 | 5 | Metric catalogue test: each metric is present |
| FR-OBS-02 | The twelve dashboards in blueprint 10.3 exist | L2 | 8 | Each opens with live data |
| FR-OBS-03 | The eight alert types in blueprint 10.4 are implemented | L1 | 5 | Each fires in a controlled test and links to a runbook |
| FR-OBS-04 | A request can be traced from submission to container start | L2 | 3 | One trace covers API, scheduler and operator |
| FR-OBS-05 | Logs are structured and carry tenant, job, attempt and trace IDs | L1 | 1 | Log schema test |
| FR-OBS-06 | Failures are grouped into incidents with timeline and resolution | L1 | 5 | A killed node produces one incident, not one per job |

### Module 14. Cost and consumption

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-BIL-01 | Usage is metered from the allocation ledger | L2 | 8 | GPU-seconds equal the sum of allocation intervals |
| FR-BIL-02 | Cost rates are versioned by hardware type and time | L2 | 8 | A rate change does not alter past costs |
| FR-BIL-03 | Cost is reported by organization, team, user, job and period | L2 | 8 | Totals agree at every level |
| FR-BIL-04 | Budgets with warning and stop thresholds | L2 | 8 | Admission is refused at the stop threshold; running jobs are not killed |

### Module 15. Model registry and artifacts

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-MOD-01 | Trained models are registered with version, metrics, checksum and lineage | L1 | 4 | A version leads back to its job, data and image |
| FR-MOD-02 | Versions have stages: draft, staging, production, archived | L2 | 7 | Promotion is permission-checked and audited |
| FR-MOD-03 | Artifacts are transferred by short-lived signed URLs | L1 | 4 | An expired or foreign URL is refused |

### Module 16. Web console

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-UI-01 | Overview, GPU Explorer, Nodes, Jobs, Organizations, Users and Settings pages | L1 | 1 | End-to-end tests pass |
| FR-UI-02 | Queues and Scheduler pages | L1 | 2 | The decision explanation is visible |
| FR-UI-03 | Logs page | L1 | 3 | Live tail and search work |
| FR-UI-04 | Training and Models pages | L1 | 4 | Curves update live |
| FR-UI-05 | Checkpoints and Incidents pages | L1 | 5 | A recovery can be followed step by step |
| FR-UI-06 | Analytics page | L2 | 6 | Policy comparison is visible |
| FR-UI-07 | Intelligence page | L3 | 7 | Predictions are shown with error and model version |
| FR-UI-08 | Cost page | L2 | 8 | Figures match the cost API |
| FR-UI-09 | Live updates by WebSocket with recovery after disconnect | L1 | 1 | No missed update after a reconnect |
| FR-UI-10 | Simulated resources are always marked as simulated | L1 | 1 | No simulated GPU is shown without the mark |

### Cross-cutting: events and delivery

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-EVT-01 | Domain changes and their events are saved in one transaction (outbox) | L1 | 1 | Killing the process between steps loses no event |
| FR-EVT-02 | Events are versioned and carry a unique ID, tenant and trace | L1 | 1 | Schema test |
| FR-EVT-03 | Events are delivered through Kafka; consumers remove duplicates | L1 | 3 | Duplicate, late and reordered events give the correct final state |
| FR-EVT-04 | Failed events are retried with backoff, then dead-lettered and can be replayed | L1 | 3 | A poison event does not block its partition |
| FR-DEP-01 | One command starts the local platform | L1 | 1 | Works from a clean clone by following the guide |
| FR-DEP-02 | CI runs lint, types, unit, integration and security checks, and builds images | L1 | 1 | A failing gate blocks merging |
| FR-DEP-03 | Helm deploys the platform to Kubernetes with health checks, smoke tests and rollback | L1 | 3 | A bad release rolls back automatically |
| FR-DEP-04 | Terraform creates the cloud test environment and removes it completely | L2 | 4 | `destroy` leaves no billable resource |
| FR-DEP-05 | Backup and restore of database and object storage | L2 | 8 | A restore drill meets the recovery targets |

### Cross-cutting: security

| ID | Requirement | Level | Gen | Acceptance criterion |
|---|---|---|---|---|
| FR-SEC-01 | All traffic between NEXUS services and agents is encrypted and authenticated | L1 | 3 | An agent without a valid certificate is refused |
| FR-SEC-02 | User secrets are encrypted at rest and delivered only to the job that needs them | L1 | 3 | Secrets appear in no log, event or API response |
| FR-SEC-03 | Workloads run without root, privileges, host access or Kubernetes credentials | L1 | 3 | The escape test set fails to break out |
| FR-SEC-04 | Workload network access is denied by default | L1 | 3 | A job cannot reach the control plane, other tenants or cloud metadata |
| FR-SEC-05 | Images come from allowed registries, are pinned by digest and scanned | L1 | 3 | An image with a critical finding is refused by policy |
| FR-SEC-06 | API rate limits per user, key and organization | L1 | 1 | Excess requests get 429 |
| FR-SEC-07 | Platform images are signed and shipped with a software bill of materials | L2 | 8 | Deployment refuses an unsigned image |

## 4. Non-functional requirements

Targets are engineering goals. None has been measured. The measuring method for each is in the [benchmark specification](../benchmarks/benchmark-spec.md).

| ID | Category | Requirement | Gen |
|---|---|---|---|
| NFR-PER-01 | Performance | API reads: P95 ≤ 200 ms, P99 ≤ 500 ms at 100 requests/s on the reference machine | 8 |
| NFR-PER-02 | Performance | Job submission: P95 ≤ 300 ms at 20 submissions/s | 8 |
| NFR-PER-03 | Performance | Scheduling decision: P95 ≤ 100 ms per job with 20 nodes, 80 GPUs and 1,000 queued jobs | 6 |
| NFR-PER-04 | Performance | Placement compute time grows no worse than linearly with nodes, up to 1,000 simulated nodes | 6 |
| NFR-PER-05 | Performance | A live update reaches the console within 2 s (P95) | 8 |
| NFR-PER-06 | Performance | Agent uses ≤ 1% of one CPU core and ≤ 150 MiB on average | 3 |
| NFR-REL-01 | Reliability | No accepted job is lost in any chaos scenario | 5 |
| NFR-REL-02 | Reliability | Zero double allocations in any test | 2 |
| NFR-REL-03 | Reliability | Node loss is detected in ≤ 45 s with default settings | 5 |
| NFR-REL-04 | Reliability | Recovery to the first new training step in ≤ 5 min when capacity is free and the image is cached | 5 |
| NFR-REL-05 | Reliability | Lost progress ≤ one checkpoint interval plus one upload | 5 |
| NFR-REL-06 | Reliability | Scheduler takes over within 30 s after a leader failure | 2 |
| NFR-REL-07 | Reliability | Disaster recovery: at most 15 min of data lost, restored within 60 min | 8 |
| NFR-AVL-01 | Availability | The API tolerates the loss of one replica without failed requests other than those in flight | 8 |
| NFR-SCL-01 | Scalability | Reference cluster with 1,000 concurrent queued jobs and 100 running jobs | 6 |
| NFR-SEC-01 | Security | No open critical finding, and no high finding older than 14 days, from Trivy and Semgrep | 8 |
| NFR-SEC-02 | Security | Every tenant table has row-level security, checked automatically | 1 |
| NFR-MNT-01 | Maintainability | Line coverage ≥ 80% overall; branch coverage ≥ 95% in scheduling, allocation and state machine | 2 |
| NFR-MNT-02 | Maintainability | Module boundaries are checked in CI | 1 |
| NFR-MNT-03 | Maintainability | Database migrations are backwards compatible for one release | 3 |
| NFR-POR-01 | Portability | The control plane runs on the reference laptop within 6 GiB | 1 |
| NFR-USA-01 | Usability | The console meets WCAG 2.2 AA for contrast, keyboard use and labels | 8 |
| NFR-REP-01 | Reproducibility | Every published benchmark can be rerun from one command and a recorded seed | 6 |

## 5. Main use cases

| ID | Actor | Flow | Alternatives |
|---|---|---|---|
| UC-01 | ML Engineer | Submits a training job → validated → queued → placed → runs → views metrics → model registered | Invalid specification; quota exceeded; no compatible hardware exists |
| UC-02 | ML Engineer | Asks why a job is waiting → sees the reason per node and its position | — |
| UC-03 | Super Admin | Creates a bootstrap token → starts an agent → node appears with its GPUs | Token reused; identity already active |
| UC-04 | Platform | Worker dies → node LOST → job RECOVERING → new placement → resumes from checkpoint | No checkpoint; no capacity; retry budget used up |
| UC-05 | Team Manager | Cancels a running job → containers stop → GPUs are free | Node unreachable: GPUs stay reserved until the node is fenced |
| UC-06 | Organization Admin | Invites a user, sets team quota | Limit above the organization's limit is refused |
| UC-07 | Super Admin | Compares two scheduling policies on the same trace and activates one | New policy is worse: result kept, policy not activated |
| UC-08 | ML Engineer | Requests a memory estimate → accepts or changes it → submits | No model active: analytic estimate, labelled as such |
| UC-09 | Super Admin | Drains a node for maintenance | Job that cannot be checkpointed: waits or is forced, by choice |
| UC-10 | Organization Admin | Reviews cost by team and sets a budget | Stop threshold reached |

## 6. External interfaces

| Interface | Document |
|---|---|
| REST and WebSocket | [openapi.yaml](../api/openapi.yaml), [API guide](../api/api-guide.md) |
| Worker gRPC | [worker.proto](../api/worker.proto) |
| Events | [Event catalogue](../api/events.md) |
| Kubernetes custom resource | [LLD, section 7](../architecture/LLD.md#7-execution-operator) |

## 7. Constraints

These were checked on the development machine on 2026-12-24.

| Constraint | Consequence |
|---|---|
| One NVIDIA RTX A2000 Laptop GPU with 4 GB | Real training uses small models. Multi-GPU results require rented hardware. |
| Windows 11, Docker Desktop on WSL2 | GPU memory, utilization, temperature and power can be queried in a container. Usage per process, ECC and Xid errors cannot. GPU allocations larger than the card do not fail but move to RAM, so the SDK must set a limit. DCGM is therefore validated only on native Linux. Details: [spike results](../architecture/spike-results.md). |
| Docker has 15.2 GiB; other projects' containers were using about 9.8 GiB | NEXUS needs its own memory profiles, and other stacks must be stopped for full tests |
| Ports 3000, 5432, 6379, 8000 and 8080 are used by other projects | NEXUS uses the 41000–41999 range |
| NCCL needs exclusive use of a GPU per process | Two ranks on the one local GPU cannot validate NCCL. Gloo is used locally for correctness only. |

## 8. Assumptions and dependencies

1. A Linux environment with at least two GPUs is available for about three validation sessions (generations 4, 5 and 6).
2. Public workload traces are used only after their licence has been read and recorded.
3. Clocks on nodes are synchronized; correctness never depends on it.

## 9. Out of scope

GPU drivers, CUDA, a new deep learning framework, a replacement for Kubernetes, a cloud provider, sharing one GPU between jobs (MIG or time slicing), serving models as permanent online endpoints, elastic change of world size within an attempt, multi-region operation, payment processing.

Batch inference is in scope. Always-on serving is not, because it needs a different lifecycle and a different scheduling model.

## 10. Open decisions

Each has a default, so work is not blocked.

| ID | Question | Default used in these documents | Needed before |
|---|---|---|---|
| OD-1 | Which provider and budget for multi-GPU tests? | A Linux virtual machine with two GPUs, rented by the hour | Gen 4 exit |
| OD-2 | Is SeaweedFS accepted in place of MinIO? | Yes ([ADR-0009](../architecture/adr/ADR-0009-s3-compatible-storage.md)) | Gen 4 |
| OD-3 | Will the repository be public? | Yes, as a portfolio. Decide the licence before publishing. | First push |
| OD-4 | One developer or a team? | One. The backlog marks parallel work in case that changes. | Gen 1 |
| OD-5 | Is there a fixed deadline? | None. If there is one, cut from L3 first, then L2, never L1. | Gen 1 |
