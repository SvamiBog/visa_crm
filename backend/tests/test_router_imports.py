"""No router takes code from the cases or the clients router (backlog 3.13.2): what the
cases, clients and queues routers share lives in app/api/case_common.py and app/core, so
editing one of them cannot break another unseen. Only app/main.py includes them."""

import ast
from importlib.util import resolve_name
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
ROUTERS = {"app.api.cases", "app.api.contacts"}


def _module(path: Path) -> str:
    parts = path.relative_to(APP.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _imported(path: Path) -> set[str]:
    module = _module(path)
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            # «from .cases import x» and «from . import cases» count too.
            source = resolve_name("." * node.level + (node.module or ""), package)
            found.add(source)
            # «from app.api import cases» takes the router module itself.
            found |= {f"{source}.{alias.name}" for alias in node.names}
    return found


def test_the_cases_and_clients_routers_are_included_by_main_only() -> None:
    users: dict[str, set[str]] = {}
    for path in APP.rglob("*.py"):
        for router in _imported(path) & ROUTERS:
            users.setdefault(router, set()).add(_module(path))
    assert users == {"app.api.cases": {"app.main"}, "app.api.contacts": {"app.main"}}
