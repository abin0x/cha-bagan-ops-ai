"""Reading fixture files that may be added, rewritten or removed while the platform runs.

Nothing parsed from a file is trusted for longer than the file stays the same: each
reader remembers the modification time and size of what it parsed and reads the file
again when either differs. To keep that cheap, the file system is looked at no more
than once per interval for each thing.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable, Dict, Hashable, Optional, Tuple

Signature = Tuple[int, int]


class UnknownDataset(KeyError):
    pass


class UnreadableDataset(Exception):
    """The file is there but cannot be used, for instance while it is still being written."""

    def __init__(self, dataset_id: str, file: str, reason: str) -> None:
        super().__init__(f"{file} cannot be read: {reason}")
        self.dataset_id = dataset_id
        self.file = file
        self.reason = reason


def signature(path: Path) -> Optional[Signature]:
    """What tells one version of a file from the next, or None when there is no file."""
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_mtime_ns, found.st_size


def read_object(path: Path, dataset_id: str, shown_as: str) -> Dict[str, Any]:
    """The JSON object in `path`. A file that is cut short, is not JSON or holds something
    other than an object is refused by name with the reason."""
    try:
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
    except json.JSONDecodeError as exc:
        raise UnreadableDataset(
            dataset_id, shown_as, f"not complete or not JSON (line {exc.lineno}, column {exc.colno}: {exc.msg})"
        ) from exc
    except (OSError, ValueError) as exc:
        raise UnreadableDataset(dataset_id, shown_as, f"could not be opened and read ({type(exc).__name__})") from exc
    if not isinstance(document, dict):
        raise UnreadableDataset(dataset_id, shown_as, "the file does not hold a JSON object")
    return document


class Pace:
    """Says whether something is due to be looked at again: once per interval at most.
    An interval of zero means every time."""

    def __init__(self, seconds: float, now: Callable[[], float] = time.monotonic) -> None:
        self._seconds = max(0.0, float(seconds))
        self._now = now
        self._looked: Dict[Hashable, float] = {}

    def due(self, key: Hashable) -> bool:
        moment = self._now()
        last = self._looked.get(key)
        if last is not None and moment - last < self._seconds:
            return False
        self._looked[key] = moment
        return True

    def forget(self, key: Hashable) -> None:
        self._looked.pop(key, None)
