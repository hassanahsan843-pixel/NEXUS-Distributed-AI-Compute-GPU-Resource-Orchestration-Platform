-- After a renewal the certificate used for it stays valid, because the answer with the new one can be lost.
ALTER TABLE nexus.nodes ADD COLUMN cert_previous_serial text, ADD COLUMN cert_expires_at timestamptz;
