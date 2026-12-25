-- Was never filled. It could not say where a permission holds (organization, team or own objects), and a second
-- list next to the one in nexus/platform/permissions.py could differ from it.
DROP TABLE nexus.role_permissions;
DROP INDEX nexus.audit_org_ix;
CREATE INDEX audit_org_ix ON nexus.audit_logs (org_id, id DESC);
