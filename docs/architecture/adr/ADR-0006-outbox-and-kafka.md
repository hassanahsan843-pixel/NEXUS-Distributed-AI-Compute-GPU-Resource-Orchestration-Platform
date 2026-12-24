# ADR-0006: Transactional outbox, with Kafka from generation 3

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

Writing to the database and then to Kafka can fail between the two steps. The blueprint requires no silent loss when Kafka is interrupted.

## Decision

State changes write an `outbox_events` row in the same transaction. From generation 1 an in-process dispatcher reads the outbox. From generation 3 a relay publishes to Kafka. Delivery is at least once; consumers record processed event IDs in the same transaction as their effect.

## Alternatives considered

Kafka as the source of truth: harder to query and to keep consistent with allocation. Change data capture: one more heavy component.

## Consequences

With Kafka down, jobs are still accepted and scheduled; only secondary consumers fall behind. The scheduler wakes on PostgreSQL notifications and on a timer, not on Kafka.
