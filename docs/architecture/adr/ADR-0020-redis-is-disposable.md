# ADR-0020: Redis holds nothing that must survive

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

Redis is useful for speed, but a cache that quietly becomes a source of truth causes data loss.

## Decision

Redis holds rate-limit counters, short-lived caches and WebSocket fan-out. Clearing it at any time may slow the platform but not make it incorrect. A chaos test does this.

## Alternatives considered

Redis for locks or queues: refused by ADR-0003.

## Consequences

If Redis is down, general rate limiting falls back to per-process limits, and login limits fail closed.
