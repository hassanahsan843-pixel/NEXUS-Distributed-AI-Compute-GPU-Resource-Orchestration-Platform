"""One-time process before a start or an upgrade: python -m nexus.main_migrate [revision to go back to]"""

import asyncio
import sys

from nexus.platform.config import load_settings
from nexus.platform.logging import configure_logging
from nexus.platform.migrate import migrate

if __name__ == "__main__":
    settings = load_settings("migrate")
    configure_logging("migrate", settings.log_level)
    asyncio.run(migrate(settings, *sys.argv[1:2]))
