# ADR-0019: State machine enforced twice; final states are final

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

The blueprint requires validated transitions and a retry function.

## Decision

Allowed transitions are listed in one table, `job_transitions`. Python code uses the same list, and a database trigger refuses any other change. COMPLETED, FAILED and CANCELLED never change. A manual retry creates a new job that points to the original. "Cancel requested" and "preempt requested" are flags, not states, because the job still holds resources.

## Alternatives considered

Application checks only: a manual fix or second process could break the history.

## Consequences

Each change also writes a `job_events` row and an outbox event in the same transaction.
