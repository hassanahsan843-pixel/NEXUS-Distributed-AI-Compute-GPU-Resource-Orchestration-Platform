# NEXUS Web Console Design

The console is a tool for people operating expensive hardware. It should let them answer three questions fast: is the cluster healthy, why is my job in this state, and what did the platform decide.

## 1. Stack and structure

React, TypeScript (strict), Vite, Tailwind CSS, TanStack Query (server state), React Router, Recharts (charts), React Flow (topology and lineage). The last two join with the first page that needs them. API types are generated from [openapi.yaml](../api/openapi.yaml), so a contract change that breaks the console fails the build.

Two parts of the first plan were dropped in G1-T15. **Zod**: the server checks a job through `POST /jobs/validate`, and a second set of rules in the console would sooner or later say something else. **A code editor for YAML**: the usual ones add styles while they run, which the content security policy forbids; a plain text field with the check of the server beside it does the work.

Server data lives only in TanStack Query. Filters and tabs live in the URL, so any view can be shared. There is no global store.

```text
frontend/
├── src/api/       types from the contract, client, login of the tab, queries
├── src/ui/        design system: controls, states, meters, page frames
├── src/pages/     one file for each page
├── nginx/         web server: files, security headers, /api to the api
└── e2e/           Playwright, run by `task test:integration`
```

**One origin.** The web server passes `/api` on to the api, so there is no CORS, and the login cookie never leaves the site. The content security policy allows only files of the console itself: no inline script or style, no other host. ESLint refuses raw HTML.

**Login.** The access token is only in the memory of a tab; the refresh token is in a cookie that scripts cannot read. All tabs share this cookie and each token in it works once. So a lock of the browser lets one tab at a time renew, and requests that need a token at the same moment share one renewal. If a page is reloaded while a renewal is under way, the api answers 409 and the console asks again. A logout reaches every tab. If another person logs in in one tab, the others load again, so nothing of the first person stays visible.

**Organization.** Each tab keeps its own, also after a reload. A member gets a token for it; a Super Admin sends `X-Org-Id`. Cached data is kept apart by organization.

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

**Built in generation 1:** pages 1 to 4, 13, 14 and 17. A page shows an action only when the API has it, and only to people who may use it; the server decides in any case. So these follow with their API: cordon, drain and removal of nodes (G3), cancel, retry and suspend of jobs (G2, G3), attempts, logs and metrics (G3, G5), quotas (G2-T06), incidents (G5), secrets (G3).

**Joining.** An invitation is a link, `/join#<token>`. The part behind `#` is never sent to a server, so the token gets into no log. The page asks before it accepts. Somebody without an account can create one there, and only there.

The twelve operational dashboards of blueprint 10.3 are Grafana dashboards for operators. Console pages show the same data in the context of a tenant.

## 3. Key screens

### Job detail

The top line states the job's state **and its reason in plain words**: "Waiting: 3 nodes have the right GPU, but none has 2 free. Position 4 in queue `research`." Below are the state timeline, then tabs for Attempts, Placement, Metrics, Logs, Events and Specification.

### Decision detail

A table with one row per node: refused nodes with the failed constraint, and eligible nodes with each score term. The chosen node is marked. This is the central screen of Demo 1.

### Job submission

The YAML text is the only place where the specification is kept. The form reads its fields from it and changes single fields in it. So both views always agree, and what the form does not know, also a comment, stays. If the text cannot be read, the form says so and changes nothing. A second try after a lost answer sends the same `Idempotency-Key`, so there is only one job.

The form and YAML editor show the same data. Validation runs on the server through `POST /jobs/validate`. The panel on the side shows whether the job fits now, fits only an empty cluster, or never fits, together with remaining quota and, from generation 7, the memory recommendation.

## 4. Live updates

1. The client opens one WebSocket with a ticket that is valid once, for 30 seconds.
2. It subscribes to `jobs` and `cluster`. Together they cover every page of generation 1, so the subscription stays the same from page to page. The server checks the permission for each.
3. Messages are hints with an entity and version. The client then refreshes the query. Only queries on the screen are asked at once, at most every 2 seconds, and in a hidden tab not before somebody looks at it. Metric points are the exception and are added directly.
4. After each connection, also the first, the client refetches active queries once the server has confirmed the subscription. No message history is needed, so none can be missed.
5. If the socket is down for 10 s, the client polls every 10 s and shows "Live updates paused". It tries again after 1 second, then after a longer time up to 30 seconds, with a part of chance so that not all come at once after a restart. Silence for 45 s counts as a loss.
6. Load, memory and the age of heartbeats change without an event. Pages with nodes ask for them every 10 s in any case.

## 5. Rules for display

- **Unknown is not zero.** A missing metric is shown as "Not available" with a reason.
- **Age is visible.** Data older than 30 s shows its age; a LOST node shows its last known values in grey.
- **Simulated is marked** on every node, GPU, job and chart (FR-UI-10).
- **Capacity, allocated and utilized** always appear as three separate values.
- **State is never shown by colour alone**: each has an icon and a word.
- **Destructive actions** state their effect ("Stops 4 containers. Last checkpoint: step 12,000, 3 minutes ago.") before confirmation.
- **What is shown once** (invitation, API key, bootstrap token) says so, and leaves the page with its dialog.
- **A dialog** holds the focus, closes with Escape, and gives the focus back to the button that opened it.
- Each view has designed loading, empty, error and no-permission states.

## 6. Visual direction

Dense and calm. A dark theme and a light theme with the same tokens, one accent colour for actions, and state colours used only for state. Tabular figures for numbers. Tables are the main element, with keyboard navigation; cards only on Overview. Animation is limited to changes in data.

Settled with the first three screens (login, GPU Explorer, Jobs) in G1-T14. The owner saw them on 2026-12-26 and went on with this design:

| Subject | Choice |
|---|---|
| Tokens | In `src/app.css`, each colour with a light and a dark value. The palette of Tailwind is switched off, so no other colour can be used |
| Colours | Neutral cool greys; plum as the accent for actions, because it is none of the state colours; green, blue, amber, red and grey for states |
| Type | IBM Plex Sans with tabular figures, IBM Plex Mono for code; five sizes, base 14 px. The files come from the console itself |
| Components | Own, on the elements of the browser. A library is added only for a control that needs one |
| GPU Explorer | One row for each computer, its GPUs beside each other in the order of their slots. Bars are neutral, because a high load is not a fault; a missing value has a dashed outline and no bar |
| Theme | Follows the system, or is chosen and kept in the browser |

## 7. Quality

Targets: WCAG 2.2 AA; initial load under 250 KB compressed JavaScript; tables of more than 200 rows are virtualized; usable from 1280 px, readable from 768 px. The build fails above the limit; the pages of generation 1 need 130 KB; the YAML library loads only with the pages that use it. Virtual tables are not built yet: the reference cluster has 20 nodes, and jobs load 50 at a time. Tests: Vitest for components, Playwright for flows, axe for accessibility.
