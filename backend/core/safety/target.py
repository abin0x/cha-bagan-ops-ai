"""The check made before the chain: is the value the action would put back a legal value
for its field? The legal range of a field belongs to its mechanism (mechanisms.yaml)."""
from __future__ import annotations

from typing import Mapping, Optional, Sequence

from core.safety.chain import ROLLBACK_TARGET
from core.safety.model import PASS, REFUSE, FieldChange, GuardResult


def _number(value) -> Optional[float]:
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def check_target(changes: Sequence[FieldChange], minimum_by_mechanism: Mapping[str, Optional[float]]) -> GuardResult:
    problems, evidence = [], []
    for change in changes:
        minimum = minimum_by_mechanism.get(change.mechanism or "")
        number = _number(change.to_value)
        if change.to_value is None:
            problems.append(f"{change.field}: the previous value is not known")
        elif minimum is not None and number is not None and number < minimum:
            problems.append(f"{change.field}: the previous value {change.to_value} is below the lowest legal value {minimum:g}")
        else:
            continue
        if change.undoes:
            evidence.append(change.undoes)
    if problems:
        return GuardResult(
            ROLLBACK_TARGET, REFUSE, "the rollback target is not valid: " + "; ".join(problems), tuple(evidence),
            details={"problems": problems},
        )
    return GuardResult(
        ROLLBACK_TARGET, PASS, "every value the action would put back is a legal value for its field",
        tuple(change.undoes for change in changes if change.undoes),
    )
