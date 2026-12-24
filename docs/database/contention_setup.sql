-- Fixture for contention.pgbench: 8 GPUs on 2 nodes, 20,000 open attempts.
SET search_path = nexus, public;
INSERT INTO organizations (id,name,slug) VALUES ('00000000-0000-0000-0000-00000000000a','Org A','org-a');
INSERT INTO users (id,email,display_name) VALUES ('00000000-0000-0000-0000-00000000000a','a@example.test','A');
INSERT INTO teams (id,org_id,name) VALUES ('00000000-0000-0000-0000-00000000000a','00000000-0000-0000-0000-00000000000a','t');
INSERT INTO queues (id,org_id,name) VALUES ('00000000-0000-0000-0000-00000000000a','00000000-0000-0000-0000-00000000000a','q');
INSERT INTO node_pools (id,name) VALUES ('00000000-0000-0000-0000-00000000000a','p');
INSERT INTO nodes (id,pool_id,hostname,state,cpu_total_millis,cpu_allocatable_millis,mem_total_bytes,mem_allocatable_bytes)
  SELECT ('00000000-0000-0000-0000-0000000000f'||n)::uuid,'00000000-0000-0000-0000-00000000000a','n'||n,'READY',64000,64000,256e9,256e9 FROM generate_series(0,1) n;
INSERT INTO gpus (id,node_id,uuid,device_index,model,mem_total_bytes)
  SELECT ('00000000-0000-0000-0000-0000000000e'||g)::uuid,('00000000-0000-0000-0000-0000000000f'||g/4)::uuid,'GPU-'||g,g%4,'sim',16e9 FROM generate_series(0,7) g;
INSERT INTO jobs (id,org_id,team_id,queue_id,submitted_by,name,type,spec,spec_hash,fingerprint,cpu_millis,mem_bytes,gpus_per_node)
  SELECT ('10000000-0000-0000-0000-'||lpad(i::text,12,'0'))::uuid,o,o,o,o,'j','TRAINING','{}','','',1000,1e9,1
  FROM generate_series(1,20000) i, (SELECT '00000000-0000-0000-0000-00000000000a'::uuid o);
INSERT INTO job_attempts (id,org_id,job_id,attempt_no,fencing_token)
  SELECT ('20000000-0000-0000-0000-'||lpad(i::text,12,'0'))::uuid,'00000000-0000-0000-0000-00000000000a',
         ('10000000-0000-0000-0000-'||lpad(i::text,12,'0'))::uuid,1,1 FROM generate_series(1,20000) i;
CREATE SEQUENCE public.attempt_no;
CREATE TABLE public.outcome (result text);
-- Deliberately careless: takes no locks and does not look whether the GPU is free.
CREATE FUNCTION public.careless_allocate(g int, i bigint) RETURNS void LANGUAGE plpgsql AS $$
DECLARE a uuid; n uuid := ('00000000-0000-0000-0000-0000000000f'||g/4)::uuid; o uuid := '00000000-0000-0000-0000-00000000000a';
BEGIN
  INSERT INTO nexus.allocations (org_id,team_id,queue_id,attempt_id,node_id,node_rank,cpu_millis,mem_bytes,gpu_count,lease_expires_at)
    VALUES (o,o,o,('20000000-0000-0000-0000-'||lpad(i::text,12,'0'))::uuid,n,0,1000,1e9,1,now()+interval '1 min') RETURNING id INTO a;
  INSERT INTO nexus.allocation_gpus VALUES (a,n,('00000000-0000-0000-0000-0000000000e'||g)::uuid);
  INSERT INTO public.outcome VALUES ('allocated');
EXCEPTION WHEN exclusion_violation OR deadlock_detected THEN INSERT INTO public.outcome VALUES (SQLSTATE);
END $$;
CREATE FUNCTION public.release_one(g int) RETURNS void LANGUAGE sql AS $$
  UPDATE nexus.allocations SET state='RELEASED', released_at=clock_timestamp() WHERE state <> 'RELEASED' AND id IN
    (SELECT allocation_id FROM nexus.allocation_gpus WHERE released_at IS NULL AND gpu_id=('00000000-0000-0000-0000-0000000000e'||g)::uuid) $$;
