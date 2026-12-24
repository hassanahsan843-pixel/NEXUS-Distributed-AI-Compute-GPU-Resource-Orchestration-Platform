"""TC-UNI-06, boundary part. import-linter checks the layers. This checks the rule it cannot express for
modules that do not exist yet: a domain module may use only the `service` of another one (LLD section 1)."""

import ast
from pathlib import Path

SOURCE = Path(__file__).parents[1] / "src/nexus"
SHARED = {"platform", "gateway"}


def violations(root: Path) -> list[str]:
    modules = {p.name for p in root.iterdir() if p.is_dir() and p.name not in SHARED | {"__pycache__"}}
    found = []
    for module in modules:
        for file in (root / module).rglob("*.py"):
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [f"{node.module}.{a.name}" for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level > 1:
                    found.append(f"{module}/{file.name}: relative import beyond its own package")
                for name in names:
                    parts = name.split(".")
                    foreign = parts[0] == "nexus" and len(parts) > 1 and parts[1] in modules - {module}
                    if foreign and parts[2:3] != ["service"]:
                        found.append(f"{module}/{file.name}: {name}")
    return sorted(found)


def test_modules_use_only_services_of_others() -> None:
    assert violations(SOURCE) == []


def test_the_check_finds_violations(tmp_path: Path) -> None:
    for name in ("job", "queue", "platform"):
        (tmp_path / name).mkdir()
    (tmp_path / "queue/ok.py").write_text(
        "from nexus.job.service import create\nfrom nexus.job import service\n"
        "from nexus.queue.domain import Q\n"
        "from nexus.platform import errors\nimport nexus.job.service\n"
    )
    assert violations(tmp_path) == []
    (tmp_path / "queue/bad.py").write_text(
        "from nexus.job.repository import x\nfrom nexus.job import domain\n"
        "import nexus.job.schemas\nfrom ..job import service\n"
    )
    assert len(violations(tmp_path)) == 4
