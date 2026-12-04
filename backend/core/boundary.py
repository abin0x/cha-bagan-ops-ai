"""The rule that keeps the core independent, as a function a test can call.

The core may import the Python standard library and itself. Anything else (a web
framework, a database driver, an HTTP client, a model SDK, a telemetry client, a Git
or Kubernetes library, or one of our own adapters) is a violation. So is any dynamic import
(`importlib.import_module`, `__import__`), whatever it loads: its target is only known
at run time, so it would be a way around this check.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import List, NamedTuple

ALLOWED_FIRST_PARTY = {"core"}


class Violation(NamedTuple):
    file: str
    line: int
    module: str


def _imported_modules(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import stays inside the package
                continue
            yield node.lineno, node.module or ""
        elif isinstance(node, ast.Call) and _is_dynamic_import(node.func):
            # A module name built at run time cannot be checked, so the call itself is refused.
            target = node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) else "?"
            yield node.lineno, f"dynamic import of {target}"


DYNAMIC_IMPORTERS = {"__import__", "import_module"}


def _is_dynamic_import(func: ast.AST) -> bool:
    if isinstance(func, ast.Name):
        return func.id in DYNAMIC_IMPORTERS
    if isinstance(func, ast.Attribute):
        return func.attr in DYNAMIC_IMPORTERS
    return False


def find_violations(root: Path) -> List[Violation]:
    """Every import under `root` that reaches outside the standard library and the core."""
    stdlib = set(sys.stdlib_module_names)
    found: List[Violation] = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for line, module in sorted(_imported_modules(tree)):
            top = module.split(".")[0]
            if not module.startswith("dynamic import") and (top in stdlib or top in ALLOWED_FIRST_PARTY):
                continue
            found.append(Violation(str(path), line, module))
    return found
