# ADR-0010: Tenant isolation at two levels

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

A single forgotten filter would expose another organization's data.

## Decision

Every tenant table carries `org_id`. The application filters by it, and PostgreSQL row-level security enforces it. The request transaction sets `nexus.org_id` with `SET LOCAL`. The API role does not own the tables and cannot bypass the policies. Platform processes use a separate role. Nobody but the owner may use a partition directly, because PostgreSQL applies the policies of a partitioned table only when that table itself is queried.

## Alternatives considered

A schema or database per tenant: stronger, but migrations and cross-tenant scheduling become costly.

## Consequences

With no tenant set, queries return no rows: failure is closed. Every policy has a test, and CI fails if the API role can use a table that has none.
