# ADR-0018: Gateway API with Envoy Gateway

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

A cluster entry point is needed. The ingress-nginx project was retired in March 2026.

## Decision

Use the Kubernetes Gateway API with Envoy Gateway. It ends TLS and applies coarse limits. Authentication, authorization and per-tenant limits stay in FastAPI. In local Compose, the API is exposed directly.

## Alternatives considered

ingress-nginx: no more security fixes. A separate gateway service written for this project: no benefit.

## Consequences

The blueprint's `api-gateway` folder becomes the `gateway` package (middleware) of the control plane.
