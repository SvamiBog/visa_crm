"""The blocks «Сроки хранения» (backlog 3.16.2, EN-07; mockup
docs/prototype/retention-report.html): the specialist's rules in «Настройки» and the admin's
table on «Обзор» (app/core/retention_report.py).

Both behind the RETENTION_REPORT flag (off: «not found», before anything else). The
specialist's block is the workspace owner's only: an employee gets «forbidden». No client's
name, id or value in either answer: counts, days and the workspaces' own names.
"""

import uuid
from datetime import UTC, date, datetime, time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import (
    CurrentUser,
    SystemSession,
    TenantSession,
    require_admin,
    require_specialist,
)
from app.core import retention, retention_log
from app.core.clock import today_in
from app.core.config import get_settings
from app.core.retention_report import (
    State,
    Summary,
    last_runs_before,
    runs_of_period,
    specialist_rules,
    summarize,
    switch,
)
from app.models import BackgroundJob, JobState, RunOutcome, Tenant
from app.worker import KINDS


def _switched_on() -> None:
    """Off, the blocks and their API are not there at all."""
    if not get_settings().retention_report_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")


router = APIRouter(tags=["retention"], dependencies=[Depends(_switched_on)])
admin_router = APIRouter(
    prefix="/admin", tags=["admin"], dependencies=[Depends(_switched_on), Depends(require_admin)]
)

StateName = Literal["on", "off", "from"]


# --- The specialist ----------------------------------------------------------------------


class LastRemovalOut(BaseModel):
    at: datetime
    removed: int


class SpecialistRuleOut(BaseModel):
    key: str
    state: StateName
    # On: works since this day here; from: starts on this day.
    since: date | None
    removes_from: date | None
    last_removal: LastRemovalOut | None
    soon: int | None


class SpecialistRetentionOut(BaseModel):
    rules: list[SpecialistRuleOut]


@router.get("/retention")
async def specialist_retention(
    user: Annotated[CurrentUser, Depends(require_specialist)], session: TenantSession
) -> SpecialistRetentionOut:
    """The terms of the workspace's data and how they run here."""
    tenant = await session.scalar(select(Tenant).where(Tenant.id == user.tenant_id))
    assert tenant is not None  # the session dependency already checked the tenant is active
    rules = await specialist_rules(session, tenant.id, tenant.timezone, tenant.created_at)
    out = []
    for rule in rules:
        last = rule.last_removal
        out.append(
            SpecialistRuleOut(
                key=rule.key,
                state=rule.switch.state,
                since=rule.switch.since,
                removes_from=rule.removes_from,
                last_removal=LastRemovalOut(at=last.at, removed=last.removed) if last else None,
                soon=rule.soon,
            )
        )
    return SpecialistRetentionOut(rules=out)


# --- The admin ---------------------------------------------------------------------------


class RunSummaryOut(BaseModel):
    key: str
    state: StateName
    removed: int
    overdue: int
    last_run: datetime | None
    outcome: Literal["done", "partial", "failed"] | None
    failed_in_row: int
    last_good: datetime | None
    had_error_on: datetime | None
    stale: bool


class WorkspaceRetentionOut(BaseModel):
    id: uuid.UUID
    name: str
    rules: list[RunSummaryOut]


class RuleSwitchOut(BaseModel):
    key: str
    state: StateName
    since: date | None


class AdminRetentionOut(BaseModel):
    # The rules of the workspaces' data and whether they work on this site.
    switches: list[RuleSwitchOut]
    workspaces: list[WorkspaceRetentionOut]
    platform: list[RunSummaryOut]
    # Workspaces whose last run of a rule failed or left something.
    with_errors: int
    # When `retention.run` runs next.
    next_run: datetime | None


def _summary_out(key: str, state: State, summary: Summary) -> RunSummaryOut:
    return RunSummaryOut(
        key=key,
        state=state,
        removed=summary.removed,
        overdue=summary.overdue,
        last_run=summary.last_run,
        outcome=summary.outcome,
        failed_in_row=summary.failed_in_row,
        last_good=summary.last_good,
        had_error_on=summary.had_error_on,
        stale=summary.stale and state == State.ON,
    )


@admin_router.get("/retention")
async def admin_retention(session: SystemSession) -> AdminRetentionOut:
    """How the terms run: each workspace's rules and the platform's cleanups, in numbers
    only, for checking that the terms are kept."""
    now = retention_log.now()
    today = today_in(None)
    workspace_rules = [r for r in retention.RULES if r.kind == retention.RUN_KIND]
    platform_rules = [
        r for r in retention.RULES if r.kind is not None and r.kind != retention.RUN_KIND
    ]
    switches = {rule.key: switch(rule, today) for rule in workspace_rules}
    workspaces = (
        await session.execute(
            select(Tenant.id, Tenant.name, Tenant.created_at).order_by(Tenant.name)
        )
    ).all()
    runs = await runs_of_period(session, now)
    pairs = [(t.id, r.key) for t in workspaces for r in workspace_rules] + [
        (None, r.key) for r in platform_rules
    ]
    older = await last_runs_before(session, now, [p for p in pairs if not runs.get(p)])

    def summary(
        tenant_id: uuid.UUID | None, rule: retention.Rule, created_at: datetime | None = None
    ) -> Summary:
        """`created_at`: the workspace's; a rule is expected to run there from the later of
        its first day here and the workspace's creation."""
        assert rule.kind is not None
        every = KINDS[rule.kind].every or retention.RUN_EVERY
        pair = (tenant_id, rule.key)
        works = switches[rule.key] if tenant_id is not None else switch(rule, today)
        since = None
        if works.state == State.ON and works.since is not None:
            since = datetime.combine(works.since, time.min, tzinfo=UTC)
            if created_at is not None:
                since = max(since, created_at)
        return summarize(runs.get(pair, []), now, every, older.get(pair), since)

    by_workspace = []
    with_errors = 0
    for tenant_id, name, created_at in workspaces:
        rules = []
        for rule in workspace_rules:
            state = switches[rule.key].state
            rules.append(_summary_out(rule.key, state, summary(tenant_id, rule, created_at)))
        if any(r.outcome in (RunOutcome.FAILED, RunOutcome.PARTIAL) for r in rules):
            with_errors += 1
        by_workspace.append(WorkspaceRetentionOut(id=tenant_id, name=name, rules=rules))
    next_run = await session.scalar(
        select(BackgroundJob.run_after).where(
            BackgroundJob.kind == retention.RUN_KIND,
            BackgroundJob.tenant_id.is_(None),
            BackgroundJob.state == JobState.QUEUED,
        )
    )
    return AdminRetentionOut(
        switches=[
            RuleSwitchOut(key=key, state=s.state, since=s.since) for key, s in switches.items()
        ],
        workspaces=by_workspace,
        platform=[_summary_out(r.key, State.ON, summary(None, r)) for r in platform_rules],
        with_errors=with_errors,
        next_run=next_run,
    )
