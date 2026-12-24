# ADR-0003: PostgreSQL is the source of truth for allocation

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

Two schedulers, or one scheduler with an old view, may try to reserve the same GPU. The blueprint states that an in-memory snapshot is not a sufficient guarantee.

## Decision

Every allocation is one PostgreSQL transaction that locks the affected rows in a fixed order, checks again, and inserts. Two database rules make a double allocation impossible even with faulty code: an exclusion constraint on active `allocation_gpus.gpu_id`, and check constraints that keep the allocated amount within node capacity.

## Alternatives considered

Redis locks: a lock can expire while its holder is still working. Kubernetes as the ledger: it does not know tenants, quotas or gangs. Serializable isolation alone: correct, but with more retries under contention.

## Consequences

Allocation throughput is limited by row locks. This is acceptable at the target scale and is measured in benchmark B-02.
