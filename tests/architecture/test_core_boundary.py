"""The build fails if the domain core imports a framework, a driver, an SDK or an adapter."""
from pathlib import Path

from core.boundary import find_violations

CORE = Path(__file__).resolve().parents[2] / "core"


def test_core_imports_only_stdlib_and_itself():
    violations = find_violations(CORE)
    assert violations == [], "\n".join(f"{v.file}:{v.line} imports {v.module}" for v in violations)


def test_core_has_modules_to_check():
    assert len(list(CORE.rglob("*.py"))) > 5


def test_checker_catches_framework_adapter_and_driver_imports(tmp_path):
    (tmp_path / "bad.py").write_text(
        "import django.db\n"
        "from adapters.persistence import models\n"
        "import psycopg\n"
        "from core.domain import events\n"
        "import json\n",
        encoding="utf-8",
    )
    modules = [v.module for v in find_violations(tmp_path)]
    assert modules == ["django.db", "adapters.persistence", "psycopg"]


def test_checker_catches_imports_inside_functions(tmp_path):
    (tmp_path / "sneaky.py").write_text("def f():\n    import requests\n    return requests\n", encoding="utf-8")
    assert [v.module for v in find_violations(tmp_path)] == ["requests"]


def test_checker_catches_dynamic_imports(tmp_path):
    lines = [
        "import importlib",
        "from importlib import import_module",
        "a = importlib.import_module('django.db')",
        "b = import_module('json')",
        "c = __import__('psycopg')",
        "name = 'requ' + 'ests'",
        "d = __import__(name)",
        "e = importlib.import_module(name)",
    ]
    (tmp_path / "dynamic.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
    found = [(v.line, v.module) for v in find_violations(tmp_path)]
    assert found == [
        (3, "dynamic import of django.db"),
        (4, "dynamic import of json"),
        (5, "dynamic import of psycopg"),
        (7, "dynamic import of ?"),
        (8, "dynamic import of ?"),
    ]
