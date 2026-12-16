"""The guide to the JSON file on the import page (backlog 1.28): the example of each volume loads
into an empty workspace without a mistake, the prompt and the field description carry the
workspace's own lists, and with IMPORT_JSON off the page and the API are as before."""

import base64

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.dictionaries import DEFAULT_SYSTEMS
from tests.support.helpers import MakeUser, import_report, login

API = "/api/imports"


async def ok(response) -> dict | list:
    assert response.status_code in (200, 201), response.text
    return response.json()


async def specialist(client: AsyncClient, make_user: MakeUser, email: str, **kw) -> None:
    await make_user(email, **kw)
    client.cookies.clear()
    await login(client, email)


@pytest.mark.parametrize("language", ["ru", "en"])
@pytest.mark.parametrize("volume", ["main", "all"])
async def test_each_example_loads_into_an_empty_workspace_without_a_mistake(
    client: AsyncClient, make_user: MakeUser, volume: str, language: str
):
    # A workspace with its directions (France's window gives the attempts their deadlines, as
    # the prompt says) and the default vault systems.
    await specialist(client, make_user, "spec@example.com")
    for name, kind in DEFAULT_SYSTEMS:
        system = {"name": name, "kind": kind.value}
        await ok(await client.post("/api/dictionaries/vault-systems", json=system))
    response = await client.get(f"{API}/example", params={"volume": volume, "language": language})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert ".json" in response.headers["content-disposition"]
    file = {"file_name": "example.json", "content": base64.b64encode(response.content).decode()}

    check = await import_report(client, file, save=False)
    assert (check["skipped"], check["warnings"]) == ([], [])
    report = await import_report(client, file)

    assert (report["skipped"], report["warnings"]) == ([], [])
    assert report["created"]["contacts"] == 3
    if volume == "all":
        for kind in ("expenses", "queue_entries", "attempts", "bookings", "vault_entries"):
            assert report["created"].get(kind), (kind, report["created"])
    again = await import_report(client, file)
    assert (again["created"], again["updated"], again["skipped"]) == ({}, {}, [])


@pytest.mark.parametrize("language", ["ru", "en"])
async def test_the_full_example_loads_where_the_workspace_has_no_france(
    client: AsyncClient, make_user: MakeUser, language: str
):
    """A specialist who keeps only her own directions (Poland, say) tried «Всё» and saw two
    France attempts skipped for want of a window (check of 15.12.2026). Without the
    workspace's France window the example writes the window's last day itself, and loads."""
    await specialist(client, make_user, "spec@example.com")
    for name, kind in DEFAULT_SYSTEMS:
        system = {"name": name, "kind": kind.value}
        await ok(await client.post("/api/dictionaries/vault-systems", json=system))
    countries = {c["code"]: c["id"] for c in await ok(await client.get("/api/reference/countries"))}
    for rule in await ok(await client.get("/api/reference/rules")):
        if rule["destination_id"] == countries["FR"]:
            response = await client.delete(f"/api/reference/rules/{rule['id']}")
            assert response.status_code == 204, response.text
    response = await client.get(f"{API}/example", params={"volume": "all", "language": language})
    assert response.status_code == 200, response.text
    file = {"file_name": "example.json", "content": base64.b64encode(response.content).decode()}

    report = await import_report(client, file)

    assert (report["skipped"], report["warnings"]) == ([], [])
    cases = [k for c in response.json()["clients"] for k in c.get("cases", [])]
    attempts = [a for k in cases for a in k.get("attempts", [])]
    assert report["created"]["attempts"] == len(attempts) == 2
    # France's 60 days from the day the attempt was sent, as the CRM counts them.
    assert [(a["sent_on"], a.get("deadline_on")) for a in attempts] == [
        ("2026-05-01", "2026-06-30"),
        ("2026-07-01", "2026-08-30"),
    ]


async def test_the_example_leaves_the_deadline_to_the_crm_where_france_has_its_window(
    client: AsyncClient, make_user: MakeUser
):
    await specialist(client, make_user, "spec@example.com")
    response = await client.get(f"{API}/example", params={"volume": "all"})
    attempts = [
        a
        for c in response.json()["clients"]
        for k in c.get("cases", [])
        for a in k.get("attempts", [])
    ]
    assert attempts and not any("deadline_on" in a for a in attempts)


async def test_the_prompt_and_the_description_carry_the_workspace_lists(
    client: AsyncClient, make_user: MakeUser
):
    await specialist(client, make_user, "spec@example.com")
    await ok(await client.post("/api/dictionaries/partners", json={"name": "Ольга Партнёр"}))
    await ok(
        await client.post(
            "/api/dictionaries/vault-systems", json={"name": "Сайт-пример", "kind": "other"}
        )
    )
    countries = {c["code"]: c["id"] for c in await ok(await client.get("/api/reference/countries"))}
    rules = await ok(await client.get("/api/reference/rules"))
    poland = next(r for r in rules if r["destination_id"] == countries["PL"])
    await ok(
        await client.post(
            f"/api/reference/rules/{poland['id']}/visa-centers", json={"cities": ["Минск"]}
        )
    )

    main = (await ok(await client.get(f"{API}/prompt", params={"volume": "main"})))["text"]
    everything = (await ok(await client.get(f"{API}/prompt", params={"volume": "all"})))["text"]

    assert "Польша (PL), Беларусь: Минск" in main
    assert "Ольга Партнёр" in main and "Ольга Партнёр" in everything
    assert "Сайт-пример" not in main and "Сайт-пример" in everything
    assert "`queue`" not in main and "`queue`" in everything
    english = (await ok(await client.get(f"{API}/prompt", params={"language": "en"})))["text"]
    assert english.startswith("You are helping") and "Poland (PL), Belarus: " in english

    described = await ok(await client.get(f"{API}/format", params={"volume": "main"}))
    assert [s["name"] for s in described["sections"]] == [
        "clients",
        "notes",
        "consultations",
        "cases",
        "payments",
    ]
    assert described["currency"] == "BYN"
    assert {"country": "Польша", "code": "PL", "submission": "Беларусь", "cities": ["Минск"]} in (
        described["directions"]
    )
    by_name = {item["name"]: item for item in described["lists"]}
    assert "Ольга Партнёр" in by_name["partners"]["values"] and "systems" not in by_name
    everything = await ok(await client.get(f"{API}/format", params={"volume": "all"}))
    assert "Сайт-пример" in {i["name"]: i for i in everything["lists"]}["systems"]["values"]


async def test_another_workspace_sees_none_of_the_lists(client: AsyncClient, make_user: MakeUser):
    await specialist(client, make_user, "spec@example.com")
    await ok(await client.post("/api/dictionaries/partners", json={"name": "Ольга Партнёр"}))
    countries = {c["code"]: c["id"] for c in await ok(await client.get("/api/reference/countries"))}
    rules = await ok(await client.get("/api/reference/rules"))
    poland = next(r for r in rules if r["destination_id"] == countries["PL"])
    await ok(
        await client.post(
            f"/api/reference/rules/{poland['id']}/visa-centers", json={"cities": ["Минск"]}
        )
    )
    # The other workspace has no directions of its own.
    await specialist(client, make_user, "other@example.com", directions=False)

    prompt = (await ok(await client.get(f"{API}/prompt", params={"volume": "all"})))["text"]
    described = await ok(await client.get(f"{API}/format", params={"volume": "all"}))

    lists = prompt.split("ВАШИ СПИСКИ", 1)[1]
    assert "Ольга Партнёр" not in lists and "Польша" not in lists and "Минск" not in lists
    assert {i["name"]: i for i in described["lists"]}["partners"]["values"] == []
    assert described["directions"] == []


async def test_only_the_owner_gets_the_guide(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await make_user("spec@example.com")
    await make_user("emp@example.com", role="employee", tenant_id=tenant)
    # With the clients module, so the refusal is the owner's check, not the module's.
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET modules = '{clients}' WHERE email = 'emp@example.com'")
        )
    await login(client, "emp@example.com")

    for path in ("/prompt", "/format", "/example"):
        response = await client.get(f"{API}{path}")
        assert (response.status_code, response.json()["detail"]) == (403, "forbidden"), path


async def test_with_the_flag_off_the_page_offers_the_template_and_its_prompt(
    client: AsyncClient, make_user: MakeUser, environment
):
    await specialist(client, make_user, "spec@example.com")
    environment(IMPORT_JSON="false")

    prompt = (await ok(await client.get(f"{API}/prompt", params={"volume": "all"})))["text"]

    assert "один файл XLSX" in prompt and "`queue`" not in prompt
    for path in ("/format", "/example"):
        response = await client.get(f"{API}{path}")
        assert (response.status_code, response.json()["detail"]) == (404, "not_found")
    assert (await client.get(f"{API}/template")).status_code == 200
