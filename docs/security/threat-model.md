# NEXUS Security Threat Model

## 1. What is protected

| Asset | Harm if lost |
|---|---|
| Tenant data, models, checkpoints | Disclosure of confidential work |
| Secrets and credentials | Access to other systems |
| GPU capacity | Theft of computing time, blocked teams |
| Allocation ledger, job state | Wrong scheduling, lost work |
| Audit log | Attacks go unnoticed |
| Keys: JWT, master key, agent CA | Complete takeover |

## 2. Trust zones

```mermaid
flowchart LR
  subgraph Z0["Zone 0: public, not trusted"]
    U["Browser, CLI"]
  end
  subgraph Z1["Zone 1: control plane, trusted"]
    A["api"]
    S["scheduler, worker, operator"]
    D[("Database, keys")]
  end
  subgraph Z2["Zone 2: nodes, partly trusted"]
    G["agent"]
  end
  subgraph Z3["Zone 3: workloads, hostile"]
    W["User code, user image"]
  end
  U -->|"TLS, token"| A
  A --> D
  S --> D
  G -->|"mTLS, own node only"| A
  W -->|"attempt token, few endpoints"| A
  W -. "must not reach" .-> G
  W -. "must not reach" .-> D
```

Workloads run arbitrary code by design. The question is not whether hostile code runs, but what it can reach.

**Attackers considered:** outsider without account; tenant user who wants more than permitted; author of a malicious image or package; someone with control of one worker node. **Not considered:** a malicious Super Admin, physical access, hardware side channels, a compromised cloud provider.

## 3. Threats and measures

STRIDE: S spoofing, T tampering, R repudiation, I information disclosure, D denial of service, E elevation of privilege. Severity is estimated before measures.

| ID | Threat | STRIDE | Severity | Measures | Tests |
|---|---|---|---|---|---|
| TH-01 | User reads data of another organization by changing an ID | I | Critical | Tenant from token only; repository filter; row-level security; 404 | TC-SEC-01, 02 |
| TH-02 | User raises own role or acts outside their team | E | Critical | Central permission check, denied by default; roles from the database; no self-promotion; permission matrix test | TC-SEC-03 |
| TH-03 | Password guessing, stolen token | S | High | Argon2id, lockout with delay, 10-min tokens, refresh rotation with reuse detection (from 10 s after a refresh), login limit | TC-SEC-04 |
| TH-04 | API key leaks | S, I | High | Shown once, stored hashed, scopes, expiry, recognizable prefix for secret scanners, last use visible | TC-SEC-05 |
| TH-05 | Workload escapes its container | E | Critical | Restricted pod security: no root, no privileges, no host paths, seccomp, all capabilities dropped, read-only root. Separate nodes for the control plane. Dedicated pools for sensitive tenants. gVisor evaluated in Gen 8 | TC-SEC-06 |
| TH-06 | Workload reaches control plane, other tenants or cloud metadata | I, E | Critical | Default-deny network policy; allowed: DNS, workload API, storage, own gang. Metadata address blocked. CNI must enforce policies | TC-SEC-07 |
| TH-07 | Malicious or vulnerable image | T, E | High | Registry allowlist, digest pinning, Trivy scan before admission, repeated scan | TC-SEC-08 |
| TH-08 | Workload uses a GPU it was not given | E, T | High | Device plugin grants devices; users cannot set `NVIDIA_*` variables; actual UUID compared with the ledger | TC-SEC-09 |
| TH-09 | Resource exhaustion by many or large jobs | D | High | Quotas, queue limits, rate limits, time limits, CPU, memory, disk and process limits | TC-SEC-10 |
| TH-10 | Secrets leak through logs, events, errors or job specification | I | High | Secrets by reference, envelope encryption, delivered as files, masking, scan in CI; the console warns when a variable looks like a secret | TC-SEC-11 |
| TH-11 | Compromised worker node sends false reports | S, T | High | Own certificate per node, identity from certificate, can report only its own attempts, plausibility checks, revocation. No access to database, Kafka or the Kubernetes API beyond its own node | TC-SEC-12 |
| TH-12 | Old worker overwrites newer results | T | High | Fencing token, attempt token closed with the attempt, storage prefix per attempt | TC-SEC-13 |
| TH-13 | Prompted server request to internal addresses, through image or dataset addresses | I | Medium | Only `s3://` and allowed registries; addresses checked after name resolution; no redirects | TC-SEC-14 |
| TH-14 | Injection: SQL, shell, YAML, log | T, E | High | Bound parameters, command as list, safe YAML loader with size and depth limits, structured logs | TC-SEC-15 |
| TH-15 | Cross-site scripting, request forgery in the console | S, T | Medium | React escaping, no raw HTML, strict content security policy, token in header, SameSite cookie, log lines shown as text | TC-SEC-16 |
| TH-16 | Actions denied afterwards | R | Medium | Append-only audit log, written in the same transaction, daily export to separate storage | TC-SEC-17 |
| TH-17 | Compromised dependency or build | T | High | Lock files with hashes, minimal CI rights, actions pinned by commit, SBOM, signatures | TC-SEC-18 |
| TH-18 | Malicious model or checkpoint file runs code when loaded | E | High | The control plane never loads user files. The SDK loads weights only (`weights_only=True`). Predictors use formats without code | TC-SEC-19 |
| TH-19 | Remains of a previous tenant in GPU memory or on disk | I | Medium | Scratch volume removed with the pod; GPU given to one container at a time; behaviour of GPU memory after release tested at T4; dedicated pools for sensitive work | TC-SEC-20 |
| TH-20 | Misuse of WebSocket: foreign topics, stolen ticket | I | Medium | Permission per topic, checked repeatedly; ticket valid once, 30 s | TC-SEC-21 |

## 4. Baseline for workloads

```yaml
automountServiceAccountToken: false
hostNetwork: false
hostPID: false
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  fsGroup: 10001
  seccompProfile: { type: RuntimeDefault }
containers:
  - securityContext:
      allowPrivilegeEscalation: false
      readOnlyRootFilesystem: true
      capabilities: { drop: [ALL] }
    volumeMounts:
      - { name: scratch, mountPath: /workspace }   # size-limited, deleted with the pod
```

An image that needs root is refused with an explanation. The network plug-in must enforce policies. Whether the plug-in in kind does is verified by TC-SEC-07 itself, and not assumed.

## 5. Cryptography and keys

| Use | Method | Rotation |
|---|---|---|
| External traffic | TLS 1.3 (1.2 accepted) | Automatic |
| Agent | mTLS, certificate 24 h, private CA | Automatic; CA yearly (deployment guide, section 6) |
| Between services | mTLS or an encrypted cluster network; decided in Gen 3 | Automatic |
| Access tokens | EdDSA signature, key ID in the header | 90 days, two keys valid during change |
| Secrets | AES-256-GCM, one data key per secret, wrapped by the master key | Yearly, re-wrapping only |
| Tokens and keys in the database | SHA-256 of random values of at least 256 bits; Argon2id for passwords | — |

## 6. Remaining risks

| Risk | Reason for acceptance |
|---|---|
| A kernel or driver vulnerability allows escape on shared nodes | Containers share the kernel. Virtual machines per tenant are outside the scope. Dedicated pools reduce the risk |
| A Super Admin can see everything | Required for operation; every access is audited |
| The local environment is less strict (no TLS between containers) | Listens only on 127.0.0.1; `staging` settings are tested |
| Vulnerabilities in the NVIDIA stack | Updates; no own control |

## 7. Security in the process

A security review is part of each generation's exit. Findings have a deadline: critical before merging, high within 14 days, medium within 60. Generation 8 includes a complete check against the OWASP API Security Top 10 and the CIS Kubernetes Benchmark (with kube-bench). A `SECURITY.md` explains how to report a vulnerability.
