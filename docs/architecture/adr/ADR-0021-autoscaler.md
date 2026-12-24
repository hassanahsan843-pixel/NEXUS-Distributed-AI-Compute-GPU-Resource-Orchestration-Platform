# ADR-0021: Own scaling decision, replaceable provider

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

Kubernetes autoscalers react to pending pods. NEXUS keeps waiting jobs in its own queues, so no pods are pending.

## Decision

NEXUS computes the needed nodes by placing the waiting jobs on hypothetical nodes with the real placement code. A provider interface carries out the change: simulated first, then Terraform or a cloud API. The Horizontal Pod Autoscaler is used for the API only.

## Alternatives considered

Cluster Autoscaler or Karpenter as the decision maker: would need placeholder pods and would not see budgets or priorities. Either may serve as a provider later.

## Consequences

Scaling decisions can be tested in the simulator before any money is spent.
