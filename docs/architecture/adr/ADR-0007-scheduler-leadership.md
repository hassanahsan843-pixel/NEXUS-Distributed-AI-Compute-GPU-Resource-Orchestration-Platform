# ADR-0007: One active scheduler, safe without leadership

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

Running two schedulers improves availability, but they compete.

## Decision

A PostgreSQL session-level advisory lock elects one active scheduler; others stand by. Leadership avoids wasted work. Safety comes from ADR-0003 and still holds if two schedulers are active.

## Alternatives considered

Partitioned active schedulers: more throughput, but makes fairness and gang placement harder. A Kubernetes lease: ties the scheduler to Kubernetes and does not work in simulation.

## Consequences

The scheduler needs a direct database connection, because session locks do not work through a transaction-mode connection pooler.
