# NEXUS Failure Analysis and Recovery

## 1. Principles

1. **Safe before fast.** If it is not known whether a container still runs, its GPUs stay reserved.
2. **Every wait has a limit.** Every state has a timer that ends it.
3. **Every action can be repeated.** After a restart, a component continues by reading the database.
4. **The first cause is reported,** not the consequences.

## 2. Overview

| ID | Failure | Detected by | Time | Automatic response | Work lost |
|---|---|---|---|---|---|
| F-01 | Worker node lost | Heartbeat | ≤ 45 s | Recover its jobs elsewhere | Since last checkpoint |
| F-02 | Network partition | Heartbeat, stream | 15–45 s | Buffer, then as F-01 | None if short |
| F-03 | GPU fault | NVML, exit cause | ≤ 10 s | Exclude GPU, recover the job | Since last checkpoint |
| F-04 | GPU memory exhausted | SDK, exit cause | At once | Fail with advice; no blind retry | The attempt |
| F-05 | Training stalled | No step | ≤ 5 min or 10 steps | Alert; restart if configured | Since last checkpoint |
| F-06 | Checkpoint upload interrupted | Missing commit | 15 min | Mark ABANDONED, keep the previous one | None |
| F-07 | PostgreSQL unavailable | Connection | Seconds | Refuse changes, containers continue | None that was confirmed |
| F-08 | Kafka unavailable | Outbox age | 60 s | Events wait in the outbox | None |
| F-09 | Redis unavailable | Connection | Seconds | Reduced service | None |
| F-10 | Scheduler crash | Lock released | ≤ 30 s | Standby takes over | None |
| F-11 | Ledger and cluster differ | Reconciliation | ≤ 30 s | Correct in the safe direction | — |
| F-12 | Queue overload | Depth, age | Seconds | Backpressure | None |
| F-13 | Kubernetes API unavailable | Operator | Seconds | No new starts; running pods continue | None |
| F-14 | Object storage unavailable | Upload errors | Seconds | Training continues; retries; alert | Risk grows |
| F-15 | Partial gang start | Start limit | ≤ 10 min | Release all, queue again | None |
| F-16 | Mass loss of heartbeats | Share of nodes | ≤ 60 s | Suspend LOST transitions, alert | None |
| F-17 | Faulty predictor | Coverage, error | Next check | Return to baseline | None |
| F-18 | Disk full on a node | Agent | ≤ 10 s | No new jobs; clean the image cache | Affected job |

## 3. Runbooks

### F-01 Worker node lost

**Signs:** alert WorkerUnavailable, incident with list of jobs. **Automatic:** jobs become RECOVERING, healthy ranks are stopped, the last checkpoint is chosen, and a new attempt is queued. **Check:** is the machine reachable? Do the jobs have new attempts? If they are waiting, is there capacity? **Return of the node:** the agent stops old containers first; then the node becomes READY. **If it does not return:** remove the node, which revokes its certificate.

### F-02 Network partition

The node lives, but the control plane cannot see it. Training on one node may continue to run there. After 45 s the job restarts elsewhere, so two copies may exist for some time. **Why this is safe:** the old copy has an old fencing token and cannot publish checkpoints or status, and its storage prefix is separate. **Cost:** double computation until the node returns. Workloads that write to external systems need their own protection; this is stated in the user documentation.

### F-03 GPU fault

**Automatic:** GPU UNHEALTHY, excluded; the job recovers if it fails. **Check:** driver log on the node, temperature, ECC. **Then:** drain the node, reset or replace the GPU, run `gpu:check`, set it to healthy.

### F-04 GPU memory exhausted

Usually caused by the job. **Advice to the user:** the measured peak and the recommended memory; smaller batch, mixed precision, gradient checkpointing, FSDP. **Check for platform causes:** is another process using this GPU? That would be F-11.

### F-05 Training stalled

**Possible causes:** hanging collective, blocked data loader, endless loop, slow storage. **Check:** last step of each rank. If one rank is behind, see that node. **Action:** restart from the checkpoint. If it stalls at the same step again, the fault is in the job.

### F-06 Checkpoint upload interrupted

**Automatic:** the row stays UPLOADING, becomes ABANDONED after 15 minutes, and its files are removed after 24 hours. **Check:** storage reachable and not full? Has the size grown? **Risk:** the last checkpoint becomes older; the alert states its age.

### F-07 PostgreSQL unavailable

**Effect:** the API answers 503 for changes; nothing is confirmed that is not stored. Running containers continue; agents and SDK buffer. **After return:** components reconnect, reconciliation runs, liveness timers restart from the moment of return so that nodes are not wrongly declared LOST. **If data is damaged:** restore according to the deployment guide, section 8.

### F-08 Kafka unavailable

**Effect:** notifications and secondary functions are late. Submission, scheduling and execution continue. **After return:** the outbox is sent in order. **Watch:** size of `outbox_events`. **Kafka data lost:** the outbox keeps published events for 7 days and can send them again.

### F-09 Redis unavailable

**Effect:** live updates stop, and the console polls; per-process rate limits apply; login is refused after a few attempts per process. No data has to be restored.

### F-10 Scheduler crash

**Automatic:** the database releases the lock when the connection ends, and the standby starts from a new snapshot. An interrupted transaction was rolled back. **If no leader appears:** look for a hanging session holding the lock in `pg_locks`; end it.

### F-11 Ledger and cluster differ

**A container without allocation:** it is stopped, and the incident is critical, because a GPU may have been used twice. **An allocation without container:** recovery. **Repeated:** stop scheduling on this node and look at operator logs.

### F-12 Queue overload

**Automatic:** 429 with a retry time. **Check:** is one tenant responsible? Is capacity missing, or can jobs not fit? The reason codes of waiting jobs show this. **Actions:** scale up, adjust quota, pause a queue.

### F-16 Mass loss of heartbeats

Likely a fault of the control plane or network, not of 20 machines. Transitions to LOST are suspended if at least three nodes, and more than half of all, fell silent within one minute. After the cause is removed, nodes return by themselves. An administrator can declare nodes LOST by hand if they are really gone.

## 4. Crash points

For each step, what happens if the process stops immediately afterwards:

| After | State in the database | Continues by |
|---|---|---|
| Job stored | SUBMITTED | Validation timer |
| Allocation committed | SCHEDULED, lease | Execution consumer, or lease end |
| NexusJob created, state not updated | SCHEDULED | The same name is found; the state is updated |
| Pods started | ALLOCATING | Reconciliation reads the status |
| Pods finished | RUNNING | Reconciliation reads the status |
| Shards uploaded | UPLOADING | SDK repeats the commit, or ABANDONED |
| Stop ordered | RELEASING | Reconciliation waits for `Stopped` |
| Event sent, not marked | Unpublished | Sent again; consumers skip it |

Each row is a test: the process is stopped at that exact point by a fault hook that exists only in test builds.

## 5. Recovery measures

$$T_{recovery}=T_{detect}+T_{stop}+T_{schedule}+T_{start}+T_{restore}+T_{first\ step}$$

| Part | Budget |
|---|---|
| Detection | 45 s |
| Stopping the other ranks | 60 s |
| Scheduling | 10 s |
| Container start, image cached | 45 s |
| Restore | 90 s |
| First new step | 30 s |
| **Total** | **280 s, below the target of 300 s** |

Each part is measured on its own, so the slowest is visible. Lost progress is the difference between the last step reported and the step restored.

## 6. After an incident

A critical incident gets a short report: timeline, cause, effect, what helped, what is changed. It is stored in `docs/reliability/incidents/`. Every newly found failure gets an entry here and a test.
