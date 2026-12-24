# ADR-0016: Evidence tiers for simulated and real hardware

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

Most development happens without the target hardware. The blueprint states that a simulated worker is not a GPU.

## Decision

Five tiers: T0 virtual-time simulator, T1 simulated agents, T2 kind cluster with simulated GPUs, T3 local RTX A2000, T4 rented Linux machines with several GPUs. Each test, demo and benchmark names its tier. Results always show it. Simulated nodes carry a flag from the database to the console.

## Alternatives considered

Simulation only: cannot support claims about GPUs. Cloud only: expensive and slow to work with.

## Consequences

Distributed training counts as complete only with T4 evidence.
