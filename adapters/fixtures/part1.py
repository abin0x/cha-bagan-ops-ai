"""Reads the compact fixture files and translates them into the core's records.

Datasets are found by listing the directory. The fixture index and the commentary keys
inside each file describe the intended answer, so they are discarded here, at the
boundary, before anything else can see them.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping

from core.domain.dataset import DatasetInfo
from core.domain.telemetry import TimeWindow

# Commentary written for a human reader of the fixture. Never evidence.
COMMENTARY_KEYS = frozenset({"errata", "corrections", "reading", "title", "scenario"})
SUFFIX = ".compact.json"


class UnknownDataset(KeyError):
    pass


def parse_time(raw: str) -> datetime:
    moment = datetime.fromisoformat(raw)
    if moment.utcoffset() is None:
        raise ValueError(f"timestamp without an offset: {raw!r}")
    return moment


class Part1Fixtures:
    """`root` holds one set of files directly and may hold further sets in sub-directories.
    A dataset id is `<set>/<file stem>`; the set of the files directly under root is `original`."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._cache: Dict[str, Dict[str, Any]] = {}

    def dataset_ids(self) -> List[str]:
        found = []
        for path in sorted(self.root.glob(f"*{SUFFIX}")):
            found.append(f"original/{path.name[: -len(SUFFIX)]}")
        for path in sorted(self.root.glob(f"*/*{SUFFIX}")):
            found.append(f"{path.parent.name}/{path.name[: -len(SUFFIX)]}")
        return found

    def _path(self, dataset_id: str) -> Path:
        group, _, stem = dataset_id.partition("/")
        if not stem or "/" in stem or ".." in dataset_id or "\\" in dataset_id:
            raise UnknownDataset(dataset_id)
        folder = self.root if group == "original" else self.root / group
        path = folder / f"{stem}{SUFFIX}"
        if not path.is_file():
            raise UnknownDataset(dataset_id)
        return path

    def _document(self, dataset_id: str) -> Dict[str, Any]:
        if dataset_id not in self._cache:
            with open(self._path(dataset_id), encoding="utf-8") as handle:
                document = json.load(handle)
            for key in COMMENTARY_KEYS:
                document.pop(key, None)
            self._cache[dataset_id] = document
        return self._cache[dataset_id]

    def raw_context(self, dataset_id: str) -> Mapping[str, Any]:
        return self._document(dataset_id).get("context") or {}

    def info(self, dataset_id: str) -> DatasetInfo:
        document = self._document(dataset_id)
        window = TimeWindow(parse_time(document["window"]["start"]), parse_time(document["window"]["end"]))
        declared = self.raw_context(dataset_id).get("decision_time")
        return DatasetInfo(dataset_id, window, parse_time(declared) if declared else None)
