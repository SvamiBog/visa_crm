"""The deletion log (backlog 3.16.2, EN-07; migration 0060): every run of a retention rule
leaves a row with counts and no client in it, only the system scope writes it, nobody
changes it, a workspace reads only its own rows, and a row outlives «delete all data» and
the workspace itself until the end of the fifth year after the year of its run."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app import worker
from app.cli import purge_passports
from app.core import passport_purge, retention, retention_log
from app.core.db import scope_to_system, scope_to_tenant
from app.core.erase import erase_workspace
from tests.support.helpers import MakeUser, login
from tests.test_passport_purge import decided_client, entered_days_ago

COLUMNS = "rule, rule_version, tenant_id, outcome, error, due, removed, remaining, postponed"


async def log(owner_engine: AsyncEngine) -> list[dict]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(f"SELECT {COLUMNS} FROM retention_runs ORDER BY started_at, rule")
        )
        return [dict(row._mapping) for row in rows]


async def a_row(owner_engine: AsyncEngine, tenant_id: uuid.UUID | None, started: str) -> None:
    """A row of a run at `started`, put in as the owner past the trigger (as a restore or the
    years would)."""
    async with owner_engine.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "INSERT INTO retention_runs (id, rule, rule_version, tenant_id, started_at, "
                "ended_at, outcome) VALUES (gen_random_uuid(), 'passport', 1, :tenant, "
                ":started, :started, 'done')"
            ),
            {"tenant": tenant_id, "started": datetime.fromisoformat(started)},
        )


async def due_client(client: AsyncClient, make_user: MakeUser, owner_engine, email, name):
    tenant_id = await make_user(email)
    client.cookies.clear()
    await login(client, email)
    person = await decided_client(client, 7, name)
    await entered_days_ago(owner_engine, person["case_id"], 7)
    return tenant_id


# --- What the rounds write -------------------------------------------------------------


async def test_each_workspace_gets_a_row_of_the_round_with_counts_only(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    anna = await due_client(client, make_user, owner_engine, "anna@example.com", "Анна")
    boris = await make_user("boris@example.com")  # nothing due: a row all the same

    await retention.run_on_schedule()

    rows = {row["tenant_id"]: row for row in await log(owner_engine)}
    assert rows[anna] == {
        "rule": "passport",
        "rule_version": 1,
        "tenant_id": anna,
        "outcome": "done",
        "error": None,
        "due": 1,
        "removed": 1,
        "remaining": 0,
        "postponed": 0,
    }
    assert rows[boris] | {"tenant_id": None} == rows[anna] | {
        "tenant_id": None,
        "due": 0,
        "removed": 0,
    }


async def test_the_manual_removal_logs_its_run_like_the_scheduled_one(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """`python -m app.cli purge-passports` (docs/operations.md, docs/backup.md) removes by
    term as well, so it leaves the same rows of the deletion log."""
    anna = await due_client(client, make_user, owner_engine, "anna@example.com", "Анна")
    boris = await make_user("boris@example.com")

    assert await purge_passports() == 1

    rows = {row["tenant_id"]: row for row in await log(owner_engine)}
    assert set(rows) == {anna, boris}
    assert (rows[anna]["rule"], rows[anna]["removed"]) == ("passport", 1)
    assert (rows[boris]["rule"], rows[boris]["removed"]) == ("passport", 0)


async def test_a_failed_workspace_is_logged_as_failed_with_the_errors_type_only(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
):
    broken = await due_client(client, make_user, owner_engine, "anna@example.com", "Анна")
    fine = await due_client(client, make_user, owner_engine, "boris@example.com", "Борис")

    async def passport(tenant_id: uuid.UUID, timezone: str, tally: retention_log.Tally):
        if tenant_id != broken:
            return await passport_purge.purge_workspace(tenant_id, timezone, tally)
        tally.due = 1  # counted, then the database said no
        raise ValueError("KOVALEVA MP1234567")

    monkeypatch.setitem(retention.WORKSPACE_RULES, "passport", passport)
    await retention.run_on_schedule()

    rows = {row["tenant_id"]: row for row in await log(owner_engine)}
    assert (rows[broken]["outcome"], rows[broken]["error"]) == ("failed", "ValueError")
    assert (rows[broken]["due"], rows[broken]["removed"], rows[broken]["remaining"]) == (1, 0, 1)
    assert (rows[fine]["outcome"], rows[fine]["removed"]) == ("done", 1)


async def test_a_put_off_passport_is_counted_as_postponed(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await due_client(client, make_user, owner_engine, "anna@example.com", "Анна")
    reminders = (await client.get("/api/reminders")).json()
    contact_id = next(r["contact_id"] for r in reminders if r["kind"] == "passport_purge")
    response = await client.post(f"/api/reminders/passport/{contact_id}/postpone")
    assert response.status_code == 200, response.text

    await retention.run_on_schedule()

    [row] = await log(owner_engine)
    assert (row["tenant_id"], row["due"], row["removed"], row["postponed"]) == (tenant_id, 0, 0, 1)


async def test_a_rule_switched_off_on_the_site_writes_nothing(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    environment: Callable[..., None],
):
    await due_client(client, make_user, owner_engine, "anna@example.com", "Анна")
    environment(ENV="production", SECRET_KEY="test-only-server-key-0123456789abcdef")

    await retention.run_on_schedule()

    assert await log(owner_engine) == []


async def test_a_cleanup_writes_its_row_and_one_for_each_workspace_it_removed_from(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await make_user("anna@example.com")
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO import_uploads (id, tenant_id, file_name, size, sheets, clients, "
                "content, used_at) VALUES (gen_random_uuid(), :tenant, 'clients.xlsx', 1, "
                "'[]', 1, 'x', now() - interval '2 days')"
            ),
            {"tenant": tenant_id},
        )

    await worker.KINDS["imports.clean"].handler(None, None)  # type: ignore[arg-type]

    rows = [
        (row["rule"], row["tenant_id"], row["removed"], row["outcome"])
        for row in await log(owner_engine)
    ]
    assert sorted(rows, key=str) == sorted(
        [
            ("import_job", None, 0, "done"),
            ("import_upload", None, 1, "done"),
            ("import_upload", tenant_id, 1, "done"),
        ],
        key=str,
    )


async def test_a_cleanup_that_fails_is_logged_and_the_next_one_still_runs(
    client: AsyncClient, owner_engine: AsyncEngine
):
    async def broken(session: AsyncSession) -> int:
        raise RuntimeError("anything")

    async def fine(session: AsyncSession) -> int:
        return 3

    with pytest.raises(RuntimeError):
        await retention.run_cleanups(("import_job", broken), ("login_attempt", fine))

    rows = {r["rule"]: r for r in await log(owner_engine)}
    failed = rows["import_job"]
    assert (failed["outcome"], failed["error"]) == ("failed", "RuntimeError")
    assert (rows["login_attempt"]["outcome"], rows["login_attempt"]["removed"]) == ("done", 3)


def test_an_error_is_logged_by_a_plain_type_name_only():
    long = type("E" * 81, (Exception,), {})
    assert retention_log.error_name(ValueError("Анна KOVALEVA")) == "ValueError"
    assert retention_log.error_name(long()) == retention_log.UNKNOWN_ERROR


# --- Who reads and writes the log --------------------------------------------------------


@pytest.fixture
async def two_logs(client: AsyncClient, make_user: MakeUser) -> tuple[uuid.UUID, uuid.UUID]:
    """A row of each of two workspaces and one of the platform (`client` sets the app's
    database up)."""
    ours, theirs = await make_user("anna@example.com"), await make_user("boris@example.com")
    for tenant_id in (ours, theirs, None):
        now = retention_log.now()
        await retention_log.write("passport", 1, tenant_id, now, retention_log.Tally())
    return ours, theirs


async def test_a_workspace_reads_its_own_rows_only(
    sessionmaker: async_sessionmaker[AsyncSession], two_logs: tuple[uuid.UUID, uuid.UUID]
):
    ours, _ = two_logs
    async with sessionmaker() as session:
        scope_to_tenant(session, ours)
        seen = (await session.execute(text("SELECT tenant_id FROM retention_runs"))).scalars()
        assert list(seen) == [ours]


async def test_an_employee_reads_no_row(
    sessionmaker: async_sessionmaker[AsyncSession], two_logs: tuple[uuid.UUID, uuid.UUID]
):
    ours, _ = two_logs
    async with sessionmaker() as session:
        scope_to_tenant(session, ours, employee_id=uuid.uuid4())
        assert (await session.execute(text("SELECT count(*) FROM retention_runs"))).scalar() == 0


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO retention_runs (id, rule, rule_version, tenant_id, started_at, ended_at, "
        "outcome) VALUES (gen_random_uuid(), 'passport', 1, :tenant, now(), now(), 'done')",
        "UPDATE retention_runs SET removed = 0",
        "TRUNCATE retention_runs",
    ],
)
async def test_a_workspace_cannot_write_or_change_the_log(
    sessionmaker: async_sessionmaker[AsyncSession],
    two_logs: tuple[uuid.UUID, uuid.UUID],
    statement: str,
):
    ours, _ = two_logs
    async with sessionmaker() as session:
        scope_to_tenant(session, ours)
        with pytest.raises(DBAPIError, match="row-level security|permission denied"):
            await session.execute(text(statement), {"tenant": ours})


async def test_a_workspace_deletes_nothing_of_the_log(
    sessionmaker: async_sessionmaker[AsyncSession],
    owner_engine: AsyncEngine,
    two_logs: tuple[uuid.UUID, uuid.UUID],
):
    ours, _ = two_logs
    async with sessionmaker() as session:
        scope_to_tenant(session, ours)
        gone = await session.execute(text("DELETE FROM retention_runs"))
        await session.commit()
    assert gone.rowcount == 0
    assert len(await log(owner_engine)) == 3


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE retention_runs SET removed = 0",
        "DELETE FROM retention_runs",
        "TRUNCATE retention_runs",
    ],
)
async def test_even_the_owner_cannot_change_a_row_within_its_term(
    owner_engine: AsyncEngine, two_logs: tuple[uuid.UUID, uuid.UUID], statement: str
):
    async with owner_engine.begin() as conn:
        with pytest.raises(DBAPIError, match="keeps its rows"):
            await conn.execute(text(statement))


async def test_a_row_of_a_run_long_ago_is_refused_even_from_the_system_scope(
    sessionmaker: async_sessionmaker[AsyncSession],
):
    async with sessionmaker() as session:
        scope_to_system(session)
        with pytest.raises(DBAPIError, match="runs of now only"):
            await session.execute(
                text(
                    "INSERT INTO retention_runs (id, rule, rule_version, started_at, ended_at, "
                    "outcome) VALUES (gen_random_uuid(), 'passport', 1, now() - interval "
                    "'7 years', now() - interval '7 years', 'done')"
                )
            )


async def test_a_long_cleanup_is_judged_by_the_clock_not_by_its_transactions_start(
    sessionmaker: async_sessionmaker[AsyncSession],
):
    """A cleanup writes its row in the transaction that removed the data, and that may run
    for minutes: the row's end is the clock's now, and the trigger checks it against the
    clock too, not against the start of the transaction (or the removal never commits)."""
    async with sessionmaker() as session:
        scope_to_system(session)
        await session.execute(text("SELECT pg_sleep(1.5)"))
        await session.execute(
            text(
                "INSERT INTO retention_runs (id, rule, rule_version, started_at, ended_at, "
                "outcome) VALUES (gen_random_uuid(), 'job', 1, now(), clock_timestamp() + "
                "interval '59 seconds', 'done')"
            )
        )
        await session.rollback()


async def test_rows_outlive_delete_all_data_and_the_workspace_itself(
    sessionmaker: async_sessionmaker[AsyncSession],
    owner_engine: AsyncEngine,
    two_logs: tuple[uuid.UUID, uuid.UUID],
):
    ours, _ = two_logs
    async with sessionmaker() as session:
        scope_to_tenant(session, ours)
        await erase_workspace(session, ours)
        await session.commit()
    assert ours in {row["tenant_id"] for row in await log(owner_engine)}

    async with owner_engine.begin() as conn:
        await conn.execute(text("DELETE FROM users WHERE tenant_id = :id"), {"id": ours})
        await conn.execute(text("DELETE FROM tenants WHERE id = :id"), {"id": ours})
    assert ours in {row["tenant_id"] for row in await log(owner_engine)}


async def test_the_daily_cleanup_removes_only_rows_past_the_fifth_year_after_their_year(
    client: AsyncClient, owner_engine: AsyncEngine, make_user: MakeUser
):
    tenant_id = await make_user("anna@example.com")
    gone_year = datetime.now(UTC).year - 6
    # The last moment of the UTC year six years back goes, and so does a run already in the
    # next year in Minsk but not in UTC; the first moment of the next UTC year stays.
    await a_row(owner_engine, tenant_id, f"{gone_year}-12-31 23:59:59.999999+00:00")
    await a_row(owner_engine, tenant_id, f"{gone_year + 1}-01-01 02:00:00+03:00")
    await a_row(owner_engine, tenant_id, f"{gone_year + 1}-01-01 00:00:00+00:00")

    await worker.KINDS[retention.CLEAN_KIND].handler(None, None)  # type: ignore[arg-type]

    async with owner_engine.connect() as conn:
        kept = await conn.execute(
            text(
                "SELECT to_char(started_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') "
                "FROM retention_runs WHERE rule = 'passport' ORDER BY started_at"
            )
        )
        assert list(kept.scalars()) == [f"{gone_year + 1}-01-01 00:00"]
    [own_run] = [r for r in await log(owner_engine) if r["rule"] == "retention_run"]
    assert (own_run["tenant_id"], own_run["removed"], own_run["outcome"]) == (None, 2, "done")
