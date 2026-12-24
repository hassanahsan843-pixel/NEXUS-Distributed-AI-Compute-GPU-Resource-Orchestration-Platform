# ADR-0015: Predictions are advisory

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

The blueprint forbids a prediction from causing overcommitment.

## Decision

A prediction only produces a recommended value before admission. The value then passes the same validation, quota and capacity checks as one typed by a user. An explicit user value is never replaced. The scheduler works with the intelligence module switched off.

## Alternatives considered

Predictions as constraints within the scheduler: a model fault would become a scheduling fault.

## Consequences

Benefit appears only for jobs that request automatic sizing, and in duration estimates for backfilling. Tests replace the model with one that returns extreme values.
