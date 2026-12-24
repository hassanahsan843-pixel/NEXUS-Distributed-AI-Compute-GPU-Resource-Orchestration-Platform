# NEXUS AI/ML Engineering Specification

There are two kinds of machine learning in NEXUS:

- **Part A: workloads.** Models that users train *through* NEXUS. NEXUS provides the infrastructure, and reference workloads prove that it works.
- **Part B: intelligence.** Models that NEXUS uses *itself* to predict memory, duration, failure and demand.

Distributed training has [its own document](distributed-training-design.md).

---

# Part A. Training workloads

## 1. Reference workloads

They are sized for the 4 GB local GPU.

| ID | Model | Data | Purpose | Tier |
|---|---|---|---|---|
| W0 | Two-layer network written in NumPy | Generated | Understand and test forward and backward passes | CPU |
| W1 | Multilayer perceptron, PyTorch | MNIST | First job through NEXUS | T2, T3 |
| W2 | ResNet-18, adapted for 32×32 images | CIFAR-10 | Main training, DDP and recovery workload | T3, T4 |
| W3 | Small transformer, about 10 million parameters | Public-domain text | Sequence length and mixed precision; memory data | T3, T4 |
| W4 | Transformer too large for one test GPU under DDP | Same | FSDP, pipeline, model parallelism | T4 |
| W5 | LoRA fine-tuning of a small open language model | Small open data set | The fine-tuning job type | T3 if it fits, else T4 |

Licences of data sets and models are recorded when they are registered.

## 2. Forward pass, loss, backward pass

W0 implements this by hand. For a batch $X$ with $N$ rows, hidden activation $f$ = ReLU and output $g$ = softmax:

$$Z_1=XW_1+b_1,\quad H=f(Z_1),\quad Z_2=HW_2+b_2,\quad \hat Y=g(Z_2)$$

Cross-entropy over the batch, with one-hot labels $Y$: $L=-\frac1N\sum_{i}\sum_{c}Y_{ic}\log\hat Y_{ic}$

The chain rule gives, from back to front:

$$\delta_2=\tfrac1N(\hat Y-Y),\qquad \frac{\partial L}{\partial W_2}=H^\top\delta_2,\qquad \frac{\partial L}{\partial b_2}=\textstyle\sum_i\delta_{2,i}$$

$$\delta_1=(\delta_2W_2^\top)\odot f'(Z_1),\qquad \frac{\partial L}{\partial W_1}=X^\top\delta_1,\qquad \frac{\partial L}{\partial b_1}=\textstyle\sum_i\delta_{1,i}$$

For regression, $L=\frac1N\sum_i(y_i-\hat y_i)^2$ with a linear output gives $\delta_2=\frac2N(\hat Y-Y)$.

**Tests.** Each gradient is compared with the numerical estimate $\frac{L(\theta+\epsilon)-L(\theta-\epsilon)}{2\epsilon}$ ($\epsilon=10^{-6}$, 64-bit, relative error below $10^{-6}$, away from the kink of ReLU) and with PyTorch autograd (below $10^{-10}$ in 64-bit). A small data set must be learned almost perfectly.

**In practice,** softmax is computed from logits by subtracting the maximum first, to prevent overflow. PyTorch's `CrossEntropyLoss` expects logits, so the model must not apply softmax itself.

## 3. Optimizers

| Optimizer | Update | Extra memory per parameter |
|---|---|---|
| SGD | $\theta\leftarrow\theta-\eta g$ | 0 |
| Momentum | $v\leftarrow\mu v+g;\ \theta\leftarrow\theta-\eta v$ | 1 value |
| Adam | $m\leftarrow\beta_1m+(1-\beta_1)g;\ v\leftarrow\beta_2v+(1-\beta_2)g^2;\ \theta\leftarrow\theta-\eta\frac{\hat m}{\sqrt{\hat v}+\epsilon}$ | 2 values |
| AdamW | As Adam, plus $\theta\leftarrow\theta-\eta\lambda\theta$ applied separately | 2 values |

$\hat m=m/(1-\beta_1^t)$ and $\hat v=v/(1-\beta_2^t)$ correct the start-up bias. With Adam, L2 regularization in the gradient is scaled by the adaptive step; AdamW's separate weight decay is not. That is why AdamW is the default for W3 to W5.

Also covered by the reference code: warm-up with cosine decay of the learning rate, and gradient clipping by total norm. With mixed precision, gradients are unscaled before clipping. All of this state belongs in a checkpoint.

## 4. What happens on the GPU

Loader processes read and prepare batches in RAM → pinned memory → asynchronous copy to the GPU → kernels are queued on a CUDA stream → forward, loss, backward, update → metrics are read back.

Three consequences for NEXUS:

- **Kernels run asynchronously.** Timing without synchronization measures only the time to queue work. The SDK uses CUDA events and synchronizes only on sampled steps (1 in 50).
- **PyTorch keeps freed memory.** NVML shows reserved memory, which is more than what tensors use. The SDK reports both `max_memory_allocated` and `max_memory_reserved`. The prediction target is reserved memory plus the CUDA context, because that is what must fit.
- **`loss.item()` forces synchronization.** The SDK reads values only at logging steps.

## 5. Metrics

| Metric | Source |
|---|---|
| `train/loss`, `val/loss`, `val/accuracy`, `lr`, `grad_norm` | User code through the SDK |
| `time/epoch`, `time/step`, `time/data`, `time/forward`, `time/backward`, `time/sync`, `time/optimizer` | SDK timers |
| `throughput/samples_per_s` | All ranks together |
| `gpu/mem_allocated`, `gpu/mem_reserved` | SDK |
| GPU utilization, memory, temperature, power | Agent |

Rank 0 reports model metrics. Every rank reports timing, so that slow ranks can be found.

## 6. Reproducibility

Each run records the code revision, image digest, dataset version, hyperparameters, seeds, library versions, GPU model and world size. On the same hardware and software, with deterministic settings, two runs must match exactly. On different hardware they must agree within a stated tolerance. Exact equality across GPU models is not promised.

---

# Part B. Predictive intelligence

## 7. Principles

1. **Advice only** ([ADR-0015](../architecture/adr/ADR-0015-ml-is-advisory.md)). All values pass normal validation.
2. **A simple method first.** Each task has a baseline without ML. A model is activated only if it beats the baseline on held-out data.
3. **Honest data labels.** Each record is REAL, PROFILED, PUBLIC_TRACE or SIMULATED. Accuracy claims use only REAL and PROFILED data for memory, and never SIMULATED data for anything. Simulated data tests the pipeline.
4. **Uncertainty matters more than the average.** Underestimating memory crashes a job; overestimating wastes a little.

## 8. Tasks

| Task | Target | Baseline | Models | Main measure | Gate for activation |
|---|---|---|---|---|---|
| GPU memory | Peak reserved memory per GPU | Analytic formula (section 10); highest value of equal earlier jobs | Random forest, XGBoost with quantile loss | Share of underestimates, MAE | Upper estimate covers ≥ 95% of held-out jobs, **and** average excess is lower than the baseline's at equal coverage |
| Duration | Log of run time | Median of equal earlier jobs; else the time limit | Ridge regression, XGBoost | MAE, median relative error | MAE at least 10% lower, with a confidence interval that excludes 0 |
| Failure | Failure within the attempt, excluding user cancellation | Base rate per job type | Logistic regression, XGBoost, then calibration | PR-AUC, Brier score, calibration error | Brier score below the base rate's; calibration error ≤ 0.05 |
| Demand | GPU-hours requested per hour, 24 h ahead | Same hour last week | Exponential smoothing, gradient boosting on lags | MAE, RMSE by horizon | Better than the baseline over rolling tests |
| Anomaly | Unusual resource pattern | Fixed limits | Isolation forest | Precision, recall on injected anomalies | Precision ≥ 0.8 at recall ≥ 0.5 |
| Clustering | Workload groups | — | K-means, *k* by silhouette score | Stability across resamples | Informative only |

All regression reports also give RMSE and R²; classification reports give precision, recall, F1 and ROC-AUC. A small neural network is compared once with XGBoost for GPU memory, using the same split. It is used only if it is clearly better.

## 9. Data

A new platform has no history. The plan for this cold start:

| Source | Used for | Limits |
|---|---|---|
| Profiling sweep on the RTX A2000 | Memory, short durations | Real, but only one GPU model and up to 4 GB |
| Profiling during T4 sessions | A second GPU model, larger memory | Few hours; planned in the T4 checklist |
| NEXUS history (`workload_history`) | All | Grows from generation 4 |
| Public cluster traces | Duration, demand, failure | Other hardware and features; licence must be checked first |
| Simulator | Pipeline tests only | Never for accuracy |

**Profiling sweep.** Vary the family (MLP, CNN, ResNet, transformer), width, depth, batch size, sequence or image size, precision and optimizer. Sample about 600 configurations by a space-filling design. Each runs 30 steps in a fresh process, and out-of-memory results are kept as censored records ("needs more than 4 GB"). Record peak reserved memory, step time and all features.

### Features

| Group | Features |
|---|---|
| Model | parameters, layers, largest layer, family, activation-size estimate |
| Input | batch size per GPU, sequence length, input dimensions |
| Training | precision, optimizer, gradient checkpointing, accumulation |
| Hardware | GPU model, architecture, memory, driver, framework version |
| Distribution | strategy, world size |
| History | highest memory, median duration and failure rate for equal jobs, *using earlier jobs only* |

Users give model features in `training.model_profile`, or the SDK measures them on the first run. Missing features are marked as missing, not guessed.

### Data quality checks

Schema and ranges; duplicates; peak memory not above the hardware's; duration above zero; no feature that is known only after the start. The last rule is the most important: it prevents leakage. A test lists the features available at submission and fails if any other is used.

### Splits

- **Memory:** by model family and architecture configuration, so that near-copies are never on both sides. One entire family is held out to measure behaviour on unknown models.
- **Duration, failure, demand:** by time. Train on the past, test on the future.
- The test set is used once per released model.

## 10. Analytic memory estimate

This is the baseline and the fallback:

$$\hat M = P\,(b_w+b_g+b_o)\;+\;B\cdot a\cdot b_a\;+\;M_{ctx}$$

*P* is the number of parameters. $b_w, b_g, b_o$ are bytes per parameter for weights, gradients and optimizer state: 4 + 4 + 8 = 16 for Adam in 32-bit. *B* is the batch size, *a* the number of activation values kept per sample, $b_a$ their size, and $M_{ctx}$ the CUDA context and framework overhead, measured once per GPU model.

*Example:* 11.17 million parameters with Adam need 170 MiB for the first term. For image models, activations are normally the largest part, so parameter count alone is a poor predictor.

## 11. From prediction to scheduling

```text
recommend_gpu_memory(job):
  upper = predictor.q95(job) if active and features are within the training range
          else analytic(job) * 1.3
  value = max(upper * 1.05, highest value observed for equal jobs)
  value = round up to whole GiB
  if value > largest GPU memory in the cluster: return the largest, with a warning
  return value, source, interval
```

- Applied only for `gpu_memory: auto`. An explicit value stays; if it is below the estimate, the user gets a warning.
- **Out of range:** a job outside the ranges of the training data uses the analytic estimate, because tree models cannot extrapolate.
- **After OOM:** the observed limit is stored, and the recommendation for equal jobs rises to at least 1.5 times that value.
- **Duration** affects backfilling plans, never guarantees.
- **Failure probability** is shown to the user and can shorten the checkpoint interval. It never refuses a job or lowers its priority.

Whole GPUs are allocated, so the benefit of a good memory estimate is specific: small jobs avoid large GPUs, and fewer jobs crash. The benchmark therefore uses a cluster with mixed GPU sizes. On a uniform cluster no improvement is expected, and the report says so.

## 12. Lifecycle

```mermaid
flowchart LR
  H["workload_history"] --> Q["Quality checks"] --> F["Feature build<br/>versioned"] --> S["Split"] --> T["Train<br/>as a NEXUS job"]
  T --> E["Evaluate against baseline"] --> G{"Gate passed?"}
  G -->|no| X["Kept, cannot be activated"]
  G -->|yes| SH["Shadow mode<br/>predict, do not use"] --> A["Active"] --> M["Monitor error and drift"]
  M -->|"error above limit"| B["Return to baseline, alert"]
  M -->|"new data"| Q
```

- **Shadow mode** lasts at least 100 finished jobs or 7 days.
- **Monitoring:** rolling coverage and MAE over the last 200 jobs; population stability index of features. If coverage falls below 90%, the baseline takes over automatically.
- **Serving:** the model is loaded in the worker and API process; the target is under 20 ms at P95. An error or a delay over 200 ms falls back to the analytic estimate.
- **Artifacts** are stored with SHA-256 and in formats that cannot execute code (XGBoost JSON, `skops` for scikit-learn). Pickle files are not loaded.

## 13. Experiment: does it help?

Compare four variants on the same traces with a mixed GPU cluster: (1) user requests as given, (2) analytic, (3) ML, (4) perfect knowledge as the upper limit. User requests are simulated with overestimates and errors taken from the profiling study. Measure crashes from lack of memory, stranded GPU memory, waiting time and J. The method is in the [benchmark specification](../benchmarks/benchmark-spec.md), experiment B-08. A negative result is published like a positive one.
