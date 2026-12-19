"""The admin's overview (backlog 3.9, EP-24a; docs/decisions/platform-analytics-and-admin.md):
which workspaces work (3.9.1), where a new specialist is stuck (3.9.2) and what the
subscription brought (3.9.3).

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
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import Date, cast, exists, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, SystemSession, require_admin
from app.core.clock import DEFAULT_TIMEZONE, calendar_day_in, today_in
from app.core.config import get_settings
from app.core.finance import money
from app.core.onboarding import (
    CLIENTS,
    SECOND_WEEK,
    Step,
    follow,
    is_new,
    second_week,
)
from app.core.platform_money import (
    EUR,
    TRIAL_ENDING_DAYS,
    DueKind,
    History,
    due_kind,
    in_eur,
    last_months,
    months_owed,
)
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
    AuditAction,
    CasePayment,
    Consultation,
    Contact,
    ContactDocument,
    CountryRule,
    DocumentTemplate,
    ExchangeRate,
    ImportRun,
    SubscriptionPayment,
    Tariff,
    Tenant,
    User,
    UserRole,
    VisaCase,
    WorkspaceActivityDay,
)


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
    # The block «Сроки хранения» on «Обзор» (backlog 3.16.2, app/api/retention.py).
    retention_report: bool


@features_router.get("/features")
async def features() -> FeaturesOut:
    settings = get_settings()
    return FeaturesOut(
        platform_analytics=settings.platform_analytics_enabled,
        retention_report=settings.retention_report_enabled,
    )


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


# --- 3.9.2 The path of a new specialist ------------------------------------------------


class StepOut(BaseModel):
    key: str
    done: bool
    on: date | None


class JourneyOut(BaseModel):
    """A new workspace on its path: days, step numbers and days of waiting, no other
    figure of her work."""

    tenant_id: uuid.UUID
    name: str
    created_on: date
    steps: list[StepOut]
    current: int | None
    waiting_days: int | None
    stuck: bool


class FinishedOut(BaseModel):
    tenant_id: uuid.UUID
    name: str
    created_on: date
    finished_on: date


class OnboardingOut(BaseModel):
    # Created less than 60 days ago and a step left; the newest first.
    new: list[JourneyOut]
    # Every step done, at any age; the last to finish first.
    finished: list[FinishedOut]


# The counters that date a step: the specialist's own password, the tax rate, a direction.
_DATED_BY_COUNTERS = {
    (AuditAction.PASSWORD_CHANGED.value, ""): "password",
    (AuditAction.REFERENCE_UPDATED.value, "tax_rate"): "settings",
    (AuditAction.REFERENCE_CREATED.value, "country_rule"): "directions",
}


def _created_on_local():
    """The day the workspace was created, in its time zone, as SQL."""
    return cast(func.timezone(Tenant.timezone, Tenant.created_at), Date)


async def _firsts(
    session: AsyncSession, column: object, tenant: object
) -> dict[uuid.UUID, datetime]:
    rows = await session.execute(select(tenant, func.min(column)).group_by(tenant))
    return dict(rows.all())


async def _counted_firsts(session: AsyncSession) -> dict[tuple[uuid.UUID, str], date]:
    """The first day the counters saw each dated step, by workspace."""
    a = WorkspaceActivityDay
    rows = await session.execute(
        select(a.tenant_id, a.action, a.target_type, func.min(a.day))
        .where(
            tuple_(a.action, a.target_type).in_(list(_DATED_BY_COUNTERS)),
            # An employee's own new password is not the specialist's step.
            (a.action != AuditAction.PASSWORD_CHANGED.value)
            | (a.role == UserRole.SPECIALIST.value),
        )
        .group_by(a.tenant_id, a.action, a.target_type)
    )
    return {
        (tenant_id, _DATED_BY_COUNTERS[(action, target_type)]): day
        for tenant_id, action, target_type, day in rows
    }


async def _tenth_clients(session: AsyncSession) -> dict[uuid.UUID, datetime]:
    """When each workspace got its tenth client."""
    numbered = select(
        Contact.tenant_id,
        Contact.created_at,
        func.row_number()
        .over(partition_by=Contact.tenant_id, order_by=(Contact.created_at, Contact.id))
        .label("n"),
    ).subquery()
    rows = await session.execute(
        select(numbered.c.tenant_id, numbered.c.created_at).where(numbered.c.n == CLIENTS)
    )
    return dict(rows.all())


async def _second_week_days(session: AsyncSession) -> dict[uuid.UUID, set[date]]:
    """The work days in each workspace's second week: from the counters, and the days a
    client, consultation, case or payment was added, so a workspace older than the
    counters has its second week too."""
    first, last = (_created_on_local() + n for n in SECOND_WEEK)
    days: dict[uuid.UUID, set[date]] = defaultdict(set)
    a = WorkspaceActivityDay
    rows = await session.execute(
        select(a.tenant_id, a.day, a.action)
        .join(Tenant, Tenant.id == a.tenant_id)
        .where(a.day.between(first, last))
        .distinct()
    )
    for tenant_id, day, action in rows:
        if is_work(action):
            days[tenant_id].add(day)
    for model in (Contact, Consultation, VisaCase, CasePayment):
        added = cast(func.timezone(Tenant.timezone, model.created_at), Date)
        rows = await session.execute(
            select(model.tenant_id, added)
            .join(Tenant, Tenant.id == model.tenant_id)
            .where(added.between(first, last))
            .distinct()
        )
        for tenant_id, day in rows:
            days[tenant_id].add(day)
    return days


@router.get("/onboarding")
async def onboarding(session: SystemSession) -> OnboardingOut:
    rows = await session.execute(
        select(Tenant, User.must_change_password)
        .join(User, (User.tenant_id == Tenant.id) & (User.role == UserRole.SPECIALIST))
        .order_by(Tenant.created_at.desc(), Tenant.name)
    )
    counted = await _counted_firsts(session)
    rules = await _firsts(session, CountryRule.updated_at, CountryRule.tenant_id)
    imports = await _firsts(session, ImportRun.created_at, ImportRun.tenant_id)
    tenth = await _tenth_clients(session)
    cases = await _firsts(session, VisaCase.created_at, VisaCase.tenant_id)
    payments = await _firsts(session, CasePayment.created_at, CasePayment.tenant_id)
    worked = await _second_week_days(session)

    new: list[JourneyOut] = []
    finished: list[FinishedOut] = []
    for tenant, must_change_password in rows:
        zone = tenant.timezone

        def local(moment: datetime | None, zone: str = zone) -> date | None:
            return None if moment is None else _local_day(moment, zone)

        def earliest(*days: date | None) -> date | None:
            known = [d for d in days if d is not None]
            return min(known) if known else None

        created_on = _local_day(tenant.created_at, zone)
        clients_on = earliest(local(imports.get(tenant.id)), local(tenth.get(tenant.id)))
        # A rule keeps no day it was added, only its last change: for a workspace whose
        # first direction is older than the counters, its day is that of the oldest rule's
        # last change (a later day, if that rule was edited since).
        directions_on = earliest(
            counted.get((tenant.id, "directions")), local(rules.get(tenant.id))
        )
        passed = second_week(created_on, worked[tenant.id])
        steps = [
            Step("created", True, created_on),
            # Set before the counters began, it has no day.
            Step("password", not must_change_password, counted.get((tenant.id, "password"))),
            # The admin may have set the tax when creating the workspace: no day either.
            Step("settings", tenant.tax_rate is not None, counted.get((tenant.id, "settings"))),
            Step("directions", tenant.id in rules, directions_on),
            Step("clients", clients_on is not None, clients_on),
            Step("first_case", tenant.id in cases, local(cases.get(tenant.id))),
            Step("first_payment", tenant.id in payments, local(payments.get(tenant.id))),
            Step("second_week", passed is not None, passed),
        ]
        # A step undone again (the admin reset the password) keeps no day, and none is done
        # before the workspace was: an imported case keeps the day it was opened.
        steps = [
            Step(s.key, True, s.on and max(s.on, created_on)) if s.done else Step(s.key, False)
            for s in steps
        ]
        path = follow(steps, calendar_day_in(zone))
        if path.finished_on is not None:
            finished.append(
                FinishedOut(
                    tenant_id=tenant.id,
                    name=tenant.name,
                    created_on=created_on,
                    finished_on=path.finished_on,
                )
            )
        elif is_new(created_on, calendar_day_in(zone)):
            new.append(
                JourneyOut(
                    tenant_id=tenant.id,
                    name=tenant.name,
                    created_on=created_on,
                    steps=[StepOut(key=s.key, done=s.done, on=s.on) for s in path.steps],
                    current=path.current,
                    waiting_days=path.waiting_days,
                    stuck=path.stuck,
                )
            )
    finished.sort(key=lambda f: f.finished_on, reverse=True)
    return OnboardingOut(new=new, finished=finished)


# --- 3.9.3 The subscription money --------------------------------------------------------


class MoneyTotals(BaseModel):
    # This month, by the admin's calendar (Europe/Minsk), up to today.
    month: date
    today: date
    received: Decimal
    received_payments: int
    # Payments due from today to the month's end, not overdue; their days.
    expected: Decimal
    expected_on: list[date]
    # Months owed × the tariff's price, at the latest rate.
    overdue: Decimal
    overdue_specialists: int
    overdue_since: date | None
    # Of the workspaces whose trial has ended, those that paid; and those still in one.
    converted: int
    trial_ended: int
    in_trial: int
    # Sums left out: their currency has no rate on the site at all.
    missing_rates: int


class DueOut(BaseModel):
    tenant_id: uuid.UUID
    name: str
    tariff: str | None
    kind: DueKind
    due_on: date
    overdue_days: int
    # What is owed (months × price) or due next, in the tariff's currency.
    amount: Decimal
    currency: str


class MonthOut(BaseModel):
    month: date
    received: Decimal


class MoneyOut(BaseModel):
    currency: Literal["EUR"] = EUR
    # Some workspace has a tariff, or a payment was ever marked: else there is nothing to
    # count yet.
    has_subscriptions: bool
    totals: MoneyTotals
    # Overdue first, the oldest first; then the rest by their day. No blocked workspace.
    due: list[DueOut]
    # The last 12 months, the earliest first.
    months: list[MonthOut]


async def _rates(session: AsyncSession) -> dict[str, History]:
    """Every rate the site has, by currency, the earliest day first."""
    rates: dict[str, list[tuple[date, Decimal]]] = defaultdict(list)
    rows = await session.execute(
        select(ExchangeRate.currency, ExchangeRate.on_date, ExchangeRate.rate).order_by(
            ExchangeRate.currency, ExchangeRate.on_date
        )
    )
    for currency, on, rate in rows:
        rates[currency].append((on, rate))
    return rates


@router.get("/money")
async def subscription_money(session: SystemSession) -> MoneyOut:
    today = today_in(DEFAULT_TIMEZONE)
    months = last_months(today)
    rates = await _rates(session)
    prices = {tariff.id: tariff for tariff in await session.scalars(select(Tariff))}

    # What came in: each payment at its day's rate, rounded once, summed by month.
    by_month: dict[date, Decimal] = dict.fromkeys(months, Decimal(0))
    received, received_payments, missing = Decimal(0), 0, 0
    # A payment marked ahead of its day is not in yet.
    payments = await session.execute(
        select(
            SubscriptionPayment.paid_on, SubscriptionPayment.amount, SubscriptionPayment.currency
        ).where(SubscriptionPayment.paid_on.between(months[0], today))
    )
    for paid_on, amount, currency in payments:
        eur = in_eur(amount, currency, paid_on, rates)
        if eur is None:
            missing += 1
            continue
        month = paid_on.replace(day=1)
        by_month[month] += eur
        if month == months[-1]:
            received += eur
            received_payments += 1
    any_payment = await session.scalar(select(exists().select_from(SubscriptionPayment)))

    month_end = (months[-1] + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    expected, expected_on = Decimal(0), []
    overdue, overdue_count, overdue_since = Decimal(0), 0, None
    converted = trial_ended = in_trial = 0
    due: list[DueOut] = []
    workspaces = await _workspaces(session)
    for w in workspaces:
        tenant, summary = w.tenant, w.summary
        tariff = prices.get(tenant.tariff_id) if tenant.tariff_id else None
        # Blocked: in none of the figures of who pays or owes.
        if tariff is None or not tenant.is_active or summary.next_due_on is None:
            continue
        if tenant.trial_until is not None:
            if w.today < tenant.trial_until:
                in_trial += 1
            else:
                trial_ended += 1
                converted += w.months_paid > 0
        kind = due_kind(summary, tenant.trial_until, w.today)
        owed = 1
        if kind == "overdue":
            first_due = tenant.trial_until or tenant.subscription_starts_on
            assert first_due is not None  # a subscription with a tariff has its start
            owed = months_owed(first_due, w.months_paid, w.today)
            debt = in_eur(tariff.price * owed, tariff.currency, None, rates)
            if debt is None:
                missing += 1
            else:
                overdue += debt
            overdue_count += 1
            if overdue_since is None or summary.next_due_on < overdue_since:
                overdue_since = summary.next_due_on
        elif today <= summary.next_due_on <= month_end:
            next_payment = in_eur(tariff.price, tariff.currency, None, rates)
            if next_payment is None:
                missing += 1
            else:
                expected += next_payment
            expected_on.append(summary.next_due_on)
        if kind is not None:
            due.append(
                DueOut(
                    tenant_id=tenant.id,
                    name=tenant.name,
                    tariff=w.tariff,
                    kind=kind,
                    due_on=summary.next_due_on,
                    overdue_days=summary.overdue_days,
                    amount=money(tariff.price * owed),
                    currency=tariff.currency,
                )
            )
    due.sort(key=lambda d: (d.kind != "overdue", d.due_on, d.name))
    return MoneyOut(
        has_subscriptions=bool(any_payment) or any(w.tenant.tariff_id for w in workspaces),
        totals=MoneyTotals(
            month=months[-1],
            today=today,
            received=money(received),
            received_payments=received_payments,
            expected=money(expected),
            expected_on=sorted(expected_on),
            overdue=money(overdue),
            overdue_specialists=overdue_count,
            overdue_since=overdue_since,
            converted=converted,
            trial_ended=trial_ended,
            in_trial=in_trial,
            missing_rates=missing,
        ),
        due=due,
        months=[MonthOut(month=m, received=money(by_month[m])) for m in months],
    )
