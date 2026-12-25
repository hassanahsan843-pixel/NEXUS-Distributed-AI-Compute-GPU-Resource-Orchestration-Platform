"""The permission matrix lives in the code. The audit log is read by organization in the order of its IDs."""

from alembic import op

from nexus.platform.migrations import run_sql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0003_organizations.sql")


def downgrade() -> None:
    op.execute("DROP INDEX nexus.audit_org_ix")
    op.execute("CREATE INDEX audit_org_ix ON nexus.audit_logs (org_id, created_at DESC)")
    op.execute(
        "CREATE TABLE nexus.role_permissions (role_id text NOT NULL REFERENCES nexus.roles,"
        " permission text NOT NULL, PRIMARY KEY (role_id, permission))"
    )
    op.execute("GRANT SELECT ON nexus.role_permissions TO nexus_api")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON nexus.role_permissions TO nexus_system")
