"""The windows of the page «Для анкеты» that keep the client's home address and work and
the case's trip dates (backlog 2.4.2, app/api/applicant_data.py): behind APPLICANT_DATA on
top of FORM_AUTOFILL, the same modules and access as the page, a window opened before a
change is refused, and the address and the work never outlive the client's cases."""

import json
import logging
import uuid

import pytest
import sentry_sdk
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api import applicant_data as router
from app.core import error_reports
from app.core.config import Settings
from tests.support.helpers import MakeUser, give_cases
from tests.test_application_form import family, form_on, form_url, row
from tests.test_cases import as_specialist, new_contact, open_case
from tests.test_employee_cases import EMPLOYEE, switch_to, with_employee
from tests.test_employee_limits import events, set_limits
from tests.test_error_reports import DSN, SERVER_KEY, Collected

HOME = {
    "country": "BY",
    "city": "Minsk",
    "postcode": "220030",
    "street": "vul. Lenina",
    "house": "5",
    "flat": "12",
}
JOB = {
    "occupation": "Software engineer",
    "employer": "Demo Soft LLC",
    "employer_address": "vul. Surganava 2, Minsk",
    "employer_phone": "+375 17 000-00-00",
}
VALUES = ("Lenina", "220030", "Software", "Demo Soft", "Surganava", "000-00-00")


def address_url(case_id: str) -> str:
    return f"{form_url(case_id)}/address"


def work_url(case_id: str) -> str:
    return f"{form_url(case_id)}/work"


def trip_url(case_id: str) -> str:
    return f"{form_url(case_id)}/trip"


def kept_url(case_id: str) -> str:
    return f"{form_url(case_id)}/applicant-data"


def taken_url(case_id: str, member_id: str) -> str:
    """«Взять у …»: the address of another applicant of the case's group."""
    return f"{form_url(case_id)}/group-address/{member_id}"


async def page(client: AsyncClient, case_id: str) -> dict:
    response = await client.get(form_url(case_id))
    assert response.status_code == 200, response.text
    return response.json()


async def save(client: AsyncClient, url: str, body: dict, case_id: str | None = None) -> None:
    """A window sends back the stamp of the page it was opened from."""
    seen = (await page(client, case_id))["applicant_data_at"] if case_id else None
    response = await client.put(url, json=body | {"seen": seen})
    assert response.status_code == 204, response.text


async def stored(owner_engine: AsyncEngine, contact_id: str) -> tuple[dict, object]:
    async with owner_engine.connect() as conn:
        found = await conn.execute(
            text("SELECT applicant_data, applicant_data_at FROM contacts WHERE id = :id"),
            {"id": contact_id},
        )
        return tuple(found.one())  # type: ignore[return-value]


async def test_the_address_and_the_work_are_the_persons_and_show_on_each_of_their_cases(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await form_on(owner_engine, await as_specialist(client, make_user))
    cases = await family(client)
    alina = cases["alina"]
    [second] = (await open_case(client, alina["contact_id"], "IT")).json()

    await save(client, address_url(alina["id"]), HOME)
    await save(client, work_url(alina["id"]), JOB, alina["id"])
    await save(
        client, trip_url(alina["id"]), {"arrival_on": "2027-01-15", "departure_on": "2027-01-22"}
    )

    # The other case of the same client shows them; its trip is its own.
    other = await page(client, second["id"])
    assert other["applicant_data"] is True
    assert other["address"] == HOME
    assert other["work"] == JOB
    assert (other["arrival_on"], other["departure_on"]) == (None, None)
    assert [(v["part"], v["value"]) for v in row(other, 19)["values"]] == [
        ("wholeAddress", "vul. Lenina 5-12, 220030 Minsk, Belarus"),
        ("country", "BY"),
        ("city", "Minsk"),
        ("postcode", "220030"),
        ("street", "vul. Lenina"),
        ("house", "5"),
        ("flat", "12"),
        ("email", "alina.demo@example.com"),
        ("phone", "+375290001414"),
    ]
    assert [v["value"] for v in row(other, 21)["values"]] == ["Software engineer"]
    assert [(v["part"], v["value"]) for v in row(other, 22)["values"]] == [
        ("employer", "Demo Soft LLC"),
        ("address", "vul. Surganava 2, Minsk"),
        ("phone", "+375 17 000-00-00"),
    ]
    assert [v["fill"] for v in row(other, 27)["values"]] == ["trip"]
    assert row(other, 27)["notes"] == ["entries"]

    own = await page(client, alina["id"])
    assert [(v["part"], v["value"]) for v in row(own, 27)["values"]] == [
        ("arrival", "2027-01-15"),
        ("departure", "2027-01-22"),
    ]
    # 2.4.1's 14 and the address, the work and the dates: everything kept is filled.
    assert (own["filled"], own["kept"]) == (17, 17)
    # Kept as sent, nothing on the card's own answer.
    data, stamp = await stored(owner_engine, alina["contact_id"])
    assert data == {"address": HOME, "work": JOB}
    assert stamp is not None
    card = (await client.get(f"/api/contacts/{alina['contact_id']}")).json()
    assert not {"applicant_data", "address", "work"} & {*card, *card["contact"]}
    assert not [value for value in VALUES if value in json.dumps(card)]


async def test_only_the_parts_given_are_kept_and_blank_ones_are_left_out(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await form_on(owner_engine, await as_specialist(client, make_user))
    contact = await new_contact(client, last_name="Демидович", first_name="Павел")
    [case] = (await open_case(client, contact["id"], "ES")).json()

    await save(client, address_url(case["id"]), {"country": "BY", "city": " Minsk ", "flat": " "})
    await save(client, work_url(case["id"]), {"occupation": "Student", "employer": ""}, case["id"])

    form = await page(client, case["id"])
    assert form["address"] == {
        "country": "BY",
        "city": "Minsk",
        "postcode": None,
        "street": None,
        "house": None,
        "flat": None,
    }
    assert [(v["part"], v["value"]) for v in row(form, 19)["values"]][:3] == [
        ("wholeAddress", "Minsk, Belarus"),
        ("country", "BY"),
        ("city", "Minsk"),
    ]
    # No employer: field 22 waits for it.
    assert [(v["value"], v["fill"]) for v in row(form, 22)["values"]] == [(None, "work")]
    assert (await stored(owner_engine, contact["id"]))[0] == {
        "address": {"country": "BY", "city": "Minsk"},
        "work": {"occupation": "Student"},
    }


async def test_the_dates_go_to_the_group_only_with_the_mark_and_not_past_a_result(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    caplog: pytest.LogCaptureFixture,
):
    await form_on(owner_engine, await as_specialist(client, make_user))
    cases = await family(client)
    alina, pavel, eva = cases["alina"], cases["pavel"], cases["eva"]
    result = await client.patch(
        f"/api/cases/{eva['id']}", json={"outcome": "visa", "decided_on": "2026-11-01"}
    )
    assert result.status_code == 200, result.text
    assert [g["has_result"] for g in (await page(client, alina["id"]))["group"]] == [False, True]

    dates = {"arrival_on": "2027-01-15", "departure_on": "2027-01-22"}
    await save(client, trip_url(alina["id"]), dates)
    assert (await page(client, pavel["id"]))["arrival_on"] is None

    with caplog.at_level(logging.DEBUG):
        await save(client, trip_url(alina["id"]), dates | {"same_for_group": True})
    assert ((await page(client, pavel["id"]))["arrival_on"]) == "2027-01-15"
    assert (await page(client, eva["id"]))["arrival_on"] is None
    # Alina's dates did not change the second time: only Pavel's case is logged again.
    updated = [
        e for e in await events(owner_engine, "cases.updated") if "trip" in e.details["fields"]
    ]
    assert [(str(e.target_id), e.details["fields"]) for e in updated] == [
        (alina["id"], "trip_arrival_on,trip_departure_on"),
        (pavel["id"], "trip_arrival_on,trip_departure_on"),
    ]
    assert "2027-01-15" not in caplog.text + json.dumps([e.details for e in updated])

    backwards = await client.put(
        trip_url(alina["id"]), json={"arrival_on": "2027-01-22", "departure_on": "2027-01-15"}
    )
    assert (backwards.status_code, backwards.json()["detail"]) == (422, "departure_before_arrival")
    one_day = await client.put(
        trip_url(alina["id"]), json={"arrival_on": "2027-01-15", "departure_on": "2027-01-15"}
    )
    assert one_day.status_code == 204, one_day.text
    for missing in ({"arrival_on": "2027-01-15"}, {"departure_on": "2027-01-22"}):
        refused = await client.put(trip_url(alina["id"]), json=missing)
        assert refused.status_code == 422, refused.text


async def test_an_address_is_taken_from_another_of_the_group_only_when_asked(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """«Взять у …» (owner's decision 2026-12-15): the page says who of the group has an address,
    never the address; the window asks for one member's, which writes nothing and opens that
    member's card for an employee's daily limit."""
    tenant_id = await with_employee(client, make_user, owner_engine)
    await form_on(owner_engine, tenant_id, EMPLOYEE)
    cases = await family(client)
    alina, pavel, eva = cases["alina"], cases["pavel"], cases["eva"]
    stranger = await new_contact(client, last_name="Петров", first_name="Иван")
    [strangers] = (await open_case(client, stranger["id"])).json()
    await save(client, address_url(alina["id"]), HOME)

    group = (await page(client, eva["id"]))["group"]
    assert [(g["case_id"], g["has_address"]) for g in group] == [
        (alina["id"], True),
        (pavel["id"], False),
    ]
    assert not any(value in json.dumps(group) for value in VALUES)

    taken = await client.get(taken_url(eva["id"], alina["id"]))
    assert (taken.status_code, taken.json()) == (200, HOME)
    assert (await stored(owner_engine, eva["contact_id"]))[0] == {}
    # Nobody else's: a member without one, the case itself, a case of no group or of none.
    for case_id, member_id in (
        (eva["id"], pavel["id"]),
        (eva["id"], eva["id"]),
        (eva["id"], strangers["id"]),
        (strangers["id"], alina["id"]),
        (eva["id"], str(uuid.uuid4())),
    ):
        refused = await client.get(taken_url(case_id, member_id))
        assert (refused.status_code, refused.json()["detail"]) == (404, "not_found")

    await give_cases(owner_engine, EMPLOYEE, eva["id"])
    await set_limits(client, owner_engine, daily_card_limit=1)
    await switch_to(client, EMPLOYEE)
    taken = await client.get(taken_url(eva["id"], alina["id"]))
    assert (taken.status_code, taken.json()) == (200, HOME)
    viewed = await events(owner_engine, "contacts.viewed")
    assert [str(v.target_id) for v in viewed] == [alina["contact_id"]]
    hidden = await client.get(taken_url(strangers["id"], alina["id"]))
    assert (hidden.status_code, hidden.json()["detail"]) == (404, "not_found")


async def test_the_consultations_planned_trip_is_given_as_a_hint_only(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await form_on(owner_engine, await as_specialist(client, make_user))
    contact = await new_contact(client, last_name="Демидович", first_name="Павел")
    held = await client.post(
        f"/api/contacts/{contact['id']}/consultations",
        json={"held_on": "2026-11-10", "decision": "yes", "trip_planned_on": "2027-01-15"},
    )
    assert held.status_code == 201, held.text
    opened = await open_case(client, contact["id"], "ES", consultation_id=held.json()["id"])
    assert opened.status_code == 201, opened.text

    form = await page(client, opened.json()[0]["id"])

    assert form["trip_planned_on"] == "2027-01-15"
    assert (form["arrival_on"], form["departure_on"]) == (None, None)
    assert [v["fill"] for v in row(form, 27)["values"]] == ["trip"]


async def test_a_window_opened_before_a_change_or_a_removal_is_refused(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await form_on(owner_engine, await as_specialist(client, make_user))
    contact = await new_contact(client, last_name="Демидович", first_name="Павел")
    [case] = (await open_case(client, contact["id"], "ES")).json()
    opened = (await page(client, case["id"]))["applicant_data_at"]
    assert opened is None

    await save(client, address_url(case["id"]), HOME)
    # Another window opened at the same time, before the address was there.
    late = await client.put(work_url(case["id"]), json=JOB | {"seen": opened})
    assert (late.status_code, late.json()["detail"]) == (409, "applicant_data_changed")

    stamp = (await page(client, case["id"]))["applicant_data_at"]
    # Saving the same again changes nothing and keeps the stamp.
    same = await client.put(address_url(case["id"]), json=HOME | {"seen": stamp})
    assert same.status_code == 204, same.text
    assert (await page(client, case["id"]))["applicant_data_at"] == stamp

    removed = await client.delete(kept_url(case["id"]))
    assert removed.status_code == 204, removed.text
    back = await client.put(address_url(case["id"]), json=HOME | {"seen": stamp})
    assert (back.status_code, back.json()["detail"]) == (409, "applicant_data_changed")
    assert (await stored(owner_engine, contact["id"]))[0] == {}


async def test_the_address_and_the_work_are_checked_and_no_value_is_sent_back(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await form_on(owner_engine, await as_specialist(client, make_user))
    contact = await new_contact(client, last_name="Демидович", first_name="Павел")
    [case] = (await open_case(client, contact["id"], "ES")).json()

    unknown = await client.put(address_url(case["id"]), json=HOME | {"country": "XX"})
    assert (unknown.status_code, unknown.json()["detail"]) == (422, "unknown_country")
    for wrong in (
        {"country": "by"},
        {"city": "   "},
        {"city": None},
        {"postcode": "2" * 21},
        {"street": "Lenina" * 34},
        {"house": "5" * 21},
    ):
        refused = await client.put(address_url(case["id"]), json=HOME | wrong)
        assert refused.status_code == 422, wrong
        assert not any(value in refused.text for value in VALUES), refused.text
    for wrong in (
        {"occupation": ""},
        {"occupation": "x" * 101},
        {"employer_phone": "0" * 41},
        {"employer_address": "Surganava" * 34},
    ):
        refused = await client.put(work_url(case["id"]), json=JOB | wrong)
        assert refused.status_code == 422, wrong
        assert not any(value in refused.text for value in VALUES), refused.text
    assert (await stored(owner_engine, contact["id"]))[0] == {}


async def test_a_write_that_fails_reaches_the_error_report_and_the_log_without_values(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """An error may quote what it could not save, as asyncpg names a value: the 500 is
    reported and logged without it (app/core/server_errors.py, app/core/error_reports.py)."""
    await form_on(owner_engine, await as_specialist(client, make_user))
    contact = await new_contact(client, last_name="Демидович", first_name="Павел")
    [case] = (await open_case(client, contact["id"], "ES")).json()

    def fail(before: object, after: object, fields: object) -> list[str]:
        raise ValueError(f"could not save {after}")

    monkeypatch.setattr(router, "changed_fields", fail)
    sent_to = Collected()
    settings = Settings(env="staging", secret_key=SERVER_KEY, sentry_dsn=DSN)
    assert error_reports.start_error_reports(settings, transport=sent_to)
    # Alembic's logging config switches off the loggers made before it.
    monkeypatch.setattr(logging.getLogger("app.core.server_errors"), "disabled", False)
    try:
        with caplog.at_level(logging.DEBUG):
            failed = await client.put(address_url(case["id"]), json=HOME)
        sentry_sdk.flush()
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)

    assert failed.status_code == 500
    [event] = sent_to.events
    assert event["exception"]["values"][-1]["type"] == "ValueError"
    assert "failed: ValueError" in caplog.text
    sent = json.dumps(event, ensure_ascii=False) + caplog.text + failed.text
    assert not any(value in sent for value in VALUES)
    assert (await stored(owner_engine, contact["id"]))[0] == {}


async def test_a_client_without_a_case_has_nowhere_to_keep_them(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """Only a case's page writes them: the card refuses them, and the case is gone with the
    last one."""
    await form_on(owner_engine, await as_specialist(client, make_user))
    contact = await new_contact(client, last_name="Демидович", first_name="Павел")
    url = f"/api/contacts/{contact['id']}"
    card = await client.patch(url, json={"applicant_data": {"address": HOME}, "address": HOME})
    assert card.status_code in (200, 422), card.text
    created = await client.post(
        "/api/contacts", json={"last_name": "Демидович", "first_name": "Ева", "address": HOME}
    )
    assert created.status_code in (201, 422), created.text
    [case] = (await open_case(client, contact["id"], "ES")).json()
    assert (await client.delete(f"/api/cases/{case['id']}")).status_code == 204

    gone = await client.put(address_url(case["id"]), json=HOME)
    assert (gone.status_code, gone.json()["detail"]) == (404, "not_found")
    assert (await stored(owner_engine, contact["id"]))[0] == {}
    if created.status_code == 201:
        assert (await stored(owner_engine, created.json()["id"]))[0] == {}


async def test_removing_them_keeps_the_card_the_passport_and_the_dates_and_logs_only_names(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    caplog: pytest.LogCaptureFixture,
):
    tenant_id = await with_employee(client, make_user, owner_engine)
    await form_on(owner_engine, tenant_id, EMPLOYEE)
    cases = await family(client)
    alina = cases["alina"]
    await give_cases(owner_engine, EMPLOYEE, alina["id"])
    await switch_to(client, EMPLOYEE)

    with caplog.at_level(logging.DEBUG):
        await save(client, address_url(alina["id"]), HOME)
        await save(client, work_url(alina["id"]), JOB, alina["id"])
        await save(
            client,
            trip_url(alina["id"]),
            {"arrival_on": "2027-01-15", "departure_on": "2027-01-22"},
        )
        removed = await client.delete(kept_url(alina["id"]))
        assert removed.status_code == 204, removed.text
        # Nothing left: nothing more to log.
        assert (await client.delete(kept_url(alina["id"]))).status_code == 204

    form = await page(client, alina["id"])
    assert (form["address"], form["work"]) == (None, None)
    assert form["arrival_on"] == "2027-01-15"
    assert [v["value"] for v in row(form, 13)["values"]] == ["MP0000014"]
    updated = await events(owner_engine, "contacts.applicant_data_updated")
    deleted = await events(owner_engine, "contacts.applicant_data_deleted")
    assert [(e.details["group"], e.details["fields"]) for e in updated] == [
        ("address", "country,city,postcode,street,house,flat"),
        ("work", "occupation,employer,employer_address,employer_phone"),
    ]
    assert [e.details for e in deleted] == [{"case": alina["id"], "groups": "address,work"}]
    assert {str(e.target_id) for e in updated + deleted} == {alina["contact_id"]}
    logged = caplog.text + json.dumps([e.details for e in updated + deleted])
    assert not any(value in logged for value in VALUES)


async def test_the_last_case_takes_them_with_it_and_the_question_says_so(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await form_on(owner_engine, await as_specialist(client, make_user))
    contact = await new_contact(client, last_name="Демидович", first_name="Павел")
    [first] = (await open_case(client, contact["id"], "ES")).json()
    [last] = (await open_case(client, contact["id"], "IT")).json()
    await save(client, address_url(first["id"]), HOME)

    # Another case is left: the address stays.
    assert (await client.get(f"/api/cases/{first['id']}/deletion")).json()[
        "applicant_data"
    ] is False
    assert (await client.delete(f"/api/cases/{first['id']}")).status_code == 204
    assert (await stored(owner_engine, contact["id"]))[0] == {"address": HOME}

    question = (await client.get(f"/api/cases/{last['id']}/deletion")).json()
    assert question["applicant_data"] is True
    assert (await client.delete(f"/api/cases/{last['id']}")).status_code == 204

    data, stamp = await stored(owner_engine, contact["id"])
    assert (data, stamp is not None) == ({}, True)
    [deleted] = await events(owner_engine, "contacts.applicant_data_deleted")
    assert (str(deleted.target_id), deleted.details) == (
        contact["id"],
        {"groups": "address", "reason": "last_case"},
    )
    # The card stays, with nothing of the address on it.
    assert (await client.get(f"/api/contacts/{contact['id']}")).status_code == 200


async def test_a_card_deleted_with_its_cases_names_them_and_logs_no_removal_of_its_own(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await form_on(owner_engine, await as_specialist(client, make_user))
    contact = await new_contact(client, last_name="Демидович", first_name="Павел")
    [case] = (await open_case(client, contact["id"], "ES")).json()
    bare = await new_contact(client, last_name="Демидович", first_name="Ева")
    url = f"/api/contacts/{contact['id']}"
    assert (await client.get(f"{url}/deletion")).json()["applicant_data"] is False
    assert (await client.get(f"/api/contacts/{bare['id']}/deletion")).json()[
        "applicant_data"
    ] is False

    await save(client, work_url(case["id"]), JOB)
    assert (await client.get(f"{url}/deletion")).json()["applicant_data"] is True
    assert (await client.delete(url)).status_code == 204

    assert await events(owner_engine, "contacts.applicant_data_deleted") == []
    assert [str(e.target_id) for e in await events(owner_engine, "contacts.deleted")] == [
        contact["id"]
    ]


async def test_another_workspace_and_a_case_not_given_are_not_found(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await with_employee(client, make_user, owner_engine)
    await form_on(owner_engine, tenant_id, EMPLOYEE)
    cases = await family(client)
    stranger = await new_contact(client, last_name="Петров", first_name="Иван")
    [strangers] = (await open_case(client, stranger["id"])).json()
    await give_cases(owner_engine, EMPLOYEE, cases["alina"]["id"])
    await switch_to(client, EMPLOYEE)

    # The rest of a given case's group is the employee's to fill in, the dates too.
    await save(client, address_url(cases["eva"]["id"]), HOME)
    dates = {"arrival_on": "2027-01-15", "departure_on": "2027-01-22"}
    await save(client, trip_url(cases["alina"]["id"]), dates | {"same_for_group": True})
    for member in ("pavel", "eva"):
        assert (await page(client, cases[member]["id"]))["departure_on"] == "2027-01-22"
    for request in (
        client.put(address_url(strangers["id"]), json=HOME),
        client.put(work_url(strangers["id"]), json=JOB),
        client.put(
            trip_url(strangers["id"]),
            json={"arrival_on": "2027-01-15", "departure_on": "2027-01-22"},
        ),
        client.delete(kept_url(strangers["id"])),
    ):
        hidden = await request
        assert (hidden.status_code, hidden.json()["detail"]) == (404, "not_found")

    client.cookies.clear()
    tenant_b = await as_specialist(client, make_user, "boris@example.com")
    await form_on(owner_engine, tenant_b)
    for case_id in (cases["alina"]["id"], str(uuid.uuid4())):
        foreign = await client.put(address_url(case_id), json=HOME)
        assert (foreign.status_code, foreign.json()["detail"]) == (404, "not_found")
        gone = await client.delete(kept_url(case_id))
        assert (gone.status_code, gone.json()["detail"]) == (404, "not_found")
    assert (await stored(owner_engine, stranger["id"]))[0] == {}


async def test_an_employees_write_opens_the_card_for_the_daily_limit(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await with_employee(client, make_user, owner_engine)
    await form_on(owner_engine, tenant_id, EMPLOYEE)
    cases = await family(client)
    await give_cases(owner_engine, EMPLOYEE, cases["alina"]["id"])
    await set_limits(client, owner_engine, daily_card_limit=1)
    await switch_to(client, EMPLOYEE)

    await save(client, work_url(cases["eva"]["id"]), JOB)
    refused = await client.put(address_url(cases["pavel"]["id"]), json=HOME)
    assert (refused.status_code, refused.json()["detail"]) == (429, "card_limit_reached")
    viewed = await events(owner_engine, "contacts.viewed")
    assert [str(v.target_id) for v in viewed] == [cases["eva"]["contact_id"]]
    assert (await stored(owner_engine, cases["pavel"]["contact_id"]))[0] == {}


async def test_without_the_module_the_windows_are_refused(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await with_employee(client, make_user, owner_engine)
    cases = await family(client)
    await give_cases(owner_engine, EMPLOYEE, cases["alina"]["id"])

    refused = await client.put(address_url(cases["alina"]["id"]), json=HOME)
    assert (refused.status_code, refused.json()["detail"]) == (403, "module_disabled")
    await form_on(owner_engine, tenant_id)
    await switch_to(client, EMPLOYEE)
    refused = await client.delete(kept_url(cases["alina"]["id"]))
    assert (refused.status_code, refused.json()["detail"]) == (403, "module_disabled")


@pytest.mark.parametrize("flag", ["APPLICANT_DATA", "FORM_AUTOFILL"])
async def test_with_a_flag_off_the_windows_are_not_found_and_the_page_is_as_before(
    flag: str,
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    environment,
):
    await form_on(owner_engine, await as_specialist(client, make_user))
    cases = await family(client)
    alina = cases["alina"]
    await save(client, address_url(alina["id"]), HOME)

    environment(**{flag: "false"})

    for request in (
        client.put(address_url(alina["id"]), json=HOME),
        client.put(work_url(alina["id"]), json=JOB),
        client.put(
            trip_url(alina["id"]), json={"arrival_on": "2027-01-15", "departure_on": "2027-01-22"}
        ),
        client.delete(kept_url(alina["id"])),
    ):
        off = await request
        assert (off.status_code, off.json()["detail"]) == (404, "not_found")
    if flag == "APPLICANT_DATA":
        # The page of 2.4.1: no address, no rows 21, 22 and 27.
        form = await page(client, alina["id"])
        assert (form["applicant_data"], form["address"], form["applicant_data_at"]) == (
            False,
            None,
            None,
        )
        assert (form["filled"], form["kept"]) == (14, 14)
        assert [row(form, num)["kind"] for num in (21, 22, 27)] == ["not_kept"] * 3
        assert row(form, 19)["notes"] == ["address"]
    # Kept as it was.
    assert (await stored(owner_engine, alina["contact_id"]))[0] == {"address": HOME}


@pytest.mark.parametrize("env", ["local", "staging", "production"])
def test_unset_the_flag_is_on_at_the_stands_and_off_in_production_and_needs_form_autofill(
    env: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("APPLICANT_DATA", raising=False)
    monkeypatch.delenv("FORM_AUTOFILL", raising=False)
    key = "test-only-server-key-0123456789abcdef"

    def enabled(**flags: bool) -> bool:
        return Settings(env=env, secret_key=key, **flags).applicant_data_enabled

    assert enabled() is (env != "production")
    assert enabled(form_autofill=True, applicant_data=True)
    assert not enabled(form_autofill=True, applicant_data=False)
    assert not enabled(form_autofill=False, applicant_data=True)
