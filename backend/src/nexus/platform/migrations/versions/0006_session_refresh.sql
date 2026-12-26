-- A page that is reloaded twice sends the same refresh token twice. That is not a theft.
ALTER TABLE nexus.sessions ADD COLUMN refreshed_at timestamptz;
