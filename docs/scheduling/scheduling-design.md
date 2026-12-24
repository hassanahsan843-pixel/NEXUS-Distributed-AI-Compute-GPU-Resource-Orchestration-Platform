# NEXUS Scheduling Design

The scheduler answers two separate questions: **which job is next** (ordering) and **where it runs** (placement). Keeping them apart makes each one testable and lets policies be combined.

All logic here is in the pure library `nexus_sched`: snapshot in, decision out, no I/O, no clock, no hidden randomness. The live scheduler, simulator and autoscaler use the same code.

## 1. Model

A cluster is a set of nodes *n*, each with free CPU, free memory and a set of free, healthy GPUs. A job *j* asks for *k* nodes and, per node, CPU, memory and *g* GPUs with minimum memory and optionally a model. GPUs are whole ([ADR-0008](../architecture/adr/ADR-0008-whole-gpu-allocation.md)).

"Free" always means *allocatable minus allocated in the ledger*. Measured utilization is never part of it.

## 2. Placement step 1: hard constraints

A node is eligible only if every rule holds. The first failed rule per category is recorded for the explanation.

| # | Rule | Refusal code |
|---|---|---|
| H1 | Node READY, not cordoned, heartbeat recent | `NODE_UNAVAILABLE` |
| H2 | Pool is shared or belongs to the job's organization | `POOL_RESTRICTED` |
| H3 | CPU requested ≤ CPU free | `CPU` |
| H4 | Memory requested ≤ memory free | `MEMORY` |
| H5 | Enough free, healthy GPUs that also satisfy H6 and H7 | `GPU_COUNT` |
| H6 | GPU model is accepted by the job | `GPU_MODEL` |
| H7 | GPU memory ≥ requested minimum | `GPU_MEMORY` |
| H8 | All GPUs of a gang are of the same model, unless the job allows a mix | `GPU_MIXED` |
| H9 | Required affinity and anti-affinity | `AFFINITY` |
| H10 | Node is not being avoided after a recent start failure of this job | `BACKOFF` |
| H11 | Capacity is not reserved for someone else during the job's run | `RESERVED` |
| H12 | Free scratch disk above the minimum | `DISK` |

Organization, team and queue quotas are checked once per job before placement, and again in the transaction.

## 3. Placement step 2: score

$$S(n,j)=w_1C+w_2M+w_3G+w_4D-w_5F$$

All terms are normalized, so weights can be compared.

| Term | Definition | Range |
|---|---|---|
| C | $1-\dfrac{cpu_{free}-cpu_{req}}{cpu_{total}}$: how closely CPU fits | 0–1 |
| M | The same for memory | 0–1 |
| G | $\tfrac12\left(1-\dfrac{g_{free}-g_{req}}{g_{total}}\right)+\tfrac12\dfrac{mem_{req}}{mem_{gpu}}$: fit by count, and avoidance of oversized GPUs. If no GPU memory is given, the second half is 0.5. Jobs without GPUs: G = 1 on nodes without GPUs, else 0 | 0–1 |
| D | Share of the dataset's bytes already on the node | 0–1 |
| F | $Frag(n\ \text{after}) - Frag(n\ \text{before})$. Negative values are a benefit | −1–1 |

Default weights: $w=(0.15,\ 0.15,\ 0.35,\ 0.15,\ 0.20)$. They are a starting point, to be tuned by experiment (section 9).

Generation 6 adds three terms, each 0 until its feature is on: topology $+w_6T$, preferred affinity $+w_7A$, network distance $-w_8N$.

Ties are broken by the higher D, then by node ID, so results are repeatable.

### Fragmentation

A free GPU is wasted if the node cannot give it to a typical job, because it is too few, or because CPU or memory has run out. Given job classes *c* with probability $p_c$, needing $g_c$ GPUs with matching CPU and memory:

$$Frag(n)=\frac{1}{G_n}\sum_c p_c\,\bigl(g_{free}-g_c\cdot k_c(n)\bigr)$$

where $k_c(n)$ is the number of class-*c* jobs that still fit on the node. Cluster fragmentation is the average weighted by GPU count. The class mix is estimated from the last 14 days, with this default: 1 GPU 50%, 2 GPUs 30%, 4 GPUs 15%, 8 GPUs 5%, each with 4 cores and 16 GB per GPU.

### Worked example

The blueprint's job: 8 cores, 32 GB, 2 GPUs, 16 GB of memory per GPU. "Free / total" per node:

| Node | CPU | RAM (GB) | GPUs | GPU memory | Dataset |
|---|---|---|---|---|---|
| A | 16 / 32 | 64 / 128 | 2 / 4 | 24 | 0% |
| B | 48 / 64 | 200 / 256 | 8 / 8 | 80 | 100% |
| C | 8 / 32 | 40 / 128 | 3 / 4 | 24 | 50% |
| D | 32 / 32 | 128 / 128 | 4 / 4 | 8 | 100% |
| E | 4 / 16 | 48 / 64 | 4 / 4 | 24 | 100% |

D is refused by H7 and E by H3, although both have the most free GPUs and the data. The others:

| Node | C | M | G | D | Frag before → after | F | **S** |
|---|---|---|---|---|---|---|---|
| A | 0.7500 | 0.7500 | 0.8333 | 0 | 0.100 → 0.000 | −0.100 | **0.5367** |
| B | 0.3750 | 0.3438 | 0.2250 | 1 | 0.000 → 0.075 | +0.075 | **0.3216** |
| C | 1.0000 | 0.9375 | 0.7083 | 0.5 | 0.350 → 0.250 | −0.100 | **0.6335** |

C wins. The large GPUs of B are kept for jobs that need them, even though the data is there. Note what the greedy score does not see: on C, one GPU remains with no CPU left to use it, while A would have been filled exactly. The tuned policy has to handle such cases, which is why weights are judged by simulation and not by single examples. This table is a test fixture.

## 4. Ordering

### Priority with aging

$$P_{eff}=\min\bigl(P_{base}+a\cdot t_{wait},\ 399\bigr)\quad\text{for all classes below CRITICAL}$$

Base values: LOW 100, NORMAL 200, HIGH 300, CRITICAL 400 (fixed). Aging rate *a* = 2 points per minute. Equal values are ordered by submission time.

**Starvation bound.** A LOW job reaches 399 after 299 / *a* ≈ 150 minutes. From then on no job below CRITICAL that was submitted later can pass it: it can at most reach the same value, and then the earlier submission wins. So only jobs that were already waiting, a finite number, can still be ahead. CRITICAL is limited by a queue ceiling that only a Super Admin can raise, and by quota. This bound is on *position*. Actual start also needs resources, which section 6 guarantees through reservations.

### Fair share (generation 6)

For each organization *i* with weight $\omega_i$, the dominant share is the largest of its shares of GPU, CPU and memory:

$$s_i=\frac{1}{\omega_i}\max\left(\frac{gpu_i}{GPU},\frac{cpu_i}{CPU},\frac{mem_i}{MEM}\right)$$

The organization with the lowest $s_i$ is next, then the team and queue within it by the same rule, then $P_{eff}$. Past use counts with a half-life of 24 hours, so a team that was idle gets a temporary advantage. Priority therefore works only within an organization: marking everything HIGH gives no advantage over others.

*Example* on the reference cluster (80 GPUs, 500 cores): A has weight 2 and uses 20 GPUs and 100 cores, so $s_A = 0.25/2 = 0.125$. B has weight 1 and uses 10 GPUs and 150 cores, so $s_B = 0.30$ (CPU is dominant). A is next, although it holds more GPUs.

### Deadline (generation 6, research)

Slack = deadline − now − expected duration. Jobs with slack below a threshold get a bonus of up to 80 points, limited by the same maximum of 399. An unreachable deadline is reported at submission and gives no bonus.

## 5. Policies

| Policy | Order | Node choice | Gen |
|---|---|---|---|
| FIFO | Submission time, strictly; the head blocks | First fit | 2 |
| Priority | $P_{eff}$ | First fit | 2 |
| Round robin | One job per queue in turn | First fit | 2 |
| First fit | $P_{eff}$ | First eligible node by ID | 2 |
| Best fit | $P_{eff}$ | Fewest GPUs left, then least CPU left | 2 |
| Bin packing | Large jobs first within equal priority (first-fit decreasing) | Fullest eligible node | 2 |
| Least loaded | $P_{eff}$ | Lowest allocated share; spreads load | 2 |
| Backfilling | $P_{eff}$ with reservation | As combined | 6 |
| Fair share | Dominant share | As combined | 6 |
| Gang | — | All *k* nodes or none | 6 |
| **NEXUS** | Fair share + aging | Score S with all terms, backfilling, gang | 2 (score), 6 (all) |

FIFO is the baseline for every comparison. From generation 2, all policies except FIFO try later jobs when the first does not fit. This removes head-of-line blocking, but large jobs could wait forever; hence reservations.

## 6. Reservation and backfilling

1. The first job that does not fit gets a **reservation**. Running jobs are sorted by latest end time (start + timeout), and capacity is released on paper until the job fits. This is the shadow time $t_s$, on specific nodes.
2. A later job may start now only if it (a) ends before $t_s$ by its own time limit, or (b) uses nothing the reservation needs.
3. Reservations are recalculated each cycle. When jobs end early, $t_s$ moves earlier.

*Example.* Two nodes with 4 GPUs. Node 1 is occupied until 14:00; node 2 has 2 free GPUs, and its other job ends at 12:00. Job X needs 4 GPUs on one node, so $t_s$ = 12:00 on node 2. At 11:00, job Y (2 GPUs, limit 45 min) may start on node 2. Job Z (2 GPUs, limit 90 min) may not.

**Until generation 6**, a simpler rule protects large jobs: when a job has been passed for more than 30 minutes, the scheduler stops placing others on the nodes with the best chance of fitting it.

**Predicted durations** (generation 7) may move $t_s$ for planning. The guarantee is always calculated from time limits, so a wrong prediction cannot delay the reserved job beyond the guaranteed time.

## 7. Gang scheduling

For *k* nodes: take the eligible nodes, choose the best *k* by score and distance (nodes in the same zone first), and commit all in one transaction. If fewer than *k* are eligible, nothing is reserved, so two half-placed gangs can never block each other. A gang that waits uses the reservation above.

After commit, all pods must be ready within the start limit. Otherwise the whole gang is released.

**GPU topology.** Within a node, choose the *g* free GPUs with the highest sum of link weights: NVLink 100, same PCIe switch 50, same CPU 20, across CPUs 5. $T$ is this sum divided by the best possible on that node. Exact choice needs [ADR-0005](../architecture/adr/ADR-0005-gpu-identity.md), stage two.

**Network.** $N$ = 0 for one node, 0.3 in the same rack, 0.6 in the same zone, 1 across zones. For DDP, one ring all-reduce of *S* bytes takes about $2\frac{p-1}{p}\cdot\frac{S}{B}$ plus latency. For an 11.17-million-parameter model (44.7 MB of 32-bit gradients) and 4 processes over different links:

| Link | Usable bandwidth | Time per step |
|---|---|---|
| 1 Gbit/s Ethernet | 0.125 GB/s | 536 ms |
| 10 Gbit/s Ethernet | 1.25 GB/s | 54 ms |

Placement across slow links can therefore cost more than waiting for one node.

## 8. Preemption

A job may be preempted only if it is `preemptible`, has a lower **base** class than the waiting job, has run at least 10 minutes, has been preempted fewer than 3 times, and its organization is above its fair share or the same as the waiting job's.

Choice: the smallest set of victims that makes the waiting job fit, preferring the lowest priority, then the least work lost since the last checkpoint. Then remove any victim that turns out to be unnecessary.

Procedure: mark victims → SDK saves a checkpoint (limit 120 s) → containers stop → SUSPENDED → queued automatically with original submission time. Capacity is held for the waiting job meanwhile. If the checkpoint fails, the last committed one is used.

Aging does not allow preemption. Otherwise two jobs could preempt each other in turn.

## 9. Objective and tuning

$$\min J=\alpha I+\beta F+\gamma W+\delta C$$

S decides single placements online. J judges a **whole simulated run** and is used to tune S.

| Term | Definition |
|---|---|
| I | GPU-seconds idle while an eligible job was waiting ÷ total GPU-seconds |
| F | Cluster fragmentation, averaged over time |
| W | Mean of $1-\frac{run}{run+wait}$, with a minimum run of 60 s so that tiny jobs do not dominate |
| C | Mean of N over multi-node jobs, weighted by GPU-seconds |

Default: α = 0.4, β = 0.2, γ = 0.3, δ = 0.1. They express preference and are fixed **before** the comparison.

Tuning: random search over w (200 samples) on training traces with common random seeds. The best 10 are checked on validation traces. The winner is reported once on test traces that were not used before. Constraints: no invariant broken, fair-share deviation ≤ 5 points, and P99 waiting time not more than 10% worse than FIFO's.

## 10. Simulator

The simulator processes events in virtual time: job arrival, start, end, node failure, node return. Inputs are a cluster profile, a trace, a policy and a seed. It uses the real `nexus_sched` code and a model of the ledger with the same rules.

| Trace | Source |
|---|---|
| `uniform`, `bursty`, `heavy-tail`, `large-job-mix` | Generated: Poisson or two-state arrivals, log-normal durations |
| `adversarial` | Designed for starvation, head-of-line blocking and fragmentation |
| `replay-nexus` | NEXUS's own history |
| `replay-public` | Alibaba's GPU cluster trace from 2020, once its licence is confirmed. It records fractional GPU requests, which are rounded up. This is noted in the report |

Limits, stated in each report: no contention between jobs on one node, start-up time from a fixed distribution (calibrated from generation 3), and no slowdown through the network except through C.

## 11. Bottlenecks and consolidation

| Signal over at least 5 min | Diagnosis |
|---|---|
| Data-loading time > 20% of step time, GPU utilization < 60% | Data loading |
| CPU use > 90% of the request, GPU utilization < 60% | CPU |
| GPU memory > 95% | GPU memory: at risk |
| Synchronization > 30% of step time | Network |
| None of these and GPU utilization > 85% | GPU: healthy |

Without a utilization value, the SDK's step timing is used alone and the confidence is shown as lower.

Consolidation looks for nodes whose jobs are all preemptible and would fit elsewhere, and reports the nodes that would become free. In generation 6 it only recommends. An administrator applies it.

## 12. Invariants

These are checked by property tests, by the simulator after each event, and by a check against the database after each integration test.

1. A GPU has at most one active allocation.
2. Allocated CPU, memory and GPUs never exceed the node's allocatable amount.
3. Usage never exceeds a quota, except after an administrator lowers it.
4. A gang has all of its allocations or none.
5. Every job is in exactly one state, and each non-terminal job has a next step (timer, queue or running container).
6. No allocation of a terminal job is active for longer than the release limit.
7. The same snapshot and policy give the same decision.

## 13. Reference designs

Volcano (gang scheduling, queue plugins), Kueue (quota and admission), EASY backfilling, dominant resource fairness, and fragmentation gradient descent for GPU clusters are studied for ideas. A short comparison with Kueue and Volcano belongs in the final benchmark report. NEXUS's code is its own.
