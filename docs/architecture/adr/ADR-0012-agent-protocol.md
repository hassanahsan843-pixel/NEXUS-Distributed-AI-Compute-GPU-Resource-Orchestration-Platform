# ADR-0012: Agents connect outwards over gRPC with mutual TLS

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

Worker nodes may be behind NAT and are less trusted than the control plane.

## Decision

Agents open one bidirectional gRPC stream to the control plane. A single-use bootstrap token is exchanged for a certificate valid for 24 hours, renewed automatically. The node identity comes from the certificate and never from the message body.

## Alternatives considered

The control plane connects to agents: needs open ports on every node. Agents write to Kafka: gives every node access to the message bus.

## Consequences

A compromised agent can lie only about its own node. Containers are created by the operator, so the agent needs no permission to create workloads.
