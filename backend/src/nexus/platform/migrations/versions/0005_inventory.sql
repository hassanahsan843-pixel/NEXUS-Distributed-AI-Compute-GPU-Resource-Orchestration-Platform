-- Reports of agents: which connection counts, what is stored already, and versions for the events.
ALTER TABLE nexus.nodes ADD COLUMN version int NOT NULL DEFAULT 1, ADD COLUMN agent_connection uuid,
  ADD COLUMN agent_session uuid, ADD COLUMN agent_sequence bigint NOT NULL DEFAULT 0;
ALTER TABLE nexus.gpus ADD COLUMN version int NOT NULL DEFAULT 1;
