"""The path of a new specialist on the admin's overview (backlog 3.9.2): eight steps with
the day each was done, from what the workspace has and from the daily counters (3.9.1).
Only the admin reads it, behind PLATFORM_ANALYTICS, and it carries no figure of her work
but days, step numbers and days of waiting."""

import uuid
from datetime import date, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.support.helpers import PASSWORD, MakeUser, login, workspace_today

ADMIN = "root@example.com"
ANNA = "anna@example.com"
NEW_PASSWORD = "a-new-password-of-anna"
ONBOARDING = "/api/admin/overview/onboarding"
STEPS = [
    "created",
    "password",
    "settings",
    "directions",
    "clients",
    "first_case",
    "first_payment",
    "second_week",
]


async def as_admin(client: AsyncClient) -> None:
    client.cookies.clear()
    assert (await login(client, ADMIN)).status_code == 200


async def as_anna(client: AsyncClient, password: str = NEW_PASSWORD) -> None:
    client.cookies.clear()
    assert (await login(client, ANNA, password)).status_code == 200


async def onboarding(client: AsyncClient) -> dict:
    """As the admin; the client is left signed in as the admin."""
    await as_admin(client)
    response = await client.get(ONBOARDING)
    assert response.status_code == 200, response.text
    return response.json()


def journey(body: dict, tenant_id: uuid.UUID) -> dict | None:
    return next((w for w in body["new"] if w["tenant_id"] == str(tenant_id)), None)


def done(body: dict, tenant_id: uuid.UUID) -> dict[str, str | None]:
    """The steps done, with their day."""
    mine = journey(body, tenant_id)
    assert mine is not None
    return {s["key"]: s["on"] for s in mine["steps"] if s["done"]}


async def created_days_ago(owner_engine: AsyncEngine, tenant_id: uuid.UUID, days: int) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE tenants SET created_at = created_at - make_interval(days => :d) "
                "WHERE id = :t"
            ),
            {"d": days, "t": tenant_id},
        )


async def count_on(
    owner_engine: AsyncEngine, tenant_id: uuid.UUID, day: date, action: str = "contacts.updated"
) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO workspace_activity_days (tenant_id, day, action, target_type, role) "
                "VALUES (:t, :d, :a, 'contact', 'specialist')"
            ),
            {"t": tenant_id, "d": day, "a": action},
        )


async def countries(client: AsyncClient) -> dict[str, str]:
    return {c["code"]: c["id"] for c in (await client.get("/api/reference/countries")).json()}


async def new_contact(client: AsyncClient) -> dict:
    response = await client.post("/api/contacts", json={"first_name": "Анна"})
    assert response.status_code == 201, response.text
    return response.json()


def _is_number(value: object) -> bool:
    """A number, or one written as a string (as money is)."""
    if isinstance(value, bool):
        return False
    if isinstance(value, str):
        return value.replace(".", "", 1).isdigit()
    return isinstance(value, int | float)


# --- Who reads it -----------------------------------------------------------------------


async def test_only_the_admin_reads_the_path(client: AsyncClient, make_user: MakeUser):
    await make_user(ANNA)
    await make_user(ADMIN, role="admin")
    assert (await client.get(ONBOARDING)).status_code == 401
    assert (await login(client, ANNA)).status_code == 200
    assert (await client.get(ONBOARDING)).status_code == 403
    await as_admin(client)
    assert (await client.get(ONBOARDING)).status_code == 200


async def test_with_the_flag_off_the_path_is_not_found(
    client: AsyncClient, make_user: MakeUser, environment
):
    await make_user(ADMIN, role="admin")
    environment(PLATFORM_ANALYTICS="false")
    await as_admin(client)
    response = await client.get(ONBOARDING)
    assert (response.status_code, response.json()["detail"]) == (404, "not_found")


# --- The eight steps --------------------------------------------------------------------


async def test_a_new_workspace_walks_the_eight_steps(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """Each step shows as done, with its day, right after she does it. The workspace was
    created ten days ago, so today is its 11th day, in its second week."""
    anna = await make_user(ANNA, must_change_password=True, directions=False)
    await make_user(ADMIN, role="admin")
    await created_days_ago(owner_engine, anna, 10)
    today = workspace_today()
    created = (today - timedelta(days=10)).isoformat()
    on = today.isoformat()

    body = await onboarding(client)
    assert done(body, anna) == {"created": created}
    mine = journey(body, anna)
    assert [s["key"] for s in mine["steps"]] == STEPS
    assert (mine["name"], mine["created_on"]) == (f"Workspace of {ANNA}", created)
    assert (mine["current"], mine["waiting_days"], mine["stuck"]) == (2, 10, True)

    # 2. Her own password instead of the temporary one.
    client.cookies.clear()
    assert (await login(client, ANNA)).status_code == 200
    changed = await client.post(
        "/api/auth/change-password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert changed.status_code in (200, 204), changed.text
    body = await onboarding(client)
    assert done(body, anna) == {"created": created, "password": on}
    assert (journey(body, anna)["current"], journey(body, anna)["waiting_days"]) == (3, 0)

    # 3. The tax rate in «Деньги».
    await as_anna(client)
    saved = await client.patch("/api/dictionaries/money", json={"tax_rate": "6"})
    assert saved.status_code == 200, saved.text
    assert done(await onboarding(client), anna)["settings"] == on

    # 4. A direction of her own.
    await as_anna(client)
    codes = await countries(client)
    direction = await client.post(
        "/api/reference/rules",
        json={
            "destination_ids": [codes["PL"]],
            "submission_id": codes["BY"],
            "booking_type": "direct_slot",
        },
    )
    assert direction.status_code == 201, direction.text
    assert done(await onboarding(client), anna)["directions"] == on

    # 5. Ten clients; nine are not enough.
    await as_anna(client)
    contacts = [await new_contact(client) for _ in range(9)]
    assert "clients" not in done(await onboarding(client), anna)
    await as_anna(client)
    contacts.append(await new_contact(client))
    assert done(await onboarding(client), anna)["clients"] == on

    # 6. The first case.
    await as_anna(client)
    case = await client.post(
        f"/api/contacts/{contacts[0]['id']}/cases",
        json={
            "destination_id": codes["PL"],
            "submission_country_id": codes["BY"],
            "applicants": [{"contact_id": contacts[0]["id"]}],
        },
    )
    assert case.status_code == 201, case.text
    assert done(await onboarding(client), anna)["first_case"] == on

    # 7. The first payment of a client.
    await as_anna(client)
    paid = await client.post(
        f"/api/cases/{case.json()[0]['id']}/payments",
        json={"paid_on": on, "amount": "100", "currency": "BYN"},
    )
    assert paid.status_code == 201, paid.text
    body = await onboarding(client)
    assert done(body, anna)["first_payment"] == on
    # Today is her only work day of the second week so far.
    assert (journey(body, anna)["current"], journey(body, anna)["stuck"]) == (8, False)

    # 8. A second work day in the second week: two days ago, its 9th day.
    await count_on(owner_engine, anna, today - timedelta(days=2))
    body = await onboarding(client)
    assert journey(body, anna) is None
    assert [w for w in body["finished"] if w["tenant_id"] == str(anna)] == [
        {
            "tenant_id": str(anna),
            "name": f"Workspace of {ANNA}",
            "created_on": created,
            "finished_on": on,
        }
    ]


async def test_seeing_and_signing_in_do_not_make_the_second_week(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    anna = await make_user(ANNA)
    await make_user(ADMIN, role="admin")
    await created_days_ago(owner_engine, anna, 10)
    today = workspace_today()
    await count_on(owner_engine, anna, today - timedelta(days=1), "auth.login")
    await count_on(owner_engine, anna, today - timedelta(days=2), "contacts.viewed")
    await count_on(owner_engine, anna, today - timedelta(days=3))  # a work day, its 8th
    # Before the second week: its 7th day.
    await count_on(owner_engine, anna, today - timedelta(days=4))
    assert "second_week" not in done(await onboarding(client), anna)

    await count_on(owner_engine, anna, today)
    assert done(await onboarding(client), anna)["second_week"] == today.isoformat()


async def test_a_client_added_in_the_second_week_makes_a_work_day_of_it(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """The second week of a workspace older than the counters: its clients, cases and
    payments tell its work days too."""
    anna = await make_user(ANNA)
    await make_user(ADMIN, role="admin")
    await created_days_ago(owner_engine, anna, 12)
    today = workspace_today()
    await as_anna(client, PASSWORD)
    added = [await new_contact(client) for _ in range(2)]
    async with owner_engine.begin() as conn:
        # Added on its 10th and 9th days, before the counters began: none of them counted.
        await conn.execute(
            text("DELETE FROM workspace_activity_days WHERE tenant_id = :t"), {"t": anna}
        )
        for contact, days in zip(added, (3, 4), strict=True):
            await conn.execute(
                text(
                    "UPDATE contacts SET created_at = now() - make_interval(days => :d) "
                    "WHERE id = :id"
                ),
                {"d": days, "id": contact["id"]},
            )
    assert (
        done(await onboarding(client), anna)["second_week"]
        == (today - timedelta(days=3)).isoformat()
    )


async def test_no_step_is_done_before_the_workspace_was_created(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """An imported case keeps the day it was opened, long before the workspace."""
    anna = await make_user(ANNA)
    await make_user(ADMIN, role="admin")
    await as_anna(client, PASSWORD)
    contact = await new_contact(client)
    codes = await countries(client)
    case = await client.post(
        f"/api/contacts/{contact['id']}/cases",
        json={
            "destination_id": codes["PL"],
            "submission_country_id": codes["BY"],
            "applicants": [{"contact_id": contact["id"]}],
        },
    )
    assert case.status_code == 201, case.text
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE visa_cases SET created_at = now() - interval '400 days' "
                "WHERE tenant_id = :t"
            ),
            {"t": anna},
        )
    assert done(await onboarding(client), anna)["first_case"] == workspace_today().isoformat()


# --- Who is new, and what the answer carries -------------------------------------------


@pytest.mark.parametrize(("age", "new"), [(59, True), (60, False)])
async def test_a_workspace_is_new_for_sixty_days(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, age: int, new: bool
):
    anna = await make_user(ANNA)
    await make_user(ADMIN, role="admin")
    await created_days_ago(owner_engine, anna, age)
    body = await onboarding(client)
    assert (journey(body, anna) is not None) is new
    assert body["finished"] == []


async def test_the_path_carries_no_figure_but_days_steps_and_waiting(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    anna = await make_user(ANNA)
    await make_user(ADMIN, role="admin")
    await created_days_ago(owner_engine, anna, 5)
    await as_anna(client, PASSWORD)
    for _ in range(12):
        await new_contact(client)
    body = await onboarding(client)

    numbers: list[tuple[str, object]] = []

    def walk(value: object, key: str = "") -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, k)
        elif isinstance(value, list):
            for v in value:
                walk(v, key)
        elif _is_number(value):
            numbers.append((key, value))

    walk(body)
    assert numbers  # the step she is on and how long she waits
    assert {key for key, _ in numbers} <= {"current", "waiting_days"}
