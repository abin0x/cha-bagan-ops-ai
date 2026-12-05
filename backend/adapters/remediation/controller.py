"""Record applied Git revisions and synthetic payment probes outside the recovery worker."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.ports.remediation import RecoveryTargetError


INTERVAL = timedelta(minutes=1)
SCOPE = "payments-api"
BURSTS_PER_PROBE = 10
PAYMENTS_PER_BURST = 100
SCHEMA = """
CREATE TABLE IF NOT EXISTS application (
    id INTEGER PRIMARY KEY,
    revision TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    max_connections INTEGER NOT NULL,
    max_pending INTEGER NOT NULL,
    cause_removed INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS payment_sample (
    application_id INTEGER NOT NULL REFERENCES application(id),
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    eligible INTEGER NOT NULL,
    failed INTEGER NOT NULL,
    overflow INTEGER NOT NULL,
    PRIMARY KEY (application_id, window_start)
);
CREATE TABLE IF NOT EXISTS probe_detail (
    application_id INTEGER NOT NULL REFERENCES application(id),
    window_start TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (application_id, window_start)
);
"""


def _location(repo: Path) -> Path:
    return repo / "controlled-runtime.sqlite3"


@contextmanager
def _store(repo: Path, *, writable: bool = False):
    try:
        path = _location(repo)
        database = str(path) if writable else f"{path.as_uri()}?mode=ro"
        connection = sqlite3.connect(database, uri=not writable, timeout=5)
        try:
            connection.row_factory = sqlite3.Row
            with connection:
                if writable:
                    connection.executescript(SCHEMA)
                    connection.execute("BEGIN IMMEDIATE")
                else:
                    connection.execute("BEGIN")
                yield connection
        finally:
            connection.close()
    except (OSError, sqlite3.Error) as error:
        raise RecoveryTargetError("controller-unavailable", "The controlled observation store is unavailable.",
                                  retryable=True) from error


def _active(connection) -> sqlite3.Row | None:
    return connection.execute("SELECT * FROM application ORDER BY id DESC LIMIT 1").fetchone()


def _limits(manifest: dict) -> tuple[int, int]:
    try:
        pool = manifest["spec"]["trafficPolicy"]["connectionPool"]
        max_connections = pool["tcp"]["maxConnections"]
        max_pending = pool["http"]["http1MaxPendingRequests"]
        if any(type(limit) is not int or not 0 < limit <= 100_000 for limit in (max_connections, max_pending)):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise RecoveryTargetError("invalid-manifest", "The controller could not apply the connection pool limits.") from None
    return max_connections, max_pending


def _probe(max_connections: int, max_pending: int, merchants, retry_active) -> dict:
    """Send controlled payment bursts through connection and pending-request limits."""
    totals = {"eligible": 0, "failed": 0, "overflow": 0}
    cohorts = {name: dict(totals) for name in merchants}
    retry_attempts = 0
    for _ in range(BURSTS_PER_PROBE):
        active = pending = 0
        for sequence in range(PAYMENTS_PER_BURST):
            # The controlled workload explicitly assigns one tenth of arrivals to each configured merchant.
            merchant = merchants[sequence % 10] if sequence % 10 < len(merchants) else None
            rejected = False
            if active < max_connections:
                active += 1
            elif pending < max_pending:
                pending += 1
            else:
                rejected = True
            replayed = retry_active and not rejected and (
                totals["eligible"] == 0 if merchants else sequence == 0)
            failed = rejected or replayed
            if replayed:
                retry_attempts += 2
            for counts in ([totals, cohorts[merchant]] if merchant else [totals]):
                counts["eligible"] += 1
                counts["failed"] += int(failed)
                counts["overflow"] += int(rejected)
    return {**totals, "merchants": cohorts, "retry_attempts": retry_attempts}


def tick(repo: Path, revision: str, manifest: dict, now: datetime, *, cause_removed: bool,
         merchants=(), retry_active=False) -> None:
    if now.utcoffset() is None:
        raise ValueError("the controller clock needs a timezone")
    now = now.astimezone(timezone.utc)
    with _store(repo, writable=True) as connection:
        application = _active(connection)
        if application is not None and now < datetime.fromisoformat(application["observed_at"]):
            return
        if application is None or application["revision"] != revision:
            max_connections, max_pending = _limits(manifest)
            connection.execute(
                "INSERT INTO application (revision, observed_at, max_connections, max_pending, cause_removed) "
                "VALUES (?, ?, ?, ?, ?)",
                (revision, now.isoformat(), max_connections, max_pending, cause_removed),
            )
            return
        applied_at = datetime.fromisoformat(application["observed_at"])
        elapsed_intervals = (now - applied_at) // INTERVAL
        if elapsed_intervals < 1:
            return
        end = applied_at + elapsed_intervals * INTERVAL
        start = end - INTERVAL
        latest = connection.execute(
            "SELECT MAX(window_end) FROM payment_sample WHERE application_id = ?", (application["id"],),
        ).fetchone()[0]
        if latest is not None and end <= datetime.fromisoformat(latest):
            return
        probe = _probe(application["max_connections"], application["max_pending"], merchants, retry_active)
        connection.execute(
            "INSERT INTO payment_sample (application_id, window_start, window_end, eligible, failed, overflow) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (application["id"], start.isoformat(), end.isoformat(), probe["eligible"], probe["failed"], probe["overflow"]),
        )
        if merchants or retry_active:
            connection.execute("INSERT INTO probe_detail VALUES (?, ?, ?)", (
                application["id"], start.isoformat(), json.dumps(
                    {"merchants": probe["merchants"], "retry_attempts": probe["retry_attempts"]})))


def _application(connection) -> dict | None:
    row = _active(connection)
    if row is None:
        return None
    return {"application_id": row["id"], "revision": row["revision"], "observed_at": row["observed_at"],
            "cause_removed": bool(row["cause_removed"])}


def _payments(connection) -> list[dict]:
    # Old workspaces may be opened read-only before their controller has run a new tick.
    has_detail = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='probe_detail'").fetchone()
    detail_column = "d.payload" if has_detail else "NULL"
    detail_join = "LEFT JOIN probe_detail d USING (application_id, window_start)" if has_detail else ""
    rows = connection.execute(
        f"SELECT a.revision, s.window_start, s.window_end, s.eligible, s.failed, s.overflow, {detail_column} AS payload "
        f"FROM payment_sample s {detail_join} JOIN application a ON s.application_id = a.id "
        "WHERE a.id = (SELECT MAX(id) FROM application) ORDER BY s.window_start",
    )
    samples = []
    for row in rows:
        sample = dict(row, scope=SCOPE)
        payload = sample.pop("payload")
        if payload:
            sample.update(json.loads(payload))
        samples.append(sample)
    return samples


def observed_application(repo: Path) -> dict | None:
    if not _location(repo).is_file():
        return None
    with _store(repo) as connection:
        return _application(connection)


def observed_payments(repo: Path) -> list[dict]:
    if not _location(repo).is_file():
        return []
    with _store(repo) as connection:
        return _payments(connection)


def observed_recovery(repo: Path) -> tuple[dict | None, list[dict]]:
    if not _location(repo).is_file():
        return None, []
    with _store(repo) as connection:
        return _application(connection), _payments(connection)
