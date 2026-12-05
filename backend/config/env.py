"""Reads required settings from the environment and fails at start when one is missing.

There are no fallback secrets: a platform that starts with a guessable password or
signing key is worse than one that does not start.
"""
import os
from pathlib import Path

PLACEHOLDER = "CHANGE_ME"
OPENAI_SETTINGS = ("OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_SERVICE_TIER")
ROLE_MODELS = ("OPENAI_INVESTIGATOR_MODEL", "OPENAI_FALLBACK_MODEL", "OPENAI_PLANNER_MODEL")


class MissingSetting(RuntimeError):
    pass


def _entries(path: Path):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        yield key.strip(), value.strip().strip('"').strip("'")


def load_env_file(path: Path) -> None:
    """Load shared Django settings while keeping worker credentials out of web processes."""
    for key, value in _entries(path):
        if key not in OPENAI_SETTINGS + ROLE_MODELS:
            os.environ.setdefault(key, value)


def worker_openai_settings(path: Path) -> tuple[str, str, str]:
    """Resolve the worker's key, model and optional tier, giving the environment precedence."""
    values = {key: os.environ[key] for key in OPENAI_SETTINGS if key in os.environ}
    if len(values) < len(OPENAI_SETTINGS):
        for key, value in _entries(path):
            if key in OPENAI_SETTINGS:
                values.setdefault(key, value)
    return values.get("OPENAI_API_KEY", ""), values.get("OPENAI_MODEL", ""), values.get("OPENAI_SERVICE_TIER", "")


def worker_role_models(path: Path) -> dict[str, str]:
    values = dict(_entries(path))
    defaults = ("gpt-6-luna", "gpt-6.2-sol", "gpt-6.2-sol")
    return {
        stage: os.environ.get(name, values.get(name, "")).strip() or default
        for stage, name, default in zip(("luna", "sol", "planner"), ROLE_MODELS, defaults)
    }


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value or value == PLACEHOLDER:
        raise MissingSetting(
            f"Required environment variable {name} is not set. "
            f"Copy .env.example to .env and give {name} a value."
        )
    return value
