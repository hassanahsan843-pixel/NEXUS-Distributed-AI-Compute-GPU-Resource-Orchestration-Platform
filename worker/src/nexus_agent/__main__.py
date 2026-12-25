"""python -m nexus_agent          runs until it is stopped
python -m nexus_agent --show   prints what it finds on this machine, without connecting
python -m nexus_agent --alive  exit code 0 if the agent in this container still works
"""

import asyncio
import contextlib
import logging
import os
import signal
import sys
import time
from pathlib import Path

from google.protobuf.json_format import MessageToJson

from nexus_agent import __version__, host
from nexus_agent import worker_pb2 as pb
from nexus_agent.agent import Agent, Refused
from nexus_agent.config import STATE, Config
from nexus_agent.gpus import Gpus
from nexus_agent.identity import Store
from nexus_agent.logs import configure_logging

log = logging.getLogger("nexus_agent")
OLDEST_SIGN = 90  # seconds. The longest heartbeat interval is 60


async def run(config: Config, store: Store) -> int:
    agent = Agent(config, store)
    work = asyncio.create_task(agent.run())
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, work.cancel)
    code = 0
    try:
        with contextlib.suppress(asyncio.CancelledError):
            await work
    except Refused as refusal:
        log.error(str(refusal))
        code = 2
    except Exception:
        log.exception("the agent failed")
        code = 1
    finally:
        store.close()
    log.info("process stopped")
    if agent.stuck:  # Python would wait for the thread that hangs in the driver
        logging.shutdown()
        os._exit(code)
    return code


def show() -> None:
    config = Config("", "", Path(), "this machine", state_dir=Path("/"))
    gpus = Gpus()
    inventory = host.inventory(config)
    found, links = gpus.discover()
    inventory.gpus.extend(found)
    inventory.links.extend(links)
    samples = [r.sample for r in gpus.read([g.uuid for g in found], 90)]
    for message in (inventory, pb.Heartbeat(gpus=samples)):
        print(MessageToJson(message, preserving_proto_field_name=True))


def main(arguments: list[str]) -> int:
    if arguments == ["--show"]:
        show()
        return 0
    if arguments == ["--alive"]:
        sign = Path(os.environ.get("NEXUS_AGENT_STATE_DIR") or STATE) / "alive"
        return int(not sign.exists() or time.time() - sign.stat().st_mtime > OLDEST_SIGN)
    if arguments:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        config = Config.load(os.environ)
        if not config.ca_file.is_file():
            raise ValueError(f"NEXUS_AGENT_CA_FILE: {config.ca_file} does not exist")
        store = Store(config.state_dir)
    except (ValueError, OSError) as error:
        print(f"configuration error: {error}", file=sys.stderr)
        return 2
    configure_logging(config.log_level)
    log.info("process started", extra={"version": __version__, "hostname": config.hostname})
    return asyncio.run(run(config, store))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
