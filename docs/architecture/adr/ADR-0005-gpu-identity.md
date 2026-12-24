# ADR-0005: Reconcile GPU identity, exact binding later

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

With the NVIDIA device plugin, the kubelet chooses which physical GPU a container gets. NEXUS records specific GPU UUIDs. The two can disagree.

## Decision

Until generation 6 the count per node is authoritative. After start, the agent reports the actual UUIDs and one transaction updates the ledger. The exclusion constraint is deferrable, so two jobs on a node can swap identities in one transaction. For topology-aware placement in generation 6, use Kubernetes Dynamic Resource Allocation with a UUID selector on native Linux, after a spike.

## Alternatives considered

Setting `NVIDIA_VISIBLE_DEVICES` directly: bypasses the device plugin's accounting and lets a workload select devices it does not own.

## Consequences

Per-GPU accounting is correct only after reconciliation, normally seconds after start. Topology tests before generation 6 use simulated GPUs.
