"""Whether a scheduled window is open at a given moment.

A window opens at every firing of its five-field cron schedule, read in the window's
timezone, and stays open for its duration. The opening minute is inside, the closing
minute is outside."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional, Set
from zoneinfo import ZoneInfo

FIELDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
LONGEST = timedelta(days=31)


class WindowError(ValueError):
    """The window's schedule, duration or timezone cannot be evaluated."""


def _values(text: str, low: int, high: int) -> Set[int]:
    found: Set[int] = set()
    for part in text.split(","):
        body, _, step_text = part.partition("/")
        try:
            step = int(step_text) if step_text else 1
            if body == "*":
                first, last = low, high
            elif "-" in body:
                first_text, last_text = body.split("-", 1)
                first, last = int(first_text), int(last_text)
            else:
                first = last = int(body)
                if step_text:
                    last = high
        except ValueError as exc:
            raise WindowError(f"not a schedule field: {part!r}") from exc
        if step < 1 or first < low or last > high or first > last:
            raise WindowError(f"schedule field out of range: {part!r}")
        found.update(range(first, last + 1, step))
    return found


def _parse(schedule: str):
    parts = str(schedule).split()
    if len(parts) != 5:
        raise WindowError("a schedule has five fields: minute hour day month weekday")
    sets = [_values(part, low, high) for part, (low, high) in zip(parts, FIELDS)]
    sets[4] = {0 if day == 7 else day for day in sets[4]}
    return sets, parts[2] != "*", parts[4] != "*"


def _fires(parsed, moment: datetime) -> bool:
    (minute, hour, day, month, weekday), day_set, weekday_set = parsed
    if moment.minute not in minute or moment.hour not in hour or moment.month not in month:
        return False
    in_day = moment.day in day
    in_weekday = (moment.weekday() + 1) % 7 in weekday
    # As cron does: with both day fields restricted, either one is enough.
    return (in_day or in_weekday) if (day_set and weekday_set) else (in_day and in_weekday)


def cron_matches(schedule: str, moment: datetime) -> bool:
    return _fires(_parse(schedule), moment)


def active_until(schedule: str, duration: timedelta, timezone_name: str, moment: datetime) -> Optional[datetime]:
    """When the window that is open at `moment` closes, or None when none is open."""
    if moment.utcoffset() is None:
        raise WindowError("the moment has no offset")
    if not isinstance(duration, timedelta) or duration <= timedelta(0) or duration > LONGEST:
        raise WindowError("the window has no usable duration")
    try:
        zone = ZoneInfo(str(timezone_name))
    except Exception as exc:  # unknown key, bad name, no timezone data
        raise WindowError(f"unknown timezone {timezone_name!r}") from exc
    parsed = _parse(schedule)
    local = moment.astimezone(zone)
    opening = local.replace(second=0, microsecond=0)
    earliest = local - duration
    while opening > earliest:
        if _fires(parsed, opening):
            return (opening + duration).astimezone(moment.tzinfo)
        opening -= timedelta(minutes=1)
    return None
