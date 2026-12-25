"""Which certificates of a node are valid, and until when."""

from alembic import op

from nexus.platform.migrations import run_sql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0004_node_certificates.sql")


def downgrade() -> None:
    op.execute("ALTER TABLE nexus.nodes DROP COLUMN cert_previous_serial, DROP COLUMN cert_expires_at")
