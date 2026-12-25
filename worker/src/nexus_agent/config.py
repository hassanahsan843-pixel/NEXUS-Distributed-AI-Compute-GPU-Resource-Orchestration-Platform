"""Settings from NEXUS_* environment variables. An agent that is configured wrongly does not start."""

import re
import socket
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

STATE = Path("/var/lib/nexus-agent")


@dataclass(frozen=True, slots=True)
class Config:
    control_address: str
    bootstrap_address: str
    ca_file: Path
    hostname: str
    state_dir: Path = STATE
    token: str = field(default="", repr=False)  # of a simulation: one for each node, with commas
    kubernetes_node_name: str = ""
    labels: Mapping[str, str] = field(default_factory=dict)
    # For the operating system and NEXUS itself. Jobs never get this part.
    reserved_cpu_millis: int = 1000
    reserved_memory_mib: int = 2048
    log_level: str = "INFO"
    most_reports: int = 10_000  # that wait for the control plane

    @classmethod
    def load(cls, env: Mapping[str, str]) -> "Config":
        """ValueError says which variable is wrong, and never shows the token."""

        def required(name: str) -> str:
            if not (value := env.get(name, "").strip()):
                raise ValueError(f"{name} is required")
            return value

        def address(name: str) -> str:
            if not re.fullmatch(r"(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+):\d{1,5}", value := required(name)):
                raise ValueError(f"{name} must look like host:port")
            return value

        def number(name: str, default: int) -> int:
            if not re.fullmatch(r"\d{1,9}", value := env.get(name, "").strip() or str(default)):
                raise ValueError(f"{name} must be a whole number, not negative")
            return int(value)

        labels = {}
        for pair in filter(None, env.get("NEXUS_AGENT_LABELS", "").split(",")):
            key, equals, value = (part.strip() for part in pair.partition("="))
            if not key or not equals:
                raise ValueError("NEXUS_AGENT_LABELS must look like zone=a,rack=b")
            labels[key] = value
        level = env.get("NEXUS_LOG_LEVEL", "").strip() or "INFO"
        if level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            raise ValueError("NEXUS_LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR")
        node = env.get("NEXUS_KUBERNETES_NODE_NAME", "").strip()
        return cls(
            control_address=address("NEXUS_AGENT_CONTROL_ADDRESS"),
            bootstrap_address=address("NEXUS_AGENT_BOOTSTRAP_ADDRESS"),
            ca_file=Path(required("NEXUS_AGENT_CA_FILE")),
            # In a container the own name is a random number, so the name of the machine has to be given.
            hostname=env.get("NEXUS_AGENT_HOSTNAME", "").strip() or node or socket.gethostname(),
            state_dir=Path(env.get("NEXUS_AGENT_STATE_DIR", "").strip() or STATE),
            token=env.get("NEXUS_AGENT_BOOTSTRAP_TOKEN", "").strip(),
            kubernetes_node_name=node,
            labels=labels,
            reserved_cpu_millis=number("NEXUS_AGENT_RESERVED_CPU_MILLIS", 1000),
            reserved_memory_mib=number("NEXUS_AGENT_RESERVED_MEMORY_MIB", 2048),
            log_level=level,
        )
