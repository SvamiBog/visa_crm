"""The platform's daily cleanups of the retention register that have no module of their
own (backlog 3.16.3, EN-07; app/core/retention.py, docs/operations.md → «Сроки хранения»):
expired sign-in sessions, codes of an email change, the workspaces' daily counters. Each
runs in the system scope inside `retention.run_cleanups` (the worker's daily
`retention.clean`), which writes its run to the deletion log. Each deletes only what is past
its term, so a second run the same day removes nothing."""

import calendar
from datetime import date, timedelta

from sqlalchemy import delete, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import today_in
from app.models import EmailChange, UserSession, WorkspaceActivityDay

# An email change's row stays this long after its code expired or was cancelled: the pause
# before the next code reads it (app/api/email_change.py), a day is far past that pause.
EMAIL_CODE_KEPT = timedelta(days=1)
# The workspaces' daily counters are kept this many months (decision of 10.12.2026,
# docs/decisions/platform-analytics-and-admin.md): a counter of exactly 13 months ago stays.
COUNTER_MONTHS = 13


async def sessions(session: AsyncSession) -> int:
    """Expired sign-in sessions and unfinished two-factor sign-ins of every user. A sign-in
    removes its own user's expired ones too; these are of browsers that never came back."""
    result = await session.execute(delete(UserSession).where(UserSession.expires_at <= func.now()))
    return result.rowcount


async def email_codes(session: AsyncSession) -> int:
    """Email changes whose code expired, or was cancelled (that ends it at once), a day ago."""
    result = await session.execute(
        delete(EmailChange).where(EmailChange.expires_at <= func.now() - EMAIL_CODE_KEPT)
    )
    return result.rowcount


async def activity_counters(session: AsyncSession) -> int:
    """The daily counters of days more than COUNTER_MONTHS months back."""
    oldest = months_before(today_in(None), COUNTER_MONTHS)
    result = await session.execute(
        delete(WorkspaceActivityDay).where(WorkspaceActivityDay.day < oldest)
    )
    return result.rowcount


def months_before(day: date, months: int) -> date:
    """The same day `months` months earlier, or that month's last day when it is shorter
    (31 March less one month is 28 or 29 February)."""
    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(day.day, last))
