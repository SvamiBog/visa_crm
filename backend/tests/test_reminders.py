"""«Требует внимания» (backlog 1.11): reminders computed from clients, cases, bookings and
money; «Готово» hides one occurrence; the windows are the specialist's settings."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.support.helpers import MakeUser, give_cases, login, workspace_today


def day(n: int) -> str:
    return (workspace_today() + timedelta(days=n)).isoformat()


async def countries(client: AsyncClient) -> dict[str, str]:
    return {c["code"]: c["id"] for c in (await client.get("/api/reference/countries")).json()}


async def contact(client: AsyncClient, name: str, **fields) -> dict:
    response = await client.post("/api/contacts", json={"first_name": name, **fields})
    assert response.status_code == 201, response.text
    return response.json()


async def open_case(client: AsyncClient, codes: dict, person: dict, country: str, **case) -> dict:
    response = await client.post(
        f"/api/contacts/{person['id']}/cases",
        json={
            "destination_id": codes[country],
            "submission_country_id": codes["BY"],
            "applicants": [{"contact_id": person["id"]}],
        }
        | case,
    )
    assert response.status_code == 201, response.text
    return response.json()[0]


async def patch_case(client: AsyncClient, case: dict, **body) -> dict:
    response = await client.patch(f"/api/cases/{case['id']}", json=body)
    assert response.status_code == 200, response.text
    return response.json()


async def workspace_with_everything(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
) -> dict:
    """One client or registrar for every kind of reminder; returns them by name."""
    tenant_id = await make_user("anna@example.com")
    await login(client, "anna@example.com")
    codes = await countries(client)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE country_rules SET appeals_accepted = true, appeal_deadline_days = 14 "
                "WHERE destination_id = :lt AND submission_id = :by"
            ),
            {"lt": codes["LT"], "by": codes["BY"]},
        )

    today = workspace_today()
    birthday = (
        today.replace(year=1990) if (today.month, today.day) != (2, 29) else date(1992, 2, 29)
    )
    anna = await contact(client, "Анна", birth_date=birthday.isoformat())
    poland = await open_case(client, codes, anna, "PL")
    await patch_case(client, poland, submission_on=day(2))
    await client.patch(f"/api/cases/{poland['id']}/finance", json={"price": "500"})
    hotel = await client.post(
        f"/api/cases/{poland['id']}/bookings",
        json={
            "kind": "hotel",
            "place": "Отель, Краков",
            "starts_on": day(10),
            "ends_on": day(14),
            "free_cancel_until": day(1),
        },
    )
    assert hotel.status_code == 201, hotel.text

    boris = await contact(client, "Борис")
    thinking = await client.post(
        f"/api/contacts/{boris['id']}/consultations",
        json={"held_on": day(-40), "decision": "thinking"},
    )
    assert thinking.status_code == 201, thinking.text

    vera = await contact(client, "Вера")
    france = await open_case(client, codes, vera, "FR")
    sent = await client.post(f"/api/cases/{france['id']}/attempts", json={"sent_on": day(-57)})
    assert sent.status_code == 201, sent.text

    gleb = await contact(client, "Глеб")
    latvia = await open_case(client, codes, gleb, "LV")
    await patch_case(
        client,
        latvia,
        outcome="visa",
        decided_on=day(-100),
        visa_entries="multiple",
        visa_valid_from=day(-90),
        visa_valid_to=day(30),
    )

    dasha = await contact(client, "Даша")
    lithuania = await open_case(client, codes, dasha, "LT")
    await patch_case(client, lithuania, outcome="refusal", decided_on=day(-2))

    registrar = await client.post(
        "/api/dictionaries/registrars",
        json={"name": "Иван", "kind": "individual", "currency": "EUR", "low_balance": "100"},
    )
    assert registrar.status_code == 201, registrar.text
    return {"tenant_id": tenant_id, "anna": anna, "boris": boris, "poland": poland}


def by_kind(items: list[dict]) -> dict[str, dict]:
    return {item["kind"]: item for item in items}


async def test_the_attention_list(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    made = await workspace_with_everything(client, make_user, owner_engine)
    items = (await client.get("/api/reminders")).json()
    found = by_kind(items)
    assert set(found) == {
        "birthday",
        "submission",
        "balance_due",
        "application_deadline",
        "booking_deadline",
        "thinking",
        "visa_expires",
        "appeal",
        "registrar_advance",
    }
    assert (found["submission"]["due_on"], found["submission"]["days_left"]) == (day(2), 2)
    assert found["balance_due"]["amount"] == "500.00"
    assert (found["application_deadline"]["due_on"], found["booking_deadline"]["due_on"]) == (
        day(3),
        day(1),
    )
    assert found["appeal"]["due_on"] == day(12)
    assert (found["visa_expires"]["contact_name"], found["thinking"]["contact_name"]) == (
        "Глеб",
        "Борис",
    )
    advance = found["registrar_advance"]
    assert (advance["key"], advance["amount"], advance["currency"]) == (None, "0.00", "EUR")
    # Overdue and nearest first; the registrar's advance has no date and goes last.
    dated = [i["days_left"] for i in items if i["days_left"] is not None]
    assert dated == sorted(dated) and items[-1]["kind"] == "registrar_advance"
    assert found["thinking"]["since"] == day(-40)
    # Keys name ids and days only.
    assert found["submission"]["key"] == f"submission:{made['poland']['id']}:{day(-1)}"

    # «Готово» hides that occurrence for the whole workspace.
    done = await client.post("/api/reminders/dismiss", json={"key": found["submission"]["key"]})
    assert done.status_code == 204
    left = by_kind((await client.get("/api/reminders")).json())
    assert "submission" not in left and "balance_due" in left
    again = await client.post("/api/reminders/dismiss", json={"key": found["submission"]["key"]})
    assert again.status_code == 404  # no longer shown
    bad = await client.post("/api/reminders/dismiss", json={"key": "submission:1:2026-01-01"})
    assert bad.status_code == 422 and bad.json()["detail"] == "invalid_reminder"

    # In the client card: that client's reminders, without the registrars.
    card = (await client.get(f"/api/reminders?contact_id={made['anna']['id']}")).json()
    assert {i["kind"] for i in card} == {"birthday", "balance_due", "booking_deadline"}


async def test_the_windows_are_the_specialists(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await workspace_with_everything(client, make_user, owner_engine)
    defaults = (await client.get("/api/reminders/settings")).json()
    assert defaults == {
        "submission_days": 3,
        "balance_days": 3,
        "application_days": 5,
        "booking_days": 3,
        "thinking_months": [1, 3],
        "visa_expiry_months": 2,
        "appeal_days": 3,
        "consultation_days": 1,
        "contract_days": 3,
        "questionnaire_days": 1,
        "package_days": 7,
        "result_days": 14,
    }
    saved = await client.put(
        "/api/reminders/settings",
        json=defaults | {"submission_days": 1, "thinking_months": [3, 2, 3]},
    )
    assert saved.status_code == 200 and saved.json()["thinking_months"] == [2, 3]
    kinds = {i["kind"] for i in (await client.get("/api/reminders")).json()}
    assert "submission" not in kinds and "thinking" not in kinds  # 2 days ahead; 40 days ago
    too_wide = await client.put("/api/reminders/settings", json=defaults | {"booking_days": 0})
    assert too_wide.status_code == 422
    events = (await client.get("/api/audit")).json()["events"]
    assert any(e["action"] == "reminders.settings_updated" for e in events)


async def test_reminders_follow_modules_and_workspaces(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    made = await workspace_with_everything(client, make_user, owner_engine)
    key = by_kind((await client.get("/api/reminders")).json())["birthday"]["key"]

    # An employee without money sees no balances and no registrars, and sets no windows.
    client.cookies.clear()
    await make_user("olga@example.com", "employee", tenant_id=made["tenant_id"])
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE users SET modules = '{clients,cases,tasks}' "
                "WHERE email = 'olga@example.com'"
            )
        )
    await give_cases(owner_engine, "olga@example.com")
    await login(client, "olga@example.com")
    kinds = {i["kind"] for i in (await client.get("/api/reminders")).json()}
    assert "birthday" in kinds and not kinds & {"balance_due", "registrar_advance"}
    settings = (await client.get("/api/reminders/settings")).json()
    assert (await client.put("/api/reminders/settings", json=settings)).status_code == 403
    # With money: balances of their cases, but not the registrar's advance, which covers
    # every case of the workspace.
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE users SET modules = '{clients,cases,tasks,finances}' "
                "WHERE email = 'olga@example.com'"
            )
        )
    kinds = {i["kind"] for i in (await client.get("/api/reminders")).json()}
    assert "balance_due" in kinds and "registrar_advance" not in kinds

    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET modules = '{clients,cases}' WHERE email = 'olga@example.com'")
        )
    denied = await client.get("/api/reminders")
    assert denied.status_code == 403 and denied.json()["detail"] == "module_disabled"

    # Another workspace sees none of it and cannot dismiss it.
    client.cookies.clear()
    await make_user("boris@example.com")
    await login(client, "boris@example.com")
    assert (await client.get("/api/reminders")).json() == []
    stray = await client.post("/api/reminders/dismiss", json={"key": key})
    assert stray.status_code == 404


async def test_what_the_specialist_reminded_clients_of_by_hand(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """Backlog 1.19 (question 4): the consultation ahead, the agreed follow-up, an
    unsigned contract, the form questionnaire and the balance once in the queue."""
    tenant_id = await make_user("anna@example.com")
    await login(client, "anna@example.com")
    codes = await countries(client)

    # A consultation tomorrow, not held yet.
    ilya = await contact(client, "Илья")
    ahead = await client.post(f"/api/contacts/{ilya['id']}/consultations", json={"held_on": day(1)})
    assert ahead.status_code == 201, ahead.text

    # Agreed at the consultation to hear the decision today.
    ksenia = await contact(client, "Ксения")
    talked = await client.post(
        f"/api/contacts/{ksenia['id']}/consultations",
        json={"held_on": day(-10), "decision": "thinking", "follow_up_on": day(0)},
    )
    assert talked.status_code == 201 and talked.json()["follow_up_on"] == day(0)

    # A case opened three days ago, no contract; its questionnaire is due tomorrow.
    lev = await contact(client, "Лев")
    spain = await open_case(client, codes, lev, "ES")
    opened = datetime.combine(
        workspace_today() - timedelta(days=3), time(12), tzinfo=ZoneInfo("Europe/Minsk")
    )
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE visa_cases SET created_at = :at WHERE id = CAST(:id AS uuid)"),
            {"at": opened, "id": spain["id"]},
        )
    asked = await patch_case(client, spain, questionnaire_due_on=day(1))
    assert asked["questionnaire_due_on"] == day(1)

    # In the queue since five days ago, the rest not paid.
    maria = await contact(client, "Мария")
    poland = await open_case(client, codes, maria, "PL")
    await client.patch(f"/api/cases/{poland['id']}/finance", json={"price": "500"})
    queued = await client.post(f"/api/cases/{poland['id']}/queue", json={"queued_on": day(-5)})
    assert queued.status_code == 201, queued.text
    # Taken off the queue, the rest not paid either: no longer «in the queue since».
    nina = await contact(client, "Нина")
    latvia = await open_case(client, codes, nina, "LV")
    await client.patch(f"/api/cases/{latvia['id']}/finance", json={"price": "400"})
    left = await client.post(f"/api/cases/{latvia['id']}/queue", json={"queued_on": day(-20)})
    assert left.status_code == 201, left.text
    removed = await client.patch(
        f"/api/queue-entries/{left.json()[0]['id']}",
        json={"removed_on": day(-2), "removed_reason": "передумала"},
    )
    assert removed.status_code == 200, removed.text

    items = (await client.get("/api/reminders")).json()
    assert [i["contact_name"] for i in items if i["kind"] == "balance_queued"] == ["Мария"]
    found = by_kind(items)
    assert set(found) == {
        "consultation",
        "follow_up",
        "contract",
        "questionnaire",
        "balance_queued",
    }
    assert (found["consultation"]["due_on"], found["consultation"]["contact_name"]) == (
        day(1),
        "Илья",
    )
    assert found["consultation"]["key"] == f"consultation:{ahead.json()['id']}:{day(0)}"
    assert (found["follow_up"]["due_on"], found["follow_up"]["since"]) == (day(0), day(-10))
    contract = found["contract"]
    assert (contract["contact_id"], contract["since"], contract["due_on"]) == (
        lev["id"],
        day(-3),
        None,
    )
    assert contract["key"] == f"contract:{lev['id']}:{day(0)}"
    assert (found["questionnaire"]["case_id"], found["questionnaire"]["due_on"]) == (
        spain["id"],
        day(1),
    )
    balance = found["balance_queued"]
    assert (balance["amount"], balance["since"], balance["due_on"]) == ("500.00", day(-5), None)
    # In a client's card: only theirs.
    card = (await client.get(f"/api/reminders?contact_id={lev['id']}")).json()
    assert {i["kind"] for i in card} == {"contract", "questionnaire"}

    # An employee given Lev's case sees his reminders only.
    client.cookies.clear()
    await make_user("olga@example.com", "employee", tenant_id=tenant_id)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE users SET modules = '{clients,cases,tasks,finances}' "
                "WHERE email = 'olga@example.com'"
            )
        )
    await give_cases(owner_engine, "olga@example.com", spain["id"])
    await login(client, "olga@example.com")
    kinds = {i["kind"] for i in (await client.get("/api/reminders")).json()}
    assert kinds == {"contract", "questionnaire"}

    # Each goes when its matter is settled.
    client.cookies.clear()
    await login(client, "anna@example.com")
    decided = await client.patch(
        f"/api/consultations/{talked.json()['id']}", json={"decision": "no"}
    )
    assert decided.status_code == 200, decided.text
    signed = await client.patch(f"/api/contacts/{lev['id']}", json={"contract_signed_on": day(0)})
    assert signed.status_code == 200, signed.text
    await patch_case(client, spain, questionnaire_received_on=day(0))
    paid = await client.post(
        f"/api/cases/{poland['id']}/payments",
        json={"paid_on": day(0), "amount": "500", "currency": "BYN"},
    )
    assert paid.status_code == 201, paid.text
    moved = await client.patch(f"/api/consultations/{ahead.json()['id']}", json={"held_on": day(5)})
    assert moved.status_code == 200, moved.text
    assert (await client.get("/api/reminders")).json() == []

    # Field names only in the log.
    events = (await client.get("/api/audit")).json()["events"]
    assert any(
        e["action"] == "cases.updated" and "questionnaire_received_on" in str(e["details"])
        for e in events
    )


async def test_a_result_and_a_decision_not_entered(client: AsyncClient, make_user: MakeUser):
    """CRM audit 2026-11-18: 14 days after the submission with no result entered (the
    specialist's answer to question 34, 2026-11-24: the decision usually comes in two
    weeks), «внесите результат» until it is. Pilot fix 3 (owner's decision 2026-11-19): a
    consultation held without a decision asks for it only on the day to hear it that
    the specialist set («Связаться»), and is overdue only after that day."""
    await make_user("anna@example.com")
    await login(client, "anna@example.com")
    codes = await countries(client)

    petr = await contact(client, "Пётр")
    poland = await open_case(client, codes, petr, "PL")
    await patch_case(client, poland, submission_on=day(-14))
    # Thirteen days after the submission the consulate may still be deciding.
    roma = await contact(client, "Рома")
    latvia = await open_case(client, codes, roma, "LV")
    await patch_case(client, latvia, submission_on=day(-13))

    # Held yesterday, no decision and no day to hear it: nothing to remind of.
    for held_on in (day(-1), day(-3)):
        sveta = await contact(client, f"Света {held_on}")
        held = await client.post(
            f"/api/contacts/{sveta['id']}/consultations", json={"held_on": held_on}
        )
        assert held.status_code == 201, held.text
    # Held, and the specialist set a day to hear the decision: a day ahead is quiet.
    taras = await contact(client, "Тарас")
    ahead = await client.post(
        f"/api/contacts/{taras['id']}/consultations",
        json={"held_on": day(-3), "follow_up_on": day(4)},
    )
    assert ahead.status_code == 201, ahead.text
    # The day she set has passed and the client has not decided: overdue since that day.
    vera = await contact(client, "Вера")
    agreed = await client.post(
        f"/api/contacts/{vera['id']}/consultations",
        json={"held_on": day(-5), "follow_up_on": day(-2)},
    )
    assert agreed.status_code == 201, agreed.text
    # An older consultation without a decision, then a newer one with it.
    ulyana = await contact(client, "Ульяна")
    for body in ({"held_on": day(-20)}, {"held_on": day(-2), "decision": "no"}):
        made = await client.post(f"/api/contacts/{ulyana['id']}/consultations", json=body)
        assert made.status_code == 201, made.text
    # A consultation tomorrow: the day before and on the day, as ever.
    oleg = await contact(client, "Олег")
    tomorrow = await client.post(
        f"/api/contacts/{oleg['id']}/consultations", json={"held_on": day(1)}
    )
    assert tomorrow.status_code == 201, tomorrow.text

    listed = (await client.get("/api/reminders")).json()
    assert sorted(r["kind"] for r in listed) == ["consultation", "follow_up", "result"]
    found = by_kind(listed)
    result = found["result"]
    assert (result["contact_name"], result["since"], result["due_on"]) == (
        "Пётр",
        day(-14),
        day(0),
    )
    assert result["key"] == f"result:{poland['id']}:{day(0)}"
    consultation = found["consultation"]
    assert (consultation["contact_name"], consultation["due_on"]) == ("Олег", day(1))
    assert consultation["days_left"] == 1
    follow_up = found["follow_up"]
    assert (follow_up["contact_name"], follow_up["due_on"], follow_up["since"]) == (
        "Вера",
        day(-2),
        day(-5),
    )
    assert follow_up["days_left"] == -2

    # Still thinking: the reminder stays; decided: it goes.
    thinking = await client.patch(
        f"/api/consultations/{agreed.json()['id']}", json={"decision": "thinking"}
    )
    assert thinking.status_code == 200, thinking.text
    assert "follow_up" in by_kind((await client.get("/api/reminders")).json())
    await patch_case(client, poland, outcome="visa", decided_on=day(-1))
    decided = await client.patch(
        f"/api/consultations/{agreed.json()['id']}", json={"decision": "no"}
    )
    assert decided.status_code == 200, decided.text
    assert set(by_kind((await client.get("/api/reminders")).json())) == {"consultation"}


async def test_a_result_not_entered_has_no_deadline(client: AsyncClient, make_user: MakeUser):
    """Owner's answer 2026-11-20 (pilot): 14 days after the submission is the CRM's guess,
    not a deadline, so «внесите результат» is never «просрочено» or «сегодня»: it has no
    days left and comes after the reminders with a real date, overdue or not."""
    await make_user("anna@example.com")
    await login(client, "anna@example.com")
    codes = await countries(client)

    petr = await contact(client, "Пётр")
    poland = await open_case(client, codes, petr, "PL")
    await patch_case(client, poland, submission_on=day(-20))
    # A day to hear the decision that the specialist set herself: overdue, and stays so.
    vera = await contact(client, "Вера")
    agreed = await client.post(
        f"/api/contacts/{vera['id']}/consultations",
        json={"held_on": day(-5), "follow_up_on": day(-2)},
    )
    assert agreed.status_code == 201, agreed.text

    listed = (await client.get("/api/reminders")).json()
    assert [r["kind"] for r in listed] == ["follow_up", "result"]
    follow_up, result = listed
    assert follow_up["days_left"] == -2
    assert (result["since"], result["due_on"], result["days_left"]) == (day(-20), day(-6), None)
    assert result["key"] == f"result:{poland['id']}:{day(-6)}"


async def test_a_familys_reminders_name_their_group(client: AsyncClient, make_user: MakeUser):
    """So the list can show one family as one line (specialist run, 2026-11-04): each
    case reminder carries its submission group; a case alone has none."""
    await make_user("anna@example.com")
    await login(client, "anna@example.com")
    codes = await countries(client)
    anna = await contact(client, "Анна")
    response = await client.post(
        f"/api/contacts/{anna['id']}/cases",
        json={
            "destination_id": codes["PL"],
            "submission_country_id": codes["BY"],
            "applicants": [{"contact_id": anna["id"]}, {"first_name": "Сергей"}],
        },
    )
    family = response.json()
    alone = await open_case(client, codes, await contact(client, "Борис"), "PL")
    for case in (*family, alone):
        await patch_case(client, case, submission_on=day(1))

    submissions = [
        r for r in (await client.get("/api/reminders")).json() if r["kind"] == "submission"
    ]
    groups = {r["case_id"]: r["group_id"] for r in submissions}
    assert groups[family[0]["id"]] == groups[family[1]["id"]] == family[0]["group_id"]
    assert family[0]["group_id"] is not None
    assert groups[alone["id"]] is None


async def test_a_balance_in_another_currency_is_owed_in_the_base_one(
    client: AsyncClient, make_user: MakeUser
):
    # Pilot fix 4: the price is 500 PLN (0.80 BYN each, so 400 BYN), payments in BYN.
    await make_user("anna@example.com")
    await login(client, "anna@example.com")
    codes = await countries(client)
    paid_up, owing = await contact(client, "Анна"), await contact(client, "Борис")
    for person, paid in ((paid_up, "400"), (owing, "300")):
        case = await open_case(client, codes, person, "PL")
        await patch_case(client, case, submission_on=day(2))
        priced = await client.patch(
            f"/api/cases/{case['id']}/finance", json={"currency": "PLN", "price": "500"}
        )
        assert priced.status_code == 200, priced.text
        payment = await client.post(
            f"/api/cases/{case['id']}/payments",
            json={"paid_on": day(-1), "amount": paid, "currency": "BYN"},
        )
        assert payment.status_code == 201, payment.text

    due = [i for i in (await client.get("/api/reminders")).json() if i["kind"] == "balance_due"]
    # Paid in full in BYN: nothing is owed; the other one owes 100 BYN (125 PLN).
    assert [(i["contact_name"], i["amount"], i["currency"]) for i in due] == [
        ("Борис", "100.00", "BYN")
    ]


async def test_no_contract_reminder_when_the_contract_is_not_required(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """Backlog 1.15.20: a child or a family member covered by another's contract is marked
    «Договор не требуется», and «Договор не подписан» does not come up for them — on the
    home page or in the card. Cleared, it comes back by the usual rule."""
    await make_user("anna@example.com")
    await login(client, "anna@example.com")
    codes = await countries(client)
    mother = await contact(client, "Мама")
    child = await contact(client, "Сын", contract_not_required=True)
    cases = [await open_case(client, codes, person, "ES") for person in (mother, child)]
    opened = datetime.combine(
        workspace_today() - timedelta(days=3), time(12), tzinfo=ZoneInfo("Europe/Minsk")
    )
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE visa_cases SET created_at = :at WHERE id = ANY(CAST(:ids AS uuid[]))"),
            {"at": opened, "ids": [c["id"] for c in cases]},
        )

    async def contract_reminders(contact_id: str | None = None) -> list[str]:
        query = f"?contact_id={contact_id}" if contact_id else ""
        items = (await client.get(f"/api/reminders{query}")).json()
        return [i["contact_name"] for i in items if i["kind"] == "contract"]

    assert await contract_reminders() == ["Мама"]
    assert await contract_reminders(child["id"]) == []

    cleared = await client.patch(
        f"/api/contacts/{child['id']}", json={"contract_not_required": False}
    )
    assert cleared.status_code == 200, cleared.text
    assert sorted(await contract_reminders()) == ["Мама", "Сын"]
    assert await contract_reminders(child["id"]) == ["Сын"]
    # The mark for the mother: no contract reminder is left.
    marked = await client.patch(
        f"/api/contacts/{mother['id']}", json={"contract_not_required": True}
    )
    assert marked.status_code == 200, marked.text
    assert await contract_reminders() == ["Сын"]
