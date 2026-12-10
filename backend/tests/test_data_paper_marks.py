"""«Договор не требуется» and «Согласие не требуется» in the VisaCRM data format (backlog
1.15.21, docs/data-format.md): the export carries a client's marks, in the XLSX file and in
the JSON one, so a workspace moved or loaded back after «Удалить все данные» keeps them and
the «Договор не подписан» reminders do not come back. A row of an export is a snapshot: «да»
sets a mark, «нет» or an empty cell takes it off, and a file without the columns leaves them
alone. A file from the AI only sets a mark, never takes one off. The cards before the import
show a mark the file sets."""

import uuid
from datetime import timedelta

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.support.helpers import MakeUser, login, uploaded
from tests.test_data_export import edit, exported, load_back, opened, saved, table
from tests.test_data_export_json import exported_json, nothing_changed
from tests.test_data_export_json import load_back as load_back_json
from tests.test_data_import import CLIENTS, _about, _minsk_now, body, rows, run
from tests.test_import_review import card, check, ok, section, values

HEADERS = ("Договор не требуется", "Согласие не требуется")
# Anna has both marks, Olga only the contract one, Igor none.
MARKED = {"Анна": (True, True), "Игорь": (False, False), "Ольга": (True, False)}


async def marks(engine: AsyncEngine, tenant: uuid.UUID) -> dict[str, tuple[bool, bool]]:
    """Each client's marks by the first name: (contract, consent)."""
    found = await rows(
        engine,
        "SELECT first_name, contract_not_required, consent_not_required FROM contacts "
        "WHERE tenant_id = :t",
        t=tenant,
    )
    return {c["first_name"]: (c["contract_not_required"], c["consent_not_required"]) for c in found}


async def ids(engine: AsyncEngine, tenant: uuid.UUID) -> dict[str, str]:
    found = await rows(
        engine, "SELECT first_name, id::text AS id FROM contacts WHERE tenant_id = :t", t=tenant
    )
    return {c["first_name"]: c["id"] for c in found}


async def marked_workspace(
    client: AsyncClient, make_user: MakeUser, engine: AsyncEngine
) -> tuple[uuid.UUID, dict[str, str]]:
    """A specialist's three clients, marked as MARKED in their cards."""
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    await run(client, {"Клиенты": CLIENTS})
    found = await ids(engine, tenant)
    marked = {"contract_not_required": True, "consent_not_required": True}
    await ok(await client.patch(f"/api/contacts/{found['Анна']}", json=marked))
    await ok(
        await client.patch(f"/api/contacts/{found['Ольга']}", json={"contract_not_required": True})
    )
    assert await marks(engine, tenant) == MARKED
    return tenant, found


async def other_workspace(client: AsyncClient, make_user: MakeUser) -> uuid.UUID:
    client.cookies.clear()
    tenant = await make_user("other@example.com")
    await login(client, "other@example.com")
    return tenant


async def test_the_xlsx_export_carries_the_marks_into_an_empty_workspace(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant, _ = await marked_workspace(client, make_user, owner_engine)
    content = (await exported(client)).content
    book = opened(content)

    # Right after the contract's date; «да» on a marked card, an empty cell otherwise.
    headers = [cell.value for cell in book["Клиенты"][1]]
    after = headers.index("Дата договора") + 1
    assert tuple(headers[after : after + 2]) == HEADERS
    shown = {row["Имя"]: tuple(row[h] for h in HEADERS) for row in table(book, "Клиенты")}
    assert shown == {"Анна": ("да", "да"), "Игорь": (None, None), "Ольга": ("да", None)}

    # Loaded back as it is: nothing changes.
    report = await load_back(client, content)
    assert report["skipped"] == [], report["skipped"]
    assert (report["created"], report["updated"]) == ({}, {})

    # Loaded into an empty workspace: the same marks. Its rows are not snapshots there, so
    # a mark taken off in the file is not on the new card, and the first workspace keeps it.
    found = await ids(owner_engine, tenant)
    edit(book, "Клиенты", found["Анна"], "Договор не требуется", None)
    other = await other_workspace(client, make_user)
    report = await load_back(client, saved(book))
    assert report["created"]["contacts"] == 3
    assert await marks(owner_engine, other) == {**MARKED, "Анна": (False, True)}
    assert await marks(owner_engine, tenant) == MARKED


async def test_the_json_export_carries_the_marks_into_an_empty_workspace(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await marked_workspace(client, make_user, owner_engine)
    data = await exported_json(client)

    # true on a marked card; no field on the others.
    clients = {c["first_name"]: c for c in data["clients"]}
    assert {
        name: {k: v for k, v in c.items() if k.endswith("_not_required")}
        for name, c in clients.items()
    } == {
        "Анна": {"contract_not_required": True, "consent_not_required": True},
        "Игорь": {},
        "Ольга": {"contract_not_required": True},
    }

    nothing_changed(await load_back_json(client, data))

    other = await other_workspace(client, make_user)
    report = await load_back_json(client, data)
    assert report["created"]["contacts"] == 3
    assert await marks(owner_engine, other) == MARKED


async def test_a_row_of_an_xlsx_export_sets_and_takes_off_the_marks(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant, found = await marked_workspace(client, make_user, owner_engine)
    book = opened((await exported(client)).content)
    edit(book, "Клиенты", found["Анна"], "Договор не требуется", None)
    edit(book, "Клиенты", found["Анна"], "Согласие не требуется", "нет")
    edit(book, "Клиенты", found["Игорь"], "Согласие не требуется", "да")

    report = await load_back(client, saved(book))

    assert report["skipped"] == [], report["skipped"]
    assert report["updated"] == {"contacts": 2}
    assert await marks(owner_engine, tenant) == {
        "Анна": (False, False),
        "Игорь": (False, True),
        "Ольга": (True, False),
    }

    # A snapshot row without the columns (an export made before them) leaves the marks.
    later = _minsk_now() + timedelta(hours=1)
    without = [["Код клиента", "Фамилия", "Имя"], [found["Ольга"], "Сидоренко", "Ольга"]]
    report = await run(client, {"Клиенты": without, "О файле": _about(later)})

    assert report["skipped"] == [], report["skipped"]
    assert report["updated"] == {}
    assert (await marks(owner_engine, tenant))["Ольга"] == (True, False)


async def test_a_record_of_a_json_export_sets_and_takes_off_the_marks(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant, _ = await marked_workspace(client, make_user, owner_engine)
    data = await exported_json(client)
    clients = {c["first_name"]: c for c in data["clients"]}
    clients["Анна"]["contract_not_required"] = None
    clients["Анна"]["consent_not_required"] = False
    clients["Игорь"]["consent_not_required"] = True
    # A missing field changes nothing.
    del clients["Ольга"]["contract_not_required"]

    report = await load_back_json(client, data)

    assert report["skipped"] == [], report["skipped"]
    assert report["updated"] == {"contacts": 2}
    assert await marks(owner_engine, tenant) == {
        "Анна": (False, False),
        "Игорь": (False, True),
        "Ольга": (True, False),
    }


AI_FILE = {
    "Клиенты": [
        ["Код клиента", "Фамилия", "Имя", "Телефон", *HEADERS],
        # «нет» in a file from the AI takes nothing off.
        ["Подача25-2", "Петрова", "Анна", "+375291112233", "нет", None],
        ["Франция-2", "Сидоренко", "Ольга", None, None, "да"],
        ["Новый-1", "Котова", "Мария", "+375295550011", None, None],
        ["Новый-2", "Котов", "Пётр", "+375295550022", "нет", "да"],
    ]
}


async def test_a_file_from_the_ai_only_sets_a_mark_and_the_cards_show_it(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant, _ = await marked_workspace(client, make_user, owner_engine)

    # The cards before the import: Olga's card changes, with the mark it gets.
    upload = await uploaded(client, body(AI_FILE))
    await check(client, upload["id"])
    listed = await ok(await client.get(f"/api/imports/uploads/{upload['id']}/cards"))
    statuses = {c["name"]: (c["n"], c["status"]) for c in listed}  # type: ignore[union-attr]
    assert statuses["Петрова Анна Сергеевна"][1] == "same"
    n, status = statuses["Сидоренко Ольга"]
    assert status == "updated"
    [olga] = section((await card(client, upload["id"], n))["sections"], "Клиенты")
    assert olga["change"] == "updated"
    assert [values(olga).get(h) for h in HEADERS] == [True, True]
    n, status = statuses["Котова Мария"]
    [maria] = section((await card(client, upload["id"], n))["sections"], "Клиенты")
    assert not set(HEADERS) & set(values(maria))

    report = await run(client, AI_FILE)

    assert report["skipped"] == [], report["skipped"]
    assert report["created"] == {"contacts": 2}
    assert report["updated"] == {"contacts": 1}
    assert await marks(owner_engine, tenant) == {
        **MARKED,
        "Ольга": (True, True),
        "Мария": (False, False),
        "Пётр": (False, True),
    }
