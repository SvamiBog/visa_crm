"""The export of a workspace as a JSON file of the format, version 2 (backlog 1.29,
docs/data-format.md → «Выгрузка»). Loaded back as it is, it changes no row of any table, not
even a record's updated_at, with passwords too; an edit made in the file comes back, `null`
clears a field and a missing field changes nothing, a record changed in the CRM since the
export is not loaded over, also after the workspace moves to another time zone. Ids of
another workspace find nothing; a module the workspace has not is not in the file. The
confirmation, the log and the headers are the XLSX export's; with IMPORT_JSON off there is
no JSON export."""

import base64
import json
import uuid
from typing import Any

from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.demo import specialist_email
from tests.support.helpers import CLOCK, PASSWORD, MakeUser, import_report, login, workspace_today
from tests.support.json_book import json_body, nested
from tests.support.pilot_book_visacrm import SYSTEMS
from tests.support.pilot_book_visacrm import xlsx as pilot_xlsx
from tests.test_data_export import (
    DEMO_PASSWORD,
    EXPORT,
    TABLES,
    events,
    file_name,
    seed_demo,
    tenant_of,
)
from tests.test_data_import import BOOK, mail_system, rows, run


async def ok(response: Response) -> Any:
    assert response.status_code in (200, 201), response.text
    return response.json()


async def exported(client: AsyncClient, **body: Any) -> Response:
    """A JSON export confirmed with the account's password, as every export is."""
    response = await client.post(EXPORT, json={"password": PASSWORD, "format": "json", **body})
    assert response.status_code == 200, response.text
    return response


async def exported_json(client: AsyncClient, **body: Any) -> dict[str, Any]:
    return json.loads((await exported(client, **body)).content)


async def load_back(client: AsyncClient, data: dict[str, Any] | bytes, *, save: bool = True):
    content = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
    body = {"file_name": "VisaCRM-выгрузка.json", "content": base64.b64encode(content).decode()}
    return await import_report(client, body, save=save)


async def every_row(engine: AsyncEngine, tenant: uuid.UUID) -> dict[str, list[dict]]:
    """Every row of the tables an export holds, every column, updated_at too."""
    found = {}
    async with engine.connect() as conn:
        for name in TABLES:
            result = await conn.execute(
                text(f"SELECT * FROM {name} r WHERE tenant_id = :t ORDER BY r::text"), {"t": tenant}
            )
            found[name] = [dict(row) for row in result.mappings()]
    return found


def nothing_changed(report: dict[str, Any]) -> None:
    assert report["skipped"] == [], report["skipped"]
    assert report["warnings"] == [], report["warnings"]
    assert (report["created"], report["updated"]) == ({}, {})
    assert report["imported"] == report["rows"] > 0


def records(data: dict[str, Any], section: str) -> list[dict[str, Any]]:
    """Every record of a section, wherever it lies in the file."""
    found = []

    def walk(record: dict[str, Any]) -> None:
        for name, value in record.items():
            if isinstance(value, list) and value and isinstance(value[0], dict):
                if name == section:
                    found.extend(value)
                for child in value:
                    walk(child)

    walk(data)
    return found


async def test_a_json_export_of_a_workspace_loads_back_without_changing_a_row(
    client: AsyncClient,
    owner_engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
):
    # The made-up workspaces of the demo stand: clients with every kind of record.
    await seed_demo(sessionmaker)
    tenant = await tenant_of(owner_engine, specialist_email(1))
    assert (await login(client, specialist_email(1), DEMO_PASSWORD)).status_code == 200
    before = await every_row(owner_engine, tenant)
    assert all(before.values()), {name: len(found) for name, found in before.items()}

    for language in ("ru", "en"):
        response = await exported(client, language=language, password=DEMO_PASSWORD)
        data = json.loads(response.content)
        # A record's id is the CRM's.
        clients = {c["id"] for c in data["clients"]}
        assert clients == {str(c["id"]) for c in before["contacts"]}

        nothing_changed(await load_back(client, response.content))
        assert await every_row(owner_engine, tenant) == before, language


async def test_the_pilot_book_goes_through_json_load_export_load_with_its_passwords(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """docs/pilot.md: the made-up book of the first specialist as JSON, loaded, exported
    without the vault's passwords and with them, and loaded back: no row changes, and the
    passwords decrypt to the same values."""
    tenant = await make_user("pilot@example.com")
    await login(client, "pilot@example.com")
    for name, kind in SYSTEMS:
        await ok(
            await client.post("/api/dictionaries/vault-systems", json={"name": name, "kind": kind})
        )
    first = await import_report(client, json_body(nested(pilot_xlsx())))
    assert first["skipped"] == []
    book = nested(pilot_xlsx())
    written = sorted(a["password"] for a in records(book, "accounts") if a.get("password"))
    before = await every_row(owner_engine, tenant)

    plain = await exported_json(client)
    assert plain["with_passwords"] is False
    assert not [a for a in records(plain, "accounts") if "password" in a]
    nothing_changed(await load_back(client, plain))
    assert await every_row(owner_engine, tenant) == before

    data = await exported_json(client, with_passwords=True, code=CLOCK.next_code())

    assert data["with_passwords"] is True
    assert sorted(a["password"] for a in records(data, "accounts") if "password" in a) == written
    nothing_changed(await load_back(client, data))
    assert await every_row(owner_engine, tenant) == before


async def test_an_edit_in_the_json_file_comes_back_but_a_record_changed_in_the_crm_does_not(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    await mail_system(client)
    await run(client, BOOK)
    data = await exported_json(client)
    anna = next(c for c in data["clients"] if c["first_name"] == "Анна")
    olga = next(c for c in data["clients"] if c["first_name"] == "Ольга")
    [first] = [p for p in records(data, "payments") if p["amount"] == "200.00"]
    middle = anna["middle_name"]
    assert anna.get("telegram")

    # In the file: a case and a payment of Anna's, her Telegram cleared with null and her
    # middle name left out; and Olga's case, which is changed in the CRM after the export.
    [anna_case] = anna["cases"]
    anna_case["vac_number"] = "PL777"
    first["amount"] = "250.00"
    anna["telegram"] = None
    del anna["middle_name"]
    [olga_case] = olga["cases"]
    olga_case["vac_number"] = "FR-file"
    await ok(await client.patch(f"/api/cases/{olga_case['id']}", json={"vac_number": "FR1"}))

    report = await load_back(client, data)

    assert [s["reason"] for s in report["skipped"]] == ["changed_after_export"]
    assert report["created"] == {}
    assert report["updated"] == {"contacts": 1, "cases": 1, "payments": 1}
    [card] = await rows(
        owner_engine, "SELECT telegram, middle_name FROM contacts WHERE id = :c", c=anna["id"]
    )
    assert (card["telegram"], card["middle_name"]) == (None, middle)
    numbers = await rows(
        owner_engine,
        "SELECT vac_number FROM visa_cases WHERE tenant_id = :t AND vac_number IS NOT NULL "
        "ORDER BY number",
        t=tenant,
    )
    assert [n["vac_number"] for n in numbers] == ["PL777", "FR1"]
    [payment] = await rows(
        owner_engine, "SELECT amount FROM case_payments WHERE id = :p", p=first["id"]
    )
    assert str(payment["amount"]) == "250.00"


async def test_a_null_password_or_rate_in_the_json_file_keeps_the_records(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """A4: `null` never erases a password, and a rate taken off a payment keeps its own."""
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    await mail_system(client)
    await run(client, BOOK)
    before = await every_row(owner_engine, tenant)
    data = await exported_json(client, with_passwords=True, code=CLOCK.next_code())
    accounts = records(data, "accounts")
    assert len(accounts) == 2 and all(a["password"] for a in accounts)
    [euro] = [p for p in records(data, "payments") if p["currency"] == "EUR"]
    assert euro["rate"]
    for account in accounts:
        account["password"] = None
    euro["rate"] = None

    nothing_changed(await load_back(client, data))
    assert await every_row(owner_engine, tenant) == before


async def test_a_consultation_paid_without_a_date_keeps_none_but_one_paid_in_the_file_gets_one(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """The card lets a paid consultation go without a date of payment. Loaded back, it stays
    so; a consultation the file marks paid is dated on its day, as a new one is."""
    await make_user("spec@example.com")
    await login(client, "spec@example.com")
    anna = await ok(await client.post("/api/contacts", json={"first_name": "Анна"}))
    fee = {"fee_amount": "50", "fee_currency": "BYN"}
    url = f"/api/contacts/{anna['id']}/consultations"
    await ok(await client.post(url, json={"held_on": "2026-10-10", **fee, "fee_paid": True}))
    await ok(await client.post(url, json={"held_on": "2026-10-12", **fee, "fee_paid": False}))
    data = await exported_json(client)
    [client_record] = data["clients"]
    unpaid = next(c for c in client_record["consultations"] if c["date"] == "2026-10-12")
    unpaid["fee_paid"] = True
    client_record["consultations"].append({"date": "2026-10-14", **fee, "fee_paid": True})

    report = await load_back(client, data)

    assert report["skipped"] == [] and report["warnings"] == []
    assert (report["created"], report["updated"]) == ({"consultations": 1}, {"consultations": 1})
    paid = await rows(
        owner_engine, "SELECT held_on, fee_paid, fee_paid_on FROM consultations ORDER BY held_on"
    )
    assert [
        (str(p["held_on"]), p["fee_paid"], p["fee_paid_on"] and str(p["fee_paid_on"])) for p in paid
    ] == [
        ("2026-10-10", True, None),
        ("2026-10-12", True, "2026-10-12"),
        ("2026-10-14", True, "2026-10-14"),
    ]


async def test_a_json_export_holds_after_the_workspace_moves_to_another_time_zone(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """The moment of the export keeps its offset: read in the new zone's clock it would be
    hours off, and every record made just before the export would count as changed after
    it, or a record changed after it would be loaded over."""
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    await mail_system(client)
    await run(client, BOOK)
    async with owner_engine.begin() as conn:
        # Midday in UTC: the day a case or a note was made is one in both zones.
        for name in ("visa_cases", "contact_notes"):
            await conn.execute(
                text(f"UPDATE {name} SET created_at = '2026-03-10 12:00+00' WHERE tenant_id = :t"),
                {"t": tenant},
            )
    data = await exported_json(client)
    assert data["exported_at"].endswith("+03:00")
    before = await every_row(owner_engine, tenant)
    for zone in ("Asia/Tokyo", "America/New_York"):
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("UPDATE tenants SET timezone = :z WHERE id = :t"), {"z": zone, "t": tenant}
            )

        nothing_changed(await load_back(client, data, save=False))

    olga = next(c for c in data["clients"] if c["first_name"] == "Ольга")
    [case] = olga["cases"]
    case["vac_number"] = "FR-file"
    await ok(await client.patch(f"/api/cases/{case['id']}", json={"vac_number": "FR1"}))
    report = await load_back(client, data)
    assert [s["reason"] for s in report["skipped"]] == ["changed_after_export"]
    after = await every_row(owner_engine, tenant)
    assert after["contacts"] == before["contacts"]


async def test_a_json_export_of_another_workspace_finds_none_of_its_records(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    other = await make_user("other@example.com")
    await login(client, "other@example.com")
    await mail_system(client)
    await run(client, BOOK)
    theirs = await exported_json(client)
    their_rows = await every_row(owner_engine, other)
    client.cookies.clear()
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    await mail_system(client)

    # Her own export holds nothing of theirs.
    mine = await exported_json(client)
    assert (mine["clients"], mine["accounts"]) == ([], [])

    # Their file loaded here: their ids find no record, the records make her own ones.
    report = await load_back(client, theirs)

    assert report["skipped"] == [], report["skipped"]
    assert report["updated"] == {}
    assert report["created"]["contacts"] == 3 and report["created"]["cases"] == 3
    assert await every_row(owner_engine, other) == their_rows
    theirs_ids = {r["id"] for r in records(theirs, "cases")}
    mine_ids = {str(r["id"]) for r in (await every_row(owner_engine, tenant))["visa_cases"]}
    assert not theirs_ids & mine_ids


async def test_the_fields_and_sections_of_a_module_the_workspace_has_not_are_left_out(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    await mail_system(client)
    await run(client, BOOK)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE tenants SET modules = array_remove(array_remove(modules, 'finances'), "
                "'vault') WHERE id = :t"
            ),
            {"t": tenant},
        )
    before = await every_row(owner_engine, tenant)

    data = await exported_json(client)

    assert "accounts" not in data
    for case in records(data, "cases"):
        assert not {"price", "paid", "balance", "payments", "accounts"} & set(case)
    assert records(data, "accounts") == []
    nothing_changed(await load_back(client, data))
    assert await every_row(owner_engine, tenant) == before


async def test_a_json_export_is_confirmed_logged_and_never_kept_like_the_xlsx_one(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    await mail_system(client)
    await run(client, BOOK)
    secrets = ("Pa55word", "BkPass1")

    plain = await exported(client)
    data = json.loads(plain.content)
    assert data["with_passwords"] is False
    assert all("password" not in a for a in records(data, "accounts"))
    day = workspace_today().isoformat()
    assert file_name(plain) == f"VisaCRM-выгрузка-{day}.json"
    assert plain.headers["content-type"].startswith("application/json")
    assert plain.headers["cache-control"] == "no-store"

    # A wrong password or code gives no file and counts as a failed login.
    for password, code, error in (
        ("wrong-password", CLOCK.next_code(), "invalid_current_password"),
        (PASSWORD, None, "invalid_code"),
        (PASSWORD, "000000", "invalid_code"),
    ):
        response = await client.post(
            EXPORT,
            json={"format": "json", "with_passwords": True, "password": password, "code": code},
        )
        assert response.status_code == 400, response.text
        assert response.json()["detail"] == error
    [user] = await rows(
        owner_engine, "SELECT failed_login_count FROM users WHERE email = 'spec@example.com'"
    )
    assert user["failed_login_count"] == 3

    with_passwords = await exported(
        client, with_passwords=True, language="en", code=CLOCK.next_code()
    )
    shown = [a.get("password") for a in records(json.loads(with_passwords.content), "accounts")]
    assert sorted(filter(None, shown)) == sorted(secrets)
    assert file_name(with_passwords) == f"VisaCRM-export-with-passwords-{day}.json"

    logged = await events(owner_engine, tenant)
    assert [e["action"] for e in logged] == [
        "imports.exported",
        "imports.exported",
        "vault.passwords_exported",
    ]
    assert '"format": "json"' in logged[0]["details"] and '"clients": 3' in logged[0]["details"]
    assert '"count": 2' in logged[2]["details"]
    for event in logged:
        for value in (*secrets, "Петрова", "+375291112233", "anna.p@example.com"):
            assert value not in event["details"]


async def test_only_the_owner_exports_json(client: AsyncClient, make_user: MakeUser):
    tenant = await make_user("spec@example.com")
    await make_user("emp@example.com", role="employee", tenant_id=tenant)
    await login(client, "emp@example.com")

    response = await client.post(EXPORT, json={"format": "json", "password": PASSWORD})
    assert response.status_code == 403, response.text


async def test_with_the_flag_off_there_is_no_json_export(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, environment
):
    await make_user("spec@example.com")
    await login(client, "spec@example.com")
    environment(IMPORT_JSON="false")

    for password in (PASSWORD, "wrong-password"):
        response = await client.post(EXPORT, json={"format": "json", "password": password})
        assert (response.status_code, response.json()["detail"]) == (404, "not_found")
    # Nothing was asked, so nothing counts as a failed login; the XLSX export is as it was.
    [user] = await rows(
        owner_engine, "SELECT failed_login_count FROM users WHERE email = 'spec@example.com'"
    )
    assert user["failed_login_count"] == 0
    xlsx = await client.post(EXPORT, json={"password": PASSWORD})
    assert xlsx.status_code == 200 and file_name(xlsx).endswith(".xlsx")
