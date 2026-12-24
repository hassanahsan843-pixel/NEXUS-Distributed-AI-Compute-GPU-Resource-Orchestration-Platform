# ADR-0002: Python control plane and agent, Go operator

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

The blueprint names Python, FastAPI and Go. Kubernetes controllers are best supported in Go; machine learning and the API are best supported in Python.

## Decision

Python 3.13 for the control plane, scheduler, ML, SDK and worker agent. Go for the Kubernetes operator only, using controller-runtime. TypeScript for the console.

## Alternatives considered

Go agent: lower memory use, but it would duplicate discovery logic the blueprint places in Python. Python operator: possible, but with a weaker ecosystem. Go scheduler: reconsidered only if NFR-PER-03 fails after profiling.

## Consequences

Two build chains. The protobuf file and the custom resource definition are the only contracts between languages.
