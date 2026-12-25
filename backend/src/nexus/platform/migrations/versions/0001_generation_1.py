"""Generation 1: tenants, users, nodes, queues, jobs, events, audit."""

from alembic import op

from nexus.platform.migrations import run_sql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0001_generation_1.sql")


def downgrade() -> None:
    """Removes everything. The two roles stay, because they belong to the server and not to this database."""
    op.execute("DROP SCHEMA nexus CASCADE")
