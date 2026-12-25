# NEXUS Database Design

PostgreSQL 18 is the source of truth. The complete definition is [schema.sql](schema.sql): 47 tables, including all 16 the blueprint asks for.

Run `bash docs/database/verify.sh` to load the schema in a throwaway container and test its guarantees. The script needs Docker and leaves nothing behind.

## 1. Relationships

### Tenants and access

```mermaid
erDiagram
  organizations ||--o{ teams : has
  organizations ||--o{ memberships : has
  users ||--o{ memberships : holds
  teams |o--o{ memberships : "limits scope"
  roles ||--o{ memberships : grants
  organizations ||--o{ invitations : sends
  users ||--o{ sessions : opens
  users ||--o{ api_keys : creates
  organizations ||--o{ secrets : owns
  organizations ||--o{ audit_logs : records
```

### Jobs and allocation

```mermaid
erDiagram
  teams ||--o{ jobs : owns
  queues ||--o{ jobs : holds
  jobs ||--o{ job_events : "has history"
  jobs ||--o{ job_attempts : "runs as"
  job_attempts ||--o{ allocations : "one per node"
  nodes ||--o{ allocations : hosts
  allocations ||--o{ allocation_gpus : reserves
  gpus ||--o{ allocation_gpus : "held by, one active"
  node_pools ||--o{ nodes : groups
  nodes ||--o{ gpus : contains
  jobs ||--o{ scheduling_decisions : "explained by"
  scheduling_policies ||--o{ scheduling_decisions : "applied in"
  jobs {
    uuid id PK
    uuid org_id FK
    job_state state
    jsonb spec
    bigint fencing_token
    int version
  }
  job_attempts {
    uuid id PK
    uuid job_id FK
    int attempt_no UK
    bigint fencing_token UK
    failure_class failure
  }
  allocations {
    uuid id PK
    uuid attempt_id FK
    uuid node_id FK
    allocation_state state
    timestamptz lease_expires_at
  }
  allocation_gpus {
    uuid allocation_id PK
    uuid gpu_id PK
    timestamptz released_at
  }
```

### Training, models and intelligence

```mermaid
erDiagram
  datasets ||--o{ dataset_versions : has
  dataset_versions |o--o{ jobs : "input of"
  jobs ||--o| training_runs : produces
  training_runs ||--o{ training_metrics : records
  jobs ||--o{ checkpoints : saves
  job_attempts ||--o{ checkpoints : writes
  checkpoints ||--o{ checkpoint_files : "consists of"
  checkpoints |o--o{ job_attempts : "restored by"
  models ||--o{ model_versions : has
  jobs |o--o{ model_versions : produced
  job_attempts ||--o| workload_history : "summarized as"
  predictor_versions |o--o{ predictions : makes
  jobs |o--o{ predictions : about
```

## 2. Tables by generation

| Gen | Tables |
|---|---|
| 1 | organizations, users, teams, roles, memberships, invitations, sessions, api_keys, audit_logs, node_pools, bootstrap_tokens, nodes, gpus, queues, job_transitions, jobs, job_events, outbox_events, processed_events, dead_letter_events, idempotency_keys, datasets, dataset_versions (the last two are empty until Gen 4 but referenced by jobs) |
| 2 | quotas, scheduling_policies, job_attempts, allocations, allocation_gpus, scheduling_decisions |
| 3 | secrets, container_images |
| 4 | training_runs, training_metrics, models, model_versions, workload_history |
| 5 | checkpoints, checkpoint_files, incidents, incident_events |
| 6 | capacity_reservations, scaling_events |
| 7 | predictor_versions, predictions |
| 8 | cost_rates, usage_records, budgets |

Migration `0001` delivers generation 1. `0002` and `0003` change it. The permission matrix is in the code (`nexus/platform/permissions.py`), and a test compares it with the API guide.

## 3. How the required concepts are used

| Concept | Where and why |
|---|---|
| Normalization | Third normal form for transactional data. Three deliberate exceptions: resource columns in `jobs` copied from `spec` for indexing; counters in `nodes` and `quotas` maintained by trigger; `org_id` repeated in child tables for row security |
| Primary keys | UUIDv7: unique without coordination and ordered by time, so indexes stay compact |
| Foreign keys | Composite `(org_id, id)` keys make it impossible to link a job to another organization's team, queue or dataset |
| Composite and partial indexes | Queue order, open jobs, latest committed checkpoint, active allocations |
| Constraints | Capacity checks, exclusion constraint for GPUs, one open attempt per job, one active policy |
| Transactions | Placement, admission, state change with event and audit |
| Optimistic concurrency | `version` in jobs, queues and quotas; returned as ETag, required in `If-Match` |
| Pessimistic locks | Allocation only, in the fixed order given in the [LLD](../architecture/LLD.md#lock-order) |
| Row-level security | Every tenant table; closed when no tenant is set. No role may use a partition directly, because the policies would not apply |
| Partitioning | By month: decisions, training metrics, usage, audit |
| Connection pooling | SQLAlchemy pool per process, at most 60 connections in total. PgBouncer in transaction mode only if replicas make it necessary; the scheduler always connects directly |
| Migrations | Alembic, in expand, migrate, contract steps, so that the previous release keeps working. A test compares the result with `schema.sql` |

## 4. Protection against double allocation

There are four layers. Each is enough on its own against the fault next to it.

| Layer | Protects against |
|---|---|
| 1. Leader election | Wasted work by two schedulers |
| 2. Row locks and a second check | An old snapshot |
| 3. Exclusion constraint and capacity checks | Faulty code that skips layer 2 |
| 4. Reconciliation with the cluster | Differences between ledger and reality |

Layer 3 was tested alone on 2026-12-24: 32 connections made 12,800 allocation attempts on 8 GPUs without taking locks or checking first. 1,536 succeeded, 11,264 were refused by the constraint, no GPU was held twice, and all counters matched the ledger. This tests the schema, not the scheduler, which does not exist yet.

## 5. Retention

| Data | Kept for |
|---|---|
| Jobs, attempts, allocations, usage | Indefinitely |
| Audit log | 365 days |
| Scheduling decisions | 90 days |
| Training metrics | 180 days in full; summary kept in `training_runs` |
| Published outbox events | 7 days |
| Processed event IDs | 30 days, always longer than Kafka's retention of 7 days |
| Idempotency keys | 24 hours |
| Checkpoints | Last 3, plus pinned ones, plus the final one; 30 days after the job ends |
| Dead-letter events | Until handled |

## 6. Size estimate

For 1,000 jobs per day, a decision row of about 8 KB (20 nodes with score terms) and 5 stored decisions per job, `scheduling_decisions` grows by about 40 MB per day, or 3.6 GB in its 90 days. Training metrics are the largest table: 100 runs per day, 10 metrics and 5,000 logged points give 5 million rows per day. The SDK therefore limits logging to one point per second and per metric, and the server refuses more than 50 metric names per run.
