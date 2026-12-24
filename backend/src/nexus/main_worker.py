"""Process `worker`. Outbox relay, consumers and timers are added from G1-T05."""

from nexus.gateway.process import run
from nexus.platform.loops import Loop


async def _heartbeat() -> None:
    """Shows that the event loop is not blocked, until the process has real loops."""


def main() -> None:
    run("worker", lambda _: [Loop("heartbeat", 5, _heartbeat)])


if __name__ == "__main__":
    main()
