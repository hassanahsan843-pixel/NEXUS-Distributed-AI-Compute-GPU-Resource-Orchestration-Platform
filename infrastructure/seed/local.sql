-- Example data for local use: two organizations, their teams, queues and one person per role. Can be run repeatedly.
-- People are PENDING without a password. `task up` gives the administrator a temporary one, `task password` the others.
BEGIN;
SET LOCAL search_path = nexus, public;

INSERT INTO organizations (name, slug, fair_share_weight) VALUES
  ('Aurora Research', 'aurora', 2), ('Borealis Robotics', 'borealis', 1)
ON CONFLICT DO NOTHING;

INSERT INTO teams (org_id, name)
SELECT o.id, t.name FROM (VALUES ('aurora','vision'), ('aurora','language'), ('borealis','perception')) t (slug, name)
JOIN organizations o USING (slug)
ON CONFLICT DO NOTHING;

INSERT INTO users (email, display_name, is_super_admin, status) VALUES
  ('admin@nexus.example', 'Platform Administrator', true, 'PENDING'),
  ('orgadmin@aurora.example', 'Aurora Admin', false, 'PENDING'),
  ('manager@aurora.example', 'Vision Manager', false, 'PENDING'),
  ('engineer@aurora.example', 'Vision Engineer', false, 'PENDING'),
  ('viewer@aurora.example', 'Aurora Viewer', false, 'PENDING'),
  ('orgadmin@borealis.example', 'Borealis Admin', false, 'PENDING'),
  ('engineer@borealis.example', 'Perception Engineer', false, 'PENDING')
ON CONFLICT DO NOTHING;

INSERT INTO memberships (org_id, user_id, team_id, role_id)
SELECT o.id, u.id, t.id, m.role FROM (VALUES
  ('orgadmin@aurora.example','aurora',NULL,'ORG_ADMIN'), ('manager@aurora.example','aurora','vision','TEAM_MANAGER'),
  ('engineer@aurora.example','aurora','vision','ML_ENGINEER'), ('viewer@aurora.example','aurora',NULL,'VIEWER'),
  ('orgadmin@borealis.example','borealis',NULL,'ORG_ADMIN'),
  ('engineer@borealis.example','borealis','perception','ML_ENGINEER')) m (email, slug, team, role)
JOIN organizations o USING (slug) JOIN users u USING (email) LEFT JOIN teams t ON t.org_id = o.id AND t.name = m.team
ON CONFLICT DO NOTHING;

INSERT INTO queues (org_id, team_id, name)
SELECT org_id, id, name FROM teams
ON CONFLICT DO NOTHING;

INSERT INTO node_pools (name, provider) VALUES ('local', 'MANUAL'), ('reference', 'SIMULATED')
ON CONFLICT DO NOTHING;
COMMIT;
