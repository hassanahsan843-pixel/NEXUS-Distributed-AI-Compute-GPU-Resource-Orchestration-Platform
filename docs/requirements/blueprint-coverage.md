# Blueprint coverage

Where each part of the master blueprint is handled, and where these documents depart from it.

## 1. Parts

| Part | Subject | Document |
|---|---|---|
| 1 | Problem, objectives | [SRS 1](SRS.md#1-purpose-and-scope); each of the ten problems in section 2 below |
| 2 | Architecture | [HLD](../architecture/HLD.md), [C4](../architecture/c4-diagrams.md) |
| 3 | Modules | [SRS 3](SRS.md#3-functional-requirements), [LLD](../architecture/LLD.md) |
| 4 | Forward and backward pass, optimizers, GPU | [ML design, part A](../ml/ml-design.md) |
| 5 | Distributed training | [Distributed training design](../ml/distributed-training-design.md) |
| 6 | Checkpoints, fault tolerance | [LLD 10](../architecture/LLD.md#10-checkpoint-commit), [failure analysis](../reliability/failure-analysis.md) |
| 7 | Optimization | [Scheduling design](../scheduling/scheduling-design.md) |
| 8 | Predictive ML | [ML design, part B](../ml/ml-design.md) |
| 9 | Autoscaling | [Infrastructure 8](../deployment/infrastructure-spec.md#8-autoscaler) |
| 10 | Observability | [Infrastructure 9](../deployment/infrastructure-spec.md#9-observability) |
| 11 | Backend, API, communication | [LLD](../architecture/LLD.md), [API guide](../api/api-guide.md), [OpenAPI](../api/openapi.yaml), [worker protocol](../api/worker.proto), [events](../api/events.md) |
| 12 | Database | [Database design](../database/ERD.md), [schema](../database/schema.sql) |
| 13 | Security | [Threat model](../security/threat-model.md) |
| 14 | System boundaries | [HLD 6](../architecture/HLD.md#6-system-boundaries) |
| 15 | Testing | [Test plan](../testing/test-plan.md) |
| 16 | CI/CD, environments | [Infrastructure 1, 6](../deployment/infrastructure-spec.md) |
| 17 | Frontend | [Console design](../architecture/frontend-design.md) |
| 18 | Technology | [HLD 9](../architecture/HLD.md#9-technology-choices), [decisions](../architecture/adr/README.md) |
| 19 | Repository structure | [LLD 1](../architecture/LLD.md#1-repository-structure) |
| 20 | Generations | [Master plan](../plan/master-plan.md), [backlog](../plan/backlog.md) |
| 21 | Acceptance, metrics to publish | [Test plan 12](../testing/test-plan.md#12-final-acceptance-blueprint-part-21), [benchmarks](../benchmarks/benchmark-spec.md) |
| 22 | Demonstrations | [Master plan 8](../plan/master-plan.md#8-the-five-demonstrations) |
| 23 | Required documents | Section 3 below |
| 24 | Hardware | [ADR-0016](../architecture/adr/ADR-0016-evidence-tiers.md), [SRS 7](SRS.md#7-constraints) |
| 25 | Levels | Column "Level" in the SRS |
| 26 | Evidence for reviewers | [Traceability](traceability.md), [master plan 7](../plan/master-plan.md#7-the-seven-original-contributions) |
| 27 | Seven deliverables | Section 3 below |

## 2. The ten industry problems

| Problem | Answered by |
|---|---|
| Poor GPU allocation | FR-SCH-01..03, FR-OPT-02 |
| Resource contention | FR-SCH-04, FR-QUE-02 |
| GPU memory exhaustion | FR-SCH-01, FR-EXE-08, FR-INT-02 |
| Inefficient scheduling | FR-SCH-08, FR-QUE-03 |
| Worker failures | FR-CKP-01..10 |
| Network bottlenecks | FR-SCH-13, FR-OPT-06 |
| Poor monitoring | FR-OBS-01..06 |
| Fragmentation | FR-OPT-01, FR-OPT-03 |
| Infrastructure costs | FR-BIL-01..04, FR-ASC-02 |
| Lack of isolation | FR-IAM-06, FR-SEC-03, FR-SEC-04 |

## 3. Required documents

| Blueprint document | File |
|---|---|
| 1. SRS | [SRS](SRS.md) |
| 2. System architecture (HLD, C4) | [HLD](../architecture/HLD.md), [C4](../architecture/c4-diagrams.md) |
| 3. Low-level design (LLD, ERD, API, scheduling, failures) | [LLD](../architecture/LLD.md), [ERD](../database/ERD.md), [API](../api/api-guide.md), [scheduling](../scheduling/scheduling-design.md), [failure analysis](../reliability/failure-analysis.md) |
| 4. AI/ML specification (ML, distributed training) | [ML](../ml/ml-design.md), [distributed training](../ml/distributed-training-design.md) |
| 5. Infrastructure and DevOps (deployment guide) | [Infrastructure](../deployment/infrastructure-spec.md), [deployment guide](../deployment/deployment-guide.md) |
| 6. Testing and benchmarks | [Test plan](../testing/test-plan.md), [benchmark specification](../benchmarks/benchmark-spec.md) |
| 7. Master plan | [Plan](../plan/master-plan.md), [backlog](../plan/backlog.md) |
| Security threat model | [Threat model](../security/threat-model.md) |
| ADRs | [22 decisions](../architecture/adr/README.md) |
| Benchmark report | [Template](../benchmarks/report-template.md) only. It needs measurements from running software |

## 4. Departures from the blueprint

| Blueprint | Here | Reason |
|---|---|---|
| MinIO | SeaweedFS behind an S3 interface | MinIO's community project was archived ([ADR-0009](../architecture/adr/ADR-0009-s3-compatible-storage.md)). **Needs your confirmation** |
| 16 modules, seven described | Nine derived from Parts 5 to 17 | The blueprint does not name them |
| `api-gateway/` as a service | Middleware package, Envoy at the edge | [ADR-0018](../architecture/adr/ADR-0018-edge-gateway.md) |
| `scheduler/allocation/` | In the backend | Allocation needs the database; the scheduling library must not |
| `docs/api` as only place for contracts | Moves to `contracts/` when coding starts | Shared by several programs |
| Job example without image, with command as text | Image required, command as list | Execution and security |
| DCGM for GPU monitoring | NVML in the agent, DCGM on native Linux | [ADR-0017](../architecture/adr/ADR-0017-telemetry.md) |
| Users belong to one team | Users can belong to several teams and organizations | Common in practice; costs little now, much later |
| Retry of a job | Creates a new, linked job | Finished records do not change |
| Eight generations | One more at the start, for decisions and spikes | Tests risky assumptions first |
| Locust or k6 | k6 | Already installed |
| Improved predictions required in Gen 7 | Predictors must beat a baseline to be switched on | A forced success would not be honest |
