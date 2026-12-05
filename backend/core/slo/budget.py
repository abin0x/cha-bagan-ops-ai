"""The error budget of the policy's window (30 days unless configured) and what is left of it.

The telemetry covers minutes; the budget window covers a month. What the covered part
spent is measured: its failures against the failures the objective allows for the same
traffic over the whole window. That is the burn rate times the covered share of the
window, so a burn of 1 kept up for the whole window spends exactly the budget.

What was spent before the telemetry starts cannot be read from it. The policy declares
it (opening_budget_spent, 0 by default) and the report says it is declared, not measured.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction
from math import floor
from typing import Optional

_MICRO = timedelta(microseconds=1)


@dataclass(frozen=True)
class ErrorBudget:
    """status: ok | no_budget (an objective of 100% allows no failures)"""

    window: timedelta
    allowed_error_rate: Fraction
    observed: timedelta                 # telemetry time counted, up to the decision time
    opening_spent: Fraction             # declared in configuration
    status: str
    spent: Optional[Fraction]           # by the failures in the telemetry, as a share of the budget
    remaining: Optional[Fraction]       # 1 - opening - spent; below 0 when overspent
    allowed_failures: Optional[int]     # the whole budget in failed requests, at the observed traffic
    time_left: Optional[timedelta]      # at the current burn; None when nothing burns

    @property
    def exhausted(self) -> bool:
        return self.remaining is not None and self.remaining <= 0


def error_budget(
    errors: int, valid: int, allowed: Fraction, observed: timedelta, window: timedelta, opening: Fraction,
) -> ErrorBudget:
    if allowed == 0:
        return ErrorBudget(window, allowed, observed, opening, "no_budget", None, None, None, None)
    burn: Optional[Fraction] = None
    allowed_failures: Optional[int] = None
    spent = Fraction(0)
    if valid and observed > timedelta(0):
        share = Fraction(observed // _MICRO, window // _MICRO)
        burn = Fraction(errors, valid) / allowed
        spent = burn * share
        allowed_failures = floor(allowed * valid / share)
    remaining = 1 - opening - spent
    if remaining <= 0:
        time_left: Optional[timedelta] = timedelta(0)
    elif burn:
        time_left = timedelta(microseconds=floor((window // _MICRO) * remaining / burn))
    else:
        time_left = None
    return ErrorBudget(window, allowed, observed, opening, "ok", spent, remaining, allowed_failures, time_left)
