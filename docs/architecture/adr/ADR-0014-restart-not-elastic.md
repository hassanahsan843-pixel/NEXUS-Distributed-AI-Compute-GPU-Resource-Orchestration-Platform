# ADR-0014: Recovery restarts the whole gang

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

When a rank fails, the others block in collective communication. Elastic training can continue with fewer ranks, but this changes batch size and results.

## Decision

On failure of any rank, NEXUS stops the attempt, allocates a full new gang and restarts all ranks from the last committed checkpoint with the same world size.

## Alternatives considered

Elastic `torchrun`: listed as a later research option.

## Consequences

Recovery costs a full restart and the progress since the last checkpoint. Results remain reproducible.
