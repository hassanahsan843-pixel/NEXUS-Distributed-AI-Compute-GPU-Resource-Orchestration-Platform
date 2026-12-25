-- Checks the guarantees that schema.sql promises. Run on an empty database after schema.sql.
-- Every check prints PASS or stops with an error.
\set ON_ERROR_STOP on
\set QUIET on
SET client_min_messages = notice;
SET search_path = nexus, public;

CREATE FUNCTION pg_temp.must_fail(label text, stmt text, expect text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  BEGIN EXECUTE stmt;
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM NOT ILIKE '%' || expect || '%' THEN
      RAISE EXCEPTION 'FAIL %: wrong error: %', label, SQLERRM; END IF;
    RAISE NOTICE 'PASS %', label; RETURN;
  END;
  RAISE EXCEPTION 'FAIL %: statement was accepted', label;
END $$;
CREATE FUNCTION pg_temp.must_be(label text, actual anyelement, expected anyelement) RETURNS void LANGUAGE plpgsql AS $$
BEGIN IF actual IS DISTINCT FROM expected THEN
  RAISE EXCEPTION 'FAIL %: got %, expected %', label, actual, expected; END IF;
  RAISE NOTICE 'PASS %', label; END $$;

-- fixtures: two organizations, one node with two GPUs and 16 cores, team A limited to 2 GPUs
INSERT INTO organizations (id,name,slug) VALUES ('00000000-0000-0000-0000-00000000000a','Org A','org-a'),
                                                ('00000000-0000-0000-0000-00000000000b','Org B','org-b');
INSERT INTO users (id,email,display_name) VALUES ('00000000-0000-0000-0000-0000000000a1','a@example.test','A'),
                                                 ('00000000-0000-0000-0000-0000000000b1','b@example.test','B');
INSERT INTO teams (id,org_id,name) SELECT o.id, o.id, 'team' FROM organizations o;
INSERT INTO memberships (org_id,user_id,team_id,role_id) VALUES
  ('00000000-0000-0000-0000-00000000000a','00000000-0000-0000-0000-0000000000a1','00000000-0000-0000-0000-00000000000a','ML_ENGINEER'),
  ('00000000-0000-0000-0000-00000000000b','00000000-0000-0000-0000-0000000000b1','00000000-0000-0000-0000-00000000000b','ML_ENGINEER');
INSERT INTO queues (id,org_id,name) SELECT o.id, o.id, 'default' FROM organizations o;
INSERT INTO quotas (org_id,scope,scope_id,max_gpus) VALUES
  ('00000000-0000-0000-0000-00000000000a','TEAM','00000000-0000-0000-0000-00000000000a',2);
INSERT INTO node_pools (id,name) VALUES ('00000000-0000-0000-0000-0000000000f0','shared');
INSERT INTO nodes (id,pool_id,hostname,state,cpu_total_millis,cpu_allocatable_millis,mem_total_bytes,mem_allocatable_bytes)
  VALUES ('00000000-0000-0000-0000-0000000000f1','00000000-0000-0000-0000-0000000000f0','n1','READY',16000,16000,64e9,64e9);
INSERT INTO gpus (id,node_id,uuid,device_index,model,mem_total_bytes) VALUES
  ('00000000-0000-0000-0000-0000000000e0','00000000-0000-0000-0000-0000000000f1','GPU-0',0,'A2000',4e9),
  ('00000000-0000-0000-0000-0000000000e1','00000000-0000-0000-0000-0000000000f1','GPU-1',1,'A2000',4e9);
INSERT INTO jobs (id,org_id,team_id,queue_id,submitted_by,name,type,spec,spec_hash,fingerprint,cpu_millis,mem_bytes,gpus_per_node)
  SELECT ('10000000-0000-0000-0000-00000000000'||n)::uuid, o, o, o, u, 'job'||n, 'TRAINING','{}','','',4000,8e9,1
  FROM (VALUES (1,'00000000-0000-0000-0000-00000000000a'::uuid,'00000000-0000-0000-0000-0000000000a1'::uuid),
               (2,'00000000-0000-0000-0000-00000000000a','00000000-0000-0000-0000-0000000000a1'),
               (3,'00000000-0000-0000-0000-00000000000b','00000000-0000-0000-0000-0000000000b1')) v(n,o,u);
INSERT INTO job_attempts (id,org_id,job_id,attempt_no,fencing_token)
  SELECT replace(j.id::text,'10000000','20000000')::uuid, j.org_id, j.id, 1, 1 FROM jobs j;
UPDATE jobs SET fencing_token = 1;

CREATE FUNCTION pg_temp.alloc(n int, org text, gpus int DEFAULT 1, cpu bigint DEFAULT 4000) RETURNS text LANGUAGE sql AS $$
  SELECT format('INSERT INTO nexus.allocations (id,org_id,team_id,queue_id,attempt_id,node_id,node_rank,cpu_millis,mem_bytes,gpu_count,lease_expires_at)
    VALUES (''30000000-0000-0000-0000-00000000000%1$s'',''%2$s'',''%2$s'',''%2$s'',''20000000-0000-0000-0000-00000000000%1$s'',
    ''00000000-0000-0000-0000-0000000000f1'',0,%4$s,8000000000,%3$s,now()+interval ''2 min'')',
    n, '00000000-0000-0000-0000-00000000000'||org, gpus, cpu) $$;
CREATE FUNCTION pg_temp.hold(n int, g int) RETURNS text LANGUAGE sql AS $$
  SELECT format('INSERT INTO nexus.allocation_gpus VALUES (''30000000-0000-0000-0000-00000000000%s'',
    ''00000000-0000-0000-0000-0000000000f1'',''00000000-0000-0000-0000-0000000000e%s'')', n, g) $$;

-- allocation ledger
SELECT pg_temp.must_fail('cpu overcommit refused', pg_temp.alloc(3,'b',1,99000), 'nodes_cpu_capacity');
SELECT pg_temp.must_fail('quota overrun refused', pg_temp.alloc(1,'a',3), 'quota exceeded');
SELECT pg_temp.alloc(1,'a') \gexec
SELECT pg_temp.hold(1,0) \gexec
SELECT pg_temp.alloc(2,'a') \gexec
SELECT pg_temp.must_fail('double GPU allocation refused', pg_temp.hold(2,0), 'one_active_holder_per_gpu');
SELECT pg_temp.hold(2,1) \gexec
SELECT pg_temp.must_be('node counter follows ledger', (SELECT cpu_allocated_millis FROM nodes), 8000::bigint);
SELECT pg_temp.must_be('quota counter follows ledger', (SELECT used_gpus FROM quotas), 2);
SELECT pg_temp.must_fail('allocation size is fixed', 'UPDATE nexus.allocations SET cpu_millis = 1', 'size is fixed');

BEGIN;  -- the kubelet gave the two jobs each other's GPU
SET CONSTRAINTS one_active_holder_per_gpu DEFERRED;
UPDATE allocation_gpus SET gpu_id = CASE right(gpu_id::text,1) WHEN '0' THEN '00000000-0000-0000-0000-0000000000e1'::uuid
                                         ELSE '00000000-0000-0000-0000-0000000000e0'::uuid END;
COMMIT;
SELECT pg_temp.must_be('GPU identities can be swapped', (SELECT right(gpu_id::text,1) FROM allocation_gpus
  WHERE allocation_id = '30000000-0000-0000-0000-000000000001'), '1'::text);

UPDATE allocations SET state='RELEASED', released_at=now(), release_reason='test' WHERE id='30000000-0000-0000-0000-000000000001';
SELECT pg_temp.must_be('release returns CPU', (SELECT cpu_allocated_millis FROM nodes), 4000::bigint);
SELECT pg_temp.must_be('release returns quota', (SELECT used_gpus FROM quotas), 1);
SELECT pg_temp.must_fail('released allocation cannot return',
  $$UPDATE nexus.allocations SET state='ACTIVE', released_at=NULL WHERE state='RELEASED'$$, 'cannot be reused');
SELECT pg_temp.alloc(3,'b') \gexec
SELECT pg_temp.hold(3,1) \gexec
SELECT pg_temp.must_be('released GPU can be given again', (SELECT count(*) FROM allocation_gpus WHERE released_at IS NULL), 2::bigint);

-- state machine: try all 144 pairs
DO $$
DECLARE a nexus.job_state; b nexus.job_state; ok boolean; allowed boolean; n int := 0;
BEGIN
  FOR a IN SELECT unnest(enum_range(NULL::nexus.job_state)) LOOP
    FOR b IN SELECT unnest(enum_range(NULL::nexus.job_state)) LOOP
      CONTINUE WHEN a = b;
      SET LOCAL session_replication_role = replica;      -- put the row into state a without the trigger
      UPDATE nexus.jobs SET state = a WHERE id = '10000000-0000-0000-0000-000000000002';
      SET LOCAL session_replication_role = origin;
      BEGIN
        UPDATE nexus.jobs SET state = b WHERE id = '10000000-0000-0000-0000-000000000002'; ok := true;
      EXCEPTION WHEN check_violation THEN ok := false; END;
      allowed := EXISTS (SELECT FROM nexus.job_transitions WHERE from_state = a AND to_state = b);
      IF ok <> allowed THEN RAISE EXCEPTION 'FAIL transition % -> %', a, b; END IF;
      n := n + 1;
    END LOOP;
  END LOOP;
  RAISE NOTICE 'PASS state machine (% pairs)', n;
END $$;
SELECT pg_temp.must_fail('job cannot be created as RUNNING',
  $$INSERT INTO nexus.jobs (org_id,team_id,queue_id,submitted_by,name,type,state,spec,spec_hash,fingerprint,cpu_millis,mem_bytes)
    SELECT org_id,team_id,queue_id,submitted_by,'x',type,'RUNNING','{}','','',1,1 FROM nexus.jobs LIMIT 1$$, 'must start as SUBMITTED');

-- checkpoint commit
INSERT INTO checkpoints (id,org_id,job_id,attempt_id,fencing_token,step,world_size,uri_prefix,format,expected_files)
  VALUES ('40000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000a','10000000-0000-0000-0000-000000000001',
          '20000000-0000-0000-0000-000000000001',1,100,2,'s3://c/1','dcp',2);
INSERT INTO checkpoint_files VALUES ('40000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000a','r0',0,100,1,repeat('a',64));
SELECT pg_temp.must_fail('incomplete checkpoint refused', $$UPDATE nexus.checkpoints SET state='COMMITTED'$$, 'incomplete');
INSERT INTO checkpoint_files VALUES ('40000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000a','r1',1,99,1,repeat('b',64));
SELECT pg_temp.must_fail('mixed-step checkpoint refused', $$UPDATE nexus.checkpoints SET state='COMMITTED'$$, 'mixes steps');
UPDATE checkpoint_files SET step = 100;
UPDATE jobs SET fencing_token = 2 WHERE id='10000000-0000-0000-0000-000000000001';
SELECT pg_temp.must_fail('stale worker refused', $$UPDATE nexus.checkpoints SET state='COMMITTED'$$, 'stale attempt');
UPDATE checkpoints SET fencing_token = 2;
UPDATE checkpoints SET state='COMMITTED', committed_at=now();
SELECT pg_temp.must_be('valid checkpoint committed', (SELECT state::text FROM checkpoints), 'COMMITTED'::text);

-- tenant isolation, as the API role
INSERT INTO audit_logs (org_id,actor_type,actor_id,action,outcome) VALUES ('00000000-0000-0000-0000-00000000000a','SYSTEM','t','t','SUCCESS');
SET ROLE nexus_api;
SELECT pg_temp.must_be('no tenant set: no rows', (SELECT count(*) FROM jobs), 0::bigint);
BEGIN; SET LOCAL nexus.org_id = '00000000-0000-0000-0000-00000000000a';
SELECT pg_temp.must_be('org A sees only its jobs', (SELECT count(*) FROM jobs), 2::bigint);
SELECT pg_temp.must_be('org A sees only its allocations', (SELECT count(*) FROM allocations), 2::bigint);
SELECT pg_temp.must_be('org A sees only its colleagues', (SELECT count(id) FROM users), 1::bigint);
SELECT pg_temp.must_be('shared nodes are visible', (SELECT count(*) FROM gpus), 2::bigint);
SELECT pg_temp.must_fail('org A cannot write into org B',
  $$INSERT INTO nexus.teams (org_id,name) VALUES ('00000000-0000-0000-0000-00000000000b','x')$$, 'row-level security');
SELECT pg_temp.must_fail('API role cannot allocate', 'INSERT INTO nexus.allocations DEFAULT VALUES', 'permission denied');
SELECT pg_temp.must_fail('API role cannot read password hashes', 'SELECT password_hash FROM nexus.users', 'permission denied');
SELECT pg_temp.must_fail('API role cannot change audit log', 'DELETE FROM nexus.audit_logs', 'permission denied');
COMMIT;
RESET ROLE;
SELECT pg_temp.must_fail('owner cannot change audit log', $$UPDATE nexus.audit_logs SET action='x'$$, 'append-only');

-- partitions: policies do not apply when a partition is queried directly
SELECT pg_temp.must_be('partitions with direct access', (SELECT count(*) FROM pg_class c, unnest(ARRAY['nexus_api','nexus_system']) r
  WHERE c.relnamespace = 'nexus'::regnamespace AND c.relispartition AND c.relkind = 'r'
    AND has_table_privilege(r, c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')), 0::bigint);
SET ROLE nexus_system;
SELECT nexus.ensure_month_partition('audit_logs', '2099-01-01');
SELECT pg_temp.must_fail('partition only of partitioned tables', $$SELECT nexus.ensure_month_partition('jobs', '2099-01-01')$$, 'not a partitioned table');
SET ROLE nexus_api;
SELECT pg_temp.must_fail('API role cannot create partitions', $$SELECT nexus.ensure_month_partition('audit_logs', '2099-02-01')$$, 'permission denied');
SELECT pg_temp.must_fail('new partition is closed', 'SELECT FROM nexus.audit_logs_209901', 'permission denied');
RESET ROLE;

-- every table with org_id has row-level security
SELECT pg_temp.must_be('tables with org_id but without RLS', (SELECT coalesce(string_agg(c.relname, ', '), 'none')
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'nexus' AND c.relkind IN ('r','p') AND NOT c.relispartition AND NOT c.relrowsecurity
    AND EXISTS (SELECT FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attname = 'org_id')), 'none'::text);
SELECT 'tables: ' || count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
  WHERE nspname='nexus' AND relkind IN ('r','p') AND NOT relispartition;
