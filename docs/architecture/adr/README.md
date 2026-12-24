# Architecture decision records

Each record becomes **Accepted** when the documentation baseline is approved. A changed decision gets a new record that supersedes the old one.

| Record | Title |
|---|---|
| [ADR-0001](ADR-0001-modular-monolith.md) | Modular monolith with separate processes |
| [ADR-0002](ADR-0002-languages.md) | Python control plane and agent, Go operator |
| [ADR-0003](ADR-0003-postgres-allocation-ledger.md) | PostgreSQL is the source of truth for allocation |
| [ADR-0004](ADR-0004-kubernetes-executes.md) | NEXUS decides, Kubernetes executes |
| [ADR-0005](ADR-0005-gpu-identity.md) | Reconcile GPU identity, exact binding later |
| [ADR-0006](ADR-0006-outbox-and-kafka.md) | Transactional outbox, with Kafka from generation 3 |
| [ADR-0007](ADR-0007-scheduler-leadership.md) | One active scheduler, safe without leadership |
| [ADR-0008](ADR-0008-whole-gpu-allocation.md) | Whole-GPU allocation only |
| [ADR-0009](ADR-0009-s3-compatible-storage.md) | S3 interface, with SeaweedFS instead of MinIO |
| [ADR-0010](ADR-0010-tenant-isolation.md) | Tenant isolation at two levels |
| [ADR-0011](ADR-0011-authentication.md) | Local accounts first, OpenID Connect in generation 8 |
| [ADR-0012](ADR-0012-agent-protocol.md) | Agents connect outwards over gRPC with mutual TLS |
| [ADR-0013](ADR-0013-checkpoint-commit.md) | Checkpoint publication by manifest and fenced commit |
| [ADR-0014](ADR-0014-restart-not-elastic.md) | Recovery restarts the whole gang |
| [ADR-0015](ADR-0015-ml-is-advisory.md) | Predictions are advisory |
| [ADR-0016](ADR-0016-evidence-tiers.md) | Evidence tiers for simulated and real hardware |
| [ADR-0017](ADR-0017-telemetry.md) | NVML in the agent, DCGM on Linux, Alloy for logs |
| [ADR-0018](ADR-0018-edge-gateway.md) | Gateway API with Envoy Gateway |
| [ADR-0019](ADR-0019-job-state-machine.md) | State machine enforced twice; final states are final |
| [ADR-0020](ADR-0020-redis-is-disposable.md) | Redis holds nothing that must survive |
| [ADR-0021](ADR-0021-autoscaler.md) | Own scaling decision, replaceable provider |
| [ADR-0022](ADR-0022-version-policy.md) | Version policy |
