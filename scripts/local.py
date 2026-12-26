"""Local platform helper behind the Taskfile: env, doctor, seed, agent, sim, export. Standard library only."""

import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"
SECRETS = {
    "NEXUS_POSTGRES_PASSWORD": 24,
    "NEXUS_DATABASE_API_PASSWORD": 24,
    "NEXUS_DATABASE_SYSTEM_PASSWORD": 24,
    "NEXUS_REDIS_PASSWORD": 24,
    "NEXUS_JWT_PRIVATE_KEY": 32,
    "NEXUS_S3_ACCESS_KEY": 10,
    "NEXUS_S3_SECRET_KEY": 24,
    "NEXUS_GRAFANA_PASSWORD": 12,
}  # bytes
PORTS = {  # variable: default, first profile that uses it
    "NEXUS_CONSOLE_PORT": (41000, "core"),
    "NEXUS_API_PORT": (41001, "core"),
    "NEXUS_AGENT_PORT": (41002, "core"),
    "NEXUS_AGENT_BOOTSTRAP_PORT": (41003, "core"),
    "NEXUS_POSTGRES_PORT": (41432, "core"),
    "NEXUS_REDIS_PORT": (41379, "core"),
    "NEXUS_KAFKA_PORT": (41092, "events"),
    "NEXUS_S3_PORT": (41333, "storage"),
    "NEXUS_PROMETHEUS_PORT": (41090, "observe"),
    "NEXUS_GRAFANA_PORT": (41030, "observe"),
}
# MiB that must be available in Docker: measured use with a margin, not the sum of the limits.
NEEDED = {"core": 1500, "events": 2200, "storage": 2600, "observe": 3500}
PROFILES = list(NEEDED)


def run(*command: str, stdin: str | None = None, timeout: float = 30) -> tuple[int, str]:
    try:
        done = subprocess.run(
            command, cwd=ROOT, input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=timeout
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return 127, type(error).__name__
    return done.returncode, (done.stdout + done.stderr).strip()


def read_env(path: Path = ENV) -> dict[str, str]:
    if not path.exists():
        return {}
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def env(path: Path = ENV) -> None:
    """Creates .env, or adds what is missing. Existing values never change: volumes were created with them."""
    missing = [name for name in SECRETS if not read_env(path).get(name)]
    if not missing:
        return
    old = path.read_text(encoding="utf-8") if path.exists() else "# Local secrets. Never commit this file.\n"
    old = re.sub(rf"(?m)^({'|'.join(missing)})=[ \t]*\n?", "", old)
    new = "".join(f"{name}={secrets.token_hex(SECRETS[name])}\n" for name in missing)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with open(descriptor, "w", encoding="utf-8", newline="\n") as file:
        file.write(old + ("" if old.endswith("\n") else "\n") + new)
    print(f"{path.name}: created {', '.join(missing)}")


def port_owner(port: int) -> str:
    code, name = run("docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}")
    if code == 0 and name:
        return f"container {name.splitlines()[0]}"
    if sys.platform == "win32":
        _, table = run("netstat", "-ano", "-p", "TCP")
        found = re.search(rf"TCP\s+\S+:{port}\s+\S+\s+LISTENING\s+(\d+)", table)
        if found:
            _, task = run("tasklist", "/FI", f"PID eq {found[1]}", "/FO", "CSV", "/NH")
            return f"{task.split(',')[0].strip(chr(34))} (PID {found[1]})"
    return "another program"


def port_free(port: int) -> bool:
    with socket.socket() as s:
        if sys.platform != "win32":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def judge_memory(text: str, profile: str, running: bool) -> list[tuple[str, str]]:
    """Input: /proc/loadavg, number of CPUs and /proc/meminfo of Docker's Linux."""
    lines = text.splitlines()
    load, cpus = float(lines[0].split()[0]), int(lines[1])
    info = {k: int(v) // 1024 for k, v in re.findall(r"(?m)^(\w+): +(\d+) kB$", text)}
    swap_low = info["SwapTotal"] > 0 and info["SwapFree"] < info["SwapTotal"] * 0.15
    # With full swap nothing can give way, and a start that looks possible can block the whole computer.
    free, need = info["MemAvailable"], 0 if running else NEEDED[profile] + (1500 if swap_low else 0)
    result = [
        ("ok", f"{free} MiB available in Docker")
        if free >= need
        else ("FAIL", f"{free} MiB available in Docker, {profile} needs {need}. Stop other projects first")
    ]
    if swap_low:
        result.append(("warn", f"swap is almost full ({info['SwapFree']} MiB left), so 1500 MiB more are required"))
    if load > cpus and not running:
        state = "FAIL" if load > 3 * cpus else "warn"
        result.append((state, f"load {load:.0f} on {cpus} CPUs: another project is busy"))
    return result


def memory(profile: str, running: bool) -> list[tuple[str, str]]:
    image = re.search(r"postgres:\S+", (ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    script = "cat /proc/loadavg; nproc; cat /proc/meminfo"
    options = ("--rm", "--network", "none", "--entrypoint", "sh")
    _, out = run("docker", "run", *options, image[0] if image else "", "-c", script, timeout=180)
    # If the image is downloaded first, Docker's messages stand before or after the values.
    found = re.search(r"^[\d.]+ [\d.]+ [\d.]+ \d+/\d+ \d+\n.*", out, re.M | re.S)
    return judge_memory(found[0], profile, running) if found else [("warn", "Docker's memory is unknown")]


def doctor(profile: str) -> int:
    rows: list[tuple[str, str]] = []
    for tool, why in {"git": "", "docker": "", "uv": "", "task": ""}.items():
        rows.append(("ok", tool) if shutil.which(tool) else ("FAIL", f"{tool} is not installed{why}"))
    code, out = run("docker", "compose", "version", "--short")
    version = tuple(map(int, re.findall(r"\d+", out)[:2])) if code == 0 else (0, 0)
    rows.append(
        (
            "ok" if version >= (2, 24) else "FAIL",
            f"Docker Compose {out if code == 0 else 'not found'}, needs 2.24",
        )
    )
    code, out = run("docker", "info", "--format", "{{.ServerVersion}}")
    alive = code == 0
    rows.append(("ok", f"Docker {out} answers") if alive else ("FAIL", "Docker does not answer. Is it started?"))
    running = False
    if alive:
        _, mine = run("docker", "ps", "--filter", "label=com.docker.compose.project=nexus", "--format", "{{.Ports}}")
        running = bool(mine)
        rows += memory(profile, running)
    disk = shutil.disk_usage(ROOT).free // 2**30
    rows.append(("ok" if disk >= 40 else "warn" if disk >= 15 else "FAIL", f"{disk} GiB disk free, 40 recommended"))
    values = read_env() | {k: v for k, v in os.environ.items() if k in PORTS}
    for name, (default, first) in PORTS.items():
        if PROFILES.index(first) > PROFILES.index(profile):
            continue
        port = int(values.get(name) or default)
        if port_free(port):
            rows.append(("ok", f"port {port} free"))
        elif alive and (owner := port_owner(port)).startswith("container nexus-"):
            rows.append(("ok", f"port {port} used by NEXUS itself"))
        else:
            rows.append(("FAIL", f"port {port} is used by {owner if alive else port_owner(port)}. Set {name} in .env"))
    code, out = run("nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader")
    rows.append(
        ("ok", f"GPU: {out.splitlines()[0]}") if code == 0 and out else ("info", "no NVIDIA GPU: T3 tests are skipped")
    )
    for state, text in rows:
        print(f"{state:5} {text}")
    failed = sum(state == "FAIL" for state, _ in rows)
    print(f"{failed} problem(s) prevent the start" if failed else f"ready for profile {profile}")
    return int(bool(failed))


PSQL = [
    "docker",
    "compose",
    "exec",
    "-T",
    "postgres",
    "psql",
    "-U",
    "nexus_owner",
    "-d",
    "nexus",
    "-qAt",
    "-v",
    "ON_ERROR_STOP=1",
]


def seed() -> int:
    code, out = run(*PSQL, "-f", "-", stdin=(ROOT / "infrastructure/seed/local.sql").read_text(encoding="utf-8"))
    print(out or "seed data: loaded", file=sys.stderr if code else sys.stdout)
    if code == 0:  # prints a temporary password, but only the first time
        command = ("python", "-m", "nexus.main_admin", "admin@nexus.example")
        code, out = run("docker", "compose", "exec", "-T", "api", *command)
        print(out, file=sys.stderr if code else sys.stdout)
    return int(code != 0)


def has_gpu() -> bool:
    return run("nvidia-smi", "--query-gpu=name", "--format=csv,noheader")[0] == 0


def compose_files() -> list[str]:
    """Docker refuses a container that asks for a GPU where there is none."""
    return ["-f", "docker-compose.yml", *(["-f", "docker-compose.gpu.yml"] if has_gpu() else [])]


TOKENS = """
INSERT INTO nexus.bootstrap_tokens (pool_id, token_hash, created_by, expires_at)
SELECT p.id, decode(h.hash, 'hex'), u.id, now() + interval '1 hour'
FROM nexus.node_pools p, nexus.users u, unnest(string_to_array(:'hashes', ',')) h (hash)
WHERE p.name = :'pool' AND u.email = 'admin@nexus.example' RETURNING 1;
"""


def tokens(pool: str, count: int, psql: Sequence[str] = PSQL) -> str:
    """One for each node, with commas. Needed only the first time; unused ones end by themselves after an hour."""
    made = ["nxb_" + secrets.token_urlsafe(32) for _ in range(count)]
    hashes = ",".join(hashlib.sha256(token.encode()).hexdigest() for token in made)
    code, out = run(*psql, "-v", f"hashes={hashes}", "-v", f"pool={pool}", stdin=TOKENS)
    if code or len(out.split()) != count:
        raise SystemExit(out if code else "the example data is missing: task seed")
    return ",".join(made)


def judge_agents(log: str) -> tuple[set[str], dict[str, str]]:
    """Which nodes are connected, and which have given up and why."""
    connected, failed = set(), {}
    for line in log.splitlines():
        if line.startswith("{"):
            entry = json.loads(line)
            if entry["message"] == "connected":
                connected.add(entry["hostname"])
            elif entry["level"] == "ERROR":
                failed[entry.get("hostname", "")] = entry["message"]
    return connected, failed


def start(service: str, profile: str, nodes: int, *files: str) -> int:
    """Healthy means only that the agent observes. So this waits until every node is connected or has given up."""
    compose = ("docker", "compose", *files, "--profile", profile)
    code, out = run(*compose, "up", "--detach", "--no-deps", service, timeout=120)
    if code:
        print(out, file=sys.stderr)
        return 1
    end = time.monotonic() + 90
    while True:
        _, log = run(*compose, "logs", "--no-log-prefix", service)
        connected, failed = judge_agents(log)
        if len(connected | failed.keys()) >= nodes or time.monotonic() > end:
            break
        time.sleep(1)
    print(f"{len(connected)} of {nodes} node(s) connected. Their log: task logs")
    for reason in sorted(set(failed.values())):
        print(f"{list(failed.values()).count(reason)} failed: {reason}", file=sys.stderr)
    if not connected and not failed:
        print("\n".join(log.splitlines()[-6:]), file=sys.stderr)
    return int(len(connected) < nodes)


def agent() -> int:
    """Makes this computer a node."""
    os.environ["NEXUS_AGENT_BOOTSTRAP_TOKEN"] = tokens("local", 1)
    return start("agent", "agent", 1, *compose_files())


def sim(nodes: int, cluster: str) -> int:
    os.environ["NEXUS_AGENT_BOOTSTRAP_TOKEN"] = tokens("reference", nodes)
    os.environ |= {"NEXUS_SIM_NODES": str(nodes), "NEXUS_SIM_CLUSTER": cluster}
    return start("sim-agents", "sim", nodes)


def export_image(name: str) -> int:
    """dist/image.tar for the scanner, which then needs no access to the Docker service."""
    (ROOT / "dist").mkdir(exist_ok=True)
    code, out = run(
        "docker",
        "save",
        "--platform",
        "linux/amd64",
        "--output",
        "dist/image.tar",
        f"nexus-{name}:dev",
        timeout=300,
    )
    print(out, end="", file=sys.stderr)
    return code


def main(arguments: list[str]) -> int:
    match arguments:
        case ["env"]:
            env()
            return 0
        case ["doctor", profile] if profile in PROFILES:
            return doctor(profile)
        case ["export", ("backend" | "agent" | "console") as name]:
            return export_image(name)
        case ["agent"]:
            return agent()
        case ["sim", nodes, ("reference" | "mixed") as cluster] if nodes.isdecimal() and 0 < int(nodes) <= 100:
            return sim(int(nodes), cluster)
        case ["seed"]:
            return seed()
        case _:
            print(
                f"usage: local.py env | doctor {'|'.join(PROFILES)} | seed | agent"
                " | sim 1..100 reference|mixed | export backend|agent|console",
                file=sys.stderr,
            )
            return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
