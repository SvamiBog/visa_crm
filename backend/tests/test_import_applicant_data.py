"""The visa form's address, work and trip dates in the VisaCRM data format (backlog 2.4.4,
docs/data-format.md): the export of a workspace with the module «Данные для анкет» and the
APPLICANT_DATA flag on has them, the file loads them back unchanged, a client without a case
gets none (the report says so without the values), and without the module or the flag the
files, the description, the example and the prompt have none of them."""

import base64
import io
import json
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.data_format import APPLICANT_DATA, BY_KEY
from app.core.data_import import ADDRESS, WORK
from tests.support.helpers import MakeUser, import_report
from tests.support.pilot_book_visacrm import SYSTEMS
from tests.support.pilot_book_visacrm import xlsx as pilot_xlsx
from tests.test_applicant_data import HOME, JOB, address_url, save, stored, trip_url, work_url
from tests.test_application_form import form_on
from tests.test_cases import new_contact, open_case
from tests.test_data_export import counts, edit, exported, opened, table
from tests.test_data_import import body
from tests.test_data_json import book, line, lines, specialist

API = "/api/imports"
FIELDS = {c.name for sheet in BY_KEY.values() for c in sheet.fields if c.module == APPLICANT_DATA}
# The values of the files below: none of them may be in a report.
ANNA = {
    "last_name": "Пример",
    "first_name": "Анна",
    "phone": "+375290000002",
    "home_country": "Беларусь",
    "home_city": "Minsk",
    "home_street": "Prospekt Pobeditelei",
    "home_house": "10",
    "occupation": "Manager",
    "employer": "Primer Trade LLC",
}
SECRET = ("Minsk", "Pobeditelei", "Manager", "Primer Trade")


async def ok(response: Any) -> Any:
    assert response.status_code in (200, 201), response.text
    return response.json()


def test_the_import_fills_each_part_from_the_format_column_named_for_it():
    # The columns of data_format.py and the parts of app/core/applicant_data.py, one to one.
    assert set(ADDRESS) | set(WORK) == {c.key for c in BY_KEY["clients"].columns} & FIELDS
    assert {"arrival_on", "departure_on"} == {c.key for c in BY_KEY["cases"].columns} & FIELDS


async def with_form(client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, email):
    """A workspace with the module «Данные для анкет»; the flag is on at the tests' stand."""
    tenant = await specialist(client, make_user, email)
    await form_on(owner_engine, tenant)
    return tenant


def loaded(content: bytes, name: str) -> dict[str, str]:
    return {"file_name": name, "content": base64.b64encode(content).decode()}


async def trip_of(owner_engine: AsyncEngine, case_id: str) -> tuple:
    async with owner_engine.connect() as conn:
        found = await conn.execute(
            text("SELECT trip_arrival_on, trip_departure_on FROM visa_cases WHERE id = :id"),
            {"id": case_id},
        )
        return tuple(str(d) if d else None for d in found.one())


async def contact_by_phone(owner_engine: AsyncEngine, phone: str) -> str:
    async with owner_engine.connect() as conn:
        found = await conn.scalar(text("SELECT id FROM contacts WHERE phone = :p"), {"p": phone})
    return str(found)


async def test_the_pilot_book_with_an_address_work_and_trip_dates_goes_out_and_back_unchanged(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await with_form(client, make_user, owner_engine, "pilot@example.com")
    for name, kind in SYSTEMS:
        await ok(
            await client.post("/api/dictionaries/vault-systems", json={"name": name, "kind": kind})
        )
    first = await import_report(client, loaded(pilot_xlsx(), "VisaCRM-импорт.xlsx"))
    assert first["skipped"] == []
    board = (await ok(await client.get("/api/cases/board")))["cases"]
    one, other = [c for c in board if c["contact_id"] != board[0]["contact_id"]][:1] + [board[0]]
    await save(client, address_url(one["id"]), HOME)
    await save(client, work_url(one["id"]), JOB, one["id"])
    await save(
        client, trip_url(one["id"]), {"arrival_on": "2027-01-15", "departure_on": "2027-01-22"}
    )
    await save(client, work_url(other["id"]), {"occupation": "Student"})
    before = await counts(owner_engine, tenant)
    kept = [await stored(owner_engine, c["contact_id"]) for c in (one, other)]

    xlsx = (await exported(client)).content
    clients = {row["Код клиента"]: row for row in table(opened(xlsx), "Клиенты")}
    assert clients[one["contact_id"]]["Город проживания"] == "Minsk"
    assert clients[one["contact_id"]]["Страна проживания"] == "Беларусь"
    assert clients[other["contact_id"]]["Род занятий"] == "Student"
    assert clients[other["contact_id"]]["Город проживания"] is None
    case_rows = {row["Код кейса"]: row for row in table(opened(xlsx), "Кейсы")}
    assert case_rows[one["id"]]["Дата прибытия"].date().isoformat() == "2027-01-15"
    data = json.loads((await exported(client, format="json")).content)
    person = next(c for c in data["clients"] if c["id"] == one["contact_id"])
    assert {k: person.get(k) for k in ("home_country", "home_city", "occupation")} == {
        "home_country": "Беларусь",
        "home_city": "Minsk",
        "occupation": "Software engineer",
    }
    case = next(c for c in person["cases"] if c["id"] == one["id"])
    assert (case["arrival_on"], case["departure_on"]) == ("2027-01-15", "2027-01-22")

    for content, name in ((xlsx, "VisaCRM-выгрузка.xlsx"), (json.dumps(data).encode(), "x.json")):
        report = await import_report(client, loaded(content, name))

        assert (report["created"], report["updated"], report["skipped"]) == ({}, {}, []), name
        assert await counts(owner_engine, tenant) == before
        assert [await stored(owner_engine, c["contact_id"]) for c in (one, other)] == kept
        assert await trip_of(owner_engine, one["id"]) == ("2027-01-15", "2027-01-22")


async def test_a_file_from_the_ai_brings_them_to_a_client_with_a_case_and_fills_only_empty_ones(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_form(client, make_user, owner_engine, "spec@example.com")
    trip = {"destination": "Польша", "arrival_on": "2027-04-10", "departure_on": "2027-04-14"}

    report = await import_report(client, book([ANNA | {"cases": [trip]}]))

    assert (report["skipped"], report["warnings"]) == ([], [])
    assert report["created"] == {"contacts": 1, "cases": 1}
    anna = await contact_by_phone(owner_engine, ANNA["phone"])
    data, at = await stored(owner_engine, anna)
    assert data == {
        "address": {
            "country": "BY",
            "city": "Minsk",
            "street": "Prospekt Pobeditelei",
            "house": "10",
        },
        "work": {"occupation": "Manager", "employer": "Primer Trade LLC"},
    }
    assert at is not None
    [case] = (await ok(await client.get(f"/api/contacts/{anna}")))["cases"]
    assert await trip_of(owner_engine, case["id"]) == ("2027-04-10", "2027-04-14")

    # The same address and work written otherwise (case, spaces, punctuation): nothing to say.
    same = ANNA | {
        "home_country": "BY",
        "home_city": "MINSK",
        "home_street": "prospekt  pobeditelei.",
        "employer": "PRIMER TRADE, LLC",
    }
    again = await import_report(client, book([same]))

    assert (again["created"], again["updated"], again["warnings"]) == ({}, {}, [])
    assert await stored(owner_engine, anna) == (data, at)

    # Another file from the AI: the card keeps its address and work, and the report names the
    # first column of each where the file says otherwise (owner's decision 2026-12-15).
    other = ANNA | {"home_city": "Grodno", "occupation": "Director", "home_flat": "7"}
    again = await import_report(client, book([other]))

    assert (again["created"], again["updated"]) == ({}, {})
    assert lines(again["warnings"]) == [
        line(("clients", 1), column="home_city", reason="kept_other"),
        line(("clients", 1), column="occupation", reason="kept_other"),
    ]
    assert not any(secret in json.dumps(again) for secret in (*SECRET, "Grodno", "Director"))
    assert await stored(owner_engine, anna) == (data, at)


async def test_a_client_without_a_case_gets_no_address_or_work_and_the_report_has_no_values(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_form(client, make_user, owner_engine, "spec@example.com")
    # Pavel has a case in the CRM: his card takes them from a file without cases.
    pavel = await new_contact(client, first_name="Павел", phone="+375290000003")
    assert (await open_case(client, pavel["id"])).status_code == 201

    pavel_row = {"first_name": "Павел", "phone": "+375290000003", "occupation": "Driver"}
    report = await import_report(client, book([ANNA, pavel_row]))

    assert report["skipped"] == []
    assert lines(report["warnings"]) == [
        line(("clients", 1), column="home_country", reason="no_case")
    ]
    anna = await contact_by_phone(owner_engine, ANNA["phone"])
    assert await stored(owner_engine, anna) == ({}, None)
    assert (await stored(owner_engine, pavel["id"]))[0] == {"work": {"occupation": "Driver"}}
    async with owner_engine.connect() as conn:
        kept = await conn.scalar(text("SELECT report::text FROM import_runs"))
    assert not [value for value in SECRET if value in kept + json.dumps(report)]


async def test_an_address_kept_for_a_case_the_file_could_not_make_goes_at_the_end(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_form(client, make_user, owner_engine, "spec@example.com")

    report = await import_report(client, book([ANNA | {"cases": [{"destination": "Атлантида"}]}]))

    assert lines(report["skipped"]) == [
        line(("clients", 1), ("cases", 1), column="destination", reason="unknown_country")
    ]
    assert line(("clients", 1), column="home_country", reason="no_case") in lines(
        report["warnings"]
    )
    anna = await contact_by_phone(owner_engine, ANNA["phone"])
    data, at = await stored(owner_engine, anna)
    # Removed, and stamped: a window opened before is refused.
    assert data == {} and at is not None


async def test_a_group_without_what_it_needs_and_dates_out_of_order_are_not_taken(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_form(client, make_user, owner_engine, "spec@example.com")
    person = {
        "first_name": "Анна",
        "phone": "+375290000002",
        "home_country": "Атлантида",
        "home_city": "Minsk",
        "employer": "Primer Trade LLC",
        "cases": [{"destination": "PL", "arrival_on": "2027-04-14", "departure_on": "2027-04-10"}],
    }
    other = {
        "first_name": "Пётр",
        "phone": "+375290000004",
        "home_country": "BY",
        "home_street": "Prospekt Pobeditelei",
        "cases": [{"destination": "PL"}],
    }

    report = await import_report(client, book([person, other]))

    assert report["skipped"] == []
    assert lines(report["warnings"]) == [
        line(("clients", 1), column="home_country", reason="unknown_value"),
        line(("clients", 1), column="occupation", reason="required"),
        line(("clients", 2), column="home_city", reason="required"),
        line(("clients", 1), ("cases", 1), column="departure_on", reason="date_order"),
    ]
    for phone in ("+375290000002", "+375290000004"):
        assert await stored(owner_engine, await contact_by_phone(owner_engine, phone)) == ({}, None)
    anna = await contact_by_phone(owner_engine, "+375290000002")
    [case] = (await ok(await client.get(f"/api/contacts/{anna}")))["cases"]
    assert await trip_of(owner_engine, case["id"]) == (None, None)


async def test_a_loaded_export_clears_what_its_cells_leave_empty(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_form(client, make_user, owner_engine, "spec@example.com")
    anna = await new_contact(client, phone="+375290000002")
    [case] = (await open_case(client, anna["id"])).json()
    await save(client, address_url(case["id"]), HOME)
    await save(client, work_url(case["id"]), JOB, case["id"])
    await save(
        client, trip_url(case["id"]), {"arrival_on": "2027-01-15", "departure_on": "2027-01-22"}
    )
    file = opened((await exported(client)).content)
    for header in ("Страна проживания", "Город проживания", "Индекс", "Улица", "Дом", "Квартира"):
        edit(file, "Клиенты", anna["id"], header, None)
    edit(file, "Клиенты", anna["id"], "Место работы или учёбы", "Other Soft LLC")
    edit(file, "Кейсы", case["id"], "Дата выезда", None)
    content = io.BytesIO()
    file.save(content)

    report = await import_report(client, loaded(content.getvalue(), "VisaCRM-выгрузка.xlsx"))

    assert (report["skipped"], report["warnings"]) == ([], [])
    assert report["updated"] == {"contacts": 1, "cases": 1}
    data, at = await stored(owner_engine, anna["id"])
    assert data == {"work": JOB | {"employer": "Other Soft LLC"}}
    assert at is not None
    assert await trip_of(owner_engine, case["id"]) == ("2027-01-15", None)


@pytest.mark.parametrize("off", ["module", "APPLICANT_DATA", "FORM_AUTOFILL"])
async def test_without_the_module_or_a_flag_the_files_and_the_guide_have_none_of_them(
    off: str,
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    environment,
):
    if off == "module":
        await specialist(client, make_user, "spec@example.com")
    else:
        await with_form(client, make_user, owner_engine, "spec@example.com")
    anna = await new_contact(client, phone="+375290000002")
    assert (await open_case(client, anna["id"])).status_code == 201
    if off != "module":
        [case] = (await ok(await client.get(f"/api/contacts/{anna['id']}")))["cases"]
        await save(client, address_url(case["id"]), HOME)
        environment(**{off: "false"})

    headers = [c.value for c in opened((await exported(client)).content)["Клиенты"][1]]
    assert "Город проживания" not in headers and "Род занятий" not in headers
    headers = [c.value for c in opened((await exported(client)).content)["Кейсы"][1]]
    assert "Дата прибытия" not in headers
    data = json.loads((await exported(client, format="json")).content)
    assert not FIELDS & {name for c in data["clients"] for name in c}
    assert not FIELDS & {name for c in data["clients"] for k in c.get("cases", []) for name in k}
    for volume in ("main", "all"):
        params = {"volume": volume}
        described = await ok(await client.get(f"{API}/format", params=params))
        named = {f for s in described["sections"] for li in s["lines"] for f in li["fields"]}
        assert not named & FIELDS
        prompt = (await ok(await client.get(f"{API}/prompt", params=params)))["text"]
        assert not [name for name in FIELDS if f"`{name}`" in prompt]
        example = (await client.get(f"{API}/example", params=params)).text
        assert not [name for name in FIELDS if f'"{name}"' in example]

    # A file that has them loads the rest; the fields are passed by with a warning.
    report = await import_report(client, book([ANNA | {"phone": "+375290000002"}]))
    assert report["skipped"] == []
    assert {(w["column"], w["reason"]) for w in report["warnings"]} >= {
        ("home_city", "module_disabled"),
        ("occupation", "module_disabled"),
    }
    kept = {"address": HOME} if off != "module" else {}
    assert (await stored(owner_engine, anna["id"]))[0] == kept


@pytest.mark.parametrize("language", ["ru", "en"])
async def test_with_the_module_the_guide_names_them_and_the_example_loads_them(
    language: str, client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_form(client, make_user, owner_engine, "spec@example.com")
    for name, kind in SYSTEMS:
        await ok(
            await client.post("/api/dictionaries/vault-systems", json={"name": name, "kind": kind})
        )
    params = {"volume": "all", "language": language}
    described = await ok(await client.get(f"{API}/format", params=params))
    named = {f for s in described["sections"] for li in s["lines"] for f in li["fields"]}
    assert named >= FIELDS
    prompt = (await ok(await client.get(f"{API}/prompt", params=params)))["text"]
    assert all(f"`{name}`" in prompt for name in FIELDS)
    main = await ok(await client.get(f"{API}/format", params=params | {"volume": "main"}))
    assert not FIELDS & {f for s in main["sections"] for li in s["lines"] for f in li["fields"]}
    example = (await client.get(f"{API}/example", params=params)).content

    report = await import_report(client, loaded(example, "example.json"))

    assert (report["skipped"], report["warnings"]) == ([], [])
    anna = await contact_by_phone(owner_engine, "+375290000002")
    data, _ = await stored(owner_engine, anna)
    assert data["address"]["city"] == "Minsk" and data["work"]["occupation"] == "Manager"
    again = await import_report(client, loaded(example, "example.json"))
    assert (again["created"], again["updated"], again["skipped"]) == ({}, {}, [])


async def test_a_file_from_the_ai_fills_the_group_the_card_lacks_and_keeps_the_other(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_form(client, make_user, owner_engine, "spec@example.com")
    anna = await new_contact(client, first_name="Анна", phone=ANNA["phone"])
    [case] = (await open_case(client, anna["id"])).json()
    await save(client, address_url(case["id"]), HOME)
    await save(
        client, trip_url(case["id"]), {"arrival_on": "2027-01-15", "departure_on": "2027-01-22"}
    )
    # The file's arrival comes after the departure the CRM has: neither date is taken. Its
    # address is another street: kept as it is, and the report says where it differs.
    late = {"destination": "PL", "arrival_on": "2027-02-01"}

    report = await import_report(client, book([ANNA | {"cases": [late]}]))

    assert lines(report["warnings"]) == [
        line(("clients", 1), column="home_street", reason="kept_other"),
        line(("clients", 1), ("cases", 1), column="arrival_on", reason="date_order"),
    ]
    assert report["updated"] == {"contacts": 1}
    data, _ = await stored(owner_engine, anna["id"])
    assert data == {
        "address": HOME,
        "work": {"occupation": "Manager", "employer": "Primer Trade LLC"},
    }
    assert await trip_of(owner_engine, case["id"]) == ("2027-01-15", "2027-01-22")


async def test_a_card_without_a_case_whose_case_in_the_file_fails_is_left_as_it_was(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_form(client, make_user, owner_engine, "spec@example.com")
    # A lead: the card is there, a case is not; an Excel file brings her address and a case
    # for a country the CRM does not know.
    lead = await new_contact(client, first_name="Анна", phone=ANNA["phone"])
    sheets = {
        "Клиенты": [
            ["Код клиента", "Имя", "Телефон", "Страна проживания", "Город проживания"],
            ["anna", "Анна", ANNA["phone"], "Беларусь", "Minsk"],
        ],
        "Кейсы": [["Код кейса", "Код клиента", "Страна визы"], ["anna-1", "anna", "Атлантида"]],
    }

    report = await import_report(client, body(sheets))

    assert [(i["sheet"], i["reason"]) for i in report["skipped"]] == [("Кейсы", "unknown_country")]
    assert [(i["column"], i["reason"]) for i in report["warnings"]] == [
        ("Страна проживания", "no_case")
    ]
    # Nothing else of the card changed: it is not counted as changed either.
    assert (report["created"], report["updated"]) == ({}, {})
    data, at = await stored(owner_engine, lead["id"])
    assert data == {}
    assert at is not None

    # Without a case row at all, the same file says so at once.
    sheets.pop("Кейсы")
    again = await import_report(client, body(sheets))
    assert [(i["column"], i["reason"]) for i in again["warnings"]] == [
        ("Страна проживания", "no_case")
    ]
    assert (await stored(owner_engine, lead["id"]))[0] == {}
