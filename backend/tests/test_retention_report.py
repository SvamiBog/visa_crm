"""The blocks «Сроки хранения» (backlog 3.16.2, EN-07): the specialist sees how the terms of
her clients' data run in her workspace, the admin how every term runs, in numbers only;
both behind RETENTION_REPORT, the specialist's for the owner only."""

import uuid
from collections.abc import Callable
from datetime import date, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import passport_purge, retention, retention_log
from app.core.config import get_settings
from tests.support.helpers import MakeUser, login, workspace_today
from tests.test_passport_purge import decided_client, entered_days_ago, open_case

Production = Callable[[date | None], None]


@pytest.fixture
def production(monkeypatch: pytest.MonkeyPatch) -> Production:
    """The rules see production settings with PASSPORT_PURGE_FROM as given; the rest of the
    app stays a test site (cookies, docs) and the blocks stay on."""

    def switch(switched_on_from: date | None) -> None:
        settings = get_settings().model_copy(
            update={"env": "production", "passport_purge_from": switched_on_from}
        )
        monkeypatch.setattr(passport_purge, "get_settings", lambda: settings)
        monkeypatch.setattr(retention, "get_settings", lambda: settings)

    return switch


async def specialist(client: AsyncClient, make_user: MakeUser, email="anna@example.com"):
    tenant_id = await make_user(email)
    client.cookies.clear()
    await login(client, email)
    return tenant_id


async def rules(client: AsyncClient) -> dict[str, dict]:
    response = await client.get("/api/retention")
    assert response.status_code == 200, response.text
    return {rule["key"]: rule for rule in response.json()["rules"]}


# --- The specialist ----------------------------------------------------------------------


async def test_the_specialist_sees_her_rules_with_the_next_30_days_and_the_last_removal(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await specialist(client, make_user)
    # On by default outside production: the settings page shows the block.
    assert (await client.get("/api/workspace")).json()["retention_report"] is True
    due = await decided_client(client, 7, "Анна")
    await entered_days_ago(owner_engine, due["case_id"], 7)
    await decided_client(client, 0, "Борис")  # goes in a week
    await open_case(client, await decided_client(client, 0, "Вера"))  # a case in work: kept

    before = await rules(client)
    assert list(before) == ["passport", "import_upload"]
    since = max(retention.BY_KEY["passport"].since, workspace_today())
    assert before["passport"] == {
        "key": "passport",
        "state": "on",
        "since": since.isoformat(),
        "removes_from": None,
        "last_removal": None,
        "soon": 2,
    }
    assert before["import_upload"]["soon"] is None

    await retention.run_on_schedule()

    after = (await rules(client))["passport"]
    assert after["soon"] == 1
    assert after["last_removal"]["removed"] == 1


async def test_a_rule_off_on_the_site_or_switched_on_later_says_so(
    client: AsyncClient, make_user: MakeUser, production: Production
):
    await specialist(client, make_user)
    await decided_client(client, 30, "Анна")

    production(None)
    off = (await rules(client))["passport"]
    assert (off["state"], off["since"], off["soon"]) == ("off", None, None)

    later = workspace_today() + timedelta(days=17)
    production(later)
    coming = (await rules(client))["passport"]
    assert (coming["state"], coming["since"], coming["soon"]) == ("from", later.isoformat(), None)
    assert coming["removes_from"] == (later + timedelta(days=14)).isoformat()
    # The import file goes as it always did.
    assert (await rules(client))["import_upload"]["state"] == "on"


async def test_an_employee_gets_no_block(client: AsyncClient, make_user: MakeUser):
    tenant_id = await make_user("anna@example.com")
    await make_user("emp@example.com", role="employee", tenant_id=tenant_id)
    client.cookies.clear()
    await login(client, "emp@example.com")

    response = await client.get("/api/retention")

    assert (response.status_code, response.json()["detail"]) == (403, "forbidden")


async def test_without_the_flag_neither_block_is_there(
    client: AsyncClient, make_user: MakeUser, environment: Callable[..., None]
):
    environment(RETENTION_REPORT="false")
    await specialist(client, make_user)
    assert (await client.get("/api/retention")).status_code == 404
    assert (await client.get("/api/workspace")).json()["retention_report"] is False
    await make_user("admin@example.com", role="admin")
    client.cookies.clear()
    await login(client, "admin@example.com")
    assert (await client.get("/api/admin/retention")).status_code == 404
    assert (await client.get("/api/admin/features")).json()["retention_report"] is False


# --- The admin ---------------------------------------------------------------------------


async def admin(client: AsyncClient, make_user: MakeUser) -> dict:
    await make_user("admin@example.com", role="admin")
    client.cookies.clear()
    await login(client, "admin@example.com")
    response = await client.get("/api/admin/retention")
    assert response.status_code == 200, response.text
    return response.json()


async def test_the_admin_sees_counts_per_workspace_and_rule_and_no_client(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await specialist(client, make_user)
    due = await decided_client(client, 7, "Анна")
    await entered_days_ago(owner_engine, due["case_id"], 7)
    await retention.run_on_schedule()
    await retention.run_cleanups(("job", lambda session: _count(5)))

    report = await admin(client, make_user)

    [workspace] = report["workspaces"]
    assert workspace["id"] == str(tenant_id)
    [passport] = workspace["rules"]
    assert (passport["key"], passport["state"], passport["removed"]) == ("passport", "on", 1)
    assert (passport["overdue"], passport["outcome"], passport["stale"]) == (0, "done", False)
    platform = {row["key"]: row for row in report["platform"]}
    platform_kinds = [r.key for r in retention.RULES if r.kind not in (None, retention.RUN_KIND)]
    assert list(platform) == platform_kinds
    assert (platform["job"]["removed"], platform["job"]["outcome"]) == (5, "done")
    assert platform["import_upload"]["last_run"] is None
    assert report["with_errors"] == 0
    # Not a name, a phone or an id of a client or a case anywhere in the answer.
    answer = str(report)
    for kept_out in ("Анна", "KOVALEVA", "MP1234567", due["id"], due["case_id"]):
        assert kept_out not in answer


async def _count(removed: int) -> int:
    return removed


async def test_failures_in_a_row_and_the_last_good_run_are_shown(
    client: AsyncClient, make_user: MakeUser
):
    tenant_id = await specialist(client, make_user)
    for outcome, remaining, error in (("done", 0, None), ("failed", 2, "RuntimeError")):
        await _a_run(tenant_id, outcome, remaining, error)
    await _a_run(tenant_id, "failed", 2, "RuntimeError")

    report = await admin(client, make_user)

    [passport] = report["workspaces"][0]["rules"]
    assert (passport["outcome"], passport["failed_in_row"], passport["overdue"]) == ("failed", 2, 2)
    assert passport["last_good"] is not None
    assert report["with_errors"] == 1


async def test_an_error_that_passed_is_shown_with_its_day(client: AsyncClient, make_user: MakeUser):
    tenant_id = await specialist(client, make_user)
    await _a_run(tenant_id, "failed", 1, "RuntimeError")
    await _a_run(tenant_id, "done", 0, None)

    report = await admin(client, make_user)

    [passport] = report["workspaces"][0]["rules"]
    assert (passport["outcome"], passport["failed_in_row"]) == ("done", 0)
    assert passport["had_error_on"] is not None
    assert report["with_errors"] == 0


async def test_a_run_older_than_two_of_its_intervals_is_stale(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await specialist(client, make_user)
    async with owner_engine.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "INSERT INTO retention_runs (id, rule, rule_version, tenant_id, started_at, "
                "ended_at, outcome) VALUES (gen_random_uuid(), 'passport', 1, :tenant, "
                "now() - interval '13 hours', now() - interval '13 hours', 'done')"
            ),
            {"tenant": tenant_id},
        )

    report = await admin(client, make_user)

    assert report["workspaces"][0]["rules"][0]["stale"] is True


async def test_a_rule_that_works_but_never_ran_is_stale_once_two_intervals_pass(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """Counted from the later of the rule's first day and the workspace's creation: a new
    workspace is not late, one that has waited for its first run past two rounds is."""
    old = await specialist(client, make_user, "boris@example.com")
    new = await specialist(client, make_user)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE tenants SET created_at = now() - interval '13 hours' WHERE id = :id"),
            {"id": old},
        )

    report = await admin(client, make_user)

    stale = {w["id"]: w["rules"][0]["stale"] for w in report["workspaces"]}
    assert stale == {str(old): True, str(new): False}
    # The platform's cleanups that work and never ran in this database are late too.
    platform = {row["key"]: row for row in report["platform"]}
    assert platform["job"]["last_run"] is None
    assert platform["job"]["stale"] is True


async def test_a_workspace_never_run_and_a_rule_off_on_the_site(
    client: AsyncClient, make_user: MakeUser, production: Production
):
    await specialist(client, make_user)
    production(None)

    report = await admin(client, make_user)

    [passport] = report["workspaces"][0]["rules"]
    assert (passport["state"], passport["last_run"], passport["stale"]) == ("off", None, False)
    assert report["switches"] == [{"key": "passport", "state": "off", "since": None}]


async def test_only_the_admin_reads_the_table(client: AsyncClient, make_user: MakeUser):
    await specialist(client, make_user)
    response = await client.get("/api/admin/retention")
    assert (response.status_code, response.json()["detail"]) == (403, "forbidden")


async def _a_run(tenant_id: uuid.UUID, outcome: str, remaining: int, error: str | None) -> None:
    tally = retention_log.Tally(due=remaining, remaining=remaining)
    failure = RuntimeError() if error else None
    if outcome == "done":
        tally = retention_log.Tally()
    await retention_log.write("passport", 1, tenant_id, retention_log.now(), tally, failure)
