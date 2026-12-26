# NEXUS Deployment Guide

> **Status 2026-12-25:** sections 1 and 2 work, except for what is marked. The other sections define how installation has to work; their commands exist once their generation is delivered. Each generation ends with someone following the guide from a clean clone.

## 1. Requirements

| Tool | Version found on the reference machine, 2026-12-24 | Needed from |
|---|---|---|
| Docker Desktop (WSL2) | 29.9.2 | Gen 0 |
| Git | 2.56 | Gen 0 |
| uv, with Python 3.13 | 0.13.7; Python 3.13.18 | Gen 0 |
| Node.js | 26.13 | Gen 1 |
| Task (`go-task`) | 3.55 | Gen 0 |
| kind, kubectl, Helm | 0.33, 1.36, 4.3 | Gen 3 |
| Go | 1.27 | Gen 3 |
| k6 | 2.4 | Gen 2 |
| Terraform | 1.17 | Gen 4 |
| Trivy, Semgrep | in containers | Gen 1 |

Hardware: 6 cores, 16 GB for Docker, 40 GB free disk. The NVIDIA GPU is optional; without it, T3 tests are skipped and reported as skipped.

Python on this machine defaults to 3.15. `uv` selects 3.13 from `.python-version`, so the default does not matter.

## 2. Local start (T1)

```powershell
git clone <repository> nexus
```
```powershell
task doctor
```
```powershell
task up
```

`doctor` checks tools, free memory, swap, load, free ports and the GPU. `up` runs it first and does not start if something would fail. `up` creates `.env` with random secrets if it is missing, builds images, runs migrations, loads seed data and waits until all services are healthy. The administrator's email and temporary password are printed once; the password must be changed at the first login. The console is at http://localhost:41000, the API at http://localhost:41001.

| Command | Effect |
|---|---|
| `task up PROFILE=observe` | Adds events, storage and monitoring |
| `task password EMAIL=engineer@aurora.example` | New temporary password for an account, for example one of the example people |
| `task ps`, `task logs` | State and logs of the services |
| `task agent` | Makes this computer a worker node, with its GPU if there is one. Can be repeated; the node keeps its identity |
| `task test:gpu` | Compares the agent with `nvidia-smi`, idle and under load. Needs an NVIDIA GPU |
| `task sim NODES=20 CLUSTER=reference` | Adds simulated nodes. `CLUSTER=mixed` has different GPU sizes. Can be repeated; nodes keep their identity. The pool takes 100 nodes, counting earlier ones |
| `task test` | Unit tests |
| `task client` | Generates the types of the console after a change of `openapi.yaml` |
| `task events` | Writes the JSON Schemas of the events after a change |
| `task check` | Everything a change must pass before a commit |
| `task test:database` | Migrations up and down, roles, tenant isolation, events, login and permissions, in a temporary PostgreSQL and Redis |
| `task test:integration PROFILE=events` | Tests the running platform as a separate project |
| `task down` | Stops everything, keeps data |
| `task reset` | Deletes NEXUS's own volumes after confirmation |

All containers, networks and volumes carry the project name `nexus`. No command touches other projects.

## 3. Local Kubernetes (T2)

```powershell
task kind:up
```
```powershell
task deploy ENV=kind
```
```powershell
task smoke ENV=kind
```

This creates a cluster named `nexus`, loads images, installs the Helm chart, joins three agents and runs a test job. Other kind clusters on the machine are not touched: each command names the context `kind-nexus` explicitly.

## 4. Local GPU (T3)

```powershell
task gpu:check
```
```powershell
task gpu:train
```

`check` reads the GPU from a container and prints which metrics are available. `train` runs reference workload W2.

## 5. GPU environment (T4)

1. Choose the provider (OD-1), set a budget alert there, and create a key with minimal rights.
2. Provide the credentials as environment variables. Never write them to a file in the repository.
3. `task t4:plan`, and read the plan and the hourly price.
4. `task t4:up`, which creates machines and k3s, GPU Operator, NEXUS.
5. `task t4:test SESSION=1`.
6. `task t4:collect`, which copies results with a manifest.
7. `task t4:down`. Then check in the provider's console that nothing is left.

## 6. Configuration

| Variable | Meaning | Secret |
|---|---|---|
| `NEXUS_DATABASE_URL`, `NEXUS_DATABASE_DIRECT_URL` | API role; direct system role for scheduler and worker, and for the login in the api | Yes |
| `NEXUS_DATABASE_OWNER_URL` | Owner of the tables; only for the migration, never for a running process | Yes |
| `NEXUS_DATABASE_API_PASSWORD`, `NEXUS_DATABASE_SYSTEM_PASSWORD` | The migration gives them to the roles `nexus_api` and `nexus_system` | Yes |
| `NEXUS_REDIS_URL` | Redis: limits, tickets and live updates, for the api and the worker | Yes |
| `NEXUS_KAFKA_BROKERS` | Empty: events stay within the process | No |
| `NEXUS_S3_ENDPOINT`, `_BUCKET`, `_ACCESS_KEY`, `_SECRET_KEY` | Object storage | Keys |
| `NEXUS_JWT_PRIVATE_KEY` | Signs access tokens (Ed25519): 64 hex digits, for example from `openssl rand -hex 32` | Yes |
| `NEXUS_JWT_PREVIOUS_KEY` | Only while the key is changed: the old one, for at least 10 minutes | Yes |
| `NEXUS_TRUSTED_PROXIES` | Addresses or networks of the console and of a reverse proxy, separated by commas. Only their `X-Forwarded-For` counts. Without it, limits per address and the audit log see only the proxy | No |
| `NEXUS_MASTER_KEY_FILE` | Wraps the keys of stored secrets | Yes |
| `NEXUS_AGENT_CA_FILE`, `NEXUS_AGENT_CA_KEY_FILE` | Private CA of the agents: `ca.crt` and `ca.key`. Required for the api | Key |
| `NEXUS_AGENT_SERVER_NAMES` | Host names and addresses by which agents reach the api, separated by commas. Default `localhost,127.0.0.1` | No |
| `NEXUS_AGENT_PORT`, `NEXUS_AGENT_BOOTSTRAP_PORT` | Ports inside the container: 8002 with mutual TLS, 8003 for registration. In the local `.env` the same names set the ports on this computer (41002, 41003) | No |
| `NEXUS_PUBLIC_URL` | Address of the console | No |

**Console** (image `nexus-console`): `NEXUS_API_UPSTREAM` is the `host:port` of the api, default `api:8000`. The console must have TLS in front of it: browsers keep the login cookie without TLS only on `localhost`. A proxy in front of the console is not supported yet, because the console then reports the address of that proxy; this follows with the cluster (generation 3).

**Agent** on a worker node (image `nexus-agent`):

| Variable | Meaning | Secret |
|---|---|---|
| `NEXUS_AGENT_CONTROL_ADDRESS`, `NEXUS_AGENT_BOOTSTRAP_ADDRESS` | `host:port` of the api for the connection and for the registration. The host must be one of `NEXUS_AGENT_SERVER_NAMES` | No |
| `NEXUS_AGENT_CA_FILE` | `ca.crt` of the private CA, never `ca.key` | No |
| `NEXUS_AGENT_BOOTSTRAP_TOKEN` | Needed only for the first start, or if the identity was lost | Yes |
| `NEXUS_AGENT_STATE_DIR` | Folder for key and certificate, default `/var/lib/nexus-agent`. It must outlive the container and belong to user 10002 | Holds the key |
| `NEXUS_AGENT_HOSTNAME`, `NEXUS_KUBERNETES_NODE_NAME` | Name of the machine. In a container one of them is needed, because its own name is random | No |
| `NEXUS_AGENT_RESERVED_CPU_MILLIS`, `NEXUS_AGENT_RESERVED_MEMORY_MIB` | Kept for the operating system and never given to jobs. Default 1000 and 2048 | No |
| `NEXUS_AGENT_SIMULATED_CLUSTER`, `NEXUS_AGENT_SIMULATED_NODES` | Simulated nodes in place of this machine: `reference`, `mixed` or the path of a `.json` file, and their number. The token variable then has one token for each node, separated by commas | No |
| `NEXUS_AGENT_LABELS` | For example `zone=a,rack=b` | No |

With Docker the agent needs `--gpus all` and `NVIDIA_DRIVER_CAPABILITIES=utility,compute`; without `compute` the CUDA version is missing. `python -m nexus_agent --show` in the container prints what it finds, without connecting. Network interfaces are those of the container unless it uses the network of the host.

**First administrator** of a new installation: run `python -m nexus.main_admin <email>` once in an api container. It creates a Super Admin and prints a temporary password. With `--reset` it replaces a forgotten password of any account and ends its sessions.

**Private CA of the agents.** `python -m nexus.main_ca <folder>` creates `ca.crt` and `ca.key`, valid for two years, and never replaces existing ones. The local platform does this by itself. Every agent needs `ca.crt`; only the api may read `ca.key`. The api warns in its log 60 days before the end. To change the CA once a year without interruption:

1. Create the new one in another folder. Append its `ca.crt` to the current file and restart the api. Agents receive both with their next renewal, so wait 24 hours.
2. Put the new certificate first in the file, use the new `ca.key`, and restart.
3. After another 24 hours remove the old certificate from the file.

The process stops at start with a clear message if a required value is missing or a default secret is used outside `local`. In Kubernetes these are Secrets, or an external secret store.

## 7. Upgrade and rollback

`task deploy ENV=<env> VERSION=<version>` runs the migration, updates, runs the smoke test, and rolls back if it fails. To roll back by hand: `task rollback ENV=<env>`. The previous version works with the current database schema by rule NFR-MNT-03. Take a backup before each upgrade.

## 8. Backup and restore

| Data | Method | Interval |
|---|---|---|
| PostgreSQL | Base backup and WAL archive to a separate bucket | Daily; WAL at most every 5 min |
| Object storage | Copy of committed checkpoints and models | Daily |
| Keys (master key, CA, JWT) | Offline copy, separate from the data backup | At change |
| Redis, Kafka, metrics | None; not needed for recovery | — |

**Restore**

1. Stop api, scheduler, worker and operator.
2. Restore PostgreSQL to the chosen time. Restore object storage.
3. Start the worker in reconciliation-only mode. It lists containers without allocation, and allocations without container.
4. Check the list, then allow it to correct the differences.
5. Start scheduler, then api. Run the smoke test.

Without step 3, containers that started after the backup would be unknown, and their GPUs could be given out twice. The drill in generation 8 measures data loss and duration against NFR-REL-07.

## 9. Common problems

| Problem | Cause, solution |
|---|---|
| Port in use | `task doctor` names the program; change the port in `.env` |
| Containers stop with code 137 | Not enough memory; stop other projects or use a smaller profile |
| GPU not visible | `nvidia-smi` in Windows first, then `task test:gpu`; update the driver or WSL |
| "An Application Control policy has blocked this file" | Windows blocks programs in `.venv`. Use `task lint` and `task test`, which run the tools in a container |
| Docker cannot resolve names (`dns error`, `i/o timeout`), but Windows can | Restart Docker Desktop. This stops the containers of all projects |
| Node stays REGISTERING | Certificate or time problem: see the agent log. The api does not see a connection that TLS refuses. If the agent is connected, see the api log for "a report of an agent is not usable" |
| Node is SUSPECT or LOST | No heartbeat for 15 s or 45 s: see the agent log. It becomes READY by itself when the agent is back |
| Many nodes stay SUSPECT, "mass loss of heartbeats" in the worker log | More than half went silent together, so the fault is probably at the api or the network. No node becomes LOST until most are back |
| The agent stops with "needs a new token" or "was refused" | Its certificate has ended or the node was removed. Create a new bootstrap token; for this computer run `task agent` |
| "A node with this host name is active" | The node lost its certificate while the old one is valid. Wait until it ends (at most 24 h), then use a new token |
| Job stays QUEUED | Open the job: the reason is stated for each node |
| Paths such as `C:/Program Files/Git/...` in an error | Git Bash rewrote a container path; set `MSYS_NO_PATHCONV=1` or use PowerShell |
