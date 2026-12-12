"""The subscription money on the admin's overview (backlog 3.9.3): what came in by month and
this month, what is expected by the month's end, what is overdue, who paid after the trial
and whom we wait for, all in EUR. Today stands at 10 December 2026 in these tests."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.support.helpers import WALL_CLOCK, MakeUser, login

ADMIN = "root@example.com"
MONEY = "/api/admin/overview/money"
TODAY = date(2026, 12, 10)


@pytest.fixture(autouse=True)
def tenth_of_december() -> None:
    """Noon in Minsk on 10 December 2026, for the app and the test."""
    WALL_CLOCK.at = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


async def as_admin(client: AsyncClient) -> None:
    client.cookies.clear()
    assert (await login(client, ADMIN)).status_code == 200


async def money(client: AsyncClient) -> dict:
    response = await client.get(MONEY)
    assert response.status_code == 200, response.text
    return response.json()


async def rates(owner_engine: AsyncEngine, *rows: tuple[str, date, str]) -> None:
    async with owner_engine.begin() as conn:
        for currency, on, rate in rows:
            await conn.execute(
                text("INSERT INTO exchange_rates (currency, on_date, rate) VALUES (:c, :d, :r)"),
                {"c": currency, "d": on, "r": Decimal(rate)},
            )


class Admin:
    """The admin's own API: tariffs, subscriptions, payments, blocking."""

    def __init__(self, client: AsyncClient) -> None:
        self.client = client
        self.tariffs: dict[str, str] = {}

    async def tariff(self, name: str, price: str, currency: str) -> None:
        made = await self.client.post(
            "/api/admin/tariffs", json={"name": name, "price": price, "currency": currency}
        )
        assert made.status_code == 201, made.text
        self.tariffs[name] = made.json()["id"]

    async def subscribe(
        self, tenant_id: uuid.UUID, tariff: str, starts: date, trial_until: date | None = None
    ) -> None:
        body = {
            "tariff_id": self.tariffs[tariff],
            "starts_on": starts.isoformat(),
            "trial_until": trial_until.isoformat() if trial_until else None,
        }
        put = await self.client.put(f"/api/admin/specialists/{tenant_id}/subscription", json=body)
        assert put.status_code == 200, put.text

    async def pay(
        self,
        tenant_id: uuid.UUID,
        on: date,
        amount: str | None = None,
        currency: str | None = None,
        months: int = 1,
    ) -> None:
        body: dict[str, str | int] = {"paid_on": on.isoformat(), "months": months}
        if amount:
            body |= {"amount": amount, "currency": currency or "EUR"}
        paid = await self.client.post(
            f"/api/admin/specialists/{tenant_id}/subscription/payments", json=body
        )
        assert paid.status_code == 201, paid.text


async def workspaces(make_user: MakeUser, *names: str) -> list[uuid.UUID]:
    out = []
    for name in names:
        tenant_id = await make_user(f"{name}@example.com")
        assert tenant_id is not None
        out.append(tenant_id)
    return out


# --- Who reads it -----------------------------------------------------------------------


async def test_only_the_admin_reads_the_money(
    client: AsyncClient, make_user: MakeUser, environment
):
    await make_user("anna@example.com")
    await make_user(ADMIN, role="admin")
    assert (await client.get(MONEY)).status_code == 401
    assert (await login(client, "anna@example.com")).status_code == 200
    assert (await client.get(MONEY)).status_code == 403
    await as_admin(client)
    assert (await client.get(MONEY)).status_code == 200
    environment(PLATFORM_ANALYTICS="false")
    assert (await client.get(MONEY)).status_code == 404


# --- The months -------------------------------------------------------------------------


async def test_payments_in_four_currencies_count_in_euro_at_their_days_rate(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await make_user(ADMIN, role="admin")
    [anna] = await workspaces(make_user, "anna")
    await rates(
        owner_engine,
        ("EUR", date(2026, 11, 2), "3.400000"),
        ("EUR", date(2026, 11, 10), "3.500000"),
        ("PLN", date(2026, 11, 2), "0.800000"),
        ("USD", date(2026, 11, 10), "3.100000"),
    )
    await as_admin(client)
    admin = Admin(client)
    await admin.tariff("Старт", "25", "EUR")
    await admin.subscribe(anna, "Старт", date(2026, 11, 1))
    # 100 BYN on the 5th: no rate that day, the 2nd's 3.40 → 29.41.
    await admin.pay(anna, date(2026, 11, 5), "100", "BYN")
    # 100 PLN × 0.80 / 3.40 = 23.529… → 23.53, rounded once.
    await admin.pay(anna, date(2026, 11, 3), "100", "PLN")
    # USD has no rate before the 10th: the nearest later, 3.10; × 30 / 3.40 → 27.35.
    await admin.pay(anna, date(2026, 11, 2), "30", "USD")
    await admin.pay(anna, date(2026, 11, 10), "25", "EUR")

    body = await money(client)
    assert body["currency"] == "EUR"
    months = {m["month"]: m["received"] for m in body["months"]}
    assert len(months) == 12
    assert min(months) == "2026-01-01" and max(months) == "2026-12-01"
    assert months["2026-11-01"] == "105.29"
    assert months["2026-12-01"] == "0.00"
    assert body["totals"]["received"] == "0.00"
    assert body["totals"]["received_payments"] == 0
    assert body["totals"]["missing_rates"] == 0


async def test_a_payment_without_a_rate_or_ahead_of_its_day_is_left_out(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await make_user(ADMIN, role="admin")
    [anna] = await workspaces(make_user, "anna")
    await rates(owner_engine, ("EUR", date(2026, 12, 1), "3.400000"))
    await as_admin(client)
    admin = Admin(client)
    await admin.tariff("Старт", "25", "EUR")
    await admin.subscribe(anna, "Старт", date(2026, 12, 1))
    await admin.pay(anna, date(2026, 12, 1), "25", "EUR")
    await admin.pay(anna, date(2026, 12, 2), "100", "PLN")  # no PLN rate on the site
    # Marked ahead of its day: not in yet, neither in the figure nor in the month's bar.
    await admin.pay(anna, date(2026, 12, 20), "25", "EUR")

    body = await money(client)
    totals = body["totals"]
    assert (totals["received"], totals["received_payments"]) == ("25.00", 1)
    assert totals["missing_rates"] == 1
    assert body["months"][-1] == {"month": "2026-12-01", "received": "25.00"}


# --- This month: in, expected, overdue, after the trial, waited for ---------------------


async def test_the_month_the_overdue_and_whom_we_wait_for(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await make_user(ADMIN, role="admin")
    paid, after_trial, unpaid_trial, overdue, blocked = await workspaces(
        make_user, "paid", "after-trial", "unpaid-trial", "overdue", "blocked"
    )
    soon, later, trial14, trial15 = await workspaces(
        make_user, "soon", "later", "trial14", "trial15"
    )
    # The latest rate: BYN for one euro.
    await rates(owner_engine, ("EUR", date(2026, 12, 1), "3.400000"))
    await as_admin(client)
    admin = Admin(client)
    await admin.tariff("Старт", "25", "EUR")
    await admin.tariff("Базовый", "85", "BYN")

    # Paid for December on the 1st: in this month, next due 1 January.
    await admin.subscribe(paid, "Старт", date(2026, 12, 1))
    await admin.pay(paid, date(2026, 12, 1))
    # A trial to 1 November, then two months paid on the 2nd of December at a discount:
    # paid after the trial, next due 1 January.
    await admin.subscribe(after_trial, "Старт", date(2026, 10, 1), date(2026, 11, 1))
    await admin.pay(after_trial, date(2026, 12, 2), "25", "EUR", months=2)
    # A trial to 5 December, not paid: overdue 5 days, one month.
    await admin.subscribe(unpaid_trial, "Старт", date(2026, 11, 5), date(2026, 12, 5))
    # Due 15 October and 15 November, never paid: two months of 85 BYN.
    await admin.subscribe(overdue, "Базовый", date(2026, 10, 15))
    # Overdue too, but blocked: nowhere.
    await admin.subscribe(blocked, "Старт", date(2026, 10, 1))
    assert (await client.post(f"/api/admin/specialists/{blocked}/block")).status_code == 200
    # Due in 7 and 8 days.
    await admin.subscribe(soon, "Старт", date(2026, 12, 17))
    await admin.subscribe(later, "Старт", date(2026, 12, 18))
    # Trials ending in 14 and 15 days.
    await admin.subscribe(trial14, "Старт", date(2026, 12, 1), date(2026, 12, 24))
    await admin.subscribe(trial15, "Старт", date(2026, 12, 1), date(2026, 12, 25))

    body = await money(client)
    assert body["totals"] == {
        "month": "2026-12-01",
        "today": "2026-12-10",
        "received": "50.00",
        "received_payments": 2,
        # 17, 18, 24 and 25 December, 25 EUR each.
        "expected": "100.00",
        "expected_on": ["2026-12-17", "2026-12-18", "2026-12-24", "2026-12-25"],
        # 2 × 85 BYN / 3.40 = 50.00, and 25 EUR.
        "overdue": "75.00",
        "overdue_specialists": 2,
        "overdue_since": "2026-10-15",
        "converted": 1,
        "trial_ended": 2,
        "in_trial": 2,
        "missing_rates": 0,
    }
    assert [(d["name"], d["kind"]) for d in body["due"]] == [
        ("Workspace of overdue@example.com", "overdue"),
        ("Workspace of unpaid-trial@example.com", "overdue"),
        ("Workspace of soon@example.com", "due_soon"),
        ("Workspace of trial14@example.com", "trial_ending"),
    ]
    first = body["due"][0]
    assert first["tenant_id"] == str(overdue)
    assert (first["tariff"], first["due_on"], first["overdue_days"]) == (
        "Базовый",
        "2026-10-15",
        56,
    )
    # What the two months come to, in the tariff's currency.
    assert (first["amount"], first["currency"]) == ("170.00", "BYN")
    trial = body["due"][3]
    assert (trial["due_on"], trial["amount"], trial["currency"]) == ("2026-12-24", "25.00", "EUR")
    assert body["months"][-1] == {"month": "2026-12-01", "received": "50.00"}


async def test_with_no_subscription_at_all_the_money_says_so(
    client: AsyncClient, make_user: MakeUser
):
    await make_user(ADMIN, role="admin")
    await workspaces(make_user, "anna")
    await as_admin(client)
    body = await money(client)
    assert body["has_subscriptions"] is False
    assert body["due"] == []
    assert {m["received"] for m in body["months"]} == {"0.00"}
