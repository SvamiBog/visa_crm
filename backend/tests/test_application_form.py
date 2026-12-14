"""The case's page «Для анкеты» (backlog 2.4.1, app/api/application_form.py): the 32 fields of
the Schengen form from the card, the passport and the case, behind the FORM_AUTOFILL flag
and the «form_autofill» module, under the employee's limits and the workspace's RLS."""

import json
import logging
import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from tests.support.helpers import MakeUser, give_cases
from tests.test_cases import as_specialist, new_contact, open_case
from tests.test_employee_cases import EMPLOYEE, switch_to, with_employee
from tests.test_employee_limits import events, set_limits

LOCALES = Path(__file__).resolve().parents[2] / "frontend" / "src" / "locales"
PASSPORT = {
    "passport_number": "MP0000014",
    "passport_issued_on": "2021-06-05",
    "passport_expires_on": "2031-06-05",
    "passport_issued_by": "MINISTRY OF INTERNAL AFFAIRS",
    "nationality": "BY",
    "sex": "F",
    "personal_number": "4140389A001PB0",
    "birth_place": "MINSK",
}
# The names of the fields as the form has them: Regulation (EC) No 810/2009, Annex I as
# replaced by Regulation (EU) 2019/1155 (EUR-Lex).
OFFICIAL_EN = {
    1: "Surname (Family name)",
    2: "Surname at birth (Former family name(s))",
    3: "First name(s) (Given name(s))",
    4: "Date of birth (day-month-year)",
    5: "Place of birth",
    6: "Country of birth",
    7: "Current nationality",
    8: "Sex",
    9: "Civil status",
    10: "Parental authority (in case of minors) /legal guardian (surname, first name, "
    "address, if different from applicant's, telephone no., e-mail address, and nationality)",
    11: "National identity number, where applicable",
    12: "Type of travel document",
    13: "Number of travel document",
    14: "Date of issue",
    15: "Valid until",
    16: "Issued by (country)",
    17: "Personal data of the family member who is an EU, EEA or CH citizen if applicable",
    18: "Family relationship with an EU, EEA or CH citizen if applicable",
    19: "Applicant's home address and e-mail address",
    20: "Residence in a country other than the country of current nationality",
    21: "Current occupation",
    22: "Employer and employer's address and telephone number. For students, name and "
    "address of educational establishment",
    23: "Purpose(s) of the journey",
    24: "Additional information on purpose of stay",
    25: "Member State of main destination (and other Member States of destination, if applicable)",
    26: "Member State of first entry",
    27: "Number of entries requested",
    28: "Fingerprints collected previously for the purpose of applying for a Schengen visa",
    29: "Entry permit for the final country of destination, where applicable",
    30: "Surname and first name of the inviting person(s) in the Member State(s). If not "
    "applicable, name of hotel(s) or temporary accommodation(s) in the Member State(s)",
    31: "Name and address of inviting company/organisation",
    32: "Cost of travelling and living during the applicant's stay is covered",
}


def form_url(case_id: str) -> str:
    return f"/api/cases/{case_id}/application-form"


async def form_on(owner_engine: AsyncEngine, tenant_id: uuid.UUID | None, email=None) -> None:
    """A stage 2 module: the admin turns it on for the workspace, the specialist for an
    employee."""
    on = "modules = array_append(modules, 'form_autofill')"
    async with owner_engine.begin() as conn:
        await conn.execute(text(f"UPDATE tenants SET {on} WHERE id = :t"), {"t": tenant_id})
        if email:
            await conn.execute(text(f"UPDATE users SET {on} WHERE email = :e"), {"e": email})


async def family(client: AsyncClient) -> dict[str, dict]:
    """Alina, Pavel and Eva filed together for Spain; the hotel is booked in Pavel's case."""
    alina = await new_contact(
        client,
        last_name="Демидович",
        first_name="Алина",
        last_name_latin="DZEMIDOVICH",
        first_name_latin="ALINA",
        birth_date="1989-03-14",
        email="alina.demo@example.com",
        phone="+375290001414",
        passport=PASSPORT,
        questionnaire={
            "visas": [
                {
                    "kind": "schengen",
                    "country": "PL",
                    "valid_from": "2023-05-01",
                    "valid_to": "2024-04-30",
                },
                {
                    "kind": "uk",
                    "country": "GB",
                    "valid_from": "2024-05-01",
                    "valid_to": "2024-10-31",
                },
                {
                    "kind": "schengen",
                    "country": "FR",
                    "valid_from": "2025-08-20",
                    "valid_to": "2027-08-19",
                },
            ]
        },
    )
    pavel = await new_contact(client, last_name="Демидович", first_name="Павел")
    eva = await new_contact(client, last_name="Демидович", first_name="Ева")
    purpose = await client.post(
        "/api/dictionaries/purposes", json={"name": "Отдых у моря", "kind": "tourism"}
    )
    response = await open_case(
        client,
        alina["id"],
        "ES",
        purpose_id=purpose.json()["id"],
        applicants=[{"contact_id": c["id"]} for c in (alina, pavel, eva)],
    )
    assert response.status_code == 201, response.text
    cases = {c["contact_id"]: c for c in response.json()}
    hotel = {"kind": "hotel", "place": "Hotel Demo Mar, Carrer de Prova 12, Barcelona"}
    booked = await client.post(
        f"/api/cases/{cases[pavel['id']]['id']}/bookings",
        json=hotel | {"starts_on": "2027-01-15", "ends_on": "2027-01-22"},
    )
    assert booked.status_code == 201, booked.text
    return {
        "alina": cases[alina["id"]],
        "pavel": cases[pavel["id"]],
        "eva": cases[eva["id"]],
    }


def row(page: dict, num: int) -> dict:
    [found] = [r for r in page["rows"] if r["num"] == num]
    return found


async def test_the_page_gives_the_32_fields_of_the_case_with_its_group(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await form_on(owner_engine, await as_specialist(client, make_user))
    cases = await family(client)

    response = await client.get(form_url(cases["alina"]["id"]))

    assert response.status_code == 200, response.text
    page = response.json()
    assert (page["number"], page["full_name"], page["destination"], page["purpose"]) == (
        cases["alina"]["number"],
        "Демидович Алина",
        "ES",
        "Отдых у моря",
    )
    assert [(g["case_id"], g["number"], g["full_name"]) for g in page["group"]] == [
        (cases["pavel"]["id"], cases["pavel"]["number"], "Демидович Павел"),
        (cases["eva"]["id"], cases["eva"]["number"], "Демидович Ева"),
    ]
    assert [r["num"] for r in page["rows"]] == list(range(1, 33))
    # 2.4.1's 14 and the address, the work and the trip's dates of 2.4.2, none given yet.
    assert (page["filled"], page["kept"]) == (13, 17)
    assert row(page, 13)["values"] == [
        {
            "kind": "text",
            "value": "MP0000014",
            "fill": None,
            "not_latin": False,
            "part": None,
            "detail": None,
            "starts_on": None,
            "ends_on": None,
            "case_id": None,
            "case_number": None,
            "full_name": None,
        }
    ]
    assert [(v["value"], v["detail"]) for v in row(page, 16)["values"]] == [
        ("BY", "MINISTRY OF INTERNAL AFFAIRS")
    ]
    assert [(v["value"], v["detail"]) for v in row(page, 23)["values"]] == [
        ("Отдых у моря", "tourism")
    ]
    assert [(v["value"], v["starts_on"]) for v in row(page, 28)["values"]] == [
        ("FR", "2025-08-20"),
        ("PL", "2023-05-01"),
    ]
    # Alina's case has no hotel: Pavel's, marked as his.
    assert [(v["value"], v["case_number"], v["full_name"]) for v in row(page, 30)["values"]] == [
        (
            "Hotel Demo Mar, Carrer de Prova 12, Barcelona",
            cases["pavel"]["number"],
            "Демидович Павел",
        )
    ]
    assert row(page, 2) == {
        "num": 2,
        "kind": "not_kept",
        "filled": False,
        "values": [],
        "notes": [],
    }

    # Pavel's card has nothing yet: his kept fields say where to enter them.
    pavels = (await client.get(form_url(cases["pavel"]["id"]))).json()
    assert (pavels["filled"], pavels["kept"]) == (2, 17)  # the purpose and the country
    assert [v["fill"] for v in row(pavels, 19)["values"]] == ["address", "email", "phone"]
    assert [v["case_number"] for v in row(pavels, 30)["values"]] == [None]


async def test_a_latin_field_typed_in_cyrillic_is_shown_to_be_fixed(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await form_on(owner_engine, await as_specialist(client, make_user))
    contact = await new_contact(
        client,
        last_name="Демидович",
        first_name="Алина",
        last_name_latin="ДЕМИДОВИЧ",
        first_name_latin="ALINA",
        passport=PASSPORT | {"birth_place": "Минск"},
    )
    opened = await open_case(client, contact["id"], "ES")
    assert opened.status_code == 201, opened.text

    page = (await client.get(form_url(opened.json()[0]["id"]))).json()

    assert [
        (v["value"], v["not_latin"], v["fill"])
        for num in (1, 3, 5)
        for v in row(page, num)["values"]
    ] == [
        ("ДЕМИДОВИЧ", True, "last_name_latin"),
        ("ALINA", False, None),
        ("Минск", True, "birth_place"),
    ]
    assert [row(page, num)["filled"] for num in (1, 3, 5)] == [False, True, False]


async def test_another_workspace_and_an_employee_get_only_their_own_cases(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await with_employee(client, make_user, owner_engine)
    await form_on(owner_engine, tenant_id, EMPLOYEE)
    cases = await family(client)
    stranger = await new_contact(client, last_name="Петров", first_name="Иван")
    [strangers] = (await open_case(client, stranger["id"])).json()
    await give_cases(owner_engine, EMPLOYEE, cases["alina"]["id"])

    await switch_to(client, EMPLOYEE)
    # The group of a given case is the employee's to see; another case is not there.
    assert (await client.get(form_url(cases["eva"]["id"]))).status_code == 200
    hidden = await client.get(form_url(strangers["id"]))
    assert (hidden.status_code, hidden.json()["detail"]) == (404, "not_found")

    client.cookies.clear()
    tenant_b = await as_specialist(client, make_user, "boris@example.com")
    await form_on(owner_engine, tenant_b)
    for case_id in (cases["alina"]["id"], str(uuid.uuid4())):
        foreign = await client.get(form_url(case_id))
        assert (foreign.status_code, foreign.json()["detail"]) == (404, "not_found")


async def test_an_employee_opening_the_page_opens_the_card_and_the_log_has_only_ids(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    caplog: pytest.LogCaptureFixture,
):
    tenant_id = await with_employee(client, make_user, owner_engine)
    await form_on(owner_engine, tenant_id, EMPLOYEE)
    cases = await family(client)
    # Eva has only a flight and a cancelled hotel: nothing to borrow, her card stays shut.
    eva_bookings = f"/api/cases/{cases['eva']['id']}/bookings"
    flight = await client.post(eva_bookings, json={"kind": "flight", "place": "MSQ-BCN"})
    assert flight.status_code == 201, flight.text
    hotel = await client.post(eva_bookings, json={"kind": "hotel", "place": "Gone Hotel"})
    assert hotel.status_code == 201, hotel.text
    cancelled = await client.patch(
        f"/api/bookings/{hotel.json()['id']}", json={"status": "cancelled"}
    )
    assert cancelled.status_code == 200, cancelled.text
    await give_cases(owner_engine, EMPLOYEE, cases["alina"]["id"])
    await switch_to(client, EMPLOYEE)

    with caplog.at_level(logging.DEBUG):
        response = await client.get(form_url(cases["alina"]["id"]))

    assert response.status_code == 200, response.text
    # Alina's card, and Pavel's, whose hotel field 30 borrows; not Eva's.
    viewed = await events(owner_engine, "contacts.viewed")
    assert [str(v.target_id) for v in viewed] == [
        cases["alina"]["contact_id"],
        cases["pavel"]["contact_id"],
    ]
    logged = caplog.text + json.dumps([v.details for v in viewed], ensure_ascii=False)
    for value in ("MP0000014", "DZEMIDOVICH", "alina.demo", "375290001414", "Демидович", "Hotel"):
        assert value not in logged


async def test_hotels_borrowed_from_the_group_open_their_clients_cards(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await with_employee(client, make_user, owner_engine)
    await form_on(owner_engine, tenant_id, EMPLOYEE)
    cases = await family(client)
    await give_cases(owner_engine, EMPLOYEE, cases["alina"]["id"])
    await set_limits(client, owner_engine, daily_card_limit=1)
    await switch_to(client, EMPLOYEE)

    # Alina's card is the one card of the day: Pavel's hotel is past the limit.
    refused = await client.get(form_url(cases["alina"]["id"]))
    assert (refused.status_code, refused.json()["detail"]) == (429, "card_limit_reached")
    viewed = await events(owner_engine, "contacts.viewed")
    assert [str(v.target_id) for v in viewed] == [cases["alina"]["contact_id"]]

    # With a hotel of her own nothing is borrowed, and her card is already open today.
    await switch_to(client, "anna@example.com")
    booked = await client.post(
        f"/api/cases/{cases['alina']['id']}/bookings",
        json={"kind": "hotel", "place": "Own Hotel, Girona"},
    )
    assert booked.status_code == 201, booked.text
    await switch_to(client, EMPLOYEE)
    page = await client.get(form_url(cases["alina"]["id"]))
    assert page.status_code == 200, page.text
    assert [v["value"] for v in row(page.json(), 30)["values"]] == ["Own Hotel, Girona"]
    assert len(await events(owner_engine, "contacts.viewed")) == 1


async def test_without_the_module_the_page_is_refused(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await with_employee(client, make_user, owner_engine)
    cases = await family(client)
    await give_cases(owner_engine, EMPLOYEE, cases["alina"]["id"])

    # Not in the workspace.
    refused = await client.get(form_url(cases["alina"]["id"]))
    assert (refused.status_code, refused.json()["detail"]) == (403, "module_disabled")

    # In the workspace, not given to the employee.
    await form_on(owner_engine, tenant_id)
    assert (await client.get(form_url(cases["alina"]["id"]))).status_code == 200
    await switch_to(client, EMPLOYEE)
    refused = await client.get(form_url(cases["alina"]["id"]))
    assert (refused.status_code, refused.json()["detail"]) == (403, "module_disabled")
    assert "form_autofill" not in (await client.get("/api/workspace")).json()["modules"]


async def test_with_the_flag_off_the_page_is_not_found(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, environment
):
    await form_on(owner_engine, await as_specialist(client, make_user))
    cases = await family(client)
    assert (await client.get("/api/workspace")).json()["form_autofill"] is True

    environment(FORM_AUTOFILL="false")

    off = await client.get(form_url(cases["alina"]["id"]))
    assert (off.status_code, off.json()["detail"]) == (404, "not_found")
    assert (await client.get("/api/workspace")).json()["form_autofill"] is False
    # Even for a stranger: a switched-off page tells nothing more than «not found».
    client.cookies.clear()
    assert (await client.get(form_url(cases["alina"]["id"]))).status_code == 404


@pytest.mark.parametrize("env", ["local", "staging", "production"])
def test_unset_the_flag_is_on_at_the_stands_and_off_in_production(
    env: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("FORM_AUTOFILL", raising=False)
    key = "test-only-server-key-0123456789abcdef"
    assert Settings(env=env, secret_key=key).form_autofill_enabled is (env != "production")
    assert Settings(env=env, secret_key=key, form_autofill=True).form_autofill_enabled
    assert not Settings(env=env, secret_key=key, form_autofill=False).form_autofill_enabled


def test_the_32_field_names_are_in_both_locales_and_english_is_the_official_text():
    prefix = "visaForm.field."
    names = {}
    for language in ("ru", "en"):
        keys = json.loads((LOCALES / f"{language}.json").read_text("utf-8"))
        names[language] = {
            k.removeprefix(prefix): v for k, v in keys.items() if k.startswith(prefix)
        }

    for language, fields in names.items():
        assert list(fields) == [str(num) for num in range(1, 33)], language
        assert all(name.strip() for name in fields.values()), language
    assert {int(num): name for num, name in names["en"].items()} == OFFICIAL_EN
