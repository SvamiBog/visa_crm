"""Document checklists (backlog 2.2): the shared list kept by the admin and a specialist's
own items on top of it."""

import uuid

from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.db import scope_to_tenant
from app.models import OwnChecklistItem
from tests.support.helpers import MakeUser, login
from tests.test_package import open_case, package


async def turn_on(owner_engine: AsyncEngine, tenant_id: uuid.UUID | None) -> None:
    """Stage 2 modules are not in a new workspace by default: the admin turns them on."""
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE tenants SET modules = array_append(modules, 'package_check') WHERE id = :t"
            ),
            {"t": tenant_id},
        )


async def as_specialist(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, email="anna@example.com"
) -> uuid.UUID | None:
    client.cookies.clear()
    tenant_id = await make_user(email)
    await turn_on(owner_engine, tenant_id)
    await login(client, email)
    return tenant_id


async def as_admin(client: AsyncClient, make_user: MakeUser) -> None:
    client.cookies.clear()
    await make_user("root@example.com", role="admin")
    await login(client, "root@example.com")


async def countries(client: AsyncClient) -> dict[str, str]:
    response = await client.get("/api/reference/countries")
    if response.status_code == 403:
        response = await client.get("/api/admin/reference/countries")
    return {c["code"]: c["id"] for c in response.json()}


async def add(client: AsyncClient, base: str, country: str, **fields) -> dict:
    response = await client.post(f"{base}/{country}/items", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


async def test_admin_keeps_the_shared_checklist(client: AsyncClient, make_user: MakeUser):
    await as_admin(client, make_user)
    codes = await countries(client)
    base = "/api/admin/checklists"
    form = await add(client, base, codes["PL"], name="  Анкета  ")
    assert (form["name"], form["required"], form["purposes"]) == ("Анкета", True, [])
    work = await add(
        client,
        base,
        codes["PL"],
        name="Справка с места работы",
        note="Должность, стаж, зарплата; на бланке",
        required=False,
        max_age_days=30,
        purposes=["visit", "tourism", "visit"],
    )
    assert work["purposes"] == ["tourism", "visit"] and work["max_age_days"] == 30
    permit = await add(
        client, base, codes["PL"], name="Вид на жительство", submission_id=codes["TR"]
    )
    assert [i["sort_order"] for i in (form, work, permit)] == [0, 1, 2]

    changed = await client.patch(
        f"{base}/items/{work['id']}", json={"max_age_days": None, "note": " ", "is_active": False}
    )
    assert changed.status_code == 200, changed.text
    assert (changed.json()["max_age_days"], changed.json()["note"]) == (None, None)

    order = [permit["id"], form["id"], work["id"]]
    reordered = await client.put(f"{base}/{codes['PL']}/order", json={"ids": order})
    assert [i["id"] for i in reordered.json()] == order
    listed = (await client.get(f"{base}/{codes['PL']}")).json()
    assert [i["id"] for i in listed] == order  # switched-off items stay in the admin's list
    # Every item of the list, each once.
    for ids in (order[:2], [*order, order[0]]):
        wrong = await client.put(f"{base}/{codes['PL']}/order", json={"ids": ids})
        assert wrong.status_code == 422 and wrong.json()["detail"] == "order_mismatch"

    counts = (await client.get(base)).json()
    assert counts == [{"country_id": codes["PL"], "count": 2}]

    # Platform-level events, with the item's name only.
    events = (await client.get("/api/admin/audit")).json()["events"]
    created = [e for e in events if e["action"] == "reference.created"]
    assert {e["target_type"] for e in created} == {"checklist_item"}
    assert {e["details"]["name"] for e in created} == {
        "Анкета",
        "Справка с места работы",
        "Вид на жительство",
    }


async def test_items_are_checked(client: AsyncClient, make_user: MakeUser):
    await as_admin(client, make_user)
    codes = await countries(client)
    base = "/api/admin/checklists"
    for body in (
        {"name": ""},
        {"name": "Выписка", "max_age_days": 0},
        {"name": "Выписка", "max_age_days": 366},
        {"name": "Выписка", "purposes": ["holiday"]},
        {"name": "x" * 201},
    ):
        response = await client.post(f"{base}/{codes['PL']}/items", json=body)
        assert response.status_code == 422, body
    unknown = str(uuid.uuid4())
    assert (
        await client.post(f"{base}/{unknown}/items", json={"name": "Анкета"})
    ).status_code == 404
    response = await client.post(
        f"{base}/{codes['PL']}/items", json={"name": "Анкета", "submission_id": unknown}
    )
    assert response.status_code == 404


async def test_specialist_adds_own_items_on_top_of_the_shared(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await as_admin(client, make_user)
    codes = await countries(client)
    base = "/api/admin/checklists"
    await add(client, base, codes["PL"], name="Анкета")
    off = await add(client, base, codes["PL"], name="Старая справка")
    await client.patch(f"{base}/items/{off['id']}", json={"is_active": False})

    await as_specialist(client, make_user, owner_engine)
    own = await add(client, "/api/checklists", codes["PL"], name="Фото 3,5×4,5", max_age_days=180)
    second = await add(client, "/api/checklists", codes["PL"], name="Копии всех страниц")
    checklist = (await client.get(f"/api/checklists/{codes['PL']}")).json()
    # The shared items in use, then the specialist's own.
    assert [i["name"] for i in checklist["shared"]] == ["Анкета"]
    assert [i["name"] for i in checklist["own"]] == ["Фото 3,5×4,5", "Копии всех страниц"]

    switched = await client.patch(f"/api/checklists/items/{own['id']}", json={"is_active": False})
    assert switched.status_code == 200 and switched.json()["is_active"] is False
    order = [second["id"], own["id"]]
    assert (
        await client.put(f"/api/checklists/{codes['PL']}/order", json={"ids": order})
    ).status_code == 200
    checklist = (await client.get(f"/api/checklists/{codes['PL']}")).json()
    assert [i["id"] for i in checklist["own"]] == order

    counts = (await client.get("/api/checklists")).json()
    # «Анкета» and the copies; her own in use among them: the copies.
    assert counts == [{"country_id": codes["PL"], "count": 2, "own": 1}]

    # A specialist does not change the shared list.
    shared_id = checklist["shared"][0]["id"]
    assert (
        await client.patch(f"/api/checklists/items/{shared_id}", json={"name": "X"})
    ).status_code == 404
    assert (await client.get("/api/admin/checklists")).status_code == 403

    # Her own items go to her workspace's log.
    events = (await client.get("/api/audit")).json()["events"]
    assert {e["action"] for e in events} >= {"reference.created", "reference.updated"}
    assert all(e["details"].get("name") != "Анкета" for e in events)


async def test_checklist_for_a_case_like_this(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await as_admin(client, make_user)
    codes = await countries(client)
    base = "/api/admin/checklists"
    await add(client, base, codes["PL"], name="Анкета")
    await add(client, base, codes["PL"], name="Приглашение", purposes=["visit"])
    await add(client, base, codes["PL"], name="ВНЖ Турции", submission_id=codes["TR"])

    await as_specialist(client, make_user, owner_engine)
    guest = await client.post(
        "/api/dictionaries/purposes", json={"name": "Гостевая", "kind": "visit"}
    )
    other = await client.post("/api/dictionaries/purposes", json={"name": "Шопинг"})
    assert guest.status_code == 201 and other.json()["kind"] is None
    await add(client, "/api/checklists", codes["PL"], name="Билеты", submission_id=codes["BY"])

    async def names(**params: str) -> list[str]:
        response = await client.get(f"/api/checklists/{codes['PL']}", params=params)
        assert response.status_code == 200, response.text
        return [i["name"] for part in ("shared", "own") for i in response.json()[part]]

    assert await names() == ["Анкета", "Приглашение", "ВНЖ Турции", "Билеты"]
    assert await names(submission=codes["BY"]) == ["Анкета", "Приглашение", "Билеты"]
    assert await names(submission=codes["TR"], purpose=guest.json()["id"]) == [
        "Анкета",
        "Приглашение",
        "ВНЖ Турции",
    ]
    # A purpose without a kind gets the items for any purpose only.
    assert await names(submission=codes["BY"], purpose=other.json()["id"]) == ["Анкета", "Билеты"]
    missing = await client.get(
        f"/api/checklists/{codes['PL']}", params={"purpose": str(uuid.uuid4())}
    )
    assert missing.status_code == 404


async def test_own_items_are_seen_in_their_workspace_only(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
):
    anna = await as_specialist(client, make_user, owner_engine)
    codes = await countries(client)
    item = await add(client, "/api/checklists", codes["DE"], name="Страховка")

    vera = await as_specialist(client, make_user, owner_engine, "vera@example.com")
    checklist = (await client.get(f"/api/checklists/{codes['DE']}")).json()
    assert checklist == {"shared": [], "own": []}
    assert (await client.get("/api/checklists")).json() == []
    stolen = await client.patch(f"/api/checklists/items/{item['id']}", json={"name": "Моё"})
    assert stolen.status_code == 404

    async with sessionmaker() as session:
        scope_to_tenant(session, vera)
        assert (await session.scalars(select(OwnChecklistItem))).all() == []
    async with sessionmaker() as session:
        scope_to_tenant(session, anna)
        assert [i.name for i in await session.scalars(select(OwnChecklistItem))] == ["Страховка"]


async def test_checklists_need_their_module(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await make_user("vera@example.com")
    await login(client, "vera@example.com")
    denied = await client.get("/api/checklists")
    assert denied.status_code == 403 and denied.json()["detail"] == "module_disabled"

    # An employee with the module reads the lists; only the specialist changes them.
    await turn_on(owner_engine, tenant_id)
    client.cookies.clear()
    await make_user("olga@example.com", "employee", tenant_id=tenant_id)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET modules = '{package_check}' WHERE email = 'olga@example.com'")
        )
    await login(client, "olga@example.com")
    codes = await countries(client)
    assert (await client.get(f"/api/checklists/{codes['PL']}")).status_code == 200
    response = await client.post(f"/api/checklists/{codes['PL']}/items", json={"name": "Анкета"})
    assert response.status_code == 403


# --- Filling the own list fast (backlog 2.18) ----------------------------------------


async def own_items(client: AsyncClient, country: str) -> list[dict]:
    response = await client.get(f"/api/checklists/{country}")
    assert response.status_code == 200, response.text
    return response.json()["own"]


async def paste(client: AsyncClient, country: str, text: str, **body):
    return await client.post(f"/api/checklists/{country}/paste", json={"text": text, **body})


async def copy(client: AsyncClient, country: str, source: str, **body):
    return await client.post(f"/api/checklists/{country}/copy", json={"source_id": source, **body})


async def test_a_pasted_list_is_previewed_then_added_at_the_end_at_once(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await as_specialist(client, make_user, owner_engine)
    codes = await countries(client)
    pl = codes["PL"]
    form = await add(client, "/api/checklists", pl, name="Анкета", purposes=["visit"])
    old = await add(client, "/api/checklists", pl, name="Старая справка")
    await client.patch(f"/api/checklists/items/{old['id']}", json={"is_active": False})
    text = "1. анкета\r\n- Фото 3,5×4,5\n\n• Паспорт\n2) фото  3,5×4,5\nСТАРАЯ СПРАВКА\n"

    preview = await paste(client, pl, text, purposes=["business"], preview=True)
    assert preview.status_code == 200, preview.text
    assert preview.json() == {
        "new": ["Фото 3,5×4,5", "Паспорт"],
        "existing": ["Анкета", "Старая справка"],
        "widened": ["Анкета"],
        "repeated": 1,
        "room": 198,
        "added": [],
    }
    assert [i["name"] for i in await own_items(client, pl)] == ["Анкета", "Старая справка"]
    assert (await own_items(client, pl))[0]["purposes"] == ["visit"]  # a preview saves nothing

    saved = await paste(client, pl, text, purposes=["business"])
    assert saved.status_code == 200, saved.text
    added = saved.json()["added"]
    assert [i["name"] for i in added] == ["Фото 3,5×4,5", "Паспорт"]
    for item in added:
        assert (item["required"], item["max_age_days"], item["note"]) == (True, None, None)
        assert (item["submission_id"], item["purposes"], item["is_active"]) == (
            None,
            ["business"],
            True,
        )
    listed = await own_items(client, pl)
    assert [i["name"] for i in listed] == ["Анкета", "Старая справка", "Фото 3,5×4,5", "Паспорт"]
    assert [i["sort_order"] for i in listed] == [0, 1, 2, 3]
    assert listed[0]["purposes"] == ["visit", "business"]  # the missing purpose is added
    assert listed[1]["is_active"] is False  # a switched-off item stays off

    # One record for each item added and each item widened, by its id.
    events = (await client.get("/api/audit")).json()["events"]
    pasted = [e for e in events if e["details"].get("via") == "paste"]
    created = {e["target_id"] for e in pasted if e["action"] == "reference.created"}
    updated = {e["target_id"] for e in pasted if e["action"] == "reference.updated"}
    assert created == {i["id"] for i in added}
    assert updated == {form["id"]}
    assert {e["target_type"] for e in pasted} == {"checklist_item"}

    # Pasted again, nothing is new and the list stays as it is.
    again = await paste(client, pl, text, purposes=["business"])
    assert again.json()["new"] == [] and again.json()["widened"] == []
    assert len(await own_items(client, pl)) == 4


async def test_a_paste_that_cannot_be_saved_adds_nothing(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await as_specialist(client, make_user, owner_engine)
    pl = (await countries(client))["PL"]

    long = await paste(client, pl, "Анкета\n\n- " + "Ж" * 201 + "\nФото\n" + "Я" * 300)
    assert long.status_code == 422
    assert long.json() == {"detail": "line_too_long", "lines": [3, 5]}
    for preview in (True, False):
        empty = await paste(client, pl, "\n  \n- \n1.", preview=preview)
        assert empty.status_code == 422 and empty.json()["detail"] == "list_empty"
    for body in ({"purposes": ["holiday"]}, {"text": "x" * 50_001}):
        response = await client.post(f"/api/checklists/{pl}/paste", json={"text": "Анкета", **body})
        assert response.status_code == 422, body
    assert await own_items(client, pl) == []

    # A list of a country holds 200 items: what does not fit is refused as a whole.
    full = await paste(client, pl, "\n".join(f"Документ {n}" for n in range(198)))
    assert full.status_code == 200 and len(full.json()["added"]) == 198
    more = "Анкета\nФото\nдокумент 5\nПаспорт"
    preview = await paste(client, pl, more, preview=True)
    assert preview.status_code == 200
    assert (preview.json()["new"], preview.json()["room"]) == (["Анкета", "Фото", "Паспорт"], 2)
    refused = await paste(client, pl, more)
    assert refused.status_code == 422
    assert refused.json() == {"detail": "too_many_to_add", "room": 2}
    assert len(await own_items(client, pl)) == 198
    assert (await paste(client, pl, "Анкета\nдокумент 7")).status_code == 200

    unknown = await paste(client, str(uuid.uuid4()), "Анкета")
    assert unknown.status_code == 404


async def test_own_items_of_another_country_are_copied_with_all_their_fields(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await as_admin(client, make_user)
    codes = await countries(client)
    pl, de = codes["PL"], codes["DE"]
    await add(client, "/api/admin/checklists", de, name="Общая анкета Германии")

    await as_specialist(client, make_user, owner_engine)
    bank = await add(
        client,
        "/api/checklists",
        de,
        name="Выписка со счёта",
        required=False,
        max_age_days=30,
        purposes=["tourism", "visit"],
        submission_id=codes["TR"],
        note="За 3 месяца, с печатью",
    )
    await add(client, "/api/checklists", de, name="Фото")
    off = await add(client, "/api/checklists", de, name="Старая справка")
    await client.patch(f"/api/checklists/items/{off['id']}", json={"is_active": False})
    await add(client, "/api/checklists", de, name="Страховка")
    await add(client, "/api/checklists", pl, name="ФОТО", purposes=["work"])

    counts = {c["country_id"]: c for c in (await client.get("/api/checklists")).json()}
    assert (counts[de]["count"], counts[de]["own"]) == (4, 3)  # her items in use and the shared

    preview = await copy(client, pl, de, preview=True)
    assert preview.status_code == 200, preview.text
    assert preview.json() == {
        "new": ["Выписка со счёта", "Страховка"],
        "existing": ["ФОТО"],
        "widened": [],
        "repeated": 0,
        "room": 199,
        "added": [],
    }
    assert len(await own_items(client, pl)) == 1

    saved = await copy(client, pl, de)
    assert saved.status_code == 200, saved.text
    listed = await own_items(client, pl)
    assert [i["name"] for i in listed] == ["ФОТО", "Выписка со счёта", "Страховка"]
    assert listed[0]["purposes"] == ["work"]  # a copy does not change her items
    copied = listed[1]
    for field in ("required", "max_age_days", "purposes", "submission_id", "note"):
        assert copied[field] == bank[field], field
    assert copied["id"] != bank["id"] and copied["country_id"] == pl
    # The source stays as it was; the shared list is not copied.
    assert [(i["name"], i["is_active"]) for i in await own_items(client, de)] == [
        ("Выписка со счёта", True),
        ("Фото", True),
        ("Старая справка", False),
        ("Страховка", True),
    ]
    events = (await client.get("/api/audit")).json()["events"]
    created = {
        e["target_id"]
        for e in events
        if e["action"] == "reference.created" and e["details"].get("via") == "copy"
    }
    assert created == {i["id"] for i in saved.json()["added"]}

    same = await copy(client, pl, pl, preview=True)
    assert same.status_code == 422 and same.json()["detail"] == "copy_into_itself"
    nothing = await copy(client, pl, codes["FR"], preview=True)
    assert nothing.status_code == 422 and nothing.json()["detail"] == "nothing_to_copy"
    assert (await copy(client, pl, str(uuid.uuid4()))).status_code == 404
    assert (await copy(client, str(uuid.uuid4()), de)).status_code == 404


async def test_a_copy_that_does_not_fit_adds_nothing(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await as_specialist(client, make_user, owner_engine)
    codes = await countries(client)
    await paste(client, codes["DE"], "Анкета\nФото\nПаспорт")
    await paste(client, codes["PL"], "\n".join(f"Документ {n}" for n in range(199)))
    refused = await copy(client, codes["PL"], codes["DE"])
    assert refused.status_code == 422
    assert refused.json() == {"detail": "too_many_to_add", "room": 1}
    assert len(await own_items(client, codes["PL"])) == 199


async def test_a_pasted_item_reaches_the_package_of_a_case_like_it(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await as_specialist(client, make_user, owner_engine)
    pl = (await countries(client))["PL"]
    guest = await client.post(
        "/api/dictionaries/purposes", json={"name": "Гостевая", "kind": "visit"}
    )
    trip = await client.post(
        "/api/dictionaries/purposes", json={"name": "Отдых", "kind": "tourism"}
    )
    await paste(client, pl, "- Анкета\n- Фото")
    await paste(client, pl, "Приглашение", purposes=["visit"])

    visit = await package(client, await open_case(client, purpose_id=guest.json()["id"]))
    assert [i["name"] for i in visit["items"]] == ["Анкета", "Фото", "Приглашение"]
    tour = await package(client, await open_case(client, purpose_id=trip.json()["id"]))
    assert [i["name"] for i in tour["items"]] == ["Анкета", "Фото"]


async def test_another_workspace_is_no_source_and_no_repeat(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await as_specialist(client, make_user, owner_engine)
    codes = await countries(client)
    await paste(client, codes["DE"], "Страховка\nФото")
    await paste(client, codes["PL"], "Анкета")

    await as_specialist(client, make_user, owner_engine, "vera@example.com")
    assert (await client.get("/api/checklists")).json() == []
    for preview in (True, False):
        stolen = await copy(client, codes["PL"], codes["DE"], preview=preview)
        assert stolen.status_code == 422 and stolen.json()["detail"] == "nothing_to_copy"
    # Anna's «Анкета» is not in Vera's list, so it is new to her.
    mine = await paste(client, codes["PL"], "Анкета", preview=True)
    assert (mine.json()["new"], mine.json()["existing"], mine.json()["room"]) == (
        ["Анкета"],
        [],
        200,
    )
    assert await own_items(client, codes["PL"]) == []


async def test_only_the_specialist_fills_her_list_with_the_module(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await make_user("vera@example.com")
    await login(client, "vera@example.com")
    codes = await countries(client)
    for response in (
        await paste(client, codes["PL"], "Анкета", preview=True),
        await copy(client, codes["PL"], codes["DE"], preview=True),
    ):
        assert response.status_code == 403 and response.json()["detail"] == "module_disabled"

    await turn_on(owner_engine, tenant_id)
    client.cookies.clear()
    await make_user("olga@example.com", "employee", tenant_id=tenant_id)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET modules = '{package_check}' WHERE email = 'olga@example.com'")
        )
    await login(client, "olga@example.com")
    for response in (
        await paste(client, codes["PL"], "Анкета"),
        await copy(client, codes["PL"], codes["DE"]),
        await paste(client, codes["PL"], "Анкета", preview=True),
    ):
        assert response.status_code == 403
    assert await own_items(client, codes["PL"]) == []
