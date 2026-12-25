"""Connection pool. Queries go through the unit of work (uow.py), which sets the tenant."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from nexus.platform.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    """Does not connect yet, so a process also starts while the database is away."""
    return create_async_engine(
        settings.database.get_secret_value(),
        pool_size=settings.database_pool_size,
        max_overflow=0,
        pool_timeout=5,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "timeout": 5,
            "server_settings": {
                "application_name": f"nexus-{settings.service}",
                "statement_timeout": str(settings.statement_timeout_ms),
                "lock_timeout": "2000",
            },
        },
    )


async def ping(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
