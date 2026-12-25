"""Schema versions. A migration is a SQL file next to a small module that names its order."""

from pathlib import Path
from typing import Any

from alembic import op

VERSIONS = Path(__file__).parent / "versions"


def run_sql(name: str) -> None:
    """Runs a file with many statements in the transaction of the migration.

    SQLAlchemy sends prepared statements, which hold one command each, so this uses the driver directly.
    """
    script = (VERSIONS / name).read_text(encoding="utf-8")
    op.execute("SELECT 1")  # SQLAlchemy opens the transaction with the first statement it sends itself
    adapter: Any = op.get_bind().connection.dbapi_connection
    adapter.run_async(lambda driver: driver.execute(script))
