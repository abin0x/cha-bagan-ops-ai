from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
BST = timezone(timedelta(hours=6))


def pytest_configure(config):
    """Test accounts need no strong password hash: the default costs over a second per
    sign-in, and the integration tests sign in dozens of operators."""
    from django.conf import settings

    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    # The test database is thrown away after the run: a commit need not wait for the disk.
    options = settings.DATABASES["default"].setdefault("OPTIONS", {})
    options["options"] = f"{options.get('options', '')} -c synchronous_commit=off".strip()


@pytest.fixture(scope="session")
def fixtures():
    from adapters.fixtures.part1 import Part1Fixtures

    return Part1Fixtures(FIXTURES)


@pytest.fixture(scope="session")
def policy():
    from adapters.config.slo_file import load_policy

    return load_policy(ROOT / "config" / "slo.yaml")


@pytest.fixture(scope="session")
def report_for(fixtures, policy):
    """Evaluate a shipped dataset under the shipped policy, or a variation of it."""
    from core.slo.engine import evaluate

    def run(dataset_id, using=None, as_of=None):
        info = fixtures.describe(dataset_id)
        rows = fixtures.requests(dataset_id, info.window)
        return evaluate(rows, using or policy, info, as_of=as_of)

    return run


def make_rows(window_start, counts, **flags):
    """Synthetic observations: `counts` is a list of (second, successes, errors)."""
    from core.domain.telemetry import RequestObservation

    rows = []
    for second, good, bad in counts:
        for outcome, n in (("success", good), ("error", bad)):
            for _ in range(n):
                rows.append(
                    RequestObservation(
                        dataset_id="synthetic",
                        id=f"REQ-{len(rows) + 1:05d}",
                        timestamp=window_start + timedelta(seconds=second),
                        route="/r",
                        service="svc",
                        outcome=outcome,
                        attempt_number=flags.get("attempt_number", 1),
                        is_canary=flags.get("is_canary", False),
                        mesh_rejected=flags.get("mesh_rejected", False),
                        latency_ms=10,
                    )
                )
    return rows


@pytest.fixture
def window():
    from core.domain.dataset import DatasetInfo
    from core.domain.telemetry import TimeWindow

    start = datetime(2026, 12, 3, 2, 0, tzinfo=BST)
    return DatasetInfo("synthetic", TimeWindow(start, start + timedelta(minutes=5)))
