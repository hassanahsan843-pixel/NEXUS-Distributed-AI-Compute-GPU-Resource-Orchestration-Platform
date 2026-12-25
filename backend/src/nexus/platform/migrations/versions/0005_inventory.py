"""What the control plane remembers of the reports of agents."""

from alembic import op

from nexus.platform.migrations import run_sql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0005_inventory.sql")


def downgrade() -> None:
    op.execute("ALTER TABLE nexus.gpus DROP COLUMN version")
    op.execute(
        "ALTER TABLE nexus.nodes DROP COLUMN version, DROP COLUMN agent_connection,"
        " DROP COLUMN agent_session, DROP COLUMN agent_sequence"
    )
