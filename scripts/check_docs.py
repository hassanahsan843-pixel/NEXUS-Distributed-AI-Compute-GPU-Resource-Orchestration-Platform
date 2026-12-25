"""Check that the NEXUS documents agree with each other, and rebuild the traceability matrix.

Usage: python scripts/check_docs.py [--check]     (--check: fail if the matrix is out of date)
Needs PyYAML.
"""

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
errors: list[str] = []


def read(path: str) -> str:
    return (DOCS / path).read_text(encoding="utf-8")


def rows(text: str, prefix: str):
    """Cells of every table row whose first cell starts with the prefix."""
    for line in text.splitlines():
        if re.match(rf"\| {prefix}", line):
            yield [c.strip() for c in line.strip().strip("|").split(" | ")]


def expand(cell: str) -> list[str]:
    """'FR-A-01..03, NFR-B-01' -> all single IDs."""
    out = []
    for base, first, last in re.findall(r"((?:N?FR-[A-Z]+|G\d-T|TC-[A-Z0-9]+)-?)(\d{2})(?:\.\.T?(\d{2}))?", cell):
        out += [f"{base}{n:02d}" for n in range(int(first), int(last or first) + 1)]
    return out


def need(ok: bool, message: str) -> None:
    if not ok:
        errors.append(message)


def unique(items: list[str], what: str) -> None:
    for x in {i for i in items if items.count(i) > 1}:
        errors.append(f"{what} defined twice: {x}")


# ---- requirements, tests, tasks
srs, plan, backlog = read("requirements/SRS.md"), read("testing/test-plan.md"), read("plan/backlog.md")
req: dict[str, dict] = {}
fr = list(rows(srs, "FR-"))
nfr = list(rows(srs, "NFR-"))
unique([r[0] for r in fr + nfr], "requirement")
for r in fr:
    req[r[0]] = {"text": r[1], "level": r[2], "gen": int(r[3])}
for r in nfr:
    req[r[0]] = {"text": r[2], "level": "–", "gen": int(r[3])}
tests = {r[0]: {"covers": expand(r[3]), "tier": r[4], "gen": int(r[5])} for r in rows(plan, "TC-") if len(r) == 6}
unique([r[0] for r in rows(plan, "TC-")], "test")
tasks = {r[0]: {"deps": expand(r[2]), "covers": expand(r[3]), "gen": int(r[0][1])} for r in rows(backlog, r"G\d-T")}
unique([r[0] for r in rows(backlog, r"G\d-T")], "task")

for key, r in req.items():  # the master plan promises that Level 1 is complete after generation 5
    need(r["level"] != "L1" or r["gen"] <= 5, f"{key} is Level 1 but arrives in generation {r['gen']}")
for kind, group in (("test", tests), ("task", tasks)):
    for key, item in group.items():
        for c in item["covers"]:
            need(c in req, f"{kind} {key} covers unknown {c}")
for key, r in req.items():
    r["tests"] = [t for t, v in tests.items() if key in v["covers"]]
    r["tasks"] = [t for t, v in tasks.items() if key in v["covers"]]
    need(
        any(tests[t]["gen"] == r["gen"] for t in r["tests"]),
        f"{key} (gen {r['gen']}) has no test in its generation: {r['tests']}",
    )
    need(
        any(tasks[t]["gen"] == r["gen"] for t in r["tasks"]),
        f"{key} (gen {r['gen']}) has no task in its generation: {r['tasks']}",
    )
for key, t in tests.items():
    for c in t["covers"]:
        if c in req:
            need(
                t["gen"] >= req[c]["gen"],
                f"{key} (gen {t['gen']}) tests {c} before it exists (gen {req[c]['gen']})",
            )

# ---- task graph: known, no later generation, no cycle, exit reaches everything
for key, t in tasks.items():
    for d in t["deps"]:
        need(d in tasks, f"task {key} depends on unknown {d}")
        if d in tasks:
            need(tasks[d]["gen"] <= t["gen"], f"task {key} depends on later {d}")


known: dict[str, set[str]] = {}  # without it, the same paths are followed millions of times


def reach(start: str, path: tuple = ()) -> set[str]:
    if start in known:
        return known[start]
    if start in path:
        errors.append("dependency cycle: " + " -> ".join((*path, start)))
        return set()
    out = {start}
    for d in tasks.get(start, {"deps": []})["deps"]:
        out |= reach(d, (*path, start))
    known[start] = out
    return out


for g in range(1, 9):
    own = sorted(k for k, v in tasks.items() if v["gen"] == g)
    missing = set(own) - reach(own[-1])
    need(not missing, f"exit {own[-1]} does not depend on {sorted(missing)}")


# ---- links, anchors, references
def slug(h: str) -> str:
    h = re.sub(r"[`*]", "", h.strip().lower())
    return re.sub(r"[^\w\- ]", "", h).replace(" ", "-")


files = [ROOT / "README.md", *DOCS.rglob("*.md")]
known = set(req) | set(tests) | set(tasks)
adrs = {p.name[:8] for p in (DOCS / "architecture/adr").glob("ADR-*.md")}
links = 0
for f in files:
    raw = f.read_text(encoding="utf-8")
    need(raw.count("```") % 2 == 0, f"{f.name}: code fence not closed")
    text = re.sub(r"```.*?```", "", raw, flags=re.S)
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if re.match(r"https?:|<", target):
            continue
        links += 1
        path, _, anchor = target.partition("#")
        dest = (f.parent / path).resolve() if path else f
        if dest.name == "traceability.md":
            continue
        need(dest.exists(), f"{f.name}: broken link {target}")
        if anchor and dest.exists():
            heads = [
                slug(h)
                for h in re.findall(
                    r"^#+ (.+)$", re.sub(r"```.*?```", "", dest.read_text(encoding="utf-8"), flags=re.S), re.M
                )
            ]
            need(anchor in heads, f"{f.name}: broken anchor {target}")
    if f.name != "traceability.md":
        for i in expand(text):
            need(i in known, f"{f.name}: unknown ID {i}")
    for a in re.findall(r"ADR-\d{4}", text):
        need(a in adrs, f"{f.name}: unknown {a}")
    # tables: same number of columns as the header
    width = 0
    for line in text.splitlines():
        if line.startswith("|"):
            n = len(re.findall(r"(?<!\\)\|", re.sub(r"\$[^$]*\$|`[^`]*`", "", line)))
            need(
                not width or n == width,
                f"{f.name}: table row has {n - 1} columns, expected {width - 1}: {line[:70]}",
            )
            width = width or n
        else:
            width = 0

# ---- schema, design and API agree
sql, lld = read("database/schema.sql"), read("architecture/LLD.md")
api = yaml.safe_load(read("api/openapi.yaml"))
guide = read("api/api-guide.md")
schemas = api["components"]["schemas"]


def sql_enum(name: str) -> set[str]:
    return set(re.findall(r"'(\w+)'", re.search(rf"CREATE TYPE {name} AS ENUM \((.*?)\);", sql, re.S)[1]))


for name, model in (
    ("job_state", "JobState"),
    ("job_type", "JobType"),
    ("priority_class", "Priority"),
    ("node_state", "NodeState"),
    ("failure_class", "FailureClass"),
    ("quota_scope", "QuotaScope"),
):
    need(sql_enum(name) == set(schemas[model]["enum"]), f"enum {name} differs between schema and API")
for name, model, field in (
    ("gpu_health", "Gpu", "health"),
    ("allocation_state", "Allocation", "state"),
    ("attempt_state", "JobAttempt", "state"),
    ("checkpoint_state", "Checkpoint", "state"),
):
    need(
        sql_enum(name) == set(schemas[model]["properties"][field]["enum"]),
        f"enum {name} differs between schema and API",
    )

block = re.search(r"INSERT INTO job_transitions VALUES(.*?);", sql, re.S)[1]
in_sql = set(re.findall(r"\('(\w+)','(\w+)'\)", block))
in_diagram = set(re.findall(r"^  ([A-Z]+) --> ([A-Z]+)$", lld, re.M))
in_table = {(r[0], r[1]) for r in rows(lld, "[A-Z]+ ") if len(r) == 4 and r[0] in sql_enum("job_state")}
no_cancel = {t for t in in_sql if t[1] != "CANCELLED"}
need(no_cancel == in_diagram, f"transitions: schema and diagram differ: {no_cancel ^ in_diagram}")
need(no_cancel == in_table, f"transitions: schema and table differ: {no_cancel ^ in_table}")
final = {"COMPLETED", "FAILED", "CANCELLED"}
need(
    {t[0] for t in in_sql if t[1] == "CANCELLED"} == sql_enum("job_state") - final,
    "cancel must be possible in all open states",
)

tables = set(re.findall(r"^CREATE TABLE (\w+)", sql, re.M))
by_gen = set(
    re.findall(
        r"\b[a-z]+(?:_[a-z]+)*\b",
        re.search(r"## 2\. Tables by generation(.*?)## 3", read("database/ERD.md"), re.S)[1],
    )
)
need(tables <= by_gen, f"tables without a generation: {tables - by_gen}")
for t in [
    "users",
    "organizations",
    "teams",
    "roles",
    "nodes",
    "gpus",
    "jobs",
    "job_attempts",
    "queues",
    "allocations",
    "checkpoints",
    "models",
    "training_runs",
    "quotas",
    "scheduling_decisions",
    "audit_logs",
]:
    need(t in tables, f"blueprint table missing: {t}")

ops = {(m, p): o for p, item in api["paths"].items() for m, o in item.items() if m != "servers"}
for m, p in (
    ("post", "/jobs"),
    ("get", "/jobs"),
    ("get", "/jobs/{job_id}"),
    ("post", "/jobs/{job_id}/cancel"),
    ("post", "/jobs/{job_id}/retry"),
    ("get", "/nodes"),
    ("get", "/gpus"),
    ("get", "/queues"),
    ("get", "/metrics/cluster"),
    ("get", "/checkpoints"),
    ("get", "/models"),
    ("get", "/organizations"),
):
    need((m, p) in ops, f"blueprint endpoint missing: {m} {p}")
matrix = set(re.findall(r"\b[a-z]+:[a-z]+\b", guide[guide.index("## 3. Permission") : guide.index("## 4. Errors")]))
used = {o["x-permission"] for o in ops.values()} - {"public", "self", "attempt"}
need(used == matrix, f"permissions differ between API and guide: {used ^ matrix}")
need(
    f"({len(ops)} operations)" in guide,
    f"API guide states a wrong number of operations, there are {len(ops)}",
)
need(
    f"{len(tables)} tables" in read("database/ERD.md"),
    f"ERD states a wrong number of tables, there are {len(tables)}",
)
need(
    f"{len(tasks)} tasks" in read("plan/master-plan.md"),
    f"master plan states a wrong number of tasks, there are {len(tasks)}",
)

threats = read("security/threat-model.md")
for t in re.findall(r"TC-SEC-(\d\d), (\d\d)", threats):
    need(all(f"TC-SEC-{x}" in tests for x in t), f"threat model: unknown tests {t}")

# ---- traceability matrix
out = [
    "# Requirements traceability",
    "",
    "Generated by `scripts/check_docs.py`. Do not edit.",
    "",
    f"{len(req)} requirements, {len(tests)} test cases, {len(tasks)} tasks. "
    "Every requirement has at least one task and one test in the generation that delivers it.",
    "",
    "| Requirement | Text | Level | Gen | Tasks | Tests |",
    "|---|---|---|---|---|---|",
]
out += [
    f"| {k} | {r['text']} | {r['level']} | {r['gen']} | {', '.join(r['tasks'])} | {', '.join(r['tests'])} |"
    for k, r in req.items()
]
target = DOCS / "requirements/traceability.md"
content = "\n".join(out) + "\n"
if "--check" in sys.argv:
    need(target.exists() and target.read_text(encoding="utf-8") == content, "traceability.md is out of date")
elif not errors:
    target.write_text(content, encoding="utf-8", newline="\n")

print(
    f"{len(files)} files, {links} links, {len(req)} requirements, {len(tests)} tests, {len(tasks)} tasks, "
    f"{len(ops)} operations, {len(tables)} tables"
)
if errors:
    print(f"\n{len(errors)} problems:")
    print("\n".join(f"- {e}" for e in errors))
    sys.exit(1)
print("All documents agree.")
