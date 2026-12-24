# ADR-0004: NEXUS decides, Kubernetes executes

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

NEXUS must own placement as its main contribution without rebuilding Kubernetes.

## Decision

NEXUS chooses node and GPUs, then creates a `NexusJob`. The operator creates pods with a required node affinity for the chosen node and normal resource requests. The default Kubernetes scheduler and the kubelet still check the pod.

## Alternatives considered

Setting `nodeName`: skips scheduler checks and may be rejected by the kubelet. A kube-scheduler plugin: ties the policy to Kubernetes internals and cannot be simulated easily. Kueue or Volcano as the engine: they would replace the original work; they remain reference designs.

## Consequences

NEXUS worker nodes are tainted so that only NEXUS workloads land there. If other pods use capacity, the reported allocatable amount falls and reconciliation raises a drift incident. Kubernetes' own gang scheduling API was still beta in 1.38, so it is not a dependency.
