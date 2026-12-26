-- The same rows for organization A and organization B, in every table of a tenant.
SET search_path = nexus, public;
DO $$
DECLARE o uuid; u uuid; t uuid; q uuid; p uuid; n uuid; j uuid; d uuid; s text;
BEGIN
  FOREACH s IN ARRAY ARRAY['a', 'b'] LOOP
    o := ('00000000-0000-0000-0000-00000000000' || s)::uuid;
    INSERT INTO organizations (id, name, slug) VALUES (o, 'Org ' || s, 'org-' || s);
    INSERT INTO users (email, display_name, password_hash) VALUES (s || '@example.test', s, 'hash') RETURNING id INTO u;
    INSERT INTO teams (org_id, name) VALUES (o, 'team') RETURNING id INTO t;
    INSERT INTO memberships (org_id, user_id, team_id, role_id) VALUES (o, u, t, 'ML_ENGINEER');
    INSERT INTO invitations (org_id, email, role_id, token_hash, invited_by, expires_at)
      VALUES (o, 'x@example.test', 'VIEWER', s::bytea, u, now());
    INSERT INTO sessions (user_id, refresh_hash, family_hash, expires_at) VALUES (u, s::bytea, s::bytea, now());
    INSERT INTO api_keys (org_id, user_id, name, prefix, secret_hash, scopes) VALUES (o, u, 'k', s, s::bytea, '{x}');
    INSERT INTO audit_logs (org_id, actor_type, actor_id, action, outcome) VALUES (o, 'USER', s, 'x', 'SUCCESS');
    INSERT INTO node_pools (org_id, name) VALUES (o, 'pool-' || s) RETURNING id INTO p;
    INSERT INTO bootstrap_tokens (pool_id, token_hash, created_by, expires_at) VALUES (p, s::bytea, u, now());
    INSERT INTO nodes (pool_id, org_id, hostname, cpu_total_millis, cpu_allocatable_millis, mem_total_bytes, mem_allocatable_bytes)
      VALUES (p, o, 'node-' || s, 1, 1, 1, 1) RETURNING id INTO n;
    INSERT INTO gpus (node_id, uuid, device_index, model, mem_total_bytes) VALUES (n, 'GPU-' || s, 0, 'm', 1);
    INSERT INTO queues (org_id, name) VALUES (o, 'default') RETURNING id INTO q;
    INSERT INTO datasets (org_id, team_id, name) VALUES (o, t, 'd') RETURNING id INTO d;
    INSERT INTO dataset_versions (org_id, dataset_id, version, uri, size_bytes, sha256) VALUES (o, d, 1, 's3://x', 1, repeat('a', 64));
    INSERT INTO jobs (org_id, team_id, queue_id, submitted_by, name, type, spec, spec_hash, fingerprint, cpu_millis, mem_bytes)
      VALUES (o, t, q, u, 'job', 'TRAINING', '{"name": "job", "type": "TRAINING", "resources": {"cpu": 1, "memory": "1Gi"},
        "execution": {"image": "x", "command": ["x"]}}', '', '', 1, 1) RETURNING id INTO j;
    INSERT INTO job_events (org_id, job_id, kind, actor) VALUES (o, j, 'x', s);
    INSERT INTO outbox_events (org_id, topic, partition_key, type, payload) VALUES (o, 't', 'k', 'x', '{}');
    INSERT INTO idempotency_keys (org_id, user_id, key, endpoint, request_hash) VALUES (o, u, '12345678', 'x', '');
  END LOOP;
END $$;
RESET search_path;
