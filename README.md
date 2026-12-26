# NEXUS

Distributed AI compute and GPU resource orchestration platform.

NEXUS manages GPU and CPU nodes, schedules AI workloads with its own scheduling engine, runs them on Kubernetes, coordinates distributed PyTorch training, recovers from failures through checkpoints, and learns from past workloads.

**Status: generation 1 is under way.** Accounts, organizations, permissions, agents with real and simulated GPUs, the inventory and the submission of jobs work, and the web console has all pages of this generation, with live updates. Nothing runs a job yet; that comes with generations 2 and 3. The documentation is a draft for approval, and no NEXUS performance figure has been measured. The riskiest assumptions about GPU, Kubernetes and storage were tested first: see the [spike results](docs/architecture/spike-results.md).

## Start here

| I want to | Read |
|---|---|
| Understand the project | [Architecture](docs/architecture/HLD.md) |
| Decide the open questions | [SRS, section 10](docs/requirements/SRS.md#10-open-decisions) |
| See the plan | [Master plan](docs/plan/master-plan.md) |
| See everything | [Documentation index](docs/README.md) |
