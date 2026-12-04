"""Retry amplification, as three separate numbers.

    failed_attempt_rate          failed attempts / all attempts      (what the upstream saw)
    attempts_per_failed_request  attempts spent on each request that failed at first try
    load_amplification           all attempts / first attempts       (extra load on the upstream)

They answer different questions and must not be merged into one "factor". None of them
is the user-visible error rate: the budget is charged on first attempts only.

The rows carry no request id, so a retry cannot be tied to its first attempt. Retries are
therefore taken to belong to the requests whose first attempt failed.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Optional, Sequence

from core.domain.telemetry import RequestObservation


@dataclass(frozen=True)
class Amplification:
    attempts: int
    failed_attempts: int
    first_attempts: int
    failed_first_attempts: int
    retries: int
    failed_attempt_rate: Optional[Fraction]
    attempts_per_failed_request: Optional[Fraction]
    load_amplification: Optional[Fraction]


def amplification(observations: Sequence[RequestObservation]) -> Amplification:
    attempts = failed = first = failed_first = 0
    for row in observations:
        attempts += 1
        is_error = row.outcome == "error"
        failed += is_error
        if row.attempt_number <= 1:
            first += 1
            failed_first += is_error
    retries = attempts - first
    return Amplification(
        attempts=attempts,
        failed_attempts=failed,
        first_attempts=first,
        failed_first_attempts=failed_first,
        retries=retries,
        failed_attempt_rate=Fraction(failed, attempts) if attempts else None,
        attempts_per_failed_request=Fraction(failed_first + retries, failed_first) if failed_first else None,
        load_amplification=Fraction(attempts, first) if first else None,
    )
