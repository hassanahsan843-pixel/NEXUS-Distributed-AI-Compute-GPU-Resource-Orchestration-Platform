# NEXUS API Guide

The contract is [openapi.yaml](openapi.yaml) (122 operations). This guide explains the rules that apply to all of them. Worker messages are in [worker.proto](worker.proto), events in [events.md](events.md).

During implementation, FastAPI generates its own OpenAPI document. CI compares it with the contract and fails on any difference that was not agreed.

## 1. Conventions

| Topic | Rule |
|---|---|
| Base path | `/api/v1`, except for `/healthz` and `/readyz`, which every process serves at the root. A breaking change needs `/api/v2`. Adding optional fields does not |
| Format | JSON. Job submission also accepts YAML |
| Identifiers | UUIDv7 |
| Time | RFC 3339 in UTC |
| Units | CPU in thousandths of a core, memory in bytes, money in millionths of the currency unit. A job specification uses readable values such as `32Gi` |
| Organization | Taken from the access token or API key. A user in several organizations chooses one with `org_id` at login or refresh; the session keeps the choice. `GET /me` lists them. Super Admins set `X-Org-Id`; each such request is audited in that organization. Without an organization the answer is 400 `ORGANIZATION_REQUIRED` |
| Lists | `limit` and `cursor`. A page has `items` and `next_cursor`. No total count, because it is expensive |
| Changes | `If-Match` with the ETag for queues and quotas. A mismatch returns 409 |
| Repeatable requests | `Idempotency-Key` on creation; required when submitting a job. The same key with a different body returns 409 `IDEMPOTENCY_MISMATCH`. Keys last 24 hours. An answer with a secret that is shown only once is not stored |
| Tracing | `traceparent` is accepted. Each response has `X-Trace-Id` |

## 2. Authentication

| Caller | Method |
|---|---|
| Console | Access token (10 min) in memory; refresh token in an HttpOnly, Secure, SameSite=Strict cookie, replaced at each use |
| Scripts, CLI | `X-API-Key`, limited by scopes; never more than the rights of the owner |
| Workload | Attempt token, valid only for `/workload/*` and one attempt |
| Agent | Client certificate, gRPC only |

If an old refresh token is used again, the whole session is revoked, because the token may have been stolen. This holds for every earlier token of the session. So two tabs must not refresh at the same moment; the console coordinates this. One exception: within 10 seconds after a refresh, the earlier token gets 409 `REQUEST_IN_PROGRESS` and the session goes on. A page that is reloaded twice sends the same token twice, and that is no theft. The earlier token never gives access.

A session ends after 7 days without a refresh, and 30 days after the login at the latest. Every request checks the session in the database, so a logout, a disabled account or a removed membership takes effect at once.

After the fifth wrong password in a row an account is locked for 1 minute, then twice as long each time, at most 15 minutes. The answer is the same `INVALID_CREDENTIALS` for a wrong password, an unknown address, a locked and a disabled account. Registration does tell whether an address is taken; the limit per address slows down such a search.

An account with a temporary password has the status `PENDING`. Until the password is changed with `POST /me/password`, only `GET /me` and logout work; everything else returns 403 `PASSWORD_CHANGE_REQUIRED`.

## 3. Permission matrix

O = whole organization, T = own teams, S = own objects only, – = not permitted. A Super Admin has every permission in all organizations.

| Permission | Org Admin | Team Manager | ML Engineer | Viewer |
|---|---|---|---|---|
| org:read | O | O | O | O |
| org:update, team:create, quota:manage | O | – | – | – |
| team:update, member:manage | O | T | – | – |
| apikey:manage | O | S | S | S |
| secret:manage | O | T | – | – |
| audit:read, budget:manage | O | – | – | – |
| node:read, metrics:read | O | O | O | O |
| job:create | O | T | T | – |
| job:read, log:read | O | T | T | T |
| job:control | O | T | S | – |
| queue:read | O | O | O | O |
| queue:manage | O | T | – | – |
| policy:read, intelligence:read | O | O | O | O |
| dataset:read, model:read, checkpoint:read | O | T | T | T |
| dataset:write, model:write, checkpoint:manage | O | T | T | – |
| model:promote | O | T | – | – |
| incident:read | O | T | T | T |
| incident:manage | O | T | – | – |
| cost:read | O | T | S | – |
| org:create, node:manage, policy:manage, intelligence:manage, cost:manage, platform:manage | – | – | – | – |

A viewer at organization level reads the whole organization. An Organization Admin can change team and queue quotas within the organization's own limit; only a Super Admin can change that limit.

A bootstrap token has the form `nxb_<secret>`, is valid for 1 hour and registers one node. Simulated nodes need a pool of the kind `SIMULATED`.

Nodes are shared, so members can see hardware and whether it is in use. They cannot see which organization uses it. An object of another organization returns 404, not 403, so that its existence is not revealed.

Rules for roles and invitations:

- Organization Admins belong to the organization, Team Managers and ML Engineers to a team. Viewers may be either.
- Nobody changes the own role. An organization keeps at least one Organization Admin; otherwise the answer is 409 `INVALID_STATE`.
- An Organization Admin may rename the organization. Only a Super Admin changes its status and its fair share. The fair share of a team is set by the Organization Admin, not by the Team Manager.
- An invitation is valid for 7 days, works once, and only for an account with the invited address. Its token is in the answer to `POST /invitations` and nowhere else, not even when the request is repeated with the same `Idempotency-Key`. The platform sends no e-mail yet, so the administrator passes the token on.
- When a member is removed or gets another role, the open invitations this member sent become void.
- A new team gets a queue of the same name. A name that a team or queue of the organization already has returns 409 `NAME_TAKEN`.
- Every refusal is written to the audit log.

Rules for API keys:

- A key has the form `nxk_<id>_<secret>`. It is in the answer to `POST /api-keys` and nowhere else; lists show `nxk_<id>`. The database holds only its SHA-256 value.
- Scopes are permissions from the table above. The creator must have each of them, except `apikey:manage`, which no key can have. If the owner later loses a right, the key loses it too.
- Without the scope the answer is 403 `SCOPE_MISSING`. `GET /me` works with every key; passwords, sessions and invitations need a login.
- A key works only in the organization where it was made, also for a Super Admin, and not with `X-Org-Id`.
- A key ends when it expires or is revoked, or when its owner is disabled or leaves the organization. After a return the old keys stay void.
- If a request has both a bearer token and a key, the token counts. The time of the last use is exact to a minute.

## 4. Errors

Errors follow RFC 9457 (`application/problem+json`):

```json
{
  "type": "https://nexus.example/errors/EXCEEDS_QUOTA",
  "title": "The request is larger than the team's quota",
  "status": 422,
  "code": "EXCEEDS_QUOTA",
  "detail": "8 GPUs were requested. The limit of team vision is 4.",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "errors": [{ "field": "resources.gpu", "code": "EXCEEDS_QUOTA", "message": "At most 4" }]
}
```

| Status | Codes |
|---|---|
| 400 | `MALFORMED_REQUEST`, `INVALID_CURSOR`, `ORGANIZATION_REQUIRED` |
| 401 | `NOT_AUTHENTICATED`, `TOKEN_EXPIRED`, `INVALID_CREDENTIALS` |
| 403 | `NOT_PERMITTED`, `PASSWORD_CHANGE_REQUIRED`, `SCOPE_MISSING`, `STALE_ATTEMPT` |
| 404 | `NOT_FOUND` |
| 405 | `METHOD_NOT_ALLOWED` |
| 409 | `IDEMPOTENCY_MISMATCH`, `REQUEST_IN_PROGRESS`, `VERSION_CONFLICT`, `INVALID_STATE`, `NAME_TAKEN`, `CHECKPOINT_IN_USE`, `NODE_NOT_EMPTY` |
| 413 | `BODY_TOO_LARGE`: a body may have at most 1 MiB |
| 422 | `VALIDATION_FAILED`, `INVITATION_INVALID` (in `errors`), `EXCEEDS_QUOTA`, `UNSATISFIABLE`, `PRIORITY_NOT_ALLOWED`, `IMAGE_NOT_ALLOWED`, `IMAGE_REJECTED`, `CHECKPOINT_INCOMPLETE`, `GATE_NOT_PASSED`, `BUDGET_EXCEEDED` |
| 429 | `RATE_LIMITED`, `QUEUE_FULL` |
| 500 | `INTERNAL_ERROR` |
| 503 | `NOT_READY`, `DEPENDENCY_UNAVAILABLE` |

`status` and `code` are stable. `title` and `detail` are written for people and may change. Internal details never appear.

## 5. Rate limits

| Scope | Default |
|---|---|
| Login and registration, per address; login and password change, per account | 10 per minute |
| Refresh, per address | 60 per minute |
| Reads, per user or key | 600 per minute |
| Changes, per user or key | 120 per minute |
| Job submission, per organization | 300 per minute, bursts of 100 |
| Training metrics, per attempt | 60 requests per minute, at most 500 points each |

A caller may use the whole minute at once; after that, requests become free evenly. While Redis is away, each process counts for itself, and a login is refused after 3 attempts per minute.

A query that is not valid returns 400, a body 422, and an ID of the wrong form 404.

Demo and load tests use their own configured limits and state them in the report.

## 6. Submitting a job

The blueprint's example, completed with the fields it needs to run:

```yaml
name: image-classifier
type: TRAINING
queue: default
resources:            # per node
  cpu: 8
  memory: 32Gi
  gpu: 2
  gpu_memory: 16Gi    # minimum for each GPU
execution:
  framework: pytorch
  image: registry.example/vision/train:1.4
  command: [python, train.py]
data:
  dataset: cifar10@3
distributed:
  nodes: 1
  strategy: DDP
scheduling:
  priority: HIGH
recovery:
  retries: 3
  checkpointing: true
```

Differences from the illustration in the blueprint: values are at the top level, not under `job:`; types and priorities are in capitals; `command` is a list, which avoids shell injection; an image is required.

### Validation rules

1. Schema and units are correct.
2. The caller may submit to the team and queue, and the priority is within the queue's ceiling.
3. The image is from an allowed registry, resolves to a digest and has passed its scan (from generation 3).
4. The dataset version exists and belongs to the team.
5. The request is within the quota limits.
6. At least one node, or a node type the autoscaler may add, could run the job when empty.
7. `strategy` agrees with the number of GPUs: DDP and FSDP need at least two processes.
8. `nccl` needs GPUs. `auto` selects `nccl` with GPUs and `gloo` without.
9. `preemptible: true` needs `checkpointing: true`, or an explicit note that losing progress is accepted.
10. `gpu_memory: auto` works from generation 7. Before that it is refused.

Rules 3 and 5 are not active yet (generations 3 and 2). `execution.secrets` (generation 3) and `scheduling.affinity` (generation 6) are refused until they work, so that nobody relies on them. Data sets can be created from generation 4 on; until then a job that names one is refused. `preemptible` always needs `checkpointing`, because the specification has no field for the note in rule 9.

### Details

- A body is `application/json` or `application/yaml`, at most 128 KiB and 20 levels deep. YAML follows version 1.2: `no` is a text, not false. Anchors, aliases, tags and fields that are given twice are refused with 400.
- Types are strict: `gpu: "2"` is an error. `cpu` is exact to a thousandth of a core and `memory` to a byte.
- All problems are reported at once, up to 50. If all have the same code, it is also the code of the answer; otherwise that is `VALIDATION_FAILED`.
- `team_id` can be left out if the caller may submit for only one team.
- `queue: default` means the queue with this name or, if there is none, the oldest queue of the team.
- `Idempotency-Key` is required. The same specification as JSON or YAML counts as the same request.
- `POST /jobs/validate` answers 200 also for a specification with errors. `fit` is `NOW`, `LATER` (when nodes or GPUs become free or come back) or `NEVER`. `warnings` do not prevent a submission.
- `reason` and `reason_text` say why a job is in its state. `queue_position` is given for one job while it is QUEUED, not in lists.

## 7. WebSocket

`POST /ws-tickets` gives a ticket to a person who is logged in; an API key gets none. It is valid once and for 30 seconds. `GET /api/v1/ws?ticket=<ticket>` opens the connection. The ticket is used instead of a token so that no lasting credential appears in a URL. It carries the organization of the request, also one that a Super Admin chose with `X-Org-Id`. Without a valid ticket the answer is 403. If live updates are not available, `POST /ws-tickets` answers 503 or the connection is refused; the client then asks the API at intervals.

```json
{ "op": "subscribe", "topics": ["job:0197f0c1-...", "cluster"] }
{ "topic": "job:0197f0c1-...", "type": "changed", "entity": "job", "id": "0197f0c1-...", "version": 7 }
{ "topic": "run:0197f0d3-...", "type": "metrics", "points": [{ "name": "loss", "step": 1200, "value": 0.412 }] }
{ "type": "subscribed", "topics": ["cluster"] }
{ "type": "refused", "topic": "job:0197f0c1-...", "code": "NOT_FOUND" }
{ "type": "alive" }
```

`unsubscribe` works like `subscribe` and has no answer. After `subscribed`, no change is left out, so the client reads the present state from the API after this message and not before. Several changes of the same thing can arrive as one message, with the newest version.

| Topic | Tells about | Gen |
|---|---|---|
| `jobs` | Each job that the caller may read | 1 |
| `job:{id}` | One job | 1 |
| `cluster` | Any node or GPU. Without its ID, because the node can belong to another organization | 1 |
| `node:{id}` | One node and its GPUs | 1 |
| `run:{id}` | Metric points of a training run | 4 |
| `logs:{job_id}` | New lines of a log | 3 |
| `incidents` | Incidents | 5 |

Load, memory and heartbeats of nodes change all the time and give no message.

Permission is checked when subscribing and again every 60 seconds. A topic that is no longer allowed ends with `refused`. When the session or the membership has ended, the connection closes with code 4401.

| Limit | Value |
|---|---|
| Size of a message to the server | 16 KiB |
| Messages to the server | 120 per minute and person |
| Topics of a connection | 100 |
| Connections of a person | 30 per api process |
| Messages that wait for a slow client | 1,000, then the connection closes with 1013; the client reconnects and refetches |

The server sends `alive` after 20 seconds without another message. A client that hears nothing for 45 seconds should connect again, with a growing time between attempts.
