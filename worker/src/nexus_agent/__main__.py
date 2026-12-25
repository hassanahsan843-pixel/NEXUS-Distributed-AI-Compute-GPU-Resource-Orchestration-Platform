"""python -m nexus_agent          runs until it is stopped
With NEXUS_AGENT_SIMULATED_CLUSTER it is a whole cluster of simulated nodes.
python -m nexus_agent --show   prints what it finds on this machine, without connecting
python -m nexus_agent --alive  exit code 0 if the agent in this container still works
"""

import asyncio
import logging
import os
import signal
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from google.protobuf.json_format import MessageToJson

from nexus_agent import __version__, host, sim
from nexus_agent import worker_pb2 as pb
from nexus_agent.agent import Agent, Refused
from nexus_agent.config import STATE, Config
from nexus_agent.gpus import Gpus
from nexus_agent.identity import Store
from nexus_agent.logs import NODE, configure_logging

log = logging.getLogger("nexus_agent")
OLDEST_SIGN = 90  # seconds. The longest heartbeat interval is 60


async def run_one(config: Config, agent: Agent, delay: float) -> int:
    NODE.set(config.hostname)
    sign = config.state_dir / "alive"
    try:
        await asyncio.sleep(delay)
        await agent.run()
    except Refused as refusal:
        log.error(str(refusal))
        sign.unlink(missing_ok=True)
        return 2
    except Exception:
        log.exception("the agent failed")
        sign.unlink(missing_ok=True)
        return 1
    return 0


async def run(agents: Sequence[tuple[Config, Agent]]) -> int:
    """Until all are stopped or have failed. A simulated node that fails does not stop the others."""
    # Not all in the same moment, as with real nodes.
    step = min(0.25, 5 / len(agents))
    work = [
        asyncio.create_task(run_one(config, agent, number * step))
        for number, (config, agent) in enumerate(agents)
    ]

    def stop() -> None:
        for task in work:
            task.cancel()

    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, stop)
    results = await asyncio.gather(*work, return_exceptions=True)
    code = max((r for r in results if isinstance(r, int)), default=0)
    log.info("process stopped")
    if any(agent.stuck for _, agent in agents):  # Python would wait for the thread in the driver
        logging.shutdown()
        os._exit(code)
    return code


def alive() -> bool:
    """Of a simulation, every node."""
    state = Path(os.environ.get("NEXUS_AGENT_STATE_DIR") or STATE)
    simulated = sim.nodes(os.environ, Config("", "", Path(), "", state))
    signs = [folder / "alive" for folder in [n.config.state_dir for n in simulated] or [state]]
    return all(sign.exists() and time.time() - sign.stat().st_mtime <= OLDEST_SIGN for sign in signs)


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
        return int(not alive())
    if arguments:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        config = Config.load(os.environ)
        if not config.ca_file.is_file():
            raise ValueError(f"NEXUS_AGENT_CA_FILE: {config.ca_file} does not exist")
        simulated = sim.nodes(os.environ, config)
        for node in simulated:
            node.config.state_dir.mkdir(mode=0o700, exist_ok=True)
        stores = [Store(c.state_dir) for c in [n.config for n in simulated] or [config]]
    except (ValueError, OSError) as error:
        print(f"configuration error: {error}", file=sys.stderr)
        return 2
    configure_logging(config.log_level)
    if simulated:
        pairs = zip(simulated, stores, strict=True)
        agents = [(n.config, Agent(n.config, store, n.machine, n.gpus)) for n, store in pairs]
        log.info("process started", extra={"version": __version__, "simulated_nodes": len(agents)})
    else:
        agents = [(config, Agent(config, stores[0]))]
        log.info("process started", extra={"version": __version__, "hostname": config.hostname})
    return asyncio.run(run(agents))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
