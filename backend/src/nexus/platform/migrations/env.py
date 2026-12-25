"""Alembic asks this file how to run. nexus.platform.migrate opens the connection and the transaction."""

from alembic import context

context.configure(connection=context.config.attributes["connection"], version_table_schema="public")
with context.begin_transaction():
    context.run_migrations()
