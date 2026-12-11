"""The admin's overview (backlog 3.9, EP-24a; docs/decisions/platform-analytics-and-admin.md):
which workspaces work, where a new specialist is stuck and what the subscription brought.

Admin only, in the system scope, behind the PLATFORM_ANALYTICS flag (off: «not found»). No
client's data leaves here: no name, phone, email or id of a client, case or employee, and
1–4 clients or cases are «<5» (app/core/platform_pulse.py). Work days come from the daily
counters (app/models/activity.py), never from the audit log itself; clients, cases,
employees and files are counted live.

Two «todays»: the subscription counts from `today_in`, as the subscriptions page does; work
days and «new in 30 days» compare with moments the database stamps with the real time, so
they count from the real calendar day (`calendar_day_in`), as the employees' limits do.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, SystemSession, require_admin
from app.core.clock import DEFAULT_TIMEZONE, calendar_day_in, today_in
from app.core.config import get_settings
from app.core.platform_pulse import (
    MONTH,
    NEW_DAYS,
    WEEK,
    Counted,
    is_work,
    is_working,
    masked,
    work_days,
)
from app.core.subscription import Status, Summary, summarize
from app.models import (
    Contact,
    ContactDocument,
    DocumentTemplate,
    SubscriptionPayment,
    Tariff,
    Tenant,
    User,
    UserRole,
    VisaCase,
    WorkspaceActivityDay,
)

# «У N кончается за 14 дней».
TRIAL_ENDING_DAYS = 14


def _switched_on() -> None:
    """Off, the overview and its API are not there at all."""
    if not get_settings().platform_analytics_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")


# The flag first: while it is off, nobody learns more than «not found».
router = APIRouter(
    prefix="/admin/overview",
    tags=["admin"],
    dependencies=[Depends(_switched_on), Depends(require_admin)],
)
# Whether the overview is on: the admin's menu and home page ask it.
features_router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])

Admin = Annotated[CurrentUser, Depends(require_admin)]


class FeaturesOut(BaseModel):
    platform_analytics: bool


@features_router.get("/features")
async def features() -> FeaturesOut:
    return FeaturesOut(platform_analytics=get_settings().platform_analytics_enabled)


# --- What every part of the overview reads ---------------------------------------------


@dataclass(frozen=True)
class _Workspace:
    tenant: Tenant
    last_login_at: datetime | None
    tariff: str | None
    months_paid: int
    summary: Summary
    # The subscription's today, in the workspace's time zone.
    today: date


async def _workspaces(session: AsyncSession) -> list[_Workspace]:
    """Every workspace with its specialist's last sign-in and its subscription, by name."""
    paid = dict(
        (
            await session.execute(
                select(
                    SubscriptionPayment.tenant_id, func.sum(SubscriptionPayment.months)
                ).group_by(SubscriptionPayment.tenant_id)
            )
        ).all()
    )
    rows = await session.execute(
        select(Tenant, User.last_login_at, Tariff.name)
        .join(User, (User.tenant_id == Tenant.id) & (User.role == UserRole.SPECIALIST))
        .outerjoin(Tariff, Tariff.id == Tenant.tariff_id)
        .order_by(Tenant.name, Tenant.created_at)
    )
    out = []
    for tenant, last_login_at, tariff in rows:
        today = today_in(tenant.timezone)
        months = int(paid.get(tenant.id) or 0)
        summary = summarize(
            starts_on=tenant.subscription_starts_on,
            trial_until=tenant.trial_until,
            months_paid=months,
            today=today,
        )
        out.append(_Workspace(tenant, last_login_at, tariff, months, summary, today))
    return out


def _local_day(moment: datetime, timezone: str) -> date:
    return moment.astimezone(ZoneInfo(timezone)).date()


# --- 3.9.1 The pulse -------------------------------------------------------------------


class PlanOut(BaseModel):
    status: Status
    next_due_on: date | None
    overdue_days: int
    tariff: str | None
    trial_until: date | None


class WorkspacePulse(BaseModel):
    """One workspace: its name and figures, never a client's data."""

    tenant_id: uuid.UUID
    name: str
    created_on: date
    is_active: bool
    subscription: PlanOut
    # The specialist's own; an employee's sign-ins are not shown one by one.
    last_login_at: datetime | None
    work_days_7: int
    work_days_28: int
    working: bool
    clients: Counted
    clients_new: Counted
    cases: Counted
    cases_new: Counted
    # Active employees.
    employees: int
    # Consents, contracts and templates, before encryption.
    file_bytes: int


class PulseTotals(BaseModel):
    connected: int
    new_in_30: int
    working: int
    trial: int
    trial_ending: int
    # Paid at least one month and not overdue; the blocked are not counted.
    paying: int
    overdue: int


class PulseOut(BaseModel):
    # The first day the counters have: work days before it were not counted.
    counting_since: date
    totals: PulseTotals
    workspaces: list[WorkspacePulse]


async def _counts(
    session: AsyncSession, created: object, tenant: object, since: datetime
) -> dict[uuid.UUID, tuple[int, int]]:
    """All and new since `since`, by workspace."""
    rows = await session.execute(
        select(tenant, func.count(), func.count().filter(created >= since)).group_by(tenant)
    )
    return {tenant_id: (total, new) for tenant_id, total, new in rows}


async def _file_bytes(session: AsyncSession) -> dict[uuid.UUID, int]:
    sizes: dict[uuid.UUID, int] = defaultdict(int)
    for model in (ContactDocument, DocumentTemplate):
        rows = await session.execute(
            select(model.tenant_id, func.sum(model.size_bytes)).group_by(model.tenant_id)
        )
        for tenant_id, size in rows:
            sizes[tenant_id] += int(size or 0)
    return sizes


async def _work_days(session: AsyncSession, first: date) -> dict[uuid.UUID, set[date]]:
    """The work days of each workspace from `first` on (a day of margin for time zones)."""
    rows = await session.execute(
        select(
            WorkspaceActivityDay.tenant_id, WorkspaceActivityDay.day, WorkspaceActivityDay.action
        )
        .where(WorkspaceActivityDay.day >= first)
        .distinct()
    )
    days: dict[uuid.UUID, set[date]] = defaultdict(set)
    for tenant_id, day, action in rows:
        if is_work(action):
            days[tenant_id].add(day)
    return days


@router.get("/workspaces")
async def workspace_pulse(session: SystemSession) -> PulseOut:
    workspaces = await _workspaces(session)
    real_today = calendar_day_in(DEFAULT_TIMEZONE)
    # «New in 30 days»: one boundary for all, a few hours either way do not matter here.
    new_since = datetime.combine(
        real_today - timedelta(days=NEW_DAYS - 1), time.min, ZoneInfo(DEFAULT_TIMEZONE)
    ).astimezone(UTC)
    clients = await _counts(session, Contact.created_at, Contact.tenant_id, new_since)
    cases = await _counts(session, VisaCase.created_at, VisaCase.tenant_id, new_since)
    employees = dict(
        (
            await session.execute(
                select(User.tenant_id, func.count())
                .where(User.role == UserRole.EMPLOYEE, User.is_active)
                .group_by(User.tenant_id)
            )
        ).all()
    )
    files = await _file_bytes(session)
    worked = await _work_days(session, real_today - timedelta(days=MONTH))
    first_counted = await session.scalar(select(func.min(WorkspaceActivityDay.day)))

    totals = PulseTotals(
        connected=len(workspaces),
        new_in_30=0,
        working=0,
        trial=0,
        trial_ending=0,
        paying=0,
        overdue=0,
    )
    out = []
    for w in workspaces:
        tenant, summary = w.tenant, w.summary
        today = calendar_day_in(tenant.timezone)
        week = work_days(worked[tenant.id], today, WEEK)
        all_clients, new_clients = clients.get(tenant.id, (0, 0))
        all_cases, new_cases = cases.get(tenant.id, (0, 0))
        out.append(
            WorkspacePulse(
                tenant_id=tenant.id,
                name=tenant.name,
                created_on=_local_day(tenant.created_at, tenant.timezone),
                is_active=tenant.is_active,
                subscription=PlanOut(
                    status=summary.status,
                    next_due_on=summary.next_due_on,
                    overdue_days=summary.overdue_days,
                    tariff=w.tariff,
                    trial_until=tenant.trial_until,
                ),
                last_login_at=w.last_login_at,
                work_days_7=week,
                work_days_28=work_days(worked[tenant.id], today, MONTH),
                working=is_working(week),
                clients=masked(all_clients),
                clients_new=masked(new_clients),
                cases=masked(all_cases),
                cases_new=masked(new_cases),
                employees=employees.get(tenant.id, 0),
                file_bytes=files[tenant.id],
            )
        )
        totals.new_in_30 += tenant.created_at >= new_since
        totals.working += is_working(week)
        if not tenant.is_active:
            continue
        # A trial is part of a subscription: without a tariff there is none (as on «Деньги»).
        if tenant.tariff_id and tenant.trial_until is not None and w.today < tenant.trial_until:
            totals.trial += 1
            totals.trial_ending += (tenant.trial_until - w.today).days <= TRIAL_ENDING_DAYS
        if summary.status == Status.OVERDUE:
            totals.overdue += 1
        elif w.months_paid > 0:
            totals.paying += 1
    return PulseOut(
        counting_since=first_counted or real_today,
        totals=totals,
        workspaces=out,
    )
