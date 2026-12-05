"""Loading a JSON file of the VisaCRM data format, version 2 (backlog 1.27, docs/data-format.md →
«Версия 2»). It goes the way an XLSX file does — sample cards, check, import — and makes the
same records; the report names a record by its place in the file and never a value; with
IMPORT_JSON off such a file is refused as before."""

import base64
import json
import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.data_import import CARD_LIMIT
from tests.support.helpers import MakeUser, finished_import, import_report, login, uploaded
from tests.support.json_book import json_body, nested
from tests.support.pilot_book_visacrm import SYSTEMS, xlsx
from tests.test_data_import import body, count, ok, rows
from tests.test_import_pilot import TABLES

API = "/api/imports"
NAMES = [
    {"last_name": "Иванова", "first_name": "Анна", "phone": "+375291234567"},
    {"first_name": "Пётр", "phone": "+375297654321"},
]


def book(clients: list[Any], **top: Any) -> dict[str, Any]:
    return json_body({"format": "visacrm", "version": 2, "clients": clients, **top})


def line(*place: tuple[str, int], column: str | None, reason: str, records: int | None = None):
    """A line of the report as the API gives it."""
    found: dict[str, Any] = {"place": [list(p) for p in place], "column": column, "reason": reason}
    return found if records is None else found | {"records": records}


def lines(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in issue.items() if k not in ("sheet", "row")} for issue in issues]


async def cards(client: AsyncClient, request: dict[str, Any]) -> list[dict[str, Any]]:
    """Every card of the file's check, as the specialist opens them."""
    path = f"{API}/uploads/{(await uploaded(client, request))['id']}"
    job = await finished_import(client, await client.post(f"{path}/check", json={}))
    assert job["status"] == "done", job
    found = await ok(await client.get(f"{path}/cards"))
    return [await ok(await client.get(f"{path}/cards/{c['n']}")) for c in found]


async def specialist(client: AsyncClient, make_user: MakeUser, email: str) -> uuid.UUID:
    tenant = await make_user(email)
    assert tenant is not None
    client.cookies.clear()
    await login(client, email)
    return tenant


async def with_systems(client: AsyncClient) -> None:
    for name, kind in SYSTEMS:
        await ok(
            await client.post("/api/dictionaries/vault-systems", json={"name": name, "kind": kind})
        )


# --- The way of a file --------------------------------------------------------------------


async def test_a_file_of_names_and_phones_goes_all_the_way_and_again_adds_nothing(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await specialist(client, make_user, "spec@example.com")
    request = book(NAMES)

    upload = await uploaded(client, request)
    assert (upload["clients"], upload["sheets"]) == (2, [{"title": "clients", "rows": 2}])
    path = f"{API}/uploads/{upload['id']}"
    job = await finished_import(client, await client.post(f"{path}/sample"))
    assert job["status"] == "done", job
    sample = await ok(await client.get(f"{path}/sample"))
    assert [(c["name"], c["phone"], c["number"]) for c in sample] == [
        ("Иванова Анна", "+375291234567", 1),
        ("Пётр", "+375297654321", 2),
    ]
    assert await count(owner_engine, "contacts", tenant) == 0

    report = await import_report(client, request)
    assert (report["rows"], report["imported"]) == (2, 2)
    assert (report["created"], report["skipped"], report["warnings"]) == ({"contacts": 2}, [], [])
    again = await import_report(client, request)
    assert (again["created"], again["updated"], again["skipped"]) == ({}, {}, [])
    assert await count(owner_engine, "contacts", tenant) == 2


def _unordered(sections: list[dict[str, Any]]) -> list[Any]:
    """The sections' records in an order of their own: the card puts equal days in the order
    of ids, which are random. A case's number is left out: cases are numbered in the order of
    the file, client by client in JSON and as the sheet has them in XLSX."""
    return [
        (
            section["sheet"],
            sorted(
                json.dumps(
                    [
                        record["change"],
                        [f for f in record["fields"] if f["label"] != "Номер кейса"],
                        _unordered(record["sections"]),
                    ],
                    sort_keys=True,
                )
                for record in section["records"]
            ),
        )
        for section in sections
    ]


async def test_one_book_in_both_files_makes_the_same_records(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """The pilot's made-up book. Whichever file comes second finds everything of the first."""
    as_xlsx = {"file_name": "a.xlsx", "content": base64.b64encode(xlsx()).decode()}
    as_json = json_body(nested(xlsx()))
    shown, tenants = [], []
    for email, first, second in (
        ("xlsx@example.com", as_xlsx, as_json),
        ("json@example.com", as_json, as_xlsx),
    ):
        tenants.append(await specialist(client, make_user, email))
        await with_systems(client)
        shown.append(await cards(client, first))

        report = await import_report(client, first)

        assert report["skipped"] == []
        # The test workspace has no visa centers in Belarus: the cities are not found.
        assert {w["reason"] for w in report["warnings"]} <= {"unknown_value"}
        for table, number in TABLES.items():
            assert await count(owner_engine, table, tenants[-1]) == number, (email, table)
        assert report["created"]["passwords"] == 8
        again = await import_report(client, second)
        assert (again["created"], again["updated"], again["skipped"]) == ({}, {}, []), email

    def same(card: dict[str, Any]) -> Any:
        """The card without what differs by the file: its issues and its number there."""
        return card["name"], card["phone"], card["status"], _unordered(card["sections"])

    assert [same(card) for card in shown[0]] == [same(card) for card in shown[1]]
    # What a card does not show: the money in the accounting currency, and whose the rest is.
    money = (
        "SELECT p.full_name, c.submission_on, c.vac_number, f.price, f.registrar_fee_base, "
        "f.registrar_fee_settled, f.partner_fixed, sum(y.amount_base) AS paid "
        "FROM visa_cases c JOIN contacts p ON p.id = c.contact_id "
        "LEFT JOIN case_finances f ON f.case_id = c.id "
        "LEFT JOIN case_payments y ON y.case_id = c.id WHERE c.tenant_id = :t "
        "GROUP BY p.full_name, c.submission_on, c.vac_number, f.case_id"
    )
    in_both = [sorted(map(str, await rows(owner_engine, money, t=t))) for t in tenants]
    assert in_both[0] == in_both[1] and len(in_both[0]) == TABLES["visa_cases"]


async def test_a_family_shares_the_consultation_and_the_group(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await specialist(client, make_user, "spec@example.com")
    case = {"destination": "PL", "family": "Ивановы", "consultation": "первая"}
    report = await import_report(
        client,
        book(
            [
                {"first_name": "Ян", "cases": [case]},
                {
                    "first_name": "Анна",
                    "consultations": [{"code": "первая", "date": "2026-01-15"}],
                    "cases": [case, {"destination": "LV", "consultation": "такой нет"}],
                },
            ]
        ),
    )
    assert report["created"]["groups"] == 1
    assert lines(report["warnings"]) == [
        line(("clients", 2), ("cases", 2), column="consultation", reason="unknown_code")
    ]
    found = await rows(
        owner_engine,
        "SELECT count(*) AS cases, count(DISTINCT consultation_id) AS consultations, "
        "count(DISTINCT group_id) AS groups FROM visa_cases WHERE tenant_id = :t AND group_id "
        "IS NOT NULL",
        t=tenant,
    )
    assert found == [{"cases": 2, "consultations": 1, "groups": 1}]


# --- Errors -------------------------------------------------------------------------------


async def test_an_error_names_the_client_the_record_and_the_field_and_never_a_value(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await specialist(client, make_user, "spec@example.com")
    payments = [{"date": "2026-02-01", "amount": "50.00"}, {"date": "2026-02-02", "amount": "сто"}]
    case = {"destination": "PL", "submission_on": "2026-05-01", "visa_valid_to": "2026-06-01"}
    people = [
        NAMES[0],
        {
            "last_name": "Тайная",
            "phone": "8 029 111",
            "питомец": "кот Барсик",
            "partner": "Турагент Сидорова",
            "cases": [{**case, "payments": payments}],
        },
    ]

    report = await import_report(client, book(people))

    payment = (("clients", 2), ("cases", 1), ("payments", 2))
    assert lines(report["skipped"]) == [line(*payment, column="amount", reason="money")]
    assert lines(report["warnings"]) == [
        line(column="питомец", reason="unknown_field", records=1),
        line(("clients", 2), column="phone", reason="phone"),
        # What the import itself finds is placed the same way.
        line(("clients", 2), ("cases", 1), column="visa_valid_to", reason="needs_outcome"),
    ]
    assert report["warnings"][0]["sheet"] == "clients"
    assert (report["rows"], report["imported"], report["skipped_count"]) == (5, 4, 1)
    assert [item["value"] for item in report["unknown"]["partner"]] == ["Турагент Сидорова"]
    [kept] = await rows(owner_engine, "SELECT report::text AS report FROM import_runs")
    for value in ("Тайная", "8 029", "сто", "Барсик", "Сидорова", "Иванова", "+375291234567"):
        assert value not in kept["report"]
    # The history gives the report as it was.
    [run] = await ok(await client.get(API))
    saved = await ok(await client.get(f"{API}/{run['id']}"))
    assert (saved["skipped"], saved["unknown"]) == (report["skipped"], {})


async def test_the_errors_of_a_client_are_on_the_card_with_its_number_in_the_file(
    client: AsyncClient, make_user: MakeUser
):
    await specialist(client, make_user, "spec@example.com")
    request = book(
        [
            {"phone": "+375291110000"},  # nobody: no card
            {**NAMES[0], "cases": [{"price": 5}], "telegram": "в вайбере"},
            NAMES[1],
        ]
    )
    first, second = await cards(client, request)

    assert (first["name"], first["number"]) == ("Иванова Анна", 2)
    assert lines(first["issues"]) == [
        line(("clients", 2), ("cases", 1), column="destination", reason="required"),
        line(("clients", 2), column="telegram", reason="telegram"),
    ]
    assert (second["number"], second["issues"]) == (3, [])
    current = await ok(await client.get(f"{API}/uploads/current"))
    listed = await ok(await client.get(f"{API}/uploads/{current['id']}/cards"))
    assert [(c["number"], c["issues"]) for c in listed] == [(2, 2), (3, 0)]


async def test_a_misnamed_section_and_a_field_to_enter_by_hand_are_on_the_card(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """Payments under «payment» are not loaded: the card of their client says so before she
    confirms, as it names the fields she is to enter by hand; the kept report has neither."""
    tenant = await specialist(client, make_user, "spec@example.com")
    payments = [{"date": "2026-01-20", "amount": "100.00", "currency": "BYN"}] * 2
    people = [
        {
            **NAMES[0],
            "любимый цвет": "синий",
            "cases": [{"destination": "PL", "payment": payments}],
        },
        NAMES[1],
    ]
    first, second = await cards(client, book(people))

    assert lines(first["issues"]) == [
        line(("clients", 1), ("cases", 1), column="payment", reason="unknown_section", records=2),
        line(("clients", 1), column="любимый цвет", reason="unknown_here"),
    ]
    assert second["issues"] == []

    report = await import_report(client, book(people))
    assert lines(report["warnings"]) == [
        line(column="любимый цвет", reason="unknown_field", records=1),
        line(("clients", 1), ("cases", 1), column="payment", reason="unknown_section", records=2),
    ]
    assert await count(owner_engine, "case_payments", tenant) == 0
    [kept] = await rows(owner_engine, "SELECT report::text AS report FROM import_runs")
    assert "unknown_here" not in kept["report"]


async def test_the_kept_report_does_not_name_what_the_file_names_and_the_format_has_not(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """A field, a column or a sheet may be named after a person: the check names it for her to
    put the file right, the history of loads only counts it (backlog 1.27)."""
    await specialist(client, make_user, "spec@example.com")
    person = "Иванова Анна Петровна"
    people = [{**NAMES[0], person: 1, "cases": [{"destination": "PL", "Сидоров": [{}]}]}]
    sheets = {
        "Клиенты": [["Фамилия", "Имя", person], ["Петрова", "Анна", "1"]],
        "Сидоров Пётр": [["что угодно"]],
    }
    for request in (book(people), body(sheets)):
        live = await import_report(client, request)
        assert person in json.dumps(live, ensure_ascii=False)

    kept = await rows(owner_engine, "SELECT report::text AS report FROM import_runs")
    assert len(kept) == 2
    for run in kept:
        for name in (person, "Сидоров"):
            assert name not in run["report"]
    saved = [
        await ok(await client.get(f"{API}/{run['id']}")) for run in await ok(await client.get(API))
    ]
    reasons = {line["reason"]: line for report in saved for line in report["warnings"]}
    assert {"unknown_field", "unknown_section", "unknown_column", "unknown_sheet"} <= set(reasons)
    assert {(line["sheet"] or "", line["column"]) for line in reasons.values()} >= {("", None)}


async def test_a_card_keeps_the_first_of_its_mistakes_and_counts_the_rest(
    client: AsyncClient, make_user: MakeUser
):
    await specialist(client, make_user, "spec@example.com")
    notes = [{"date": "2026-02-01"}] * (CARD_LIMIT + 7)
    [card] = await cards(client, book([{**NAMES[0], "notes": notes, "phone": "нет"}]))
    assert (len(card["issues"]), card["more_issues"]) == (CARD_LIMIT, 8)
    current = await ok(await client.get(f"{API}/uploads/current"))
    [listed] = await ok(await client.get(f"{API}/uploads/{current['id']}/cards"))
    assert listed["issues"] == CARD_LIMIT + 8
    assert current["report"]["skipped_count"] == CARD_LIMIT + 7


async def test_a_client_or_case_that_cannot_be_made_is_one_error_with_its_records(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await specialist(client, make_user, "spec@example.com")
    payments = [{"date": "2026-02-01", "amount": 1}, {"date": "2026-02-02", "amount": 2}]
    report = await import_report(
        client,
        book(
            [
                {
                    "phone": "+375291110000",
                    "notes": [{"text": "чья-то"}],
                    "cases": [{"destination": "PL", "payments": payments}],
                },
                {**NAMES[0], "cases": [{"destination": "Нарния", "payments": payments}]},
                {**NAMES[1], "notes": [{"text": "его"}]},
            ]
        ),
    )

    assert lines(report["skipped"]) == [
        line(("clients", 1), column=None, reason="no_name", records=4),
        line(
            ("clients", 2), ("cases", 1), column="destination", reason="unknown_country", records=2
        ),
    ]
    # Every record of the file is either loaded or not.
    assert (report["rows"], report["imported"], report["skipped_count"]) == (11, 3, 8)
    assert report["created"] == {"contacts": 2, "notes": 1}
    assert await count(owner_engine, "case_payments", tenant) == 0


async def test_a_section_of_a_module_the_workspace_has_not_is_named_once(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await specialist(client, make_user, "spec@example.com")
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE tenants SET modules = array_remove(modules, 'finances') WHERE id = :t"),
            {"t": tenant},
        )
    case = {"destination": "PL", "price": 5, "payments": [{"date": "2026-02-01", "amount": 1}]}
    report = await import_report(client, book([{**NAMES[0], "cases": [case]}]))
    assert report["skipped"] == [
        {
            "sheet": "payments",
            "row": None,
            "column": None,
            "reason": "module_disabled",
            "place": [],
        }
    ]
    assert lines(report["warnings"]) == [line(column="price", reason="module_disabled")]
    assert report["created"] == {"contacts": 1, "cases": 1}


async def test_what_lies_in_a_section_that_is_off_is_passed_by_with_it(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await specialist(client, make_user, "spec@example.com")
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE tenants SET modules = array_remove(modules, 'cases') WHERE id = :t"),
            {"t": tenant},
        )
    case = {"destination": "PL", "payments": [{"date": "2026-02-01", "amount": 1}]}
    report = await import_report(client, book([{**NAMES[0], "cases": [case]}]))
    assert lines(report["skipped"]) == [line(column=None, reason="module_disabled", records=1)]
    assert (report["rows"], report["imported"], report["skipped_count"]) == (3, 1, 2)
    assert report["created"] == {"contacts": 1}


# --- Safety -------------------------------------------------------------------------------


async def test_an_id_of_another_workspace_finds_nothing(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    other = await specialist(client, make_user, "other@example.com")
    case = {"destination": "PL", "vac_number": "PL123"}
    await import_report(client, book([{**NAMES[0], "cases": [case]}]))
    [theirs] = await rows(
        owner_engine, "SELECT id, contact_id FROM visa_cases WHERE tenant_id = :t", t=other
    )
    tenant = await specialist(client, make_user, "spec@example.com")

    stolen = {"id": str(theirs["id"]), "destination": "PL", "vac_number": "взлом"}
    stolen["payments"] = [{"date": "2026-02-01", "amount": 999}]
    contact = {"id": str(theirs["contact_id"]), "first_name": "Чужая"}
    report = await import_report(client, book([{**contact, "cases": [stolen]}]))

    # Their ids are nobody's here: the records are made anew, in this workspace.
    assert report["created"] == {"contacts": 1, "cases": 1, "payments": 1}
    assert await count(owner_engine, "case_payments", tenant) == 1
    assert await count(owner_engine, "case_payments", other) == 0
    kept = await rows(
        owner_engine,
        "SELECT c.vac_number, p.first_name FROM visa_cases c JOIN contacts p "
        "ON p.id = c.contact_id WHERE c.tenant_id = :t",
        t=other,
    )
    assert kept == [{"vac_number": "PL123", "first_name": "Анна"}]


async def test_an_id_of_the_workspace_finds_its_record(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await specialist(client, make_user, "spec@example.com")
    await import_report(client, book([{**NAMES[0], "cases": [{"destination": "PL"}]}]))
    [mine] = await rows(
        owner_engine, "SELECT id, contact_id FROM visa_cases WHERE tenant_id = :t", t=tenant
    )
    case = {"id": str(mine["id"]), "destination": "PL", "vac_number": "PL7"}
    renamed = {"id": str(mine["contact_id"]), "first_name": "Иначе", "cases": [case]}

    report = await import_report(client, book([renamed]))

    assert (report["created"], report["updated"]) == ({}, {"cases": 1})


@pytest.mark.parametrize("env", ["local", "test", "staging", "production"])
def test_json_is_on_at_the_stands_and_off_in_production_until_switched_on(
    env: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("IMPORT_JSON", raising=False)
    key = "test-only-server-key-0123456789abcdef"
    assert Settings(env=env, secret_key=key).import_json_enabled is (env != "production")
    assert Settings(env=env, secret_key=key, import_json=True).import_json_enabled
    assert not Settings(env=env, secret_key=key, import_json=False).import_json_enabled


async def test_with_the_flag_off_a_json_file_is_refused_and_xlsx_loads(
    client: AsyncClient, make_user: MakeUser, environment
):
    await specialist(client, make_user, "spec@example.com")
    assert (await ok(await client.get("/api/workspace")))["import_json"] is True
    environment(IMPORT_JSON="false")
    assert (await ok(await client.get("/api/workspace")))["import_json"] is False

    refused = await client.post(f"{API}/uploads", json=book(NAMES))

    assert (refused.status_code, refused.json()["detail"]) == (422, "file_unreadable")
    report = await import_report(client, body({"Клиенты": [["Код клиента", "Имя"], ["1", "Анна"]]}))
    assert report["created"] == {"contacts": 1}


async def test_a_json_file_of_something_else_is_refused_by_name(
    client: AsyncClient, make_user: MakeUser
):
    await specialist(client, make_user, "spec@example.com")
    refused = await client.post(f"{API}/uploads", json=json_body({"clients": NAMES}))
    assert (refused.status_code, refused.json()["detail"]) == (422, "file_not_visacrm")
