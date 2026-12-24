# ADR-0001: Modular monolith with separate processes

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

The blueprint lists twelve backend services and recommends a modular monolith first. Twelve deployments would add network failures, versioning and memory use that the laptop cannot carry.

## Decision

One Python code base with one package per service. It runs as three processes from the same image: `api`, `scheduler` and `worker` (outbox relay, event consumers, timers). Modules call each other only through their `service.py` interface and never read each other's tables. An import check in CI enforces this.

## Alternatives considered

Microservices from the start: rejected for operating cost without a matching need. A single process: rejected because a scheduler fault must not take the API down.

## Consequences

A module is extracted only for a measured scaling, deployment or fault-isolation reason, recorded in a new ADR. Cross-module transactions stay simple until then.
