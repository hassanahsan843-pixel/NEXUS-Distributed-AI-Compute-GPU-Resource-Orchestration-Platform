# ADR-0017: NVML in the agent, DCGM on Linux, Alloy for logs

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

DCGM is built for data centre drivers on Linux, and NVIDIA lists some NVML queries as unsupported on WSL2. Promtail reached end of life in March 2026.

## Decision

The agent reads NVML and reports each metric with an availability flag. DCGM exporter is used on native Linux nodes (T4). Prometheus stores metrics, Loki logs, Tempo traces. Grafana Alloy collects logs and OpenTelemetry data in the cluster.

## Alternatives considered

DCGM everywhere: not dependable on the development machine. Promtail: unsupported.

## Consequences

Dashboards must handle missing values. Training metrics go to PostgreSQL through the SDK, because run and step labels would overload Prometheus.
