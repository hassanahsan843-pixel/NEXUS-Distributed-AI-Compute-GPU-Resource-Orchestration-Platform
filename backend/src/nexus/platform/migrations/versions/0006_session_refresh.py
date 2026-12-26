"""When a session was renewed last, to tell a repeated request from a stolen token."""

from alembic import op

from nexus.platform.migrations import run_sql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0006_session_refresh.sql")


def downgrade() -> None:
    op.execute("ALTER TABLE nexus.sessions DROP COLUMN refreshed_at")
