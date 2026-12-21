"""When is a report schedule due?

Schedules are stored as a cron expression ``"M H * * DOW"``:

* ``M`` / ``H`` are the time in **UTC** (the API converts the user's local
  time to UTC before saving).
* ``DOW`` is the list of weekdays the user picked, in **their own timezone**,
  cron style (0 = Sunday ... 6 = Saturday), or ``*`` for every day.

Before this module the jobs were registered with
``schedule.every().day.at("H:M")``. That had two bugs:

1. The weekday list was ignored, so a Monday-Friday report ran every day.
2. The ``schedule`` library reads ``at()`` in the container's local time,
   but H:M is UTC, so with ``TZ=America/Phoenix`` reports ran 7 hours off.

Now each job checks every 30 seconds: is it H:M in UTC, and is today, in the
schedule's timezone, one of the chosen weekdays? Comparing the weekday
locally also covers times that fall on the next UTC day (6 PM in Arizona is
01:00 UTC the following day).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Optional, Set


def _parse_field(field: str, low: int, high: int) -> Optional[Set[int]]:
    """``*`` -> None (any); ``1,2,5`` / ``1-5`` -> set of ints."""
    field = str(field or '*').strip()
    if field in ('*', ''):
        return None
    values: Set[int] = set()
    for part in field.split(','):
        part = part.strip()
        if not part:
            continue
        if '-' in part:
            start, end = part.split('-', 1)
            if start.isdigit() and end.isdigit():
                values.update(range(int(start), int(end) + 1))
        elif part.isdigit():
            values.add(int(part))
    values = {value % 7 if high == 7 else value for value in values if low <= value <= high}
    return values or None


def cron_weekday(moment: datetime) -> int:
    """Cron weekday for a datetime: 0 = Sunday ... 6 = Saturday."""
    return (moment.weekday() + 1) % 7


def is_due(now_utc: datetime, cron_expr: str, tz=None) -> bool:
    """True if ``cron_expr`` fires in the minute of ``now_utc``."""
    parts = str(cron_expr or '').split()
    if len(parts) != 5:
        return False
    minute, hour, day, month, dow = parts
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    now_utc = now_utc.astimezone(timezone.utc)

    minutes = _parse_field(minute, 0, 59)
    hours = _parse_field(hour, 0, 23)
    if minutes is not None and now_utc.minute not in minutes:
        return False
    if hours is not None and now_utc.hour not in hours:
        return False

    local = now_utc.astimezone(tz) if tz is not None else now_utc
    days_of_month = _parse_field(day, 1, 31)
    months = _parse_field(month, 1, 12)
    weekdays = _parse_field(dow, 0, 7)
    if days_of_month is not None and local.day not in days_of_month:
        return False
    if months is not None and local.month not in months:
        return False
    if weekdays is not None and cron_weekday(local) not in weekdays:
        return False
    return True


def register(schedule_module, tag: str, cron_expr: str, job: Callable[[], None],
             tz_getter: Callable[[], object] = lambda: None, logger=None):
    """Register ``job`` with the ``schedule`` library under ``tag``.

    Runs at most once per matching minute.
    """
    state = {'last': None}

    def tick():
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        if state['last'] == now:
            return
        try:
            tz = tz_getter()
        except Exception:
            tz = None
        if is_due(now, cron_expr, tz):
            state['last'] = now
            if logger is not None:
                logger.info(f"Running {tag} (cron {cron_expr})")
            job()

    return schedule_module.every(30).seconds.do(tick).tag(tag)
