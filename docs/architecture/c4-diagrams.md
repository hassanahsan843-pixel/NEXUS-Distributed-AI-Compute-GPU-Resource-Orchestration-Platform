# NEXUS C4 diagrams

Four levels: context, containers, components, deployment. They are written as Mermaid flowcharts, which GitHub renders directly.

## Level 1. System context

```mermaid
flowchart LR
  ENG(["ML Engineer"])
  MGR(["Team Manager and<br/>Organization Admin"])
  ADM(["Super Admin"])
  NEX["<b>NEXUS</b><br/>Schedules, runs and recovers<br/>AI workloads on shared GPUs"]
  IDP["OpenID Connect provider<br/>(Gen 8)"]
  REG["Container registry"]
  CLOUD["Cloud provider API<br/>(Gen 6)"]
  MAIL["Email service"]
  HW["GPU and CPU servers"]
  ENG -->|"submits jobs, follows training"| NEX
  MGR -->|"manages users, quotas, budgets"| NEX
  ADM -->|"operates nodes and policies"| NEX
  NEX -->|"signs users in"| IDP
  NEX -->|"reads image metadata"| REG
  NEX -->|"adds and removes nodes"| CLOUD
  NEX -->|"invitations, alerts"| MAIL
  NEX -->|"runs containers"| HW
  HW -->|"pulls images"| REG
```

## Level 2. Containers

```mermaid
flowchart TB
  USER(["Users"])
  subgraph NEXUS
    WEB["Web console<br/>React, TypeScript"]
    GW["Edge gateway<br/>Envoy Gateway"]
    API["api<br/>Python, FastAPI, gRPC"]
    SCH["scheduler<br/>Python"]
    WRK["worker<br/>Python"]
    OPR["nexus-operator<br/>Go, controller-runtime"]
    AGT["worker agent<br/>Python, one per node"]
    SDK["workload container<br/>user image and NEXUS SDK"]
    PG[("PostgreSQL 18")]
    RED[("Redis")]
    KAF[["Kafka"]]
    OBJ[("S3 storage")]
  end
  KUBE["Kubernetes API"]
  USER -->|HTTPS| GW
  GW --> WEB
  GW -->|"REST, WebSocket"| API
  API -->|SQL| PG
  API --> RED
  SCH -->|"SQL, LISTEN"| PG
  WRK -->|SQL| PG
  WRK -->|"publishes, consumes"| KAF
  WRK -->|"NexusJob"| KUBE
  KUBE <-->|"watch"| OPR
  KUBE -->|"starts"| SDK
  AGT -->|"gRPC, mTLS"| API
  SDK -->|"HTTPS, attempt token"| API
  SDK -->|"signed URLs"| OBJ
  WRK -->|"verify, clean up"| OBJ
```

## Level 3. Components: scheduler process

```mermaid
flowchart TB
  TRG["Trigger<br/>notification or 5 s timer"] --> LEAD["Leader guard<br/>advisory lock"]
  LEAD --> SNAP["Snapshot builder"]
  SNAP --> ORD["Queue ordering<br/>fair share, priority, aging"]
  ORD --> FIL["Feasibility filter<br/>hard constraints"]
  FIL --> SCO["Scorer<br/>S(n,j)"]
  SCO --> GANG["Gang planner"]
  GANG --> BF["Reservation and backfill"]
  BF --> PRE["Preemption planner"]
  PRE --> COM["Allocation committer<br/>lock, re-check, insert"]
  COM --> REC["Decision recorder"]
  POL["Policy store<br/>versioned weights"] --> ORD
  POL --> SCO
  subgraph LIB["nexus_sched: pure library, shared with simulator and autoscaler"]
    ORD
    FIL
    SCO
    GANG
    BF
    PRE
  end
  COM --> PG[("PostgreSQL")]
  SNAP --> PG
  REC --> PG
```

## Level 3. Components: api process

```mermaid
flowchart LR
  REQ["Request"] --> MID["gateway: request ID, trace,<br/>authentication, rate limit, tenant context"]
  MID --> R["Routers"]
  R --> ID["identity"]
  R --> ORG["organization"]
  R --> RES["resource"]
  R --> JOB["job"]
  R --> QUE["queue"]
  R --> TRN["training"]
  R --> CKP["checkpoint"]
  R --> INT["intelligence"]
  R --> BIL["billing"]
  JOB --> QUE
  TRN --> CKP
  GRPC["Agent gRPC server"] --> RES
  GRPC --> EXE["execution"]
  ID & ORG & RES & JOB & QUE & TRN & CKP & INT & BIL & EXE --> UOW["Unit of work<br/>transaction, tenant setting, outbox"]
  UOW --> PG[("PostgreSQL")]
```

## Level 3. Components: worker agent

```mermaid
flowchart LR
  BOOT["Bootstrap and<br/>certificate renewal"] --> STR["Control stream<br/>reconnect with backoff"]
  DISC["Discovery<br/>NVML, psutil"] --> STR
  MON["Sampler<br/>every 5 s"] --> STR
  MON --> PROM["Prometheus endpoint"]
  HLT["Health checks<br/>GPU, disk, runtime"] --> STR
  CTR["Container observer<br/>GPU UUID, exit cause"] --> STR
  SIM["Simulation driver<br/>replaces discovery"] -.-> DISC
  STR --> BUF[("Local buffer<br/>bounded")]
```

## Level 4. Deployment: local (T1, T2, T3)

```mermaid
flowchart TB
  subgraph LAPTOP["Windows 11 laptop: 6 cores, 32 GB, RTX A2000 4 GB"]
    BR["Browser"]
    subgraph DD["Docker Desktop on WSL2, 15 GiB"]
      subgraph COMPOSE["Compose project: nexus"]
        C1["console :41000"]
        C2["api :41001, gRPC :41002"]
        C3["scheduler"]
        C4["worker"]
        C5[("postgres :41432")]
        C6[("redis :41379")]
        C7[["kafka :41092"]]
        C8[("seaweedfs :41333")]
        C9["sim-agents: 20 nodes, 80 GPUs"]
      end
      subgraph KIND["kind cluster: nexus"]
        K0["control-plane"]
        K1["worker 1"]
        K2["worker 2"]
        K3["worker 3"]
      end
    end
  end
  BR --> C1
  C1 --> C2
  C9 --> C2
  K1 & K2 & K3 -->|"agents"| C2
  C4 --> K0
```

## Level 4. Deployment: GPU validation environment (T4)

```mermaid
flowchart TB
  TF["Terraform"] --> VPC
  subgraph VPC["Private network, removed after each session"]
    CPN["Control-plane VM, no GPU<br/>k3s server, NEXUS Helm release, storage"]
    G1["GPU node 1<br/>2 GPUs, k3s agent, GPU Operator, DCGM"]
    G2["GPU node 2 (Gen 6)<br/>2 GPUs, k3s agent, GPU Operator, DCGM"]
  end
  ADM(["Developer"]) -->|"VPN or SSH tunnel only"| CPN
  G1 --> CPN
  G2 --> CPN
  G1 <-->|"NCCL"| G2
```
