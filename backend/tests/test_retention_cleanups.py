"""Terms that were declared and now work (backlog 3.16.3, EN-07; docs/operations.md →
«Сроки хранения»): expired sign-in sessions and unfinished two-factor sign-ins go daily, an
import file waiting for confirmation lives at most 7 days from its upload however often it
is opened (Д-75), the workspaces' daily counters go after 13 months, and the codes of an
email change a day after they expired or were cancelled. Each cleanup removes only what is
past its term and leaves a row of its run in the deletion log."""

import uuid
from datetime import date, timedelta

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import worker
from app.core import cleanups, import_uploads, retention
from app.core.clock import today_in
from tests.support.helpers import MakeUser, login, uploaded
from tests.test_data_import import body
from tests.test_import_review import API, MANY, ok


async def daily_cleanup() -> None:
    await worker.KINDS[retention.CLEAN_KIND].handler(None, None)  # type: ignore[arg-type]


async def logged(owner_engine: AsyncEngine, rule: str) -> list[tuple]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT tenant_id, rule_version, outcome, due, removed, remaining "
                "FROM retention_runs WHERE rule = :rule"
            ),
            {"rule": rule},
        )
        return [tuple(row) for row in rows]


# --- Sign-in sessions ----------------------------------------------------------------------


async def a_session(owner_engine: AsyncEngine, user_id: uuid.UUID, expires: str, mfa=False):
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO user_sessions (id, user_id, token_hash, expires_at, mfa_pending) "
                "VALUES (gen_random_uuid(), :user, md5(random()::text) || md5(random()::text), "
                f"now() + interval '{expires}', :mfa)"
            ),
            {"user": user_id, "mfa": mfa},
        )


async def sessions_of(owner_engine: AsyncEngine, user_id: uuid.UUID) -> int:
    async with owner_engine.connect() as conn:
        return await conn.scalar(
            text("SELECT count(*) FROM user_sessions WHERE user_id = :user"), {"user": user_id}
        )


async def user_id(owner_engine: AsyncEngine, email: str) -> uuid.UUID:
    async with owner_engine.connect() as conn:
        return await conn.scalar(text("SELECT id FROM users WHERE email = :e"), {"e": email})


async def test_expired_sessions_and_unfinished_two_factor_sign_ins_go_daily(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await make_user("anna@example.com")
    anna = await user_id(owner_engine, "anna@example.com")
    # A signed-in browser that never leaves: its session stays. (A sign-in clears the
    # user's own expired sessions, so it comes first: the others are of browsers gone.)
    await login(client, "anna@example.com")
    await a_session(owner_engine, anna, "-1 second")
    await a_session(owner_engine, anna, "-3 days", mfa=True)
    await a_session(owner_engine, anna, "1 hour")  # still valid
    await a_session(owner_engine, anna, "5 minutes", mfa=True)  # a code can still finish it

    await daily_cleanup()

    assert await sessions_of(owner_engine, anna) == 3
    assert (await client.get("/api/auth/me")).status_code == 200
    assert await logged(owner_engine, "session") == [(None, 1, "done", 2, 2, 0)]


# --- Email change codes --------------------------------------------------------------------


async def a_code(owner_engine: AsyncEngine, user_id: uuid.UUID, expires: str) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO email_changes (user_id, new_email, code_hash, sent_at, expires_at) "
                "VALUES (:user, 'new@example.com', 'x', now() - interval '2 days', "
                f"now() + interval '{expires}')"
            ),
            {"user": user_id},
        )


async def test_an_email_code_goes_a_day_after_it_expired_or_was_cancelled(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    for email in ("old@example.com", "recent@example.com", "live@example.com"):
        await make_user(email)
    # Expired (or cancelled: cancelling ends the code at once) more than a day ago: goes.
    await a_code(owner_engine, await user_id(owner_engine, "old@example.com"), "-25 hours")
    # Expired an hour ago: the pause before the next code still reads it.
    await a_code(owner_engine, await user_id(owner_engine, "recent@example.com"), "-1 hour")
    # Can still be typed in.
    await a_code(owner_engine, await user_id(owner_engine, "live@example.com"), "10 minutes")

    await daily_cleanup()

    async with owner_engine.connect() as conn:
        left = await conn.scalars(
            text(
                "SELECT u.email FROM email_changes c JOIN users u ON u.id = c.user_id "
                "ORDER BY u.email"
            )
        )
        assert list(left) == ["live@example.com", "recent@example.com"]
    assert await logged(owner_engine, "email_code") == [(None, 1, "done", 1, 1, 0)]


# --- Daily counters of the workspaces' work ------------------------------------------------


async def a_counter(owner_engine: AsyncEngine, tenant_id: uuid.UUID, day: date) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO workspace_activity_days (tenant_id, day, action, role, events) "
                "VALUES (:tenant, :day, 'contacts.created', 'specialist', 3)"
            ),
            {"tenant": tenant_id, "day": day},
        )


async def test_a_counter_goes_after_13_months_and_not_a_day_sooner(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await make_user("anna@example.com")
    today = today_in(None)
    edge = cleanups.months_before(today, 13)
    for day in (edge - timedelta(days=1), edge, edge + timedelta(days=1)):
        await a_counter(owner_engine, tenant_id, day)

    await daily_cleanup()

    async with owner_engine.connect() as conn:
        days = await conn.scalars(
            text(
                "SELECT day FROM workspace_activity_days WHERE action = 'contacts.created' "
                "ORDER BY day"
            )
        )
        assert list(days) == [edge, edge + timedelta(days=1)]
    assert await logged(owner_engine, "activity_counter") == [(None, 1, "done", 1, 1, 0)]


def test_months_before_keeps_the_day_or_takes_the_months_last():
    assert cleanups.months_before(date(2026, 12, 19), 13) == date(2025, 11, 19)
    assert cleanups.months_before(date(2027, 3, 31), 13) == date(2026, 2, 28)
    assert cleanups.months_before(date(2028, 3, 29), 1) == date(2028, 2, 29)
    assert cleanups.months_before(date(2027, 1, 15), 13) == date(2025, 12, 15)


# --- The import file -----------------------------------------------------------------------


async def aged(owner_engine: AsyncEngine, uploaded_ago: str, used_ago: str) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                f"UPDATE import_uploads SET created_at = now() - interval '{uploaded_ago}', "
                f"used_at = now() - interval '{used_ago}'"
            )
        )


async def test_an_import_file_lives_7_days_from_its_upload_however_often_it_is_opened(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await make_user("spec@example.com")
    await login(client, "spec@example.com")
    upload = await uploaded(client, body(MANY))

    await aged(owner_engine, "7 days - 1 minute", "1 hour")
    assert (await ok(await client.get(f"{API}/uploads/current")))["id"] == upload["id"]  # type: ignore[index]

    # Opened an hour ago, uploaded 7 days ago: gone.
    await aged(owner_engine, "7 days", "1 hour")
    assert await ok(await client.get(f"{API}/uploads/current")) is None
    assert (await client.get(f"{API}/uploads/{upload['id']}/cards")).status_code == 404

    await worker.KINDS["imports.clean"].handler(None, None)  # type: ignore[arg-type]
    async with owner_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM import_uploads")) == 0
    assert import_uploads.MAX_AGE == 7 * 24 * 3600
    tenant_runs = [row for row in await logged(owner_engine, "import_upload") if row[0]]
    assert [row[1:] for row in tenant_runs] == [(2, "done", 1, 1, 0)]
