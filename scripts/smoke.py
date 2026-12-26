"""Starts the stack as a separate project (nexus-smoke, own ports and volumes), checks it and removes it.

Usage: smoke.py [core|events|storage|observe]
"""

import base64
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import local

BASE = {name: 41900 + i for i, name in enumerate(local.PORTS)}
# Runs in the api container, which has the packages: registers a node, connects, then fails without a certificate.
AGENT = """
import sys, uuid, grpc
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as s
from cryptography.hazmat.primitives.asymmetric import ec
from nexus.platform import worker_pb2 as pb
ca, base = open('/var/lib/nexus/ca/ca.crt', 'rb').read(), '/nexus.worker.v1.'
key = ec.generate_private_key(ec.SECP256R1())
pem = key.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption())
csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, hashes.SHA256())
node = pb.Inventory(hostname='smoke-node', version=1, cpu_total_millis=1000, memory_total_bytes=2**30)
ask = pb.RegisterRequest(bootstrap_token=sys.stdin.read().strip(), agent_version='1', inventory=node,
    certificate_signing_request=csr.public_bytes(s.Encoding.PEM))
hello = pb.AgentMessage(session_id=str(uuid.uuid4()),
    hello=pb.Hello(agent_version='1', protocol_version=1, inventory=node))
def channel(port, *login):
    return grpc.secure_channel(f'localhost:{port}', grpc.ssl_channel_credentials(ca, *login))
def register():
    call = channel(8003).unary_unary(base + 'AgentBootstrap/Register', pb.RegisterRequest.SerializeToString,
        pb.RegisterResponse.FromString)
    return call(ask, timeout=10)
def connect(*login):
    call = channel(8002, *login).stream_stream(base + 'AgentControl/Connect', pb.AgentMessage.SerializeToString,
        pb.ControlMessage.FromString)
    return next(call(iter([hello]), timeout=10))
chain = register().certificate_chain
print(connect(pem, chain).WhichOneof('body'))
for again in (register, connect):
    try: again()
    except grpc.RpcError as error: print(error.code().name)
"""
# The same version as in frontend/package-lock.json, otherwise the tests do not start.
BROWSER = (
    "mcr.microsoft.com/playwright:v1.66.1-noble@sha256:6e51ecafc37cbc4a35e851b5610767561f89e7f0de7d2e91032b74a24f854199"
)
LOG_FIELDS = {"time", "level", "service", "logger", "message", "org_id", "job_id", "attempt_id", "trace_id"}
failed = 0
ALL = ("--profile", "agent", "--profile", "sim")
COMPOSE: list[str] = []  # the command for the project of this test


def check(name: str, test: Callable[[], object]) -> None:
    global failed
    try:
        ok, note = bool(test()), ""
    except Exception as error:
        ok, note = False, f"  [{type(error).__name__}: {str(error)[-300:]}]"
    failed += not ok
    print(("PASS " if ok else "FAIL ") + name + note, flush=True)


def call(path: str, body: str | None, token: str, headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """A request to the API. Without a body it is a GET."""
    address = f"http://127.0.0.1:{BASE['NEXUS_API_PORT']}/api/v1{path}"
    whole = {"Authorization": f"Bearer {token}"} | headers
    request = urllib.request.Request(address, None if body is None else body.encode(), whole)
    try:
        with urllib.request.urlopen(request, timeout=15) as answer:
            return answer.status, json.loads(answer.read() or "{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def post(path: str, body: dict[str, str], token: str = "") -> tuple[int, dict[str, Any]]:
    return call(path, json.dumps(body), token, {"Content-Type": "application/json"})


JOB = """
name: image-classifier
type: TRAINING
team_id: {team}
resources: {{cpu: 8, memory: 32Gi, gpu: 2, gpu_memory: 16Gi}}
execution: {{framework: pytorch, image: "registry.example/vision/train:1.4", command: [python, train.py]}}
distributed: {{strategy: DDP}}
scheduling: {{priority: HIGH}}
recovery: {{retries: 3, checkpointing: true}}
"""

# In the api container, but over the web server of the console: the way of a browser.
LIVE = """
import asyncio, json, sys, urllib.request, websockets
token, org, job = sys.stdin.read().split(maxsplit=2)
def post(path, body):
    headers = {"Authorization": "Bearer " + token, "X-Org-Id": org, "Idempotency-Key": "smoke-live"}
    headers["Content-Type"] = "application/yaml"
    address = "http://console:8080/api/v1" + path
    return json.loads(urllib.request.urlopen(urllib.request.Request(address, body.encode(), headers)).read())
async def main():
    ticket = post("/ws-tickets", "")["ticket"]
    address = "ws://console:8080/api/v1/ws?ticket=" + ticket
    async with websockets.connect(address) as socket, asyncio.timeout(20):
        await socket.send(json.dumps({"op": "subscribe", "topics": ["jobs", "job:" + org]}))
        first = [json.loads(await socket.recv())["type"] for _ in range(2)]
        job_id, version = post("/jobs", job)["id"], 0
        while version < 3:
            message = json.loads(await socket.recv())
            version = message["version"] if message["id"] == job_id else 0
    try:
        await websockets.connect(address)
    except websockets.InvalidStatus as error:
        print(ticket, *first, version, error.response.status_code)
asyncio.run(main())
"""


def http(service: str, path: str, user: str = "") -> tuple[int, str]:
    request = urllib.request.Request(f"http://127.0.0.1:{BASE[f'NEXUS_{service}_PORT']}{path}")
    if user:
        request.add_header("Authorization", "Basic " + base64.b64encode(user.encode()).decode())
    try:
        with urllib.request.urlopen(request, timeout=8) as answer:
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()
    except OSError:
        return 0, ""


def eventually(test: Callable[[], bool], seconds: float = 20) -> bool:
    end = time.monotonic() + seconds
    while not (result := test()) and time.monotonic() < end:
        time.sleep(0.5)
    return result


def main(profile: str) -> int:
    problems = [text for state, text in local.memory(profile, running=False) if state == "FAIL"]
    if problems:
        print("NOT RUN:", *problems)
        return 3
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "env"
        local.env(file)
        values = local.read_env(file)
        os.environ.update({k: str(v) for k, v in BASE.items()})
        compose = ("docker", "compose", "-p", "nexus-smoke", "--env-file", str(file), "--profile", profile)

        COMPOSE[:] = compose

        def dc(*arguments: str, stdin: str | None = None) -> str:
            code, out = local.run(*compose, *arguments, stdin=stdin, timeout=120)
            if code:
                raise RuntimeError(out[-600:])
            return out

        try:
            local.run(*compose, *ALL, "down", "--volumes", "--timeout", "5", timeout=120)  # left by an interrupted run
            begin = time.monotonic()
            up = [*compose, "up", "-d", "--wait", "--wait-timeout", "240", "--quiet-pull"]
            if subprocess.run(up, cwd=local.ROOT, capture_output=True).returncode:
                print(
                    local.run(*compose, "ps", "-a")[1],
                    local.run(*compose, "logs", "--tail", "15")[1],
                    sep="\n",
                )
                return 1
            print(f"     healthy after {time.monotonic() - begin:.0f} s, image already built")
            containers = dc("ps", "-q").split()
            used = local.run("docker", "stats", "--no-stream", "--format", "{{.Name}} {{.MemUsage}}", *containers)[1]
            print("     " + used.replace("nexus-smoke-", "").replace("\n", "\n     "))
            limits = local.run("docker", "inspect", "-f", "{{.HostConfig.Memory}}", *containers)[1].split()
            total = sum(map(int, limits)) / 2**30
            print(f"     sum of limits {total:.2f} GiB")
            check(
                "every container has a limit, in total at most 6 GiB",
                lambda: "0" not in limits and total <= 6,
            )
            platform_checks(dc, values)
            if profile != "core":
                check("Kafka stores and returns an event", lambda: kafka(dc))
            if profile in ("storage", "observe"):
                check("S3 refuses a request without signature", lambda: http("S3", "/x")[0] == 403)
            if profile == "observe":
                observe_checks(values)
            failure_checks(dc, values)
        finally:
            local.run(*compose, *ALL, "down", "--volumes", "--timeout", "5", timeout=120)
    print(f"{failed} failed")
    return int(failed > 0)


def platform_checks(dc: Callable[..., str], values: dict[str, str]) -> None:
    check("api is ready", lambda: http("API", "/readyz")[0] == 200)

    def problem() -> bool:
        body = json.loads(http("API", "/none")[1])
        return body["code"] == "NOT_FOUND" and re.fullmatch("[0-9a-f]{32}", body["trace_id"]) is not None

    check("unknown path is a problem with a trace ID", problem)
    check("processes do not run as root", lambda: dc("exec", "-T", "api", "id", "-u") == "10001")
    inspect = ("docker", "inspect", "-f", "{{.HostConfig.ReadonlyRootfs}}")
    check("file system is read-only", lambda: local.run(*inspect, dc("ps", "-q", "api"))[1] == "true")
    ping = ("exec", "-T", "-e")
    check("Redis answers with the password", lambda: "PONG" in dc("exec", "-T", "redis", "redis-cli", "ping"))
    check(
        "Redis refuses without it",
        lambda: "NOAUTH" in dc(*ping, "REDISCLI_AUTH=", "redis", "redis-cli", "ping"),
    )
    ports = local.run(
        "docker", "ps", "--filter", "label=com.docker.compose.project=nexus-smoke", "--format", "{{.Ports}}"
    )[1]
    check(
        "ports are bound to this computer only",
        lambda: "127.0.0.1:" in ports and not re.search(r"0\.0\.0\.0|\[::\]", ports),
    )

    psql = ("exec", "-T", "postgres", "psql", "-U", "nexus_owner", "-d", "nexus", "-qAt", "-v", "ON_ERROR_STOP=1")

    def roles() -> bool:
        """Every process connects with its own role, never with the owner of the tables."""
        ask = "import urllib.request as r; print(r.urlopen('http://127.0.0.1:8000/readyz').status)"
        for service in ("api", "scheduler", "worker"):
            dc("exec", "-T", service, "python", "-c", ask)
        used = "SELECT DISTINCT application_name || '=' || usename FROM pg_stat_activity"
        return set(dc(*psql, "-c", used + " WHERE application_name LIKE 'nexus-%'").split()) == {
            "nexus-api=nexus_api",
            "nexus-api=nexus_system",  # login only
            "nexus-scheduler=nexus_system",
            "nexus-worker=nexus_system",
        }

    check("processes use the limited database roles", roles)

    def seeded() -> bool:
        sql = (local.ROOT / "infrastructure/seed/local.sql").read_text(encoding="utf-8")
        tables = ("organizations", "teams", "users", "memberships", "queues")
        count = "SELECT " + ", ".join(f"(SELECT count(*) FROM nexus.{t})" for t in tables)
        results = []
        for _ in range(2):
            dc(*psql, "-f", "-", stdin=sql)
            results.append(dc(*psql, "-c", count))
        if results != ["2|3|7|6|3"] * 2:
            raise AssertionError(results)
        return True

    check("seed data can be loaded twice", seeded)

    def login() -> bool:
        """The way of a new installation: temporary password, login, own password. Then without Redis."""
        admin = ("exec", "-T", "api", "python", "-m", "nexus.main_admin", "admin@nexus.example")
        found = re.search(r"password: (\S+)", dc(*admin))
        if not found or "already" not in dc(*admin):
            raise AssertionError("no temporary password, or a second one")
        values["temporary password"], new = found[1], "smoke test horse battery"

        who = {"email": "admin@nexus.example"}
        code, first = post("/auth/login", who | {"password": found[1]})
        if code != 200:
            raise AssertionError(first)
        change = {"current_password": found[1], "new_password": new}
        codes = [post("/me/password", change, first["access_token"])[0]]
        codes.append(post("/auth/login", who | {"password": found[1]})[0])
        dc("stop", "redis")
        try:
            codes += [post("/auth/login", who | {"password": new})[0] for _ in range(4)]
        finally:
            dc("start", "redis")
        if codes != [204, 401, 200, 200, 200, 429]:
            raise AssertionError(codes)
        values["access token"], values["password of the administrator"] = first["access_token"], new
        path = "/node-pools/" + dc(*psql, "-c", "SELECT id FROM nexus.node_pools WHERE name = 'local'")
        code, made = post(path + "/bootstrap-tokens", {}, first["access_token"])
        if code != 201:
            raise AssertionError(made)
        values["bootstrap token"] = made["token"]
        values["second token"] = post(path + "/bootstrap-tokens", {}, first["access_token"])[1]["token"]
        return http("API", "/api/v1/me")[0] == 401

    check("the administrator logs in, also while Redis is away", login)

    def agent() -> bool:
        out = dc("exec", "-T", "api", "python", "-c", AGENT, stdin=values["bootstrap token"]).split()
        if out != ["hello_ack", "UNAUTHENTICATED", "UNAVAILABLE"]:
            raise AssertionError(out)
        return True

    check("an agent gets an identity once and connects with it", agent)

    def state(hostname: str) -> str:
        return dc(*psql, "-c", f"SELECT state FROM nexus.nodes WHERE hostname = '{hostname}'")

    def real_agent() -> bool:
        """The image as `task agent` starts it, with the GPU of this computer if it has one."""
        os.environ["NEXUS_AGENT_BOOTSTRAP_TOKEN"] = values["second token"]
        files = local.compose_files()
        dc(*files, "--profile", "agent", "up", "-d", "--no-deps", "--wait", "--wait-timeout", "90", "agent")

        def lines() -> list[dict[str, object]]:
            return [json.loads(x) for x in dc("--profile", "agent", "logs", "--no-log-prefix", "agent").splitlines()]

        def connections() -> int:
            return sum(x["message"] == "connected" for x in lines())

        if not eventually(lambda: connections() == 1, 30):
            raise AssertionError(lines()[-3:])
        node = "SELECT cpu_total_millis > 0, mem_total_bytes > mem_available_bytes, disk_total_bytes > disk_free_bytes,"
        node += " simulated, (SELECT count(*) FROM nexus.gpus g WHERE g.node_id = n.id AND NOT (health = 'HEALTHY'"
        node += " AND mem_used_bytes IS NOT NULL AND temperature_c > 0 AND power_watts > 0)),"
        node += " (SELECT count(*) FROM nexus.gpus g WHERE g.node_id = n.id)"
        node += " FROM nexus.nodes n WHERE hostname = 'nexus-local'"
        [inventory] = [x for x in lines() if x["message"] == "inventory"]
        print(f"     the agent found {inventory['gpus'] or 'no GPU'}")
        if not eventually(lambda: state("nexus-local") == "READY", 15):
            raise AssertionError(state("nexus-local"))
        row = dc(*psql, "-c", node)
        if row != f"t|t|t|f|0|{len(inventory['gpus'])}" or bool(inventory["gpus"]) != local.has_gpu():
            raise AssertionError((row, inventory))
        dc("restart", "api")
        key = dc("--profile", "agent", "exec", "-T", "agent", "sh", "-c", "ls /var/lib/nexus/*/; id -u").split()
        if not eventually(lambda: connections() == 2, 45) or key[-1] != "10002" or "ca.key" in key:
            raise AssertionError((lines()[-3:], key))
        return values["second token"] not in str(lines())

    check("the agent image registers this computer and comes back after a restart of the api", real_agent)

    def simulated_states() -> str:
        count = "SELECT state || ' ' || count(*) FROM nexus.nodes WHERE simulated GROUP BY state ORDER BY state"
        return dc(*psql, "-c", count)

    def simulated() -> bool:
        """TC-INT-05 with `task sim`."""
        os.environ["NEXUS_AGENT_BOOTSTRAP_TOKEN"] = local.tokens("reference", 20, [*COMPOSE, *psql])
        begin = time.monotonic()
        dc("--profile", "sim", "up", "-d", "--no-deps", "--wait", "--wait-timeout", "90", "sim-agents")
        log = ("--profile", "sim", "logs", "--no-log-prefix", "sim-agents")

        def named(message: str) -> list[dict[str, str]]:
            return [x for x in map(json.loads, dc(*log).splitlines()) if x["message"] == message]

        if not eventually(lambda: len({x["hostname"] for x in named("connected")}) == 20, 30):
            raise AssertionError(dc(*log)[-300:])
        used = local.run(
            "docker",
            "stats",
            "--no-stream",
            "--format",
            "{{.CPUPerc}} CPU, {{.MemUsage}}",
            dc("--profile", "sim", "ps", "-q", "sim-agents"),
        )[1]
        print(f"     20 nodes after {time.monotonic() - begin:.0f} s: {used}")
        if not eventually(lambda: simulated_states() == "READY 20", 20):
            raise AssertionError(simulated_states())
        sums = "SELECT count(*), sum(cpu_total_millis), sum(mem_total_bytes) FROM nexus.nodes WHERE simulated"
        found = dc(*psql, "-c", sums)
        real = dc(
            *psql, "-c", "SELECT string_agg(hostname, ',' ORDER BY hostname) FROM nexus.nodes WHERE NOT simulated"
        )
        gpus = dc(
            *psql, "-c", "SELECT count(*), count(sampled_at) FROM nexus.gpus g JOIN nexus.nodes n ON n.id = node_id"
            " WHERE simulated AND health = 'HEALTHY'"
        )  # fmt: skip
        if (found, real, gpus) != ("20|500000|2000000000000", "nexus-local,smoke-node", "80|80"):
            raise AssertionError((found, real, gpus))
        return not named("not connected")

    check("20 simulated nodes with 80 GPUs are ready and marked as simulated", simulated)

    def job() -> bool:
        """The example of the API guide without its data set, as YAML, from the submission to the queue."""
        find = "SELECT o.id || ' ' || t.id FROM nexus.teams t JOIN nexus.organizations o ON o.id = org_id"
        org, team = dc(*psql, "-c", find + " WHERE t.name = 'vision'").split()
        headers = {"X-Org-Id": org, "Idempotency-Key": "smoke-test", "Content-Type": "application/yaml"}
        spec = JOB.format(team=team)
        answers = [call("/jobs", spec, values["access token"], headers) for _ in range(2)]
        if [code for code, _ in answers] != [202, 202] or answers[0] != answers[1]:
            raise AssertionError(answers)
        path = "/jobs/" + answers[0][1]["id"]
        if not eventually(lambda: call(path, None, values["access token"], headers)[1]["state"] == "QUEUED", 10):
            raise AssertionError(call(path, None, values["access token"], headers))
        large = call("/jobs/validate", spec.replace("gpu: 2", "gpu: 16"), values["access token"], headers)[1]
        if large["fit"] != "NEVER" or [e["code"] for e in large["errors"]] != ["UNSATISFIABLE"]:
            raise AssertionError(large)
        queues = call("/queues", None, values["access token"], headers)[1]["items"]
        return [q["depth"] for q in queues if q["name"] == "vision"] == [1]

    check("a job is accepted once, checked and waits in its queue", job)

    def live() -> bool:
        """TC-INT-08 and TC-SEC-21 over all parts: worker, Redis, api and web server."""
        find = "SELECT o.id || ' ' || t.id FROM nexus.teams t JOIN nexus.organizations o ON o.id = org_id"
        org, team = dc(*psql, "-c", find + " WHERE t.name = 'vision'").split()
        given = f"{values['access token']} {org} " + JOB.format(team=team).replace("image-classifier", "live")
        ticket, *found = dc("exec", "-T", "api", "python", "-c", LIVE, stdin=given).split()
        if sorted(found[:2]) + found[2:] != ["refused", "subscribed", "3", "403"]:
            raise AssertionError(found)
        return len(ticket) > 40 and ticket not in dc("logs", "api", "console", "worker")

    check("a change arrives over the WebSocket, and a ticket works once and is in no log", live)

    def console() -> bool:
        """The console in a real browser, with the 20 nodes and the job from above and one with a script as its name."""
        org = dc(*psql, "-c", "SELECT id FROM nexus.organizations WHERE slug = 'aurora'")
        team = dc(*psql, "-c", "SELECT id FROM nexus.teams WHERE name = 'vision'")
        script = "<img src=x onerror=\"document.title='hacked'\"><script>document.title='hacked'</script>"
        spec = JOB.format(team=team).replace("image-classifier", json.dumps(script)).replace("TRAINING", "BATCH")
        headers = {"X-Org-Id": org, "Idempotency-Key": "smoke-script", "Content-Type": "application/yaml"}
        code, answer = call("/jobs", spec, values["access token"], headers)
        if code != 202:
            raise AssertionError(answer)
        out = dc("exec", "-T", "api", "python", "-m", "nexus.main_admin", "engineer@aurora.example")
        values["password of the engineer"] = out.split("password: ")[1].split()[0]
        os.environ["ENGINEER_PASSWORD"] = values["password of the engineer"]
        os.environ["ADMIN_PASSWORD"] = values["password of the administrator"]
        options = ("--rm", "--init", "--memory", "2g", "--network", "container:" + dc("ps", "-q", "console"))
        folders = ("-v", f"{local.ROOT}:/repo:ro", "-v", "nexus-dev-node-modules:/repo/frontend/node_modules:ro")
        secrets = ("-e", "ENGINEER_PASSWORD", "-e", "ADMIN_PASSWORD", "-e", "CI=1", "-w", "/repo/frontend")
        test = ("node_modules/.bin/playwright", "test")
        code, out = local.run("docker", "run", *options, *folders, *secrets, BROWSER, *test, timeout=400)
        print("     in the browser: " + (re.search(r"\d+ passed \(.*\)", out) or ["none passed"])[0])
        if code:
            print(out[-3000:].encode("ascii", "replace").decode())
        # The audit log has the address of the browser, which the console passes on.
        found = "SELECT DISTINCT source_ip FROM nexus.audit_logs WHERE action = 'auth.login'"
        return code == 0 and "127.0.0.1" in dc(*psql, "-c", found)

    check("the console works in a browser: login, pages, tabs, organizations, accessibility", console)

    def silence() -> bool:
        """TC-INT-04 with the real times, and then a loss of 20 nodes at once."""
        began = time.monotonic()
        dc("--profile", "agent", "stop", "agent")
        reached = {}
        for wanted in ("SUSPECT", "LOST"):
            if not eventually(lambda: state("nexus-local") == wanted, 50):  # noqa: B023  used at once
                raise AssertionError((wanted, state("nexus-local"), reached))
            reached[wanted] = round(time.monotonic() - began)
        # The last heartbeat was up to 5 s before the stop, which itself takes a moment.
        print(f"     a silent node: {reached}")
        if not (9 <= reached["SUSPECT"] <= 22 and 39 <= reached["LOST"] <= 52):
            raise AssertionError(reached)
        dc("--profile", "sim", "kill", "sim-agents")
        time.sleep(50)
        if simulated_states() != "SUSPECT 20" or "mass loss of heartbeats" not in dc("logs", "worker"):
            raise AssertionError(simulated_states())
        dc(*local.compose_files(), "--profile", "agent", "--profile", "sim", "start", "agent", "sim-agents")
        if not eventually(lambda: (simulated_states(), state("nexus-local")) == ("READY 20", "READY"), 40):
            raise AssertionError((simulated_states(), state("nexus-local")))
        return "has ended" in dc("logs", "worker")

    check("a silent node is lost and comes back, but not 20 at once", silence)

    def reachable() -> bool:
        """From this computer, with the CA certificate as an agent has it."""
        ca = dc("exec", "-T", "api", "cat", "/var/lib/nexus/ca/ca.crt")
        context = ssl.create_default_context(cadata=ca)
        context.set_alpn_protocols(["h2"])
        with (
            socket.create_connection(("127.0.0.1", BASE["NEXUS_AGENT_BOOTSTRAP_PORT"]), 5) as plain,
            context.wrap_socket(plain, server_hostname="localhost") as secure,
        ):
            return secure.version() == "TLSv1.3"

    check("agents reach the server under a name in its certificate", reachable)
    check(
        "the agent CA is created once and its key is private",
        lambda: (
            "exists already" in dc("run", "--rm", "agent-ca")
            and dc("exec", "-T", "api", "stat", "-c", "%a", "/var/lib/nexus/ca/ca.key") == "600"
        ),
    )

    def delivered() -> bool:
        event = (
            "INSERT INTO nexus.outbox_events (topic, partition_key, type, payload)"
            " VALUES ('nexus.platform', 'k', 't.t.v1', '{}');"
            " SELECT pg_notify('nexus_outbox', '')"
        )
        dc(*psql, "-c", event)
        waiting = "SELECT count(*) FROM nexus.outbox_events WHERE published_at IS NULL"
        return eventually(lambda: dc(*psql, "-c", waiting) == "0", 5)

    check("the worker delivers events", delivered)
    check(
        "migrating again changes nothing",
        lambda: (
            '"schema_version": "0006"' in dc("run", "--rm", "migrate")
            and dc(*psql, "-c", "SELECT count(*) FROM nexus.organizations") == "2"
        ),
    )


def kafka(dc: Callable[..., str]) -> bool:
    tool = ("exec", "-T", "-e", "KAFKA_HEAP_OPTS=-Xmx128m", "kafka")
    server = ("--bootstrap-server", "kafka:9092", "--topic", "smoke")
    dc(*tool, "/opt/kafka/bin/kafka-topics.sh", *server, "--create", "--partitions", "1")
    dc(*tool, "/opt/kafka/bin/kafka-console-producer.sh", *server, stdin="hello\n")
    read = ("--from-beginning", "--max-messages", "1", "--timeout-ms", "60000")
    return "hello" in dc(*tool, "/opt/kafka/bin/kafka-console-consumer.sh", *server, *read)


def observe_checks(values: dict[str, str]) -> None:
    def targets() -> bool:
        found = json.loads(http("PROMETHEUS", "/api/v1/targets")[1] or '{"data":{"activeTargets":[]}}')
        states = [t["health"] for t in found["data"]["activeTargets"]]
        return len(states) == 4 and set(states) == {"up"}

    check("Prometheus reaches Loki, Tempo and Grafana", lambda: eventually(targets, 45))
    admin = f"admin:{values['NEXUS_GRAFANA_PASSWORD']}"
    for source in ("prometheus", "loki", "tempo"):
        path = f"/api/datasources/uid/{source}/health"
        check(
            f"Grafana reads {source}",
            lambda path=path: eventually(lambda: http("GRAFANA", path, admin)[0] == 200),
        )
    check("Grafana refuses the default password", lambda: http("GRAFANA", "/api/org", "admin:admin")[0] == 401)


def gateway(dc: Callable[..., str]) -> bool:
    """The api is stopped. Afterwards it is replaced, so it can have another address."""
    gone = (http("CONSOLE", "/jobs")[0], http("CONSOLE", "/api/v1/me")[0])
    dc("up", "-d", "--no-deps", "--force-recreate", "api")
    back = eventually(lambda: http("CONSOLE", "/api/v1/me")[0] == 401, 40)
    if gone not in ((200, 502), (200, 504)) or not back:
        raise AssertionError((gone, back))
    log = dc("logs", "--no-log-prefix", "console")
    return all(line.startswith("{") for line in log.splitlines() if "[error]" not in line)


def failure_checks(dc: Callable[..., str], values: dict[str, str]) -> None:
    dc("stop", "postgres")
    check("database lost: not ready", lambda: eventually(lambda: http("API", "/readyz")[0] == 503))
    check("database lost: still alive", lambda: http("API", "/healthz")[0] == 200)
    dc("start", "postgres")
    check("database back: ready without a restart", lambda: eventually(lambda: http("API", "/readyz")[0] == 200))
    backend = ("api", "scheduler", "worker")
    dc("stop", *backend)
    for service in backend:
        state = local.run("docker", "inspect", "-f", "{{.State.ExitCode}}", dc("ps", "-aq", service))[1]
        log = dc("logs", "--no-log-prefix", service)
        strange = [line for line in log.splitlines() if not line.startswith("{")]
        check(f"{service}: every log line is JSON", lambda strange=strange: not strange or print(strange[:3]))
        lines = [json.loads(line) for line in log.splitlines() if line.startswith("{")]
        check(f"{service}: ends by itself with code 0", lambda state=state: state == "0")
        check(f"{service}: finishes its shutdown", lambda lines=lines: lines[-1]["message"] == "process stopped")
        check(
            f"{service}: every log line has all fields",
            lambda lines=lines: all(x.keys() >= LOG_FIELDS for x in lines),
        )
        check(f"{service}: no secret in the log", lambda log=log: not any(v in log for v in values.values()))
    check("the console works on without the api and finds it again", lambda: gateway(dc))
    code, out = local.run("docker", "run", "--rm", "--network", "none", "nexus-backend:dev")
    expected = "configuration error: NEXUS_DATABASE_URL is required for the api process"
    check("a missing setting stops the process with a clear message", lambda: (code, out) == (2, expected))


if __name__ == "__main__":
    choice = sys.argv[1] if len(sys.argv) > 1 else "core"
    if choice not in local.PROFILES:
        raise SystemExit(f"unknown profile {choice}")
    raise SystemExit(main(choice))
