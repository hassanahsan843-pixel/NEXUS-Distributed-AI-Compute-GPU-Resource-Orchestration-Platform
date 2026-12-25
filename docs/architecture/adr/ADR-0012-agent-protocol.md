# ADR-0012: Agents connect outwards over gRPC with mutual TLS

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

Worker nodes may be behind NAT and are less trusted than the control plane.

## Decision

Agents open one bidirectional gRPC stream to the control plane. A single-use bootstrap token is exchanged for a certificate valid for 24 hours, renewed automatically. The node identity comes from the certificate and never from the message body.

Details, added when it was built (G1-T09):

- There are two ports: one for registration (only the server shows a certificate), one with mutual TLS for everything else. gRPC for Python cannot ask for a client certificate without demanding it.
- A node certificate is valid only for a client, that of the control plane only for a server. A stolen node certificate cannot imitate the control plane.
- The database knows the newest certificate of each node and the one it was renewed with. Both are valid, because the answer to a renewal can be lost. All older ones are refused.
- A token cannot take over a node that is active. The same host name can register again when its certificate has ended, when it never connected, or when the node was removed.

## Alternatives considered

The control plane connects to agents: needs open ports on every node. Agents write to Kafka: gives every node access to the message bus.

## Consequences

A compromised agent can lie only about its own node. Containers are created by the operator, so the agent needs no permission to create workloads.
