"""Keeps the last valid version of each configuration file.

A file is read again each time it is asked for, so an edit applies to the next request.
When the file on disk cannot be read or does not pass validation, the last version that
did is served and the rejection is recorded with its reason. Only when no valid version
has ever been loaded is there nothing to serve: `ConfigUnavailable` says which file and why.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import yaml

_NOTHING = object()
REASON_LIMIT = 300


class ConfigUnavailable(Exception):
    """No valid version of this file has ever been loaded."""

    def __init__(self, name: str, file: str, reason: str) -> None:
        super().__init__(f"{file}: {reason}")
        self.name, self.file, self.reason = name, file, reason


def explain(exc: BaseException) -> str:
    """A reason an operator can act on. Names the problem, never the file's contents."""
    if isinstance(exc, FileNotFoundError):
        return "file not found"
    if isinstance(exc, PermissionError):
        return "file cannot be read (permission denied)"
    if isinstance(exc, IsADirectoryError):
        return "a directory is in the place of the file"
    if isinstance(exc, yaml.YAMLError):
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark is not None else ""
        return _one_line(f"not valid YAML{where}: {getattr(exc, 'problem', None) or type(exc).__name__}")
    if isinstance(exc, UnicodeDecodeError):
        return "file is not UTF-8 text"
    if isinstance(exc, OSError):
        return f"file cannot be read ({exc.strerror or type(exc).__name__})"
    if isinstance(exc, ValueError) and str(exc).strip():
        return _one_line(str(exc))
    # Anything else is a check that stopped half way. Its message is not repeated: it was
    # not written for an operator and may quote the file.
    return f"a value has the wrong type or shape (the check stopped with {type(exc).__name__})"


def _one_line(text: str) -> str:
    """Reasons travel in a response header: one line, bounded."""
    text = " ".join(text.split())
    return text if len(text) <= REASON_LIMIT else text[: REASON_LIMIT - 3] + "..."


@dataclass
class _Entry:
    name: str
    path: Callable[[], Path]
    load: Callable[[Path], Any]
    reload: bool                      # False: applied once at start; a later edit needs a restart
    value: Any = _NOTHING
    loaded_at: Optional[datetime] = None
    rejected_reason: Optional[str] = None
    rejected_at: Optional[datetime] = None
    pending: bool = False             # a valid edit is on disk and waits for a restart


class ConfigStore:
    def __init__(self) -> None:
        self._entries: Dict[str, _Entry] = {}
        self._lock = threading.Lock()

    def register(self, name: str, path: Callable[[], Path], load: Callable[[Path], Any], reload: bool = True) -> None:
        self._entries[name] = _Entry(name, path, load, reload)

    def _refresh(self, entry: _Entry) -> None:
        now = datetime.now(timezone.utc)
        try:
            path = Path(entry.path())
            if path.is_dir():  # opening a directory is "permission denied" on some systems
                raise IsADirectoryError(str(path))
            value = entry.load(path)
        except Exception as exc:  # the boundary: whatever is wrong with the file, the platform keeps serving
            if entry.rejected_reason is None:
                entry.rejected_at = now
            entry.rejected_reason = explain(exc)
            return
        entry.rejected_reason = entry.rejected_at = None
        if entry.value is _NOTHING or entry.reload:
            entry.value, entry.loaded_at, entry.pending = value, now, False
        else:
            entry.pending = value != entry.value

    def get(self, name: str) -> Any:
        entry = self._entries[name]
        with self._lock:
            if entry.value is _NOTHING or entry.reload:
                self._refresh(entry)
            if entry.value is _NOTHING:
                raise ConfigUnavailable(name, Path(entry.path()).name, entry.rejected_reason or "not loaded")
            return entry.value

    def states(self) -> List[Dict[str, Any]]:
        """The state of every file, checked against the disk now."""
        found = []
        with self._lock:
            for entry in self._entries.values():
                self._refresh(entry)
                if entry.rejected_reason is None:
                    state = "valid"
                elif entry.value is _NOTHING:
                    state = "unavailable"       # nothing valid has ever been loaded
                else:
                    state = "rejected"          # the last valid version is being served
                item = {
                    "name": entry.name,
                    "file": Path(entry.path()).name,
                    "state": state,
                    "serving": "nothing" if entry.value is _NOTHING else ("current" if state == "valid" else "last_valid"),
                    "reason": entry.rejected_reason,
                    "rejected_since": entry.rejected_at.isoformat() if entry.rejected_at else None,
                    "last_valid_loaded_at": entry.loaded_at.isoformat() if entry.loaded_at else None,
                    "applied": "on every request" if entry.reload else "at start; restart to apply an edit",
                }
                if entry.pending:
                    item["note"] = "a valid edit is on disk and takes effect after a restart"
                found.append(item)
        return found

    def rejected(self) -> List[Dict[str, Any]]:
        return [item for item in self.states() if item["state"] != "valid"]

    def forget(self) -> None:
        """Drop everything loaded. For tests that start from an empty store."""
        with self._lock:
            for entry in self._entries.values():
                entry.value, entry.loaded_at = _NOTHING, None
                entry.rejected_reason = entry.rejected_at = None
                entry.pending = False
