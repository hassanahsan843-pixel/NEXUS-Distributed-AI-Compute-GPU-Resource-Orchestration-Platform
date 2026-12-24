# ADR-0013: Checkpoint publication by manifest and fenced commit

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

S3 has no atomic rename for a group of files. A distributed checkpoint consists of many files.

## Decision

Ranks upload shards under a prefix unique to the attempt and step. A manifest lists size and SHA-256 of every shard. The control plane verifies it and then sets the database row to COMMITTED in a transaction that checks the fencing token. Recovery reads only COMMITTED rows.

## Alternatives considered

A marker file in the bucket: a stale worker could write it. Renaming a prefix: not atomic.

## Consequences

Abandoned uploads leave files behind, which a cleanup task removes after a delay. Without the database, no checkpoint can be selected automatically; the manifest allows manual recovery.
