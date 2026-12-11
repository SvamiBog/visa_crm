"""The admin's overview (backlog 3.9, EP-24a): the workspaces' pulse (3.9.1). Only the
admin reads it, behind the PLATFORM_ANALYTICS flag; it carries no client's data
(docs/decisions/platform-analytics-and-admin.md)."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.db import scope_to_system, scope_to_tenant
from app.models import WorkspaceActivityDay
from tests.support.helpers import MakeUser, login, workspace_today

ADMIN = "root@example.com"
ANNA = "anna@example.com"
PULSE = "/api/admin/overview/workspaces"
CONTACTS = "/api/contacts"


async def as_admin(client: AsyncClient) -> None:
    client.cookies.clear()
    assert (await login(client, ADMIN)).status_code == 200


async def as_user(client: AsyncClient, email: str, password: str | None = None) -> None:
    client.cookies.clear()
    response = await (login(client, email, password) if password else login(client, email))
    assert response.status_code == 200, response.text


async def pulse(client: AsyncClient) -> dict:
    response = await client.get(PULSE)
    assert response.status_code == 200, response.text
    return response.json()


def row(body: dict, tenant_id: uuid.UUID) -> dict:
    return next(w for w in body["workspaces"] if w["tenant_id"] == str(tenant_id))


async def rename(owner_engine: AsyncEngine, tenant_id: uuid.UUID, name: str) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE tenants SET name = :n WHERE id = :t"), {"n": name, "t": tenant_id}
        )


async def counters(owner_engine: AsyncEngine, tenant_id: uuid.UUID) -> list[tuple]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT day, action, target_type, role, events FROM workspace_activity_days "
                "WHERE tenant_id = :t ORDER BY action, role"
            ),
            {"t": tenant_id},
        )
        return [tuple(r) for r in rows]


async def count_on(
    owner_engine: AsyncEngine, tenant_id: uuid.UUID, day: date, action: str = "contacts.created"
) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO workspace_activity_days (tenant_id, day, action, target_type, role) "
                "VALUES (:t, :d, :a, 'contact', 'specialist')"
            ),
            {"t": tenant_id, "d": day, "a": action},
        )


async def new_contact(client: AsyncClient, **fields) -> dict:
    response = await client.post(CONTACTS, json={"first_name": "Анна", **fields})
    assert response.status_code == 201, response.text
    return response.json()


# --- Who reads it, and the flag --------------------------------------------------------


async def test_only_the_admin_reads_the_overview(client: AsyncClient, make_user: MakeUser):
    tenant_id = await make_user(ANNA)
    await make_user("olga@example.com", role="employee", tenant_id=tenant_id)
    await make_user(ADMIN, role="admin")
    assert (await client.get(PULSE)).status_code == 401
    for email in (ANNA, "olga@example.com"):
        await as_user(client, email)
        refused = await client.get(PULSE)
        assert refused.status_code == 403, email
    await as_admin(client)
    assert (await client.get(PULSE)).status_code == 200


async def test_with_the_flag_off_the_overview_is_not_found(
    client: AsyncClient, make_user: MakeUser, environment
):
    await make_user(ADMIN, role="admin")
    await as_admin(client)
    environment(PLATFORM_ANALYTICS="false")
    off = await client.get(PULSE)
    assert (off.status_code, off.json()["detail"]) == (404, "not_found")
    client.cookies.clear()
    assert (await client.get(PULSE)).status_code == 404


@pytest.mark.parametrize("env", ["local", "staging", "production"])
def test_unset_the_flag_is_on_at_the_stands_and_off_in_production(
    env: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("PLATFORM_ANALYTICS", raising=False)
    key = "test-only-server-key-0123456789abcdef"
    assert Settings(env=env, secret_key=key).platform_analytics_enabled is (env != "production")
    assert Settings(env=env, secret_key=key, platform_analytics=True).platform_analytics_enabled
    assert not Settings(
        env=env, secret_key=key, platform_analytics=False
    ).platform_analytics_enabled


# --- The counters in the database ------------------------------------------------------


async def test_a_workspace_neither_reads_nor_writes_the_counters(
    owner_engine: AsyncEngine, sessionmaker: async_sessionmaker[AsyncSession], make_user: MakeUser
):
    """Even a query the API never sends: only the system scope reads them, nobody writes."""
    anna = await make_user(ANNA)
    await count_on(owner_engine, anna, date(2026, 12, 1))
    write = (
        "INSERT INTO workspace_activity_days (tenant_id, day, action, role) "
        "VALUES (:t, '2026-12-02', 'contacts.created', 'specialist')"
    )
    async with sessionmaker() as session:
        scope_to_tenant(session, anna)
        assert (await session.scalars(select(WorkspaceActivityDay.day))).all() == []
        assert (await session.execute(text("DELETE FROM workspace_activity_days"))).rowcount == 0
        with pytest.raises(DBAPIError, match="permission denied"):
            await session.execute(text(write), {"t": anna})
    async with sessionmaker() as session:
        scope_to_tenant(session, anna, employee_id=uuid.uuid4())
        assert (await session.scalars(select(WorkspaceActivityDay.day))).all() == []
    async with sessionmaker() as session:
        scope_to_system(session)
        assert (await session.scalars(select(WorkspaceActivityDay.day))).all() == [
            date(2026, 12, 1)
        ]
        with pytest.raises(DBAPIError, match="permission denied"):
            await session.execute(text(write), {"t": anna})


async def test_creating_a_client_makes_a_work_day_and_signing_in_does_not(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    anna = await make_user(ANNA)
    await make_user(ADMIN, role="admin")
    await as_user(client, ANNA)
    await as_admin(client)
    assert row(await pulse(client), anna)["work_days_7"] == 0
    assert [(a, r) for _, a, _, r, _ in await counters(owner_engine, anna)] == [
        ("auth.login", "specialist")
    ]

    await as_user(client, ANNA)
    await new_contact(client)
    await as_admin(client)
    mine = row(await pulse(client), anna)
    assert (mine["work_days_7"], mine["work_days_28"], mine["working"]) == (1, 1, False)
    assert ("contacts.created", "contact", "specialist", 1) in [
        (a, k, r, n) for _, a, k, r, n in await counters(owner_engine, anna)
    ]


async def test_employees_are_summed_under_one_role(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    anna = await make_user(ANNA)
    for email in ("olga@example.com", "ivan@example.com"):
        await make_user(email, role="employee", tenant_id=anna)
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("UPDATE users SET modules = '{clients}' WHERE email = :e"), {"e": email}
            )
        await as_user(client, email)
        await new_contact(client)
    created = [
        (r, n) for _, a, _, r, n in await counters(owner_engine, anna) if a == "contacts.created"
    ]
    assert created == [("employee", 2)]


async def test_the_admins_actions_and_failed_logins_are_not_counted(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    anna = await make_user(ANNA)
    await make_user(ADMIN, role="admin")
    wrong = await client.post("/api/auth/login", json={"email": ANNA, "password": "wrong-one-1"})
    assert wrong.status_code == 401
    await as_admin(client)
    renamed = await client.patch(f"/api/admin/specialists/{anna}", json={"name": "Визы"})
    assert renamed.status_code == 200
    async with owner_engine.connect() as conn:
        logged = await conn.scalar(
            text("SELECT count(*) FROM audit_events WHERE tenant_id = :t"), {"t": anna}
        )
    assert logged == 2  # the failed login and the admin's change are in the log...
    assert await counters(owner_engine, anna) == []  # ...and in no counter


async def test_the_day_is_the_workspaces_own(make_user: MakeUser, owner_engine: AsyncEngine):
    """22:30 UTC is already the next day in Minsk, still the same day in Warsaw."""
    anna = await make_user(ANNA)
    late = datetime(2026, 12, 10, 22, 30, tzinfo=UTC)
    insert = text(
        "INSERT INTO audit_events (occurred_at, tenant_id, actor_id, action, target_type) "
        "SELECT :at, :t, id, :a, 'contact' FROM users WHERE email = :e"
    )
    async with owner_engine.begin() as conn:
        await conn.execute(insert, {"at": late, "t": anna, "a": "contacts.created", "e": ANNA})
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE tenants SET timezone = 'Europe/Warsaw' WHERE id = :t"), {"t": anna}
        )
        await conn.execute(insert, {"at": late, "t": anna, "a": "contacts.updated", "e": ANNA})
    assert [(d, a) for d, a, *_ in await counters(owner_engine, anna)] == [
        (date(2026, 12, 11), "contacts.created"),
        (date(2026, 12, 10), "contacts.updated"),
    ]


# --- The pulse -------------------------------------------------------------------------


@pytest.mark.parametrize(("ago", "week", "working"), [(7, 1, False), (6, 2, True)])
async def test_a_workspace_works_with_two_work_days_of_the_last_seven(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    ago: int,
    week: int,
    working: bool,
):
    anna = await make_user(ANNA)
    await make_user(ADMIN, role="admin")
    today = workspace_today()
    await count_on(owner_engine, anna, today)
    await count_on(owner_engine, anna, today - timedelta(days=ago))
    # Signing in and looking do not make a work day.
    await count_on(owner_engine, anna, today - timedelta(days=2), "auth.login")
    await count_on(owner_engine, anna, today - timedelta(days=3), "contacts.viewed")
    await as_admin(client)
    body = await pulse(client)
    mine = row(body, anna)
    assert (mine["work_days_7"], mine["work_days_28"], mine["working"]) == (week, 2, working)
    assert body["totals"]["working"] == (1 if working else 0)


async def test_the_pulse_carries_no_client_data(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    anna = await make_user(ANNA)
    await make_user(ADMIN, role="admin")
    await rename(owner_engine, anna, "Визовый кабинет")
    await as_user(client, ANNA)
    contact = await new_contact(
        client, last_name="Ковальчук", phone="+375291234567", email="marina.k@example.org"
    )
    codes = {c["code"]: c["id"] for c in (await client.get("/api/reference/countries")).json()}
    case = await client.post(
        f"{CONTACTS}/{contact['id']}/cases",
        json={
            "destination_id": codes["PL"],
            "submission_country_id": codes["BY"],
            "applicants": [{"contact_id": contact["id"]}],
        },
    )
    assert case.status_code == 201, case.text
    employee = await client.post(
        "/api/employees",
        json={"full_name": "Ольга Сотрудница", "email": "olga.staff@example.org", "modules": []},
    )
    assert employee.status_code == 201, employee.text
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO contact_documents (id, tenant_id, contact_id, kind, file_name, "
                "content_type, size_bytes) VALUES (gen_random_uuid(), :t, :c, 'consent', "
                "'soglasie-kovalchuk.pdf', 'application/pdf', 1500)"
            ),
            {"t": anna, "c": contact["id"]},
        )
    await as_admin(client)
    response = await client.get(PULSE)
    assert response.status_code == 200
    mine = row(response.json(), anna)
    assert mine["name"] == "Визовый кабинет"
    assert (mine["clients"], mine["clients_new"], mine["cases"], mine["cases_new"]) == (
        "<5",
        "<5",
        "<5",
        "<5",
    )
    assert (mine["employees"], mine["file_bytes"]) == (1, 1500)
    body = response.text
    for secret in (
        "Ковальчук",
        "Анна",
        "375291234567",
        "marina.k",
        "soglasie",
        "Ольга",
        "olga.staff",
        contact["id"],
        case.json()[0]["id"],
        employee.json()["employee"]["id"],
        "@",  # no email of anybody, the specialist's included
    ):
        assert secret not in body, secret


async def test_counts_of_five_and_more_are_shown_as_they_are(
    client: AsyncClient, make_user: MakeUser
):
    anna = await make_user(ANNA)
    await make_user(ADMIN, role="admin")
    await as_user(client, ANNA)
    for n in range(5):
        await new_contact(client, last_name=f"Клиент{n}")
    await as_admin(client)
    mine = row(await pulse(client), anna)
    assert (mine["clients"], mine["clients_new"], mine["cases"], mine["employees"]) == (5, 5, 0, 0)


async def test_the_totals_count_trials_payers_and_the_overdue_but_not_the_blocked(
    client: AsyncClient, make_user: MakeUser
):
    await make_user(ADMIN, role="admin")
    trial, overdue, paying, blocked, none = [
        await make_user(f"{n}@example.com") for n in ("t", "o", "p", "b", "n")
    ]
    await as_admin(client)
    tariff = await client.post(
        "/api/admin/tariffs", json={"name": "Старт", "price": "25", "currency": "EUR"}
    )
    today = workspace_today()

    async def subscribe(tenant_id: uuid.UUID, starts: date, trial_until: date | None = None):
        body = {
            "tariff_id": tariff.json()["id"],
            "starts_on": starts.isoformat(),
            "trial_until": trial_until.isoformat() if trial_until else None,
        }
        put = await client.put(f"/api/admin/specialists/{tenant_id}/subscription", json=body)
        assert put.status_code == 200, put.text

    async def pay(tenant_id: uuid.UUID) -> None:
        paid = await client.post(
            f"/api/admin/specialists/{tenant_id}/subscription/payments",
            json={"paid_on": today.isoformat()},
        )
        assert paid.status_code == 201, paid.text

    await subscribe(trial, today - timedelta(days=5), today + timedelta(days=10))
    await subscribe(overdue, today - timedelta(days=70))
    await pay(overdue)
    await subscribe(paying, today - timedelta(days=10))
    await pay(paying)
    await subscribe(blocked, today - timedelta(days=70))
    assert (await client.post(f"/api/admin/specialists/{blocked}/block")).status_code == 200

    body = await pulse(client)
    assert body["totals"] == {
        "connected": 5,
        "new_in_30": 5,
        "working": 0,
        "trial": 1,
        "trial_ending": 1,
        "paying": 1,
        "overdue": 1,
    }
    plan = {w["tenant_id"]: w["subscription"] for w in body["workspaces"]}
    assert plan[str(trial)]["status"] == "trial"
    assert plan[str(trial)]["tariff"] == "Старт"
    assert plan[str(trial)]["trial_until"] == (today + timedelta(days=10)).isoformat()
    assert plan[str(overdue)]["status"] == "overdue"
    assert plan[str(none)]["status"] == "none"
    assert row(body, blocked)["is_active"] is False
