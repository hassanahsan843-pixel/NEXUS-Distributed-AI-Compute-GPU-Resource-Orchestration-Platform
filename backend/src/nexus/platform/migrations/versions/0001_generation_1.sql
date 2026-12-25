-- Generation 1 of docs/database/schema.sql. tests/database compares this migration with that file.
-- A released migration never changes; corrections come as a new one.
SET LOCAL search_path = nexus, public;

CREATE SCHEMA nexus;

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
CREATE TABLE role_permissions (
  role_id text NOT NULL REFERENCES roles,
  permission text NOT NULL,                 -- for example jobs:create
  PRIMARY KEY (role_id, permission)
);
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
  previous_refresh_hash bytea,              -- its reuse revokes the session
  user_agent text,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz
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
CREATE INDEX audit_org_ix ON audit_logs (org_id, created_at DESC);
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
ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
CREATE POLICY own ON organizations USING (id = current_org());
ALTER TABLE gpus ENABLE ROW LEVEL SECURITY;
CREATE POLICY via_node ON gpus FOR SELECT USING (EXISTS (SELECT FROM nodes n WHERE n.id = node_id));
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_or_colleague ON users FOR SELECT
  USING (id = current_app_user() OR EXISTS (SELECT FROM memberships m WHERE m.user_id = users.id));
CREATE POLICY self_update ON users FOR UPDATE USING (id = current_app_user());
ALTER TABLE sessions ENABLE ROW LEVEL SECURITY;
CREATE POLICY own ON sessions USING (user_id = current_app_user());
ALTER TABLE outbox_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY write_only ON outbox_events FOR INSERT WITH CHECK (org_id = current_org());

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['audit_logs'] LOOP
    EXECUTE format('CREATE TABLE nexus.%I PARTITION OF nexus.%I DEFAULT', t || '_default', t);
    FOR i IN 0..2 LOOP
      PERFORM nexus.ensure_month_partition(t, (current_date + make_interval(months => i))::date);
    END LOOP;
  END LOOP;

  -- rows that always belong to one tenant
  FOREACH t IN ARRAY ARRAY['teams','memberships','invitations','api_keys','queues','datasets','dataset_versions',
    'jobs','job_events','audit_logs','idempotency_keys'] LOOP
    EXECUTE format('ALTER TABLE nexus.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant ON nexus.%I USING (org_id = nexus.current_org())
                    WITH CHECK (org_id = nexus.current_org())', t);
  END LOOP;
  -- rows that are shared when org_id is NULL: readable, but only own rows can be written
  FOREACH t IN ARRAY ARRAY['node_pools','nodes'] LOOP
    EXECUTE format('ALTER TABLE nexus.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant_read ON nexus.%I FOR SELECT
                    USING (org_id IS NULL OR org_id = nexus.current_org())', t);
    EXECUTE format('CREATE POLICY tenant_write ON nexus.%I
                    USING (org_id = nexus.current_org()) WITH CHECK (org_id = nexus.current_org())', t);
  END LOOP;
END $$;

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
GRANT INSERT ON outbox_events, audit_logs, job_events TO nexus_api;
GRANT INSERT, UPDATE ON teams, invitations, api_keys, queues, jobs, datasets, dataset_versions,
  idempotency_keys TO nexus_api;
GRANT INSERT, UPDATE, DELETE ON memberships TO nexus_api;
GRANT UPDATE (revoked_at) ON sessions TO nexus_api;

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
