"""The deletion log (backlog 3.16.2, EN-07; table `retention_runs`, migration 0060): every run
of a rule of the retention register (app/core/retention.py) leaves a row, the proof that
the terms are kept (decision «Реестр сроков хранения и журнал удалений»).

A row has the rule and its version, the workspace (None for a platform's cleanup), when the
run started and ended, how it ended and how many were due, removed, left and put off. Never
a client's name, id or value, and of an error only its type: a database error quotes the
row. Only the system scope writes the log, so a workspace's run writes its row in a session
of its own right after the workspace's transaction; a platform's cleanup writes its rows in
its own transaction, with what it removed.

The log keeps its rows to the end of the fifth year after the UTC year of the run; the
daily job `retention.clean` removes the older ones (`clean`), and the table's trigger
refuses anything sooner.
"""

import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Integer, cast, delete, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_sessionmaker, scope_to_system
from app.models import RetentionRun, RunOutcome

logger = logging.getLogger(__name__)

# Years a row stays after the year of its run (the decision: the end of the fifth year).
KEEP_YEARS = 5
# The error's type as the table takes it; anything else is written as this.
UNKNOWN_ERROR = "Error"
_ERROR_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,79}")


@dataclass
class Tally:
    """What one run did, in numbers only."""

    # Due at the start of the run.
    due: int = 0
    removed: int = 0
    # Still due after the run.
    remaining: int = 0
    # Put off by the specialist («Отложить») at the time of the run.
    postponed: int = 0


def now() -> datetime:
    """The log's clock: the real time, as the table's trigger checks it (a stand's fixed
    date, STAND_TODAY, moves the calendar of the rules, not this)."""
    return datetime.now(UTC)


def error_name(error: BaseException) -> str:
    """The error's type for the log: its class name, never the message."""
    name = type(error).__name__
    return name if _ERROR_NAME.fullmatch(name) else UNKNOWN_ERROR


def outcome_of(tally: Tally, error: BaseException | None) -> RunOutcome:
    if error is not None:
        return RunOutcome.FAILED
    return RunOutcome.PARTIAL if tally.remaining else RunOutcome.DONE


def entry(
    rule: str,
    version: int,
    tenant_id: uuid.UUID | None,
    started_at: datetime,
    tally: Tally,
    error: BaseException | None = None,
) -> RetentionRun:
    return RetentionRun(
        rule=rule,
        rule_version=version,
        tenant_id=tenant_id,
        started_at=started_at,
        ended_at=now(),
        outcome=outcome_of(tally, error),
        error=error_name(error) if error is not None else None,
        due=tally.due,
        removed=tally.removed,
        remaining=tally.remaining,
        postponed=tally.postponed,
    )


async def write(
    rule: str,
    version: int,
    tenant_id: uuid.UUID | None,
    started_at: datetime,
    tally: Tally,
    error: BaseException | None = None,
) -> None:
    """Write one run's row in a session of its own (the system scope). A row that cannot be
    written is logged by the rule and the workspace: the run itself is done by then."""
    try:
        async with get_sessionmaker()() as session:
            scope_to_system(session)
            session.add(entry(rule, version, tenant_id, started_at, tally, error))
            await session.commit()
    except Exception as failure:
        logger.warning(
            "Deletion log: the run of rule %s in workspace %s not written: %s",
            rule,
            tenant_id,
            type(failure).__name__,
        )


# A platform's cleanup: removes in the session it is given, returns how many, or how many in
# each workspace whose data it removed.
Cleanup = Callable[[AsyncSession], Awaitable[int | Mapping[uuid.UUID, int]]]


async def cleaned(rule: str, version: int, clean: Cleanup) -> int:
    """Run a platform's cleanup and write its run in the same transaction: a row for the
    platform, and one for each workspace whose data it removed. A failure writes a «failed»
    row of its own and goes on to the caller. Returns how many were removed."""
    started_at = now()
    try:
        async with get_sessionmaker()() as session:
            scope_to_system(session)
            result = await clean(session)
            by_workspace = dict(result) if isinstance(result, Mapping) else {}
            removed = sum(by_workspace.values()) if isinstance(result, Mapping) else result
            session.add(entry(rule, version, None, started_at, Tally(removed, removed)))
            for tenant_id, count in by_workspace.items():
                if count:
                    session.add(entry(rule, version, tenant_id, started_at, Tally(count, count)))
            await session.commit()
    except Exception as error:
        await write(rule, version, None, started_at, Tally(), error)
        raise
    return removed


async def clean(session: AsyncSession) -> int:
    """Remove the rows past their term: those of runs before the first of January, UTC, of
    the fifth year before this one (the same line the table's trigger draws)."""
    year = cast(func.extract("year", func.timezone("UTC", func.now())), Integer)
    cutoff = func.make_timestamptz(year - KEEP_YEARS, 1, 1, 0, 0, 0, "UTC")
    removed = await session.execute(delete(RetentionRun).where(RetentionRun.started_at < cutoff))
    return removed.rowcount
