"""A stand with a fixed date (backlog 3.11.2): STAND_TODAY makes «today» one day on the local
stand and in CI, so the demo data, deadlines, reminders and rates look the same every day and
the browser tests stop failing on the calendar. Production does not start with it; the
staging stand and the PR stands leave it unset.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cli import seed_demo
from app.core import clock, rates
from app.core.clock import today_in
from app.core.config import InvalidSettings, get_settings
from app.core.consultation_checks import add_months
from app.core.db import scope_to_system
from app.core.demo import DemoSettings, seed
from app.core.employee_limits import day_start
from app.models import ExchangeRate, Tenant
from tests.support.helpers import workspace_today

STAND_DAY = date(2026, 11, 15)
SERVER_KEY = "test-only-server-key-0123456789abcdef"


def test_production_does_not_start_with_a_stand_date(environment: Callable[..., None]):
    environment(ENV="production", SECRET_KEY=SERVER_KEY, STAND_TODAY=STAND_DAY.isoformat())
    with pytest.raises(InvalidSettings, match="STAND_TODAY"):
        get_settings()


@pytest.mark.parametrize("env", ["local", "test", "staging"])
def test_the_stand_and_ci_may_fix_their_date(environment: Callable[..., None], env: str):
    # CI starts its stand with ENV=staging, so a fixed date is allowed there too; the shared
    # staging stand and the PR stands simply do not set it.
    environment(ENV=env, SECRET_KEY=SERVER_KEY, STAND_TODAY=STAND_DAY.isoformat())
    assert get_settings().stand_today == STAND_DAY


def test_an_empty_stand_date_is_no_stand_date(environment: Callable[..., None]):
    # A variable left empty (on Railway, or by the tests over backend/.env) starts the site
    # in the real calendar instead of refusing to start.
    environment(ENV="production", SECRET_KEY=SERVER_KEY, STAND_TODAY="")
    assert get_settings().stand_today is None


def test_employee_day_limits_count_the_real_day_on_a_stand(environment: Callable[..., None]):
    # The limits count audit events, which carry the real time: from a stand's day in the past
    # they would never reset, from one in the future they would never trip.
    timezone = "Europe/Minsk"
    real = clock._now().astimezone(ZoneInfo(timezone)).date()
    environment(STAND_TODAY=(real - timedelta(days=40)).isoformat())
    midnight = datetime.combine(real, time.min, ZoneInfo(timezone)).astimezone(UTC)
    assert day_start(timezone) == midnight


def test_today_is_the_stand_date_in_any_time_zone(environment: Callable[..., None]):
    environment(STAND_TODAY=STAND_DAY.isoformat())
    for timezone in ("Europe/Minsk", "Europe/Warsaw", "America/New_York", None):
        assert today_in(timezone) == STAND_DAY


def test_without_a_stand_date_today_follows_the_calendar(environment: Callable[..., None]):
    environment(STAND_TODAY=None)
    assert today_in(None) == workspace_today()


async def test_a_stand_with_a_fixed_date_does_not_ask_the_bank(
    environment: Callable[..., None], monkeypatch: pytest.MonkeyPatch
):
    asked: list[str] = []

    def fetch(currency: str, day: date) -> Decimal:
        asked.append(currency)
        return Decimal("3")

    monkeypatch.setattr(rates, "_fetch", fetch)
    environment(STAND_TODAY=STAND_DAY.isoformat())
    # The scheduled run does nothing and comes back at its usual pause.
    assert await rates.refresh_on_schedule() == rates.REFRESH_EVERY
    assert asked == []


async def test_demo_data_and_rates_count_from_the_stand_date(
    sessionmaker: async_sessionmaker[AsyncSession],
):
    async with sessionmaker() as session:
        scope_to_system(session)
        await seed(
            session, DemoSettings("demo-password-42", specialists=1, clients=20, today=STAND_DAY)
        )
        await session.commit()
        tenant = await session.scalar(select(Tenant))
        kept = (await session.execute(select(ExchangeRate.currency, ExchangeRate.on_date))).all()
    # visa1 subscribed two months and 12 days before «today» (demo._subscribe).
    expected_start = add_months(STAND_DAY, -2) + timedelta(days=12)
    assert tenant is not None and tenant.subscription_starts_on == expected_start
    for currency in rates.KEPT:
        days = sorted(on for c, on in kept if c == currency)
        assert days[-1] == STAND_DAY, f"{currency}: the latest rate is the stand's day"
        assert days[0] == STAND_DAY - timedelta(days=59) and len(days) == 60


async def test_demo_data_without_a_stand_date_bring_no_rates(
    sessionmaker: async_sessionmaker[AsyncSession],
):
    # The shared staging stand and the PR stands keep the National Bank's real rates.
    async with sessionmaker() as session:
        scope_to_system(session)
        await seed(session, DemoSettings("demo-password-42", specialists=1, clients=20))
        await session.commit()
        assert await session.scalar(select(ExchangeRate.currency)) is None


async def test_seed_demo_takes_the_date_from_stand_today(
    environment: Callable[..., None],
    sessionmaker: async_sessionmaker[AsyncSession],
):
    environment(ENV="staging", SECRET_KEY=SERVER_KEY, DEMO_PASSWORD="demo-password-42")
    environment(STAND_TODAY=STAND_DAY.isoformat())
    await seed_demo(specialists=1, clients=10)
    async with sessionmaker() as session:
        scope_to_system(session)
        latest = await session.scalar(
            select(ExchangeRate.on_date).order_by(ExchangeRate.on_date.desc())
        )
    assert latest == STAND_DAY
