# NEXUS Event Catalogue

Events tell other parts of the system what has already happened. PostgreSQL holds the truth; an event is a notification that can arrive twice, late, or out of order.

## 1. Envelope

```json
{
  "id": "0197f0c2-7a10-7c3e-9b51-0a4f6e2d1c33",
  "type": "job.state_changed.v1",
  "occurred_at": "2027-01-15T10:22:31.120Z",
  "org_id": "0197a001-0000-7000-8000-000000000001",
  "entity_id": "0197f0c1-52aa-7d01-a3c4-9e8b7f6a5d4c",
  "entity_version": 7,
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "data": { "from_state": "QUEUED", "to_state": "SCHEDULED", "reason": null, "attempt_no": 1 }
}
```

`entity_version` increases with every change of the entity. A consumer ignores an event whose version is not higher than the one it has already applied.

## 2. Topics

| Topic | Key | Partitions | Retention |
|---|---|---|---|
| `nexus.jobs` | job ID | 12 | 7 days |
| `nexus.nodes` | node ID | 6 | 7 days |
| `nexus.training` | job ID | 12 | 7 days |
| `nexus.platform` | organization ID | 3 | 7 days |
| `nexus.<consumer>.dlq` | original key | 1 | 30 days |

Order is guaranteed only within a key. The local setup uses one broker with replication 1. Production settings are replication 3, `min.insync.replicas` 2 and producer `acks=all` with idempotence on.

## 3. Events

| Type | Published when | Main data | Consumers | Gen |
|---|---|---|---|---|
| `job.submitted.v1` | Job stored | type, team, queue | validation, live updates | 1 |
| `job.state_changed.v1` | Any transition | from, to, reason, attempt | live updates, incidents, history | 1 |
| `job.dead_lettered.v1` | Moved to the dead-letter list | failure signature | incidents | 3 |
| `allocation.reserved.v1` | Placement committed | nodes, GPUs, lease | execution | 2 |
| `allocation.released.v1` | Resources free | reason, duration | scheduler wake-up, metering | 2 |
| `node.registered.v1` | New node | inventory | live updates, autoscaler | 1 |
| `node.state_changed.v1` | READY, SUSPECT, LOST and so on | from, to | recovery, incidents | 1 |
| `gpu.health_changed.v1` | Health change | node, GPU, from, to, reason | incidents, scheduler wake-up | 1 |
| `quota.changed.v1` | Limit edited | scope, old, new | scheduler wake-up | 2 |
| `policy.activated.v1` | New scheduling policy | policy version | scheduler | 2 |
| `training.progressed.v1` | At most every 10 s per run | step, epoch, latest values | live updates, stall detection | 4 |
| `checkpoint.committed.v1` | Checkpoint usable | step, size | verification, retention | 5 |
| `checkpoint.failed.v1` | Upload or check failed | step, reason | incidents | 5 |
| `incident.opened.v1`, `incident.resolved.v1` | Incident change | severity, kind | notification | 5 |
| `scaling.requested.v1`, `scaling.finished.v1` | Scaling action | pool, from, to | provider, live updates | 6 |
| `predictor.activated.v1` | New model active | task, version | intelligence | 7 |
| `budget.threshold_reached.v1` | Warning or stop level | team, percent | notification, admission | 8 |

## 4. Delivery rules

**Publishing.** The relay reads unpublished rows in ID order, sends them, and marks them only after Kafka has confirmed. A crash between the two steps causes a duplicate, never a loss. One relay is active at a time, chosen by advisory lock, which preserves order per key. IDs are assigned before commit, so two transactions on *different* entities can appear in either order; changes to the *same* entity are serialized by its row lock.

**Until generation 3** the relay in the worker process calls the consumers directly, with the same rules: it marks an event after all consumers have handled it. If one fails, only later events with the same key wait.

**Live updates.** At its first attempt with an event about a job, node or GPU, the relay also publishes a hint in Redis: entity, ID, version, organization and team, no content. Each api process passes it on to the clients that may know of it. Hints are not stored, and one can get lost. So an api process that loses Redis closes its live connections, and the clients read everything again.

**Consuming.** In one transaction: insert into `processed_events`; if the row exists, skip; apply the effect; commit. Then commit the Kafka offset. For effects outside the database, such as email, the event ID is used as the idempotency key.

**Failure.** A temporary error is retried in place, 5 times over about 30 seconds. A permanent error, or one that lasts longer, sends the event to the dead-letter topic and to `dead_letter_events`, and the partition moves on. Admins can replay it. Replay is safe because consumers remove duplicates.

**Kafka down.** The outbox grows and an alert fires when the oldest row is more than 60 seconds old. Jobs are still accepted, scheduled and executed, because no step on that path waits for Kafka.

## 5. Versioning

Adding an optional field keeps the version. Removing a field, or changing its meaning, creates `.v2`. Both versions are published until no consumer uses the old one. Each event is a class in the module that sends it. `task events` writes its JSON Schema to `contracts/events/`, and CI fails if the two differ, so every change of the form is visible in the review. The automatic comparison with the previous release starts with `v0.1.0`.
