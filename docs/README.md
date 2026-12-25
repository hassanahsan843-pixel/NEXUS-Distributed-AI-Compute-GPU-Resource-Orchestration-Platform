# NEXUS documentation

| # | Deliverable | Documents |
|---|---|---|
| 1 | Requirements | [SRS](requirements/SRS.md) · [Traceability](requirements/traceability.md) · [Blueprint coverage](requirements/blueprint-coverage.md) |
| 2 | Architecture | [HLD](architecture/HLD.md) · [C4 diagrams](architecture/c4-diagrams.md) · [Decisions](architecture/adr/README.md) · [Spike results](architecture/spike-results.md) |
| 3 | Low-level design | [LLD](architecture/LLD.md) · [Database](database/ERD.md) · [Schema](database/schema.sql) · [API guide](api/api-guide.md) · [OpenAPI](api/openapi.yaml) · [Worker protocol](api/worker.proto) · [Events](api/events.md) · [Scheduling](scheduling/scheduling-design.md) · [Failure analysis](reliability/failure-analysis.md) · [Console](architecture/frontend-design.md) |
| 4 | AI and ML | [ML specification](ml/ml-design.md) · [Distributed training](ml/distributed-training-design.md) |
| 5 | Infrastructure | [Specification](deployment/infrastructure-spec.md) · [Deployment guide](deployment/deployment-guide.md) · [Threat model](security/threat-model.md) |
| 6 | Testing | [Test plan](testing/test-plan.md) · [Benchmarks](benchmarks/benchmark-spec.md) · [Report template](benchmarks/report-template.md) |
| 7 | Plan | [Master plan](plan/master-plan.md) · [Backlog](plan/backlog.md) |

## Checks

| Command | Checks |
|---|---|
| `python scripts/check_docs.py` | Links, IDs, dependencies, and that every requirement has a task and a test in the right generation. Rebuilds the traceability matrix |
| `task check` | Stages 1 to 3 of CI: format, lint, types, module boundaries, unit tests, contracts, documents, database |
| `task test:database` | Migrations, database roles, isolation of the tenants |
| `task test:integration` | The running platform: start, seed data, loss of the database, clean stop, log format |
| `task security` | Code, packages, configuration, image, licences |
| `bash docs/database/verify.sh` | The schema's guarantees, in a throwaway PostgreSQL container |

**Suggested order for a first reading:** HLD → SRS → scheduling design → LLD → master plan.
