"""What the «Сроки хранения» blocks show (backlog 3.16.2, EN-07; mockup
docs/prototype/retention-report.html): the specialist's rules in «Настройки» and the admin's
table on «Обзор», read from the retention register (app/core/retention.py) and the deletion
log (app/core/retention_log.py).

No client's name, id or value reaches either: the specialist sees how many clients the next
30 days touch, the admin exact counts per workspace and rule for checking that the terms are
kept, never a forecast (owner's answer В2), never as analytics of the platform (the
lawyer's condition). The log is read for the last REPORT_DAYS only: under the tables' RLS
the planner takes «the latest run» for a scan of the whole pair (review of migration 0060).
"""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, literal_column, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import passport_purge, retention
from app.core.clock import DEFAULT_TIMEZONE, today_in
from app.models import RetentionRun, RunOutcome

# Days the blocks look back: «удалено за 30 дней», errors, the last run.
REPORT_DAYS = 30
# Days ahead the specialist's «в ближайшие 30 дней» counts.
SOON_DAYS = 30
# A last run older than this many of its rule's intervals is shown in orange (answer В7).
STALE_INTERVALS = 2


class State(StrEnum):
    ON = "on"
    OFF = "off"
    # Switched on from a day still to come.
    FROM = "from"


@dataclass(frozen=True)
class Switch:
    state: State
    # On: the day it works from in this workspace; from: the day it starts.
    since: date | None


def switch(rule: retention.Rule, today: date, created_on: date | None = None) -> Switch:
    """Whether the rule works on this site today, and since when in a workspace created on
    `created_on` (the later of the two days: «Работает с …»)."""
    works_from = retention.works_from(rule)
    if works_from is None:
        return Switch(State.OFF, None)
    if works_from > today:
        if retention.held_by_switch(rule):
            return Switch(State.FROM, works_from)
        # A stand's fixed day before the rule's release: the code runs it there anyway.
        works_from = today
    return Switch(State.ON, max(works_from, created_on) if created_on else works_from)


# --- The specialist ----------------------------------------------------------------------


@dataclass(frozen=True)
class LastRemoval:
    at: datetime
    removed: int


@dataclass(frozen=True)
class SpecialistRule:
    key: str
    switch: Switch
    # The first day anything goes once a rule is switched on from a day to come (the
    # passport: the switch counts as a first run, passport_purge.with_grace).
    removes_from: date | None
    last_removal: LastRemoval | None
    # Clients whose data goes in the next SOON_DAYS days, overdue ones included; None for a
    # rule that does not count clients (the import file) or does not work.
    soon: int | None


async def specialist_rules(
    session: AsyncSession, tenant_id: uuid.UUID, timezone: str, created_at: datetime
) -> list[SpecialistRule]:
    """The rules shown to the specialist, in the register's order, for her own workspace
    (the session is scoped to it)."""
    today = today_in(timezone)
    # Never after today: the database stamps the real time, a stand's date may be behind.
    created_on = min(created_at.astimezone(ZoneInfo(timezone or DEFAULT_TIMEZONE)).date(), today)
    found = []
    for rule in retention.RULES:
        if not rule.for_specialist:
            continue
        state = switch(rule, today, created_on)
        removes_from = None
        if state.state == State.FROM and rule.key == "passport":
            removes_from = state.since + timedelta(days=passport_purge.FIRST_RUN_DAYS)
        soon = None
        if state.state == State.ON and rule.key == "passport":
            horizon = today + timedelta(days=SOON_DAYS)
            dues = await passport_purge.dues(session, timezone)
            soon = sum(1 for due in dues if due.purge_on <= horizon)
        found.append(
            SpecialistRule(
                key=rule.key,
                switch=state,
                removes_from=removes_from,
                last_removal=await _last_removal(session, tenant_id, rule.key),
                soon=soon,
            )
        )
    return found


async def _last_removal(
    session: AsyncSession, tenant_id: uuid.UUID, rule: str
) -> LastRemoval | None:
    """The latest run that removed something in the workspace, whenever it was."""
    row = (
        await session.execute(
            select(RetentionRun.ended_at, RetentionRun.removed)
            .where(
                RetentionRun.tenant_id == tenant_id,
                RetentionRun.rule == rule,
                # A literal, not a bound 0: the partial index `WHERE removed > 0` serves it
                # in a generic plan too.
                RetentionRun.removed > literal_column("0"),
            )
            .order_by(RetentionRun.started_at.desc())
            .limit(1)
        )
    ).first()
    return LastRemoval(row.ended_at, row.removed) if row else None


# --- The admin ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Run:
    started_at: datetime
    outcome: str
    removed: int
    remaining: int


@dataclass(frozen=True)
class Summary:
    removed: int
    # What was due and still there after the last run.
    overdue: int
    last_run: datetime | None
    outcome: str | None
    failed_in_row: int
    # The last good run before the failed ones in a row (within the period).
    last_good: datetime | None
    # A failure within the period after which the runs went well again.
    had_error_on: datetime | None
    stale: bool


def summarize(
    runs: Sequence[Run],
    now: datetime,
    every: float,
    older: datetime | None = None,
    since: datetime | None = None,
) -> Summary:
    """One rule in one workspace (or of the platform) from its runs of the period, newest
    first; `older` is its last run before the period, if there were none in it. `since` is
    when the rule should have started running there: one that works and has never run is
    late two intervals after it (the lawyer's review of the branch, 19.12.2026)."""
    latest = runs[0] if runs else None
    failed_in_row = 0
    for run in runs:
        if run.outcome != RunOutcome.FAILED:
            break
        failed_in_row += 1
    last_good = None
    if failed_in_row and failed_in_row < len(runs):
        last_good = runs[failed_in_row].started_at
    had_error_on = None
    if latest is not None and not failed_in_row:
        had_error_on = next((r.started_at for r in runs if r.outcome == RunOutcome.FAILED), None)
    last_run = latest.started_at if latest else older
    checked_from = last_run if last_run is not None else since
    return Summary(
        removed=sum(run.removed for run in runs),
        overdue=latest.remaining if latest else 0,
        last_run=last_run,
        outcome=latest.outcome if latest else None,
        failed_in_row=failed_in_row,
        last_good=last_good,
        had_error_on=had_error_on,
        stale=checked_from is not None
        and now - checked_from > timedelta(seconds=every * STALE_INTERVALS),
    )


async def runs_of_period(
    session: AsyncSession, now: datetime
) -> dict[tuple[uuid.UUID | None, str], list[Run]]:
    """Every run of the last REPORT_DAYS (the system scope), by workspace and rule, newest
    first."""
    rows = await session.execute(
        select(
            RetentionRun.tenant_id,
            RetentionRun.rule,
            RetentionRun.started_at,
            RetentionRun.outcome,
            RetentionRun.removed,
            RetentionRun.remaining,
        )
        .where(RetentionRun.started_at >= now - timedelta(days=REPORT_DAYS))
        .order_by(RetentionRun.started_at.desc())
    )
    found: dict[tuple[uuid.UUID | None, str], list[Run]] = defaultdict(list)
    for row in rows:
        found[(row.tenant_id, row.rule)].append(
            Run(row.started_at, row.outcome, row.removed, row.remaining)
        )
    return found


async def last_runs_before(
    session: AsyncSession, now: datetime, pairs: Sequence[tuple[uuid.UUID | None, str]]
) -> dict[tuple[uuid.UUID | None, str], datetime]:
    """The last run before the period of the pairs that had none in it: a workspace whose
    runs stopped long ago (rare; a new one has no rows to read)."""
    if not pairs:
        return {}
    in_pairs = or_(
        *(
            and_(
                RetentionRun.rule == rule,
                RetentionRun.tenant_id.is_(None)
                if tenant_id is None
                else RetentionRun.tenant_id == tenant_id,
            )
            for tenant_id, rule in pairs
        )
    )
    rows = await session.execute(
        select(RetentionRun.tenant_id, RetentionRun.rule, func.max(RetentionRun.started_at))
        .where(in_pairs, RetentionRun.started_at < now - timedelta(days=REPORT_DAYS))
        .group_by(RetentionRun.tenant_id, RetentionRun.rule)
    )
    return {(tenant_id, rule): at for tenant_id, rule, at in rows}
