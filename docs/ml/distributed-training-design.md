# NEXUS Distributed Training Design

PyTorch and NCCL do the computing. NEXUS provides resources, starts all processes with the right configuration, watches them, and recovers them.

## 1. Division of work

| NEXUS | PyTorch, NCCL |
|---|---|
| Place the whole gang | Copy, split or pipeline the model |
| Set ranks, addresses, backend, interface | Form the process group |
| Give data and checkpoint paths | Average gradients |
| Detect failure and stalls | Report errors, abort collectives |
| Restart from a consistent checkpoint | Load state |

## 2. Start

One pod per node runs:

```text
torchrun --nnodes=$NODES --nproc-per-node=$GPUS --node-rank=$NODE_RANK \
  --rdzv-backend=c10d --rdzv-endpoint=$HEAD:29500 --rdzv-id=$ATTEMPT_ID \
  --max-restarts=0 train.py
```

- `$HEAD` is the stable name of node rank 0 within the job's own namespace.
- `rdzv-id` is the attempt ID, so processes from an old attempt cannot join.
- `max-restarts=0`: NEXUS alone decides about restarts ([ADR-0014](../architecture/adr/ADR-0014-restart-not-elastic.md)).
- `torchrun` sets `RANK`, `LOCAL_RANK` and `WORLD_SIZE`.

| Setting | Value |
|---|---|
| Backend | `nccl` with GPUs, `gloo` without |
| `NCCL_SOCKET_IFNAME` | Chosen from the agent's network report |
| `NCCL_DEBUG` | `WARN`; `INFO` for a retry after a communication failure |
| Process group timeout | 10 min (start), 5 min (training) |
| Shared memory | `/dev/shm` as a memory volume, counted in the job's RAM |
| Network | Only pods of the same attempt can reach each other |

## 3. Data parallelism (DDP)

Each rank holds a full copy and processes different data. After the backward pass, gradients are averaged:

$$g=\frac1p\sum_{r=1}^{p}g_r$$

If every rank has the same number of samples and the loss is a mean, this equals the gradient of the combined batch. All ranks then apply the same update and stay identical.

**Details that often go wrong, all handled in the reference code:**

- `DistributedSampler.set_epoch(epoch)` must be called, or every epoch uses the same order.
- Unequal last batches break the equality above. Use `drop_last=True` for training.
- Batch normalization uses local statistics, so W2 on *p* GPUs does not equal one GPU with a *p*-times larger batch. The correctness test uses a model without batch normalization; W2 uses `SyncBatchNorm` when compared.
- The combined batch is *p* × the local batch. The learning rate rule is recorded with the run. Runs with different *p* are compared by accuracy reached, not by step.
- Validation must combine sums and counts from all ranks, not averages.

## 4. Proof that gradients are synchronized

| Check | Method | Tolerance |
|---|---|---|
| Equal to one process | 2 and 4 ranks (Gloo, CPU, 64-bit, no dropout or batch norm) against one process with the full batch | relative 1e-10 |
| Same on GPU | NCCL, 32-bit, on T4 | relative 1e-5 |
| Ranks identical | Compare a hash of all parameters across ranks every 100 steps in test mode | exact |
| Data complete | Union of sample indices of all ranks equals the epoch, no duplicates | exact |
| Test is meaningful | Switch synchronization off with `no_sync()`; the checks above must fail | — |

The last row matters: a test that cannot fail proves nothing.

## 5. Other strategies

| Strategy | Idea | Use when | Cost | Example in NEXUS |
|---|---|---|---|---|
| Model parallel | Layers on different GPUs | Model does not fit one GPU | One GPU works while others wait | W4 on 2 GPUs, manual split |
| FSDP | Parameters, gradients and optimizer state split across ranks, gathered per layer | Same, with better use of GPUs | More communication | W4, full shard, compared with DDP |
| Pipeline | Stages work on different microbatches at once | Deep models | Idle "bubble" at start and end | W4 with 2 stages |
| Tensor parallel | Single matrices split | Very wide layers, fast links | All-reduce in each layer | Study and small matrix example |

**Pipeline bubble.** With *s* stages and *m* microbatches, the idle share is $\frac{s-1}{m+s-1}$. For 2 stages and 4 microbatches it is 20%; for 16 microbatches, 5.9%.

**FSDP memory.** For *P* parameters with Adam in 32-bit, DDP needs 16*P* bytes per GPU. FSDP needs about 16*P*/*p* plus the largest gathered layers. Activations do not shrink. Both are measured in experiment B-06.

**Tensor parallel example.** For $Y=XW$ with $W=[W_1\ W_2]$ split by columns, each GPU computes $XW_i$ and results are concatenated. Split by rows, $X$ is split as well, and partial results are summed by all-reduce.

## 6. Checkpoints

| Strategy | Content | Files |
|---|---|---|
| Single, DDP | Model and optimizer from rank 0 (all ranks are equal); random state and data position from **each** rank | 1 + *p* |
| FSDP, pipeline, model parallel | Shards from every rank with `torch.distributed.checkpoint` | ≥ *p* + metadata |

**Consistency.** Checkpoints are saved between two steps, after the optimizer update, when no collective is running. All ranks derive "save now" from the step number. For time-based and on-request checkpoints, rank 0 broadcasts the decision. The commit protocol in the [LLD](../architecture/LLD.md#10-checkpoint-commit) refuses a set with mixed steps.

**Complete state:** model, optimizer, learning-rate schedule, gradient scaler, epoch, step, sampler position, random states (Python, NumPy, PyTorch CPU and CUDA) per rank, world size, format version.

**Resume test.** Train 200 steps without interruption. Separately, train 100, save, stop the process, restore and train 100 more. On the same hardware with deterministic settings, losses and parameters must match exactly on CPU, and within relative 1e-6 on GPU. The test is repeated with one part of the state left out each time, and must then fail.

**World size** must stay the same for exact resumption. Restoring with a different size is possible for weights and optimizer, but is marked as "not exact".

### Interval

Saving often costs time; saving rarely loses progress. Young's approximation gives the best interval $\tau\approx\sqrt{2\,C\,MTBF}$, where *C* is the time training is blocked by a checkpoint. With *C* = 20 s and one failure per day, $\tau\approx$ 31 minutes. The default is 10 minutes, which limits lost work at small cost. The console shows the value based on measured *C*.

## 7. Failure of a rank

1. A process ends or its node is lost. Other ranks block in all-reduce, or fail with an error.
2. The operator sees the pod fail (seconds), or the control plane sees the node LOST (≤ 45 s). A rank that hangs without failing is found by stall detection: no step within max(5 min, 10 × median step time).
3. All ranks are stopped. A partial gang is useless.
4. The cause is the *first* failure in time. Later errors ("connection reset by peer") are consequences and are shown as such.
5. Recovery follows the HLD, section 4.2.

## 8. Performance measures

Throughput; scaling efficiency $E_p=\frac{T_p}{p\cdot T_1}$, where *T* is samples per second at equal local batch size; share of step time for data, computation, synchronization; slowest rank against median.

## 9. What can be shown where

| Claim | T1, T2 (Gloo, CPU) | T3 (one GPU) | T4 (several GPUs) |
|---|---|---|---|
| Start, ranks, rendezvous | Yes | Yes | Yes |
| Gradient mathematics | Yes | Yes | Yes |
| Recovery logic | Yes | Yes | Yes |
| NCCL works | No | No: it needs one GPU per process | Yes |
| Speed-up through more GPUs | No | No | Yes |
| FSDP memory reduction | Logic only | No | Yes |

**Generation 4 is complete only when W2 has run with DDP and NCCL on two physical GPUs through NEXUS.** Until then, the README says "validated with Gloo on CPU".

## 10. T4 sessions

Prepare everything at T2 first, so that rented time is used for measurement. Images are pushed, scripts tested, and a checklist is ready.

| Session | Generation | Hardware | Goals |
|---|---|---|---|
| 1 | 4 | 1 machine, 2 GPUs | GPU Operator, DCGM, DDP with NCCL, gradient checks, scaling, memory profiling |
| 2 | 5 | 1 machine, 2 GPUs | Kill a rank, kill the node agent, recover, measure |
| 3 | 6 | 2 machines, 2 GPUs each | Multi-node DDP, FSDP, model and pipeline parallel, exact GPU binding, network-aware placement |

After each session: export results, run `terraform destroy`, and check the provider's console for remaining resources. A budget alert at the provider is set before the first session.
