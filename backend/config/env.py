"""Reads required settings from the environment and fails at start when one is missing.

There are no fallback secrets: a platform that starts with a guessable password or
signing key is worse than one that does not start.
"""
import os
from pathlib import Path

PLACEHOLDER = "CHANGE_ME"


class MissingSetting(RuntimeError):
    pass


def load_env_file(path: Path) -> None:
    """Fill os.environ from a KEY=VALUE file without overriding what is already set.
    Used when running on the host; in containers the variables arrive from compose."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value or value == PLACEHOLDER:
        raise MissingSetting(
            f"Required environment variable {name} is not set. "
            f"Copy .env.example to .env and give {name} a value."
        )
    return value


def optional_secret(name: str) -> str:
    """An optional secret; the placeholder counts as not set."""
    value = os.environ.get(name, "").strip()
    return "" if value == PLACEHOLDER else value
