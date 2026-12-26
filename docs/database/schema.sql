-- NEXUS reference schema, PostgreSQL 18
-- Design baseline. In the implementation it is delivered as Alembic migrations, generation by
-- generation; see ERD.md for which table arrives when.
-- Rules: UUIDv7 keys; timestamptz only; money in millionths of a currency unit; bytes and
-- milli-CPU as integers; every tenant table has org_id and row-level security.

BEGIN;

CREATE SCHEMA nexus;
SET LOCAL search_path = nexus, public;

-- ---------------------------------------------------------------- roles
-- The migration role owns the tables. nexus_api is limited by row-level security.
-- nexus_system (scheduler, worker) works across tenants. Passwords are set at deployment.
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'nexus_api') THEN
    CREATE ROLE nexus_api LOGIN NOBYPASSRLS; END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'nexus_system') THEN
    CREATE ROLE nexus_system LOGIN BYPASSRLS; END IF;
END $$;

-- Tenant and user of the current transaction. NULL when not set, so queries return no rows.
CREATE FUNCTION current_org() RETURNS uuid LANGUAGE sql STABLE
  AS $$ SELECT nullif(current_setting('nexus.org_id', true), '')::uuid $$;
CREATE FUNCTION current_app_user() RETURNS uuid LANGUAGE sql STABLE
  AS $$ SELECT nullif(current_setting('nexus.user_id', true), '')::uuid $$;

-- ---------------------------------------------------------------- types
CREATE TYPE job_state AS ENUM ('SUBMITTED','VALIDATING','QUEUED','SCHEDULED','ALLOCATING','RUNNING',
  'COMPLETED','FAILED','CANCELLED','RETRYING','SUSPENDED','RECOVERING');
CREATE TYPE job_type AS ENUM ('TRAINING','FINE_TUNING','EVALUATION','INFERENCE','PREPROCESSING',
  'DISTRIBUTED_TRAINING','BATCH');
CREATE TYPE priority_class AS ENUM ('LOW','NORMAL','HIGH','CRITICAL');
CREATE TYPE node_state AS ENUM ('REGISTERING','READY','SUSPECT','LOST','DRAINING','REMOVED');
CREATE TYPE gpu_health AS ENUM ('HEALTHY','DEGRADED','UNHEALTHY','MISSING');
CREATE TYPE allocation_state AS ENUM ('RESERVED','ACTIVE','RELEASING','RELEASED');
CREATE TYPE attempt_state AS ENUM ('PENDING','STARTING','RUNNING','SUCCEEDED','FAILED','STOPPED');
CREATE TYPE checkpoint_state AS ENUM ('UPLOADING','COMMITTED','CORRUPT','ABANDONED','DELETED');
CREATE TYPE failure_class AS ENUM ('USER_ERROR','OOM_GPU','OOM_HOST','IMAGE_ERROR','INFRA_ERROR',
  'TIMEOUT','PREEMPTED','VALIDATION_FAILED','QUEUE_TIMEOUT');
CREATE TYPE quota_scope AS ENUM ('ORGANIZATION','TEAM','QUEUE');

-- ---------------------------------------------------------------- identity and tenants
CREATE TABLE organizations (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  name text NOT NULL UNIQUE CHECK (length(name) BETWEEN 2 AND 80),
  slug text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,40}$'),
  status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','SUSPENDED','DELETED')),
  fair_share_weight numeric(8,3) NOT NULL DEFAULT 1 CHECK (fair_share_weight > 0),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE users (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  email text NOT NULL,
  display_name text NOT NULL,
  password_hash text,                       -- Argon2id; NULL for OIDC-only users
  oidc_issuer text,
  oidc_subject text,
  is_super_admin boolean NOT NULL DEFAULT false,
  status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('PENDING','ACTIVE','DISABLED')),
  failed_logins int NOT NULL DEFAULT 0,
  locked_until timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (oidc_issuer, oidc_subject),
  CHECK ((oidc_issuer IS NULL) = (oidc_subject IS NULL))
);
CREATE UNIQUE INDEX users_email_uq ON users (lower(email));

CREATE TABLE teams (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL REFERENCES organizations,
  name text NOT NULL,
  fair_share_weight numeric(8,3) NOT NULL DEFAULT 1 CHECK (fair_share_weight > 0),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (org_id, name),
  UNIQUE (org_id, id)                       -- target for tenant-safe foreign keys
);

CREATE TABLE roles (
  id text PRIMARY KEY,
  description text NOT NULL
);
INSERT INTO roles VALUES
  ('SUPER_ADMIN','Entire infrastructure'), ('ORG_ADMIN','Organization management'),
  ('TEAM_MANAGER','Team and workload management'), ('ML_ENGINEER','Submit and manage AI jobs'),
  ('VIEWER','Read-only access');

CREATE TABLE memberships (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL REFERENCES organizations,
  user_id uuid NOT NULL REFERENCES users,
  team_id uuid,                             -- NULL means the role applies to the organization
  role_id text NOT NULL REFERENCES roles CHECK (role_id <> 'SUPER_ADMIN'),
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id),
  UNIQUE NULLS NOT DISTINCT (org_id, user_id, team_id),
  CHECK (role_id <> 'ORG_ADMIN' OR team_id IS NULL),
  CHECK (role_id NOT IN ('TEAM_MANAGER','ML_ENGINEER') OR team_id IS NOT NULL)
);
CREATE INDEX memberships_user_ix ON memberships (user_id);

CREATE TABLE invitations (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL REFERENCES organizations,
  team_id uuid,
  email text NOT NULL,
  role_id text NOT NULL REFERENCES roles CHECK (role_id <> 'SUPER_ADMIN'),
  token_hash bytea NOT NULL UNIQUE,
  invited_by uuid NOT NULL REFERENCES users,
  expires_at timestamptz NOT NULL,
  accepted_at timestamptz,
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id)
);

CREATE TABLE sessions (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  user_id uuid NOT NULL REFERENCES users,
  refresh_hash bytea NOT NULL UNIQUE,
  family_hash bytea NOT NULL UNIQUE,        -- same family, other refresh_hash: an old token was used again
  org_id uuid REFERENCES organizations,     -- the chosen organization
  user_agent text,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  refreshed_at timestamptz                  -- the same token again within 10 s is a repetition, not a theft
);
CREATE INDEX sessions_user_ix ON sessions (user_id) WHERE revoked_at IS NULL;

CREATE TABLE api_keys (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL REFERENCES organizations,
  user_id uuid NOT NULL REFERENCES users,
  name text NOT NULL,
  prefix text NOT NULL UNIQUE,              -- shown in lists
  secret_hash bytea NOT NULL,
  scopes text[] NOT NULL CHECK (cardinality(scopes) > 0),
  expires_at timestamptz,
  last_used_at timestamptz,
  revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE secrets (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL REFERENCES organizations,
  team_id uuid,
  name text NOT NULL,
  ciphertext bytea NOT NULL,                -- AES-256-GCM with a per-secret data key
  wrapped_key bytea NOT NULL,
  key_version int NOT NULL,
  created_by uuid NOT NULL REFERENCES users,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id),
  UNIQUE NULLS NOT DISTINCT (org_id, team_id, name)
);

-- ---------------------------------------------------------------- infrastructure
CREATE TABLE node_pools (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid REFERENCES organizations,     -- NULL means shared by all
  name text NOT NULL UNIQUE,
  provider text NOT NULL DEFAULT 'MANUAL' CHECK (provider IN ('MANUAL','SIMULATED','TERRAFORM')),
  node_template jsonb NOT NULL DEFAULT '{}',
  min_nodes int NOT NULL DEFAULT 0 CHECK (min_nodes >= 0),
  max_nodes int NOT NULL DEFAULT 100,
  schedule jsonb NOT NULL DEFAULT '[]',
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (max_nodes >= min_nodes)
);

CREATE TABLE bootstrap_tokens (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  pool_id uuid NOT NULL REFERENCES node_pools,
  token_hash bytea NOT NULL UNIQUE,
  created_by uuid NOT NULL REFERENCES users,
  expires_at timestamptz NOT NULL,
  used_at timestamptz,
  used_by_node uuid
);

CREATE TABLE nodes (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  pool_id uuid NOT NULL REFERENCES node_pools,
  org_id uuid REFERENCES organizations,     -- copied from the pool; NULL means shared
  hostname text NOT NULL,
  k8s_node_name text,
  state node_state NOT NULL DEFAULT 'REGISTERING',
  cordoned boolean NOT NULL DEFAULT false,
  simulated boolean NOT NULL DEFAULT false,
  labels jsonb NOT NULL DEFAULT '{}',
  agent_version text,
  cert_serial text,
  cert_previous_serial text,                -- used for the last renewal; valid too, because its answer can be lost
  cert_expires_at timestamptz,              -- of cert_serial
  cpu_total_millis bigint NOT NULL CHECK (cpu_total_millis > 0),
  cpu_allocatable_millis bigint NOT NULL,
  cpu_allocated_millis bigint NOT NULL DEFAULT 0,
  mem_total_bytes bigint NOT NULL CHECK (mem_total_bytes > 0),
  mem_allocatable_bytes bigint NOT NULL,
  mem_allocated_bytes bigint NOT NULL DEFAULT 0,
  mem_available_bytes bigint,               -- measured, separate from allocated
  disk_total_bytes bigint,
  disk_free_bytes bigint,
  network jsonb NOT NULL DEFAULT '[]',
  topology jsonb NOT NULL DEFAULT '{}',
  inventory_version bigint NOT NULL DEFAULT 0,
  version int NOT NULL DEFAULT 1,           -- of the state, for events
  agent_connection uuid,                    -- the newest one; reports of an older one are refused
  agent_session uuid,                       -- one run of the agent process
  agent_sequence bigint NOT NULL DEFAULT 0, -- everything of the session up to here is stored
  last_heartbeat_at timestamptz,
  state_changed_at timestamptz NOT NULL DEFAULT now(),
  created_at timestamptz NOT NULL DEFAULT now(),
  -- last barrier against overcommitment
  CONSTRAINT nodes_cpu_capacity CHECK (cpu_allocated_millis BETWEEN 0 AND cpu_allocatable_millis),
  CONSTRAINT nodes_mem_capacity CHECK (mem_allocated_bytes BETWEEN 0 AND mem_allocatable_bytes)
);
CREATE UNIQUE INDEX nodes_hostname_uq ON nodes (hostname) WHERE state <> 'REMOVED';
CREATE INDEX nodes_liveness_ix ON nodes (last_heartbeat_at) WHERE state IN ('READY','SUSPECT','DRAINING');

CREATE TABLE gpus (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  node_id uuid NOT NULL REFERENCES nodes,
  uuid text NOT NULL UNIQUE,                -- hardware identity from NVML
  device_index int NOT NULL,
  model text NOT NULL,
  architecture text,
  mem_total_bytes bigint NOT NULL CHECK (mem_total_bytes > 0),
  driver_version text,
  cuda_version text,
  health gpu_health NOT NULL DEFAULT 'HEALTHY',
  version int NOT NULL DEFAULT 1,           -- of the health, for events
  -- latest sample; NULL means "not available", never zero
  mem_used_bytes bigint,
  utilization_pct numeric(5,2),
  temperature_c numeric(5,1),
  power_watts numeric(7,2),
  sampled_at timestamptz,
  UNIQUE (id, node_id)
);
CREATE INDEX gpus_node_ix ON gpus (node_id);
CREATE INDEX gpus_match_ix ON gpus (model, mem_total_bytes) WHERE health = 'HEALTHY';

-- ---------------------------------------------------------------- queues, quotas, policies
CREATE TABLE queues (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL REFERENCES organizations,
  team_id uuid,
  name text NOT NULL,
  weight numeric(8,3) NOT NULL DEFAULT 1 CHECK (weight > 0),
  max_queued int NOT NULL DEFAULT 1000 CHECK (max_queued > 0),
  max_wait interval,
  max_priority priority_class NOT NULL DEFAULT 'HIGH',
  paused boolean NOT NULL DEFAULT false,
  version int NOT NULL DEFAULT 1,
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id),
  UNIQUE (org_id, name),
  UNIQUE (org_id, id)
);

CREATE TABLE quotas (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL REFERENCES organizations,
  scope quota_scope NOT NULL,
  scope_id uuid NOT NULL,                   -- organization, team or queue
  max_gpus int CHECK (max_gpus >= 0),       -- NULL means unlimited
  max_cpu_millis bigint CHECK (max_cpu_millis >= 0),
  max_mem_bytes bigint CHECK (max_mem_bytes >= 0),
  max_running_jobs int CHECK (max_running_jobs >= 0),
  max_queued_jobs int CHECK (max_queued_jobs >= 0),
  used_gpus int NOT NULL DEFAULT 0 CHECK (used_gpus >= 0),
  used_cpu_millis bigint NOT NULL DEFAULT 0 CHECK (used_cpu_millis >= 0),
  used_mem_bytes bigint NOT NULL DEFAULT 0 CHECK (used_mem_bytes >= 0),
  version int NOT NULL DEFAULT 1,
  UNIQUE (scope, scope_id),
  CHECK (scope <> 'ORGANIZATION' OR scope_id = org_id)
);

CREATE TABLE scheduling_policies (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  name text NOT NULL,
  version int NOT NULL,
  algorithm text NOT NULL,
  weights jsonb NOT NULL,
  params jsonb NOT NULL DEFAULT '{}',
  active boolean NOT NULL DEFAULT false,
  created_by uuid REFERENCES users,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (name, version)
);
CREATE UNIQUE INDEX one_active_policy ON scheduling_policies (active) WHERE active;

CREATE TABLE capacity_reservations (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL REFERENCES organizations,
  team_id uuid,
  selector jsonb NOT NULL,
  gpus int NOT NULL CHECK (gpus > 0),
  during tstzrange NOT NULL CHECK (NOT isempty(during)),
  created_by uuid NOT NULL REFERENCES users,
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id)
);

-- ---------------------------------------------------------------- data and images
CREATE TABLE datasets (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL REFERENCES organizations,
  team_id uuid NOT NULL,
  name text NOT NULL,
  description text,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id),
  UNIQUE (org_id, team_id, name),
  UNIQUE (org_id, id)
);
CREATE TABLE dataset_versions (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL,
  dataset_id uuid NOT NULL,
  version int NOT NULL,
  uri text NOT NULL,
  size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
  sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  schema_info jsonb NOT NULL DEFAULT '{}',
  derived_from uuid REFERENCES dataset_versions,
  created_by_job uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, dataset_id) REFERENCES datasets (org_id, id),
  UNIQUE (dataset_id, version),
  UNIQUE (org_id, id)
);
CREATE TABLE container_images (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid REFERENCES organizations,     -- NULL means platform image
  reference text NOT NULL,
  digest text NOT NULL CHECK (digest ~ '^sha256:[0-9a-f]{64}$'),
  scan_status text NOT NULL DEFAULT 'PENDING' CHECK (scan_status IN ('PENDING','PASSED','REJECTED','ERROR')),
  scan_summary jsonb NOT NULL DEFAULT '{}',
  scanned_at timestamptz,
  UNIQUE NULLS NOT DISTINCT (org_id, reference, digest)
);

-- ---------------------------------------------------------------- jobs
CREATE TABLE job_transitions (
  from_state job_state NOT NULL,
  to_state job_state NOT NULL,
  PRIMARY KEY (from_state, to_state)
);
INSERT INTO job_transitions VALUES
  ('SUBMITTED','VALIDATING'),
  ('VALIDATING','QUEUED'), ('VALIDATING','FAILED'),
  ('QUEUED','SCHEDULED'), ('QUEUED','FAILED'),
  ('SCHEDULED','ALLOCATING'), ('SCHEDULED','QUEUED'),
  ('ALLOCATING','RUNNING'), ('ALLOCATING','QUEUED'), ('ALLOCATING','FAILED'),
  ('RUNNING','COMPLETED'), ('RUNNING','FAILED'), ('RUNNING','RETRYING'),
  ('RUNNING','RECOVERING'), ('RUNNING','SUSPENDED'),
  ('RETRYING','QUEUED'),
  ('RECOVERING','QUEUED'), ('RECOVERING','FAILED'),
  ('SUSPENDED','QUEUED'),
  ('SUBMITTED','CANCELLED'), ('VALIDATING','CANCELLED'), ('QUEUED','CANCELLED'),
  ('SCHEDULED','CANCELLED'), ('ALLOCATING','CANCELLED'), ('RUNNING','CANCELLED'),
  ('RETRYING','CANCELLED'), ('RECOVERING','CANCELLED'), ('SUSPENDED','CANCELLED');

CREATE TABLE jobs (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL REFERENCES organizations,
  team_id uuid NOT NULL,
  queue_id uuid NOT NULL,
  submitted_by uuid NOT NULL REFERENCES users,
  name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
  type job_type NOT NULL,
  state job_state NOT NULL DEFAULT 'SUBMITTED',
  state_reason text,
  state_detail jsonb NOT NULL DEFAULT '{}',
  priority priority_class NOT NULL DEFAULT 'NORMAL',
  spec jsonb NOT NULL,                      -- complete specification as submitted
  spec_hash bytea NOT NULL,
  fingerprint bytea NOT NULL,               -- groups similar workloads for prediction
  -- values used in scheduling, copied from the specification; per node
  num_nodes int NOT NULL DEFAULT 1 CHECK (num_nodes BETWEEN 1 AND 64),
  cpu_millis bigint NOT NULL CHECK (cpu_millis > 0),
  mem_bytes bigint NOT NULL CHECK (mem_bytes > 0),
  gpus_per_node int NOT NULL DEFAULT 0 CHECK (gpus_per_node BETWEEN 0 AND 16),
  gpu_models text[],
  gpu_mem_bytes bigint CHECK (gpu_mem_bytes > 0),   -- minimum memory of each GPU
  image_digest text,
  dataset_version_id uuid,
  timeout interval NOT NULL DEFAULT '24 hours' CHECK (timeout > interval '0'),
  max_retries int NOT NULL DEFAULT 0 CHECK (max_retries BETWEEN 0 AND 10),
  max_recoveries int NOT NULL DEFAULT 5 CHECK (max_recoveries BETWEEN 0 AND 50),
  retries_used int NOT NULL DEFAULT 0,
  recoveries_used int NOT NULL DEFAULT 0,
  preemptions int NOT NULL DEFAULT 0,
  checkpointing boolean NOT NULL DEFAULT false,
  preemptible boolean NOT NULL DEFAULT false,
  deadline_at timestamptz,
  not_before timestamptz,                   -- end of retry backoff
  cancel_requested_at timestamptz,
  suspend_requested_at timestamptz,
  preempt_requested_at timestamptz,
  current_attempt int NOT NULL DEFAULT 0,
  fencing_token bigint NOT NULL DEFAULT 0,
  retried_from uuid REFERENCES jobs,
  dead_lettered_at timestamptz,
  version int NOT NULL DEFAULT 1,
  submitted_at timestamptz NOT NULL DEFAULT now(),
  queued_at timestamptz,
  started_at timestamptz,
  finished_at timestamptz,
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id),
  FOREIGN KEY (org_id, queue_id) REFERENCES queues (org_id, id),
  FOREIGN KEY (org_id, dataset_version_id) REFERENCES dataset_versions (org_id, id),
  UNIQUE (org_id, id)
);
CREATE INDEX jobs_queue_ix ON jobs (queue_id, priority DESC, submitted_at) WHERE state = 'QUEUED';
CREATE INDEX jobs_list_ix ON jobs (org_id, team_id, submitted_at DESC);
CREATE INDEX jobs_open_ix ON jobs (state) WHERE state NOT IN ('COMPLETED','FAILED','CANCELLED');
CREATE INDEX jobs_fingerprint_ix ON jobs (fingerprint, finished_at DESC);

CREATE FUNCTION enforce_job_state() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.state <> 'SUBMITTED' THEN
      RAISE EXCEPTION 'a job must start as SUBMITTED' USING ERRCODE = 'check_violation'; END IF;
    RETURN NEW;
  END IF;
  IF NEW.state IS DISTINCT FROM OLD.state AND NOT EXISTS (
      SELECT FROM nexus.job_transitions WHERE from_state = OLD.state AND to_state = NEW.state) THEN
    RAISE EXCEPTION 'invalid job transition % -> %', OLD.state, NEW.state USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.fencing_token < OLD.fencing_token THEN
    RAISE EXCEPTION 'fencing token may not decrease' USING ERRCODE = 'check_violation'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER jobs_state_guard BEFORE INSERT OR UPDATE ON jobs
  FOR EACH ROW EXECUTE FUNCTION enforce_job_state();

CREATE TABLE job_events (                   -- history shown to users
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL,
  job_id uuid NOT NULL,
  attempt_no int,
  kind text NOT NULL,
  from_state job_state,
  to_state job_state,
  reason text,
  detail jsonb NOT NULL DEFAULT '{}',
  actor text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, job_id) REFERENCES jobs (org_id, id)
);
CREATE INDEX job_events_ix ON job_events (job_id, id);

CREATE TABLE job_attempts (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL,
  job_id uuid NOT NULL,
  attempt_no int NOT NULL CHECK (attempt_no > 0),
  fencing_token bigint NOT NULL,
  state attempt_state NOT NULL DEFAULT 'PENDING',
  restore_checkpoint_id uuid,
  failure failure_class,
  failure_signature text,
  exit_code int,
  failure_detail jsonb NOT NULL DEFAULT '{}',
  failure_detected_at timestamptz,
  resumed_at timestamptz,                   -- first new training step after recovery
  lost_steps bigint,
  created_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz,
  finished_at timestamptz,
  FOREIGN KEY (org_id, job_id) REFERENCES jobs (org_id, id),
  UNIQUE (job_id, attempt_no),
  UNIQUE (job_id, fencing_token),
  UNIQUE (org_id, id)
);
CREATE UNIQUE INDEX one_open_attempt ON job_attempts (job_id)
  WHERE state IN ('PENDING','STARTING','RUNNING');

-- ---------------------------------------------------------------- allocation ledger
CREATE TABLE allocations (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL,
  team_id uuid NOT NULL,
  queue_id uuid NOT NULL,
  attempt_id uuid NOT NULL,
  node_id uuid NOT NULL REFERENCES nodes,
  node_rank int NOT NULL CHECK (node_rank >= 0),
  state allocation_state NOT NULL DEFAULT 'RESERVED',
  cpu_millis bigint NOT NULL CHECK (cpu_millis > 0),
  mem_bytes bigint NOT NULL CHECK (mem_bytes > 0),
  gpu_count int NOT NULL DEFAULT 0 CHECK (gpu_count >= 0),
  lease_expires_at timestamptz,
  reserved_at timestamptz NOT NULL DEFAULT now(),
  activated_at timestamptz,
  released_at timestamptz,
  release_reason text,
  FOREIGN KEY (org_id, attempt_id) REFERENCES job_attempts (org_id, id),
  UNIQUE (attempt_id, node_rank),
  UNIQUE (attempt_id, node_id),
  UNIQUE (id, node_id),
  CHECK ((state = 'RELEASED') = (released_at IS NOT NULL)),
  CHECK (state <> 'RESERVED' OR lease_expires_at IS NOT NULL)
);
CREATE INDEX allocations_node_ix ON allocations (node_id) WHERE state <> 'RELEASED';
CREATE INDEX allocations_lease_ix ON allocations (lease_expires_at) WHERE state = 'RESERVED';

CREATE TABLE allocation_gpus (
  allocation_id uuid NOT NULL,
  node_id uuid NOT NULL,
  gpu_id uuid NOT NULL,
  released_at timestamptz,
  PRIMARY KEY (allocation_id, gpu_id),
  FOREIGN KEY (allocation_id, node_id) REFERENCES allocations (id, node_id),
  FOREIGN KEY (gpu_id, node_id) REFERENCES gpus (id, node_id),   -- the GPU is on that node
  -- A GPU has at most one active holder. Deferrable, so that two jobs on a node can swap
  -- identities in one transaction (ADR-0005).
  CONSTRAINT one_active_holder_per_gpu
    EXCLUDE USING btree (gpu_id WITH =) WHERE (released_at IS NULL) DEFERRABLE INITIALLY IMMEDIATE
);

-- Keeps node and quota counters equal to the ledger, and enforces quotas on new allocations.
CREATE FUNCTION apply_allocation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE q nexus.quotas; sign int;
BEGIN
  IF TG_OP = 'INSERT' THEN sign := 1;
  ELSIF OLD.state <> 'RELEASED' AND NEW.state = 'RELEASED' THEN sign := -1;
  ELSIF OLD.state = 'RELEASED' AND NEW.state <> 'RELEASED' THEN
    RAISE EXCEPTION 'a released allocation cannot be reused' USING ERRCODE = 'check_violation';
  ELSIF (OLD.cpu_millis, OLD.mem_bytes, OLD.gpu_count, OLD.node_id)
     IS DISTINCT FROM (NEW.cpu_millis, NEW.mem_bytes, NEW.gpu_count, NEW.node_id) THEN
    RAISE EXCEPTION 'allocation size is fixed' USING ERRCODE = 'check_violation';
  ELSE RETURN NEW;
  END IF;

  FOR q IN
    UPDATE nexus.quotas SET
      used_gpus = used_gpus + sign * NEW.gpu_count,
      used_cpu_millis = used_cpu_millis + sign * NEW.cpu_millis,
      used_mem_bytes = used_mem_bytes + sign * NEW.mem_bytes
    WHERE (scope = 'ORGANIZATION' AND scope_id = NEW.org_id)
       OR (scope = 'TEAM' AND scope_id = NEW.team_id)
       OR (scope = 'QUEUE' AND scope_id = NEW.queue_id)
    RETURNING *
  LOOP
    IF sign = 1 AND (q.used_gpus > q.max_gpus OR q.used_cpu_millis > q.max_cpu_millis
                     OR q.used_mem_bytes > q.max_mem_bytes) THEN
      RAISE EXCEPTION 'quota exceeded for % %', q.scope, q.scope_id USING ERRCODE = 'check_violation';
    END IF;
  END LOOP;

  UPDATE nexus.nodes SET
    cpu_allocated_millis = cpu_allocated_millis + sign * NEW.cpu_millis,
    mem_allocated_bytes = mem_allocated_bytes + sign * NEW.mem_bytes
  WHERE id = NEW.node_id;

  IF sign = -1 THEN
    UPDATE nexus.allocation_gpus SET released_at = NEW.released_at
    WHERE allocation_id = NEW.id AND released_at IS NULL;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER allocations_apply AFTER INSERT OR UPDATE ON allocations
  FOR EACH ROW EXECUTE FUNCTION apply_allocation();

CREATE TABLE scheduling_decisions (
  id uuid NOT NULL DEFAULT uuidv7(),
  org_id uuid NOT NULL,
  job_id uuid NOT NULL,
  attempt_id uuid,
  policy_id uuid NOT NULL,
  outcome text NOT NULL CHECK (outcome IN ('PLACED','WAITING','RESERVED','PREEMPTING','CONFLICT')),
  reason text,
  candidates jsonb NOT NULL,                -- per node: refusal reason, or score terms
  inputs jsonb NOT NULL,                    -- enough to recompute the score
  duration_us int NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id, created_at)
) PARTITION BY RANGE (created_at);
CREATE INDEX decisions_job_ix ON scheduling_decisions (job_id, created_at DESC);

-- ---------------------------------------------------------------- training
CREATE TABLE training_runs (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL,
  job_id uuid NOT NULL,
  experiment text NOT NULL DEFAULT 'default',
  framework text NOT NULL DEFAULT 'pytorch',
  strategy text NOT NULL DEFAULT 'SINGLE'
    CHECK (strategy IN ('SINGLE','DDP','FSDP','MODEL_PARALLEL','PIPELINE')),
  world_size int NOT NULL DEFAULT 1 CHECK (world_size > 0),
  hyperparameters jsonb NOT NULL DEFAULT '{}',
  environment jsonb NOT NULL DEFAULT '{}',  -- code revision, image, seeds, library versions
  last_step bigint NOT NULL DEFAULT 0,
  last_epoch int NOT NULL DEFAULT 0,
  last_progress_at timestamptz,
  summary jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, job_id) REFERENCES jobs (org_id, id),
  UNIQUE (job_id),
  UNIQUE (org_id, id)
);
CREATE TABLE training_metrics (
  org_id uuid NOT NULL,
  run_id uuid NOT NULL,
  attempt_no int NOT NULL,
  name text NOT NULL,
  step bigint NOT NULL,
  value double precision NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (run_id, name, step, attempt_no, recorded_at)
) PARTITION BY RANGE (recorded_at);

CREATE TABLE checkpoints (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL,
  job_id uuid NOT NULL,
  attempt_id uuid NOT NULL,
  fencing_token bigint NOT NULL,
  step bigint NOT NULL CHECK (step >= 0),
  epoch int NOT NULL DEFAULT 0,
  world_size int NOT NULL CHECK (world_size > 0),
  state checkpoint_state NOT NULL DEFAULT 'UPLOADING',
  uri_prefix text NOT NULL UNIQUE,
  format text NOT NULL,
  expected_files int NOT NULL CHECK (expected_files > 0),
  size_bytes bigint,
  manifest_sha256 text,
  pinned boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  committed_at timestamptz,
  verified_at timestamptz,
  FOREIGN KEY (org_id, job_id) REFERENCES jobs (org_id, id),
  FOREIGN KEY (org_id, attempt_id) REFERENCES job_attempts (org_id, id),
  UNIQUE (attempt_id, step)
);
CREATE INDEX checkpoints_latest_ix ON checkpoints (job_id, step DESC) WHERE state = 'COMMITTED';
ALTER TABLE job_attempts ADD FOREIGN KEY (restore_checkpoint_id) REFERENCES checkpoints;

CREATE TABLE checkpoint_files (
  checkpoint_id uuid NOT NULL REFERENCES checkpoints,
  org_id uuid NOT NULL,
  path text NOT NULL,
  rank int NOT NULL,
  step bigint NOT NULL,
  size_bytes bigint NOT NULL,
  sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  PRIMARY KEY (checkpoint_id, path)
);

CREATE FUNCTION guard_checkpoint_commit() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE current_token bigint; files int; other_steps int;
BEGIN
  IF NEW.state = 'COMMITTED' AND OLD.state <> 'COMMITTED' THEN
    IF OLD.state <> 'UPLOADING' THEN
      RAISE EXCEPTION 'only an uploading checkpoint can be committed' USING ERRCODE = 'check_violation'; END IF;
    -- the lock orders this commit against a new attempt being created
    SELECT fencing_token INTO current_token FROM nexus.jobs WHERE id = NEW.job_id FOR SHARE;
    IF current_token IS DISTINCT FROM NEW.fencing_token THEN
      RAISE EXCEPTION 'stale attempt: token % is not current', NEW.fencing_token USING ERRCODE = 'check_violation'; END IF;
    SELECT count(*), count(*) FILTER (WHERE step <> NEW.step) INTO files, other_steps
      FROM nexus.checkpoint_files WHERE checkpoint_id = NEW.id;
    IF files <> NEW.expected_files OR other_steps > 0 THEN
      RAISE EXCEPTION 'checkpoint is incomplete or mixes steps' USING ERRCODE = 'check_violation'; END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER checkpoints_commit_guard BEFORE UPDATE ON checkpoints
  FOR EACH ROW EXECUTE FUNCTION guard_checkpoint_commit();

CREATE TABLE models (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL REFERENCES organizations,
  team_id uuid NOT NULL,
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id),
  UNIQUE (org_id, team_id, name),
  UNIQUE (org_id, id)
);
CREATE TABLE model_versions (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL,
  model_id uuid NOT NULL,
  version int NOT NULL,
  stage text NOT NULL DEFAULT 'DRAFT' CHECK (stage IN ('DRAFT','STAGING','PRODUCTION','ARCHIVED')),
  uri text NOT NULL,
  sha256 text NOT NULL,
  size_bytes bigint NOT NULL,
  metrics jsonb NOT NULL DEFAULT '{}',
  source_job_id uuid,
  source_checkpoint_id uuid REFERENCES checkpoints,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, model_id) REFERENCES models (org_id, id),
  FOREIGN KEY (org_id, source_job_id) REFERENCES jobs (org_id, id),
  UNIQUE (model_id, version)
);
CREATE UNIQUE INDEX one_production_version ON model_versions (model_id) WHERE stage = 'PRODUCTION';

-- ---------------------------------------------------------------- intelligence (platform-wide)
CREATE TABLE workload_history (             -- one row per finished attempt
  attempt_id uuid PRIMARY KEY REFERENCES job_attempts,
  org_id uuid NOT NULL,
  fingerprint bytea NOT NULL,
  features jsonb NOT NULL,
  feature_version int NOT NULL,
  peak_gpu_mem_bytes bigint,
  peak_host_mem_bytes bigint,
  duration_s double precision,
  failure failure_class,
  source text NOT NULL CHECK (source IN ('REAL','PROFILED','PUBLIC_TRACE','SIMULATED')),
  finished_at timestamptz NOT NULL
);
CREATE INDEX history_fingerprint_ix ON workload_history (org_id, fingerprint, finished_at DESC);

CREATE TABLE predictor_versions (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  task text NOT NULL CHECK (task IN ('GPU_MEMORY','DURATION','FAILURE','DEMAND','ANOMALY','CLUSTERING')),
  version int NOT NULL,
  algorithm text NOT NULL,
  uri text NOT NULL,
  sha256 text NOT NULL,
  training_data jsonb NOT NULL,             -- sources, ranges, row counts, hash
  metrics jsonb NOT NULL,
  baseline_metrics jsonb NOT NULL,
  gate_passed boolean NOT NULL,
  active boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (task, version),
  CHECK (gate_passed OR NOT active)         -- a model that failed its gate cannot be active
);
CREATE UNIQUE INDEX one_active_predictor ON predictor_versions (task) WHERE active;

CREATE TABLE predictions (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL,
  job_id uuid,
  predictor_id uuid REFERENCES predictor_versions,   -- NULL for the analytic fallback
  task text NOT NULL,
  features jsonb NOT NULL,
  value double precision NOT NULL,
  upper double precision,
  applied boolean NOT NULL DEFAULT false,
  actual double precision,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (org_id, job_id) REFERENCES jobs (org_id, id)
);
CREATE INDEX predictions_job_ix ON predictions (job_id);

-- ---------------------------------------------------------------- scaling, cost
CREATE TABLE scaling_events (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  pool_id uuid NOT NULL REFERENCES node_pools,
  action text NOT NULL CHECK (action IN ('SCALE_UP','SCALE_DOWN','NONE')),
  from_nodes int NOT NULL,
  to_nodes int NOT NULL,
  reason jsonb NOT NULL,
  mode text NOT NULL CHECK (mode IN ('RECOMMEND','APPLY')),
  status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','IN_PROGRESS','DONE','FAILED','REJECTED')),
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);
CREATE TABLE cost_rates (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  resource text NOT NULL,                   -- cpu_core, mem_gib, or gpu:<model>
  micros_per_hour bigint NOT NULL CHECK (micros_per_hour >= 0),
  currency char(3) NOT NULL,
  valid_from timestamptz NOT NULL,
  UNIQUE (resource, valid_from)
);
CREATE TABLE usage_records (
  id uuid NOT NULL DEFAULT uuidv7(),
  org_id uuid NOT NULL,
  team_id uuid NOT NULL,
  user_id uuid NOT NULL,
  job_id uuid NOT NULL,
  allocation_id uuid NOT NULL,
  period_start timestamptz NOT NULL,
  period_end timestamptz NOT NULL,
  cpu_core_seconds double precision NOT NULL,
  mem_gib_seconds double precision NOT NULL,
  gpu_seconds double precision NOT NULL,
  gpu_model text,
  cost_micros bigint NOT NULL,
  currency char(3) NOT NULL,
  PRIMARY KEY (id, period_start),
  UNIQUE (allocation_id, period_start),     -- metering can be repeated safely
  CHECK (period_end > period_start)
) PARTITION BY RANGE (period_start);
CREATE INDEX usage_team_ix ON usage_records (org_id, team_id, period_start);
CREATE TABLE budgets (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid NOT NULL REFERENCES organizations,
  team_id uuid,
  limit_micros bigint NOT NULL CHECK (limit_micros > 0),
  currency char(3) NOT NULL,
  warn_pct int NOT NULL DEFAULT 80 CHECK (warn_pct BETWEEN 1 AND 100),
  stop_at_limit boolean NOT NULL DEFAULT false,
  FOREIGN KEY (org_id, team_id) REFERENCES teams (org_id, id),
  UNIQUE NULLS NOT DISTINCT (org_id, team_id)
);

-- ---------------------------------------------------------------- incidents, audit
CREATE TABLE incidents (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid REFERENCES organizations,     -- NULL means platform incident
  dedup_key text NOT NULL,
  kind text NOT NULL,
  severity text NOT NULL CHECK (severity IN ('INFO','WARNING','CRITICAL')),
  status text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','ACKNOWLEDGED','RESOLVED')),
  title text NOT NULL,
  node_id uuid REFERENCES nodes,
  detail jsonb NOT NULL DEFAULT '{}',
  opened_at timestamptz NOT NULL DEFAULT now(),
  acknowledged_by uuid REFERENCES users,
  resolved_at timestamptz
);
CREATE UNIQUE INDEX one_open_incident ON incidents (dedup_key) WHERE status <> 'RESOLVED';
CREATE TABLE incident_events (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  incident_id uuid NOT NULL REFERENCES incidents,
  org_id uuid,
  job_id uuid,
  message text NOT NULL,
  detail jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE audit_logs (
  id uuid NOT NULL DEFAULT uuidv7(),
  org_id uuid,
  actor_type text NOT NULL CHECK (actor_type IN ('USER','API_KEY','AGENT','SYSTEM')),
  actor_id text NOT NULL,
  action text NOT NULL,
  target_type text,
  target_id text,
  outcome text NOT NULL CHECK (outcome IN ('SUCCESS','DENIED','ERROR')),
  source_ip inet,
  trace_id text,
  detail jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id, created_at)
) PARTITION BY RANGE (created_at);
CREATE INDEX audit_org_ix ON audit_logs (org_id, id DESC);

CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege'; END $$;
CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE ON audit_logs
  FOR EACH ROW EXECUTE FUNCTION refuse_change();

-- ---------------------------------------------------------------- messaging
CREATE TABLE outbox_events (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  org_id uuid,
  topic text NOT NULL,
  partition_key text NOT NULL,
  type text NOT NULL,                       -- for example job.submitted.v1
  payload jsonb NOT NULL,
  trace_id text,
  attempts int NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  published_at timestamptz
);
CREATE INDEX outbox_pending_ix ON outbox_events (id) WHERE published_at IS NULL;
CREATE TABLE processed_events (
  consumer text NOT NULL,
  event_id uuid NOT NULL,
  processed_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (consumer, event_id)
);
CREATE TABLE dead_letter_events (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  consumer text NOT NULL,
  event_id uuid NOT NULL,
  topic text NOT NULL,
  payload jsonb NOT NULL,
  error text NOT NULL,
  attempts int NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  replayed_at timestamptz,
  UNIQUE (consumer, event_id)
);
CREATE TABLE idempotency_keys (
  org_id uuid NOT NULL REFERENCES organizations,
  user_id uuid NOT NULL REFERENCES users,
  key text NOT NULL CHECK (length(key) BETWEEN 8 AND 128),
  endpoint text NOT NULL,
  request_hash bytea NOT NULL,
  response_status int,
  response_body jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, user_id, endpoint, key)
);

-- ---------------------------------------------------------------- partitions
-- A daily task creates partitions two months ahead and drops those past retention.
-- The default partitions catch rows if that task fails; an alert fires if they are not empty.
-- The daily task runs as nexus_system, which owns no tables, so the function runs as its owner.
CREATE FUNCTION ensure_month_partition(parent text, month date) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE a date := date_trunc('month', month)::date;
BEGIN
  IF NOT EXISTS (SELECT FROM pg_partitioned_table p JOIN pg_class c ON c.oid = p.partrelid
                 WHERE c.relnamespace = 'nexus'::regnamespace AND c.relname = parent) THEN
    RAISE EXCEPTION '% is not a partitioned table', parent USING ERRCODE = 'invalid_parameter_value'; END IF;
  EXECUTE format('CREATE TABLE IF NOT EXISTS nexus.%I PARTITION OF nexus.%I FOR VALUES FROM (%L) TO (%L)',
    parent || '_' || to_char(a, 'YYYYMM'), parent, a, (a + interval '1 month')::date);
END $$;
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['scheduling_decisions','training_metrics','usage_records','audit_logs'] LOOP
    EXECUTE format('CREATE TABLE nexus.%I PARTITION OF nexus.%I DEFAULT', t || '_default', t);
    FOR i IN 0..2 LOOP
      PERFORM nexus.ensure_month_partition(t, (current_date + make_interval(months => i))::date);
    END LOOP;
  END LOOP;
END $$;

-- ---------------------------------------------------------------- row-level security
DO $$
DECLARE t text;
BEGIN
  -- rows that always belong to one tenant
  FOREACH t IN ARRAY ARRAY['teams','memberships','invitations','api_keys','secrets','queues','quotas',
    'capacity_reservations','datasets','dataset_versions','jobs','job_events','job_attempts','allocations',
    'scheduling_decisions','training_runs','training_metrics','checkpoints','checkpoint_files','models',
    'model_versions','workload_history','predictions','usage_records','budgets','audit_logs',
    'idempotency_keys'] LOOP
    EXECUTE format('ALTER TABLE nexus.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant ON nexus.%I USING (org_id = nexus.current_org())
                    WITH CHECK (org_id = nexus.current_org())', t);
  END LOOP;
  -- rows that are shared when org_id is NULL: readable, but only own rows can be written
  FOREACH t IN ARRAY ARRAY['node_pools','nodes','container_images'] LOOP
    EXECUTE format('ALTER TABLE nexus.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant_read ON nexus.%I FOR SELECT
                    USING (org_id IS NULL OR org_id = nexus.current_org())', t);
    EXECUTE format('CREATE POLICY tenant_write ON nexus.%I
                    USING (org_id = nexus.current_org()) WITH CHECK (org_id = nexus.current_org())', t);
  END LOOP;
  -- tenant events only; platform incidents are shown through the system role
  FOREACH t IN ARRAY ARRAY['incidents','incident_events'] LOOP
    EXECUTE format('ALTER TABLE nexus.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant ON nexus.%I USING (org_id = nexus.current_org())', t);
  END LOOP;
END $$;

ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
CREATE POLICY own ON organizations USING (id = current_org());
ALTER TABLE gpus ENABLE ROW LEVEL SECURITY;
CREATE POLICY via_node ON gpus FOR SELECT USING (EXISTS (SELECT FROM nodes n WHERE n.id = node_id));
ALTER TABLE allocation_gpus ENABLE ROW LEVEL SECURITY;
CREATE POLICY via_allocation ON allocation_gpus FOR SELECT
  USING (EXISTS (SELECT FROM allocations a WHERE a.id = allocation_id));
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_or_colleague ON users FOR SELECT
  USING (id = current_app_user() OR EXISTS (SELECT FROM memberships m WHERE m.user_id = users.id));
CREATE POLICY self_update ON users FOR UPDATE USING (id = current_app_user());
ALTER TABLE sessions ENABLE ROW LEVEL SECURITY;
CREATE POLICY own ON sessions USING (user_id = current_app_user());
ALTER TABLE outbox_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY write_only ON outbox_events FOR INSERT WITH CHECK (org_id = current_org());

-- ---------------------------------------------------------------- privileges
-- Login, token refresh, invitation acceptance, node registration and Super Admin actions use
-- nexus_system through the identity and resource services, which apply their own checks.
GRANT USAGE ON SCHEMA nexus TO nexus_api, nexus_system;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA nexus TO nexus_system;
REVOKE UPDATE, DELETE ON audit_logs FROM nexus_system;

GRANT SELECT ON ALL TABLES IN SCHEMA nexus TO nexus_api;
REVOKE SELECT ON bootstrap_tokens, outbox_events, processed_events, dead_letter_events FROM nexus_api;
REVOKE SELECT ON users FROM nexus_api;
GRANT SELECT (id, email, display_name, status, is_super_admin, created_at) ON users TO nexus_api;
GRANT UPDATE (display_name) ON users TO nexus_api;
GRANT INSERT ON outbox_events, audit_logs, job_events, predictions, training_metrics TO nexus_api;
GRANT INSERT, UPDATE ON teams, invitations, api_keys, secrets, queues, quotas, budgets, jobs, datasets,
  dataset_versions, container_images, training_runs, checkpoints, checkpoint_files, models,
  model_versions, capacity_reservations, idempotency_keys, incidents, incident_events TO nexus_api;
GRANT INSERT, UPDATE, DELETE ON memberships TO nexus_api;
GRANT DELETE ON secrets, capacity_reservations TO nexus_api;
GRANT UPDATE (revoked_at) ON sessions TO nexus_api;
REVOKE SELECT ON sessions FROM nexus_api;
GRANT SELECT (id, user_id, org_id, user_agent, created_at, expires_at, revoked_at) ON sessions TO nexus_api;

REVOKE EXECUTE ON FUNCTION ensure_month_partition FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ensure_month_partition TO nexus_system;
-- Policies protect a partitioned table only when it is queried itself, not its partitions. So nobody may
-- use a partition directly. Partitions created later have no privileges to begin with.
DO $$
DECLARE p regclass;
BEGIN
  FOR p IN SELECT oid FROM pg_class WHERE relnamespace = 'nexus'::regnamespace AND relispartition AND relkind = 'r' LOOP
    EXECUTE format('REVOKE ALL ON %s FROM nexus_api, nexus_system', p);
  END LOOP;
END $$;

COMMIT;
