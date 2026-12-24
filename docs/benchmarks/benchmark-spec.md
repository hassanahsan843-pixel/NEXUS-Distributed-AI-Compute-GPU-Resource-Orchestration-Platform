# NEXUS Benchmark Specification

> **No NEXUS benchmark has been run yet.** This document defines how they are done, so that the method is fixed before any result is known. Results go into copies of the [report template](report-template.md).

## 1. Rules

1. **Question first.** Hypothesis, measure, and decision rule are written before the run.
2. **Same conditions.** All variants use the same traces, seeds and hardware, in random order.
3. **Repeat.** At least 30 seeds in simulation; at least 5 runs on real systems, after a warm-up that is not counted.
4. **Show uncertainty.** Differences are calculated per seed (paired) and reported with a 95% bootstrap confidence interval. An improvement is claimed only if the interval excludes zero **and** the effect is at least 5%.
5. **Several comparisons.** With more than one variant, use the Holm correction.
6. **Name the tier.** Simulated results are never presented as GPU results.
7. **Publish all.** Also unfavourable and undecided results.
8. **Reproducible.** One command; recorded are commit, configuration, seed, versions, hardware and raw data.
9. **Quiet machine.** Other projects' containers are stopped before timing measurements, by the user. The report lists what was running.

## 2. Measures

| Measure | Definition |
|---|---|
| GPU allocation rate | Allocated GPU-seconds ÷ available GPU-seconds |
| GPU utilization | Average of NVML or DCGM utilization over allocated GPUs. T3 and T4 only; a simulator cannot measure it |
| Waiting time | From first QUEUED to first RUNNING; median, P95, P99 |
| Completion time | From submission to end |
| Bounded slowdown | (wait + run) ÷ max(run, 60 s) |
| Throughput | Finished jobs, and finished GPU-hours, per hour |
| Fragmentation, J | [Scheduling design](../scheduling/scheduling-design.md), sections 3 and 9 |
| Fairness | Largest deviation from the target share; Jain's index |
| Decision latency | From start of the evaluation of a job to its decision; and separately until commit |
| Recovery time | [Failure analysis](../reliability/failure-analysis.md), section 5, by part |
| Cost per workload | Cost model with a fixed example price list |

Allocation rate and utilization are different things. The blueprint's "GPU utilization" is reported as allocation rate in simulation and as both on real hardware.

## 3. Experiments

### B-01 Scheduling policies (T0)

**Question:** does the NEXUS policy improve on FIFO and on the best simple policy? **Variants:** all eleven policies, and NEXUS with single features switched off (no fragmentation term, no backfilling, no fair share, no locality, no network term), which shows what each contributes. **Traces:** six groups of the scheduling design, at 50%, 80%, 100% and 120% load. **Clusters:** reference, and mixed GPU sizes. **Main measure:** J, then waiting time P95 and allocation rate. **Rule:** weights are tuned on training traces and frozen before the test traces are opened.

At 50% load, hardly any policy waits, so no difference is expected there.

### B-02 Allocation (T1)

Transactions per second and conflicts with 1 to 64 connections on 8 to 80 GPUs. **Must hold:** no double allocation, no drift.

### B-03 Decision latency (T0, T1)

Nodes 20, 100, 500, 1,000; queue 100, 1,000, 5,000; library alone and with database. Report P50, P95, P99 and the growth rate. **Target:** NFR-PER-03, NFR-PER-04.

### B-04 API (T1)

k6: reads at 100 per second for 5 minutes; submissions at 20 per second for 5 minutes; steps up to the breaking point; 200 WebSocket clients. The load generator runs on the same machine, which is stated as a limitation.

### B-05 DDP scaling (T4)

W2 and W3 with 1, 2 and 4 GPUs, on one and two machines, at equal local batch size (weak scaling) and equal total batch size (strong scaling). Samples per second, efficiency, share of synchronization, utilization.

### B-06 Strategies (T4)

W4 with DDP, FSDP, model parallel and pipeline: peak memory per GPU, throughput, largest model that fits.

### B-07 Recovery (T2, T4)

20 failures at random times for each kind: process, node, network. Time by part, lost steps, success rate. Comparison without checkpoints.

### B-08 ML-assisted scheduling (T0, with REAL and PROFILED data)

Four variants from the [ML design](../ml/ml-design.md), section 13. Out-of-memory failures, stranded memory, waiting time, J.

### B-09 Checkpoint cost (T3, T4)

Step time without, with synchronous and with asynchronous checkpoints, at three intervals and two model sizes.

### B-10 Autoscaling (T0)

Fixed size, reactive, and with forecast, under bursts and daily patterns. Waiting time against node-hours.

### B-11 Resource use (T1, T2)

Memory and CPU of every NEXUS component, idle and under load.

## 4. Publication (blueprint Part 21)

| Category | Measure | Experiment |
|---|---|---|
| Scheduling | Decision latency | B-03 |
| Performance | Job throughput | B-01, B-04 |
| Resource efficiency | Allocation rate, GPU utilization | B-01, B-05 |
| Reliability | Recovery time | B-07 |
| ML | Prediction error | B-08 |
| Training | Samples per second | B-05 |
| API | P95, P99 | B-04 |
| Scalability | Behaviour as load grows | B-03, B-04 |
| Cost | Cost per workload | B-01, B-10 |
| Correctness | Allocation conflicts, lost jobs | B-02, chaos tests |
