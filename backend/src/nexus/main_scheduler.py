"""Process `scheduler`. The scheduling loop is added in G2-T07."""

from nexus.gateway.process import run
from nexus.platform.loops import Loop


async def _heartbeat() -> None:
    """Shows that the event loop is not blocked, until the process has real loops."""


def main() -> None:
    run("scheduler", lambda *_: [Loop("heartbeat", 5, _heartbeat)])


if __name__ == "__main__":
    main()
