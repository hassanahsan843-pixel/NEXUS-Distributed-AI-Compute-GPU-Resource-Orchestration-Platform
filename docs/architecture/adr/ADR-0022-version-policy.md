# ADR-0022: Version policy

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

The development machine has Python 3.15 as default. PyTorch 2.15 supports 3.11 to 3.15, but other ML packages often follow later.

## Decision

Python 3.13 managed by `uv`, exact lock files, container images pinned by digest. Start from versions already present on the machine where suitable: PostgreSQL 18.7, Kafka 4.4.0, Redis 8.12.2, SeaweedFS 4.59, Kubernetes 1.37 in kind, Prometheus 3.17, Loki 3.7, Tempo 3.1. The set used in the spikes, including PyTorch 2.16 under Python 3.13, is in the [spike results](../spike-results.md#versions).

## Alternatives considered

Always the newest: unplanned breakage. System Python: not reproducible.

## Consequences

An automated bot proposes updates weekly; each must pass CI.
