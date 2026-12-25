# ADR-0009: S3 interface, with SeaweedFS instead of MinIO

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

The blueprint selects MinIO. Its community repository was archived in 2026 and official community container images ended in October 2025, so it no longer gets security fixes.

## Decision

NEXUS uses only the common S3 operations (put, get, head, list, delete, multipart, signed URL) behind one storage interface. The local and test deployment is SeaweedFS. A cloud deployment can use the provider's S3 service.

## Alternatives considered

The last MinIO image: unpatched. Rebuilds by third parties: unclear origin. MinIO's successor product: different licence terms.

## Consequences

This departs from the blueprint and needs confirmation (OD-2). A contract test runs against every supported store, so going back is a configuration change. No correctness rule depends on a store-specific feature.

Spike S-05 confirmed the needed operations with SeaweedFS 4.59. Clients must set signature version 4, or signed part uploads fail ([results](../spike-results.md#s-05-object-storage)).
