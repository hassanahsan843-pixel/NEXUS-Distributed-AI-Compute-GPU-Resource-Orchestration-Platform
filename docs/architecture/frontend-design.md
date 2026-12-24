# NEXUS Web Console Design

The console is a tool for people operating expensive hardware. It should let them answer three questions fast: is the cluster healthy, why is my job in this state, and what did the platform decide.

## 1. Stack and structure

React, TypeScript (strict), Vite, Tailwind CSS, TanStack Query (server state), React Router, Recharts (charts), React Flow (topology and lineage), Zod (forms). API types are generated from [openapi.yaml](../api/openapi.yaml), so a contract change that breaks the console fails the build.

Server data lives only in TanStack Query. Filters and tabs live in the URL, so any view can be shared. There is no global store.

## 2. Pages

| # | Page | Route | Main content | Main actions | Roles | Gen |
|---|---|---|---|---|---|---|
| 1 | Overview | `/` | Capacity against allocated and used, node health, jobs by state, queue pressure, open incidents | — | All | 1 |
| 2 | GPU Explorer | `/gpus` | Grid by node: model, memory, utilization, temperature, holder | Filter | All (tenants see others' use only as "in use") | 1 |
| 3 | Nodes | `/nodes`, `/nodes/:id` | Status, heartbeat age, inventory, jobs, topology | Create token, cordon, drain, remove | Super Admin acts | 1 |
| 4 | Jobs | `/jobs`, `/jobs/new`, `/jobs/:id` | List; form and YAML editor; detail with timeline, attempts, events, logs, metrics | Submit, cancel, retry, suspend, resume | Engineer and above | 1 |
| 5 | Queues | `/queues` | Depth, wait times, shares, order with explanation, dead-letter list | Create, edit, requeue | Manager and above | 2 |
| 6 | Scheduler | `/scheduler` | Active policy, weights, decision feed, decision detail with node scores and refusals, policy comparison | Create and activate policy | Super Admin acts | 2 |
| 7 | Training | `/training`, `/training/:id` | Loss, accuracy, throughput, time split per step, run comparison | Compare | Team | 4 |
| 8 | Checkpoints | `/checkpoints` | Versions, size, state, verification, retention | Pin, delete, start job from | Team | 5 |
| 9 | Models | `/models`, `/models/:id` | Versions, metrics, lineage graph, stage | Register, promote, download | Team | 4 |
| 10 | Intelligence | `/intelligence` | Predicted against actual, active models, forecast, anomalies, recommendations | Activate, roll back | Super Admin acts | 7 |
| 11 | Analytics | `/analytics` | Utilization, waiting time, fragmentation, throughput, benchmark comparison | Export CSV | Manager and above | 6 |
| 12 | Cost | `/cost` | Cost by team, user and job; idle cost; budgets | Set budget, export | Organization Admin | 8 |
| 13 | Organizations | `/organizations` | Organizations, teams, quotas and use | Create, edit quota | Organization Admin and above | 1 |
| 14 | Users | `/users` | Members, roles, invitations | Invite, change role, remove | Manager and above | 1 |
| 15 | Incidents | `/incidents`, `/incidents/:id` | Severity, timeline, affected jobs, recovery time | Acknowledge, resolve, note | All view own | 5 |
| 16 | Logs | `/logs` | Search by job, node, level, time; live tail; audit log tab | Export | Tenant-limited | 3 |
| 17 | Settings | `/settings` | Profile, sessions, API keys, secrets, platform settings | Edit | Per section | 1 |

The twelve operational dashboards of blueprint 10.3 are Grafana dashboards for operators. Console pages show the same data in the context of a tenant.

## 3. Key screens

### Job detail

The top line states the job's state **and its reason in plain words**: "Waiting: 3 nodes have the right GPU, but none has 2 free. Position 4 in queue `research`." Below are the state timeline, then tabs for Attempts, Placement, Metrics, Logs, Events and Specification.

### Decision detail

A table with one row per node: refused nodes with the failed constraint, and eligible nodes with each score term. The chosen node is marked. This is the central screen of Demo 1.

### Job submission

The form and YAML editor show the same data. Validation runs on the server through `POST /jobs/validate`. The panel on the side shows whether the job fits now, fits only an empty cluster, or never fits, together with remaining quota and, from generation 7, the memory recommendation.

## 4. Live updates

1. The client opens one WebSocket with a ticket that is valid once, for 30 seconds.
2. It subscribes to topics such as `job:{id}` or `cluster`. The server checks permission for each.
3. Messages are hints with an entity and version. The client then refreshes the query. Metric points are the exception and are added directly.
4. After a reconnect, the client refetches active queries. No message history is needed, so none can be missed.
5. If the socket is down for 10 s, the client polls every 10 s and shows "Live updates paused".

## 5. Rules for display

- **Unknown is not zero.** A missing metric is shown as "Not available" with a reason.
- **Age is visible.** Data older than 30 s shows its age; a LOST node shows its last known values in grey.
- **Simulated is marked** on every node, GPU, job and chart (FR-UI-10).
- **Capacity, allocated and utilized** always appear as three separate values.
- **State is never shown by colour alone**: each has an icon and a word.
- **Destructive actions** state their effect ("Stops 4 containers. Last checkpoint: step 12,000, 3 minutes ago.") before confirmation.
- Each view has designed loading, empty, error and no-permission states.

## 6. Visual direction

Dense and calm. A dark theme and a light theme with the same tokens, one accent colour for actions, and state colours used only for state. Tabular figures for numbers. Tables are the main element, with keyboard navigation; cards only on Overview. Animation is limited to changes in data. The final palette and component library are settled in generation 1 with a small set of screens, before other pages are built.

## 7. Quality

Targets: WCAG 2.2 AA; initial load under 250 KB compressed JavaScript; tables of more than 200 rows are virtualized; usable from 1280 px, readable from 768 px. Tests: Vitest for components, Playwright for flows, axe for accessibility.
