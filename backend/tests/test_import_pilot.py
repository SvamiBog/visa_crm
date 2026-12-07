"""Перенос таблиц перед пилотом (backlog 1.15, 1.21; docs/pilot.md): the made-up book of the
first specialist (tests/support/pilot_book.py), turned into the VisaCRM data format by following the
prompt (tests/support/pilot_book_visacrm.py), loads in one go. One person is one card across the
years, the queues and France find the case of «Подача», old talons are no debt, a case of
2023 stays in 2023, and loading the file again changes nothing. Before it loads, the check
shows a card for every person of the book."""

import base64
from datetime import date

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.support.helpers import MakeUser, finished_import, import_report, login, uploaded
from tests.support.json_book import json_body, nested
from tests.support.pilot_book_visacrm import BOOK, CLIENTS, SYSTEMS, xlsx
from tests.test_data_export import exported, load_back

API = "/api/imports"
TABLES = {
    "contacts": 10,
    "contact_notes": 7,
    "consultations": 9,
    "visa_cases": 11,
    "case_payments": 9,
    "waiting_list_entries": 7,
    "application_attempts": 2,
    "vault_entries": 8,
    "bookings": 2,
}


def content(book: dict[str, list[list]] | None = None) -> str:
    return base64.b64encode(xlsx(book)).decode()


async def ok(response) -> dict | list:
    assert response.status_code in (200, 201), response.text
    return response.json()


async def rows(engine: AsyncEngine, sql: str) -> list[dict]:
    async with engine.connect() as conn:
        return [dict(r) for r in (await conn.execute(text(sql))).mappings()]


# The book as the XLSX file of version 1 and as the JSON file of version 2 (backlog 1.28).
@pytest.mark.parametrize("kind", ["xlsx", "json"])
async def test_the_pilot_book_in_the_format_loads_whole_and_once(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, kind: str
):
    tenant = await make_user("pilot@example.com")
    await login(client, "pilot@example.com")
    for name, system in SYSTEMS:
        await ok(
            await client.post(
                "/api/dictionaries/vault-systems", json={"name": name, "kind": system}
            )
        )
    request = (
        {"file_name": "VisaCRM-импорт.xlsx", "content": content()}
        if kind == "xlsx"
        else json_body(nested(xlsx()), file_name="VisaCRM-импорт.json")
    )

    # The file waits on the server: a few sample cards, the check with every card, and
    # only then the import (backlog 1.22).
    path = f"{API}/uploads/{(await uploaded(client, request))['id']}"
    job = await finished_import(client, await client.post(f"{path}/sample"))
    assert job["status"] == "done", job
    sample = await ok(await client.get(f"{path}/sample"))
    job = await finished_import(client, await client.post(f"{path}/check", json={}))
    assert job["status"] == "done", job
    every = await ok(await client.get(f"{path}/cards"))
    people = [c for c in every if c["name"] is not None]
    assert len(people) == TABLES["contacts"] and {c["status"] for c in every} == {"new"}
    assert [c["name"] for c in sample] == [c["name"] for c in people[:5]]
    assert sum(c["cases"] for c in people) == TABLES["visa_cases"]
    job = await finished_import(client, await client.post(f"{path}/import", json={}))
    assert job["status"] == "done", job
    report = job["report"]

    assert report["skipped"] == []
    # The test workspace has no visa centers in Belarus: the cities are not found.
    assert {(w["sheet"], w["column"], w["reason"]) for w in report["warnings"]} <= {
        ("Кейсы", "Город подачи", "unknown_value"),
        ("cases", "city", "unknown_value"),
    }
    for table, number in TABLES.items():
        async with owner_engine.connect() as conn:
            found = await conn.scalar(
                text(f"SELECT count(*) FROM {table} WHERE tenant_id = :t"), {"t": tenant}
            )
        assert found == number, table
    assert report["created"]["passwords"] == 8

    # Anna: two visas to Poland, from the consultation before each.
    anna = await rows(
        owner_engine,
        "SELECT k.held_on, c.submission_on, c.outcome FROM visa_cases c "
        "JOIN contacts p ON p.id = c.contact_id JOIN consultations k ON k.id = c.consultation_id "
        "WHERE p.full_name = 'Иванова Анна' ORDER BY k.held_on",
    )
    assert [(str(a["held_on"]), a["outcome"]) for a in anna] == [
        ("2025-03-10", "visa"),
        ("2026-01-15", None),
    ]
    # The case of 2023 without a single date stays in 2023; Oleg's «думает» became «yes».
    [old] = await rows(owner_engine, "SELECT created_at FROM visa_cases WHERE vac_number = 'CD34'")
    assert old["created_at"].year == 2023
    [oleg] = await rows(
        owner_engine,
        "SELECT k.decision FROM consultations k JOIN contacts p ON p.id = k.contact_id "
        "WHERE p.full_name = 'Сидоров Олег'",
    )
    assert oleg["decision"] == "yes"
    # Italy: the first queue ends where the new visa center's starts.
    vera = await rows(
        owner_engine,
        "SELECT q.queued_on, q.removed_on FROM waiting_list_entries q "
        "JOIN visa_cases c ON c.id = q.case_id JOIN contacts p ON p.id = c.contact_id "
        "WHERE p.full_name = 'Кузнецова Вера' ORDER BY q.queued_on",
    )
    assert [(str(q["queued_on"]), str(q["removed_on"])) for q in vera] == [
        ("2025-08-01", "2026-05-05"),
        ("2026-05-05", "None"),
    ]
    # France: the CRM counts the window, the sent date + 60 days, a day after «60й день» of
    # the book, and closes the expired attempt on its last day (backlog 1.25).
    denis = await rows(
        owner_engine,
        "SELECT a.sent_on, a.deadline_on, a.outcome, a.closed_on FROM application_attempts a "
        "JOIN visa_cases c ON c.id = a.case_id JOIN contacts p ON p.id = c.contact_id "
        "WHERE p.full_name = 'Морозов Денис' ORDER BY a.number",
    )
    assert [tuple(str(v) for v in a.values()) for a in denis] == [
        ("2026-05-01", "2026-06-30", "expired", "2026-06-30"),
        ("2026-07-01", "2026-08-30", "cancelled", "None"),
    ]
    # The talons from the book are paid: no debt to the registrars.
    ledgers = await ok(await client.get("/api/registrars/ledgers"))
    assert {(r["name"], r["balance"], r["talons"]) for r in ledgers} == {
        ("Наталья", "0.00", 0),
        ("Агентство Виза", "0.00", 0),
    }

    again = await import_report(client, request)
    assert (again["created"], again["updated"], again["skipped"]) == ({}, {}, [])


async def test_a_family_on_one_phone_keeps_a_card_each_through_an_export(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """Backlog 1.24 (question 33): Maria Kozlova's mother came too, on the family's number.
    The book loads with a card for each of them, both with the number (before, the mother's
    card was left without it). Loading the book again, and then the workspace's export
    back, changes nothing, nor the phone of any card."""
    await make_user("pilot@example.com")
    await login(client, "pilot@example.com")
    for name, kind in SYSTEMS:
        await ok(
            await client.post("/api/dictionaries/vault-systems", json={"name": name, "kind": kind})
        )
    # The mother's row: the family's number, her own name and date of birth.
    mother = ["Консультации25-4", "Козлова", "Елена", "+375293333333"]
    book = {**BOOK, "Клиенты": [*CLIENTS, [*mother, None, None, date(1968, 9, 9), "Инста"]]}
    request = {"file_name": "VisaCRM-импорт.xlsx", "content": content(book)}

    first = await import_report(client, request)

    assert first["skipped"] == [] and first["created"]["contacts"] == TABLES["contacts"] + 1
    assert {w["reason"] for w in first["warnings"]} <= {"unknown_value"}, first["warnings"]
    family = await rows(
        owner_engine,
        "SELECT full_name, phone FROM contacts WHERE last_name = 'Козлова' ORDER BY full_name",
    )
    assert family == [
        {"full_name": "Козлова Елена", "phone": "+375293333333"},
        {"full_name": "Козлова Мария", "phone": "+375293333333"},
    ]
    phones = await rows(owner_engine, "SELECT id, phone FROM contacts ORDER BY id")

    again = await import_report(client, request)
    assert (again["created"], again["updated"], again["skipped"]) == ({}, {}, [])
    back = await load_back(client, (await exported(client)).content)
    assert (back["created"], back["updated"]) == ({}, {})
    assert (back["skipped"], back["warnings"]) == ([], [])
    assert await rows(owner_engine, "SELECT id, phone FROM contacts ORDER BY id") == phones
