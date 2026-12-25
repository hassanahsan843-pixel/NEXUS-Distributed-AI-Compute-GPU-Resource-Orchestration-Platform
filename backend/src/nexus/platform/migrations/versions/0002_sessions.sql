-- No session exists yet: login comes with this version. A leftover row could not be used any more.
DELETE FROM nexus.sessions;
ALTER TABLE nexus.sessions RENAME previous_refresh_hash TO family_hash;
ALTER TABLE nexus.sessions ALTER family_hash SET NOT NULL, ADD UNIQUE (family_hash),
  ADD org_id uuid REFERENCES nexus.organizations;
REVOKE SELECT ON nexus.sessions FROM nexus_api;
GRANT SELECT (id, user_id, org_id, user_agent, created_at, expires_at, revoked_at) ON nexus.sessions TO nexus_api;
