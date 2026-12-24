# ADR-0008: Whole-GPU allocation only

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

Sharing a GPU raises density but weakens isolation. The blueprint requires both efficiency and isolation.

## Decision

One active allocation per GPU. `gpu_memory` in a job is the minimum memory each GPU must have. It is not a share.

## Alternatives considered

MIG: not supported by the available GPU. Time slicing: no memory isolation, so one tenant can crash another.

## Consequences

A small job can waste a large GPU. The score penalizes this and it is reported as stranded memory. The ledger can be extended to MIG instances later, since each instance has its own UUID.
