# ADR-0011: Local accounts first, OpenID Connect in generation 8

| Status | Date |
|---|---|
| Proposed | 2026-12-24 |

## Context

The blueprint requires OAuth 2.0 / OIDC and JWT. An identity server costs several hundred MiB on a limited machine.

## Decision

Generation 1 uses local accounts (Argon2id) and issues access tokens valid for 10 minutes plus rotating refresh tokens in an HttpOnly cookie. Generation 8 adds OIDC authorization code flow with PKCE. Both end in the same internal session, so authorization does not change.

## Alternatives considered

An external identity server from day one: correct for a company, but heavy here and not where the project's value lies.

## Consequences

Roles are read from the database on each request (cached for up to 30 seconds) and not from the token, so removing a role takes effect quickly.
