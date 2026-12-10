"""Today in a workspace's time zone (CLAUDE.md → «Время»): deadlines, waits and
reminders count from it. Every «today» of the app comes from here, so the tests hold
this one clock still for the length of a test (tests/conftest.py), and a stand with a fixed
date (STAND_TODAY, backlog 3.11.2) lives in that one day whatever the calendar says.
"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.core.config import get_settings

DEFAULT_TIMEZONE = "Europe/Minsk"


def _now() -> datetime:
    return datetime.now(UTC)


def today_in(timezone: str | None) -> date:
    """The calendar day in the time zone; Europe/Minsk for a workspace without one. On a
    stand with STAND_TODAY, that day in every time zone."""
    fixed = get_settings().stand_today
    if fixed is not None:
        return fixed
    return calendar_day_in(timezone)


def calendar_day_in(timezone: str | None) -> date:
    """The real calendar day in the time zone, even on a stand with STAND_TODAY: for what is
    counted against moments the database writes with the real time (the employee's daily
    limits count audit events)."""
    return _now().astimezone(ZoneInfo(timezone or DEFAULT_TIMEZONE)).date()
