"""Sessions: detect every reused refresh token, remember the organization, hide the hashes from the API."""

from alembic import op

from nexus.platform.migrations import run_sql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0002_sessions.sql")


def downgrade() -> None:
    op.execute("ALTER TABLE nexus.sessions DROP CONSTRAINT sessions_family_hash_key")
    op.execute("ALTER TABLE nexus.sessions ALTER family_hash DROP NOT NULL")
    op.execute("ALTER TABLE nexus.sessions RENAME family_hash TO previous_refresh_hash")
    op.execute("ALTER TABLE nexus.sessions DROP org_id")
    op.execute("GRANT SELECT ON nexus.sessions TO nexus_api")
