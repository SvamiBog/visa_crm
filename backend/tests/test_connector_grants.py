"""The access a specialist gives her Claude (backlog 3.20.1, EP-49a): kept only as hashes,
honoured only while she and her workspace may use it, and ended wherever her login
sessions end (docs/decisions/claude-connector.md → «Токен только на `/mcp`»).

A grant is made here straight through app/core/connector.py, as the consent screen will
(3.20.2); every check that a token is honoured runs under the app's role, like /mcp."""

import asyncio
import base64
import hashlib
import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.api.auth import MAX_FAILED_LOGINS
from app.cli import rekey_after_leak, reset_user_two_factor
from app.core import connector
from app.core.connector import ConnectorError, Consent, TokenPair
from app.core.db import scope_to_system, scope_to_tenant
from app.models import User
from tests.support.helpers import CLOCK, NEW_PASSWORD, PASSWORD, TOTP_SECRET, MakeUser, login

Sessions = async_sessionmaker[AsyncSession]

CLIENT = "https://claude.ai/oauth/mcp-client-metadata"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
RESOURCE = "http://testserver/mcp"
VERIFIER = "v" * 43 + "-verifier"
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=")
CONSENT = Consent(
    version=connector.CONSENT_VERSION,
    language="ru",
    text_hash="0" * 64,
    team_plan=True,
    country=True,
    clients_informed=True,
)


def now() -> datetime:
    return datetime.now(UTC)


async def specialist(
    make_user: MakeUser, owner_engine: AsyncEngine, email: str = "anna@example.com"
) -> uuid.UUID:
    """A specialist with two-factor login whose workspace has the connector module."""
    tenant_id = await make_user(email)
    assert tenant_id is not None
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE tenants SET modules = array_append(modules, 'ai_connector') WHERE id = :t"
            ),
            {"t": tenant_id},
        )
    return tenant_id


async def user_of(sessionmaker: Sessions, email: str) -> User:
    async with sessionmaker() as session:
        scope_to_system(session)
        user = await session.scalar(text("SELECT id FROM users WHERE email = :e"), {"e": email})
        found = await session.get(User, user)
        assert found is not None
        return found


async def connect(
    sessionmaker: Sessions, email: str = "anna@example.com", scope: str = connector.SCOPES[0]
) -> TokenPair:
    """What the consent screen and Claude's first call to the token endpoint do."""
    async with sessionmaker() as session:
        scope_to_system(session)
        user = await session.scalar(text("SELECT id FROM users WHERE email = :e"), {"e": email})
        account = await session.get_one(User, user)
        _, code = await connector.start_grant(
            session,
            user=account,
            client_id=CLIENT,
            redirect_uri=CALLBACK,
            resource=RESOURCE,
            scope=scope,
            consent=CONSENT,
            code_challenge=CHALLENGE.decode(),
            now=now(),
        )
        await session.commit()
    async with sessionmaker() as session:
        scope_to_system(session)
        pair = await connector.exchange_code(
            session,
            code=code,
            client_id=CLIENT,
            redirect_uri=CALLBACK,
            code_verifier=VERIFIER,
            resource=RESOURCE,
            now=now(),
        )
        await session.commit()
    return pair


async def accepted(sessionmaker: Sessions, token: str, *, at: datetime | None = None) -> bool:
    async with sessionmaker() as session:
        scope_to_system(session)
        found = await connector.authenticate(session, token, resource=RESOURCE, now=at or now())
        await session.commit()
    return found is not None


async def refreshed(sessionmaker: Sessions, token: str, *, at: datetime | None = None) -> TokenPair:
    async with sessionmaker() as session:
        scope_to_system(session)
        try:
            return await connector.refresh_tokens(
                session, refresh_token=token, client_id=CLIENT, resource=RESOURCE, now=at or now()
            )
        finally:
            await session.commit()


async def grants(owner_engine: AsyncEngine) -> int:
    async with owner_engine.connect() as conn:
        return await conn.scalar(text("SELECT count(*) FROM connector_grants"))


# --- Honoured while she and her workspace may use it ------------------------------------


async def test_a_connected_claude_is_let_in_and_its_tokens_are_kept_only_as_hashes(
    make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)

    assert await accepted(sessionmaker, pair.access_token)
    assert pair.expires_in == 3600 and pair.scope == "crm.read"
    rows = []
    async with owner_engine.connect() as conn:
        for table in ("connector_tokens", "connector_grants", "audit_events"):
            rows += (await conn.execute(text(f"SELECT * FROM {table}"))).all()
    stored = " ".join(map(str, rows))
    for token in (pair.access_token, pair.refresh_token):
        assert token not in stored
        assert connector.token_hash(token) in stored


async def test_unknown_expired_and_other_resources_tokens_find_nobody(
    make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)

    assert not await accepted(sessionmaker, "made-up-token")
    assert not await accepted(sessionmaker, pair.refresh_token)  # not an access token
    assert not await accepted(sessionmaker, pair.access_token, at=now() + timedelta(hours=1))
    async with sessionmaker() as session:
        scope_to_system(session)
        other = await connector.authenticate(
            session, pair.access_token, resource="https://elsewhere.example/mcp", now=now()
        )
    assert other is None


async def test_the_refresh_gives_a_new_pair_and_a_spent_refresh_token_ends_the_grant(
    make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    await specialist(make_user, owner_engine)
    first = await connect(sessionmaker)
    second = await refreshed(sessionmaker, first.refresh_token)
    assert await accepted(sessionmaker, second.access_token)

    # Shown again, the spent token ends everything: someone else may hold a copy.
    with pytest.raises(ConnectorError, match="invalid_grant"):
        await refreshed(sessionmaker, first.refresh_token)
    assert not await accepted(sessionmaker, second.access_token)
    with pytest.raises(ConnectorError, match="invalid_grant"):
        await refreshed(sessionmaker, second.refresh_token)
    assert await grants(owner_engine) == 0


async def test_a_code_is_good_once_and_its_second_use_ends_the_grant(
    make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    await specialist(make_user, owner_engine)
    async with sessionmaker() as session:
        scope_to_system(session)
        account = await session.get_one(
            User, await session.scalar(text("SELECT id FROM users LIMIT 1"))
        )
        _, code = await connector.start_grant(
            session,
            user=account,
            client_id=CLIENT,
            redirect_uri=CALLBACK,
            resource=RESOURCE,
            scope="crm.read",
            consent=CONSENT,
            code_challenge=CHALLENGE.decode(),
            now=now(),
        )
        await session.commit()

    async def exchange(**changes) -> TokenPair:
        arguments = {
            "code": code,
            "client_id": CLIENT,
            "redirect_uri": CALLBACK,
            "code_verifier": VERIFIER,
            "resource": RESOURCE,
            "now": now(),
        } | changes
        async with sessionmaker() as session:
            scope_to_system(session)
            try:
                return await connector.exchange_code(session, **arguments)
            finally:
                await session.commit()

    # A wrong verifier, another app, another return address, another resource, a late
    # exchange: refused, and the code is still there for the right call.
    for wrong in (
        {"code_verifier": "w" * 43},
        {"client_id": "https://claude.ai/other"},
        {"redirect_uri": "https://claude.ai/elsewhere"},
        {"resource": "https://elsewhere.example/mcp"},
        {"now": now() + connector.CODE_TTL},
    ):
        with pytest.raises(ConnectorError, match="invalid_grant"):
            await exchange(**wrong)
    pair = await exchange()
    assert await accepted(sessionmaker, pair.access_token)

    with pytest.raises(ConnectorError, match="invalid_grant"):
        await exchange()
    assert not await accepted(sessionmaker, pair.access_token)
    assert await grants(owner_engine) == 0


async def test_no_grant_without_the_three_confirmations(
    make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    await specialist(make_user, owner_engine)
    account = await user_of(sessionmaker, "anna@example.com")
    for missing in ("team_plan", "country", "clients_informed"):
        consent = Consent(**{**CONSENT.__dict__, missing: False})
        async with sessionmaker() as session:
            scope_to_system(session)
            with pytest.raises(ValueError):
                await connector.start_grant(
                    session,
                    user=account,
                    client_id=CLIENT,
                    redirect_uri=CALLBACK,
                    resource=RESOURCE,
                    scope="crm.read",
                    consent=consent,
                    code_challenge=CHALLENGE.decode(),
                    now=now(),
                )
    # The database holds it too, for a statement the code never sends.
    async with owner_engine.connect() as conn:
        with pytest.raises(DBAPIError, match="all_confirmed"):
            await conn.execute(
                text(
                    "INSERT INTO connector_grants (id, tenant_id, user_id, client_id, "
                    "redirect_uri, resource, scope, consent_version, consent_language, "
                    "consent_hash, dataset_version, team_plan_confirmed, country_confirmed, "
                    "clients_informed, expires_at) SELECT gen_random_uuid(), tenant_id, id, "
                    "'c', 'r', 'm', 'crm.read', 1, 'ru', 'h', 1, true, true, false, now() "
                    "FROM users"
                )
            )


async def test_the_grant_ends_after_ninety_days_however_often_it_is_refreshed(
    make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    await specialist(make_user, owner_engine)
    start = now()
    pair = await connect(sessionmaker)
    # A refresh token lives 30 days: refreshed every 29, the grant reaches its last hour.
    last_hour = connector.GRANT_TTL - timedelta(minutes=40)
    for at in (timedelta(days=29), timedelta(days=58), timedelta(days=87), last_hour):
        pair = await refreshed(sessionmaker, pair.refresh_token, at=start + at)
    late = start + connector.GRANT_TTL - timedelta(minutes=30)
    assert await accepted(sessionmaker, pair.access_token, at=late)
    # The access token issued then would live an hour, but not past day 90.
    day_90 = start + connector.GRANT_TTL + timedelta(seconds=1)
    assert not await accepted(sessionmaker, pair.access_token, at=day_90)
    with pytest.raises(ConnectorError, match="invalid_grant"):
        await refreshed(sessionmaker, pair.refresh_token, at=day_90)


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE users SET must_change_password = true",
        "UPDATE users SET totp_enabled_at = NULL",
        "UPDATE users SET is_active = false",
        "UPDATE tenants SET is_active = false",
        "UPDATE tenants SET modules = array_remove(modules, 'ai_connector')",
    ],
    ids=["temporary-password", "no-two-factor", "account-blocked", "workspace-blocked", "module"],
)
async def test_a_token_is_not_honoured_once_the_account_or_workspace_may_not_use_it(
    make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions, change: str
):
    await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)
    async with owner_engine.begin() as conn:
        await conn.execute(text(change))
    assert not await accepted(sessionmaker, pair.access_token)
    with pytest.raises(ConnectorError, match="invalid_grant"):
        await refreshed(sessionmaker, pair.refresh_token)


@pytest.mark.parametrize("version", ["CONSENT_VERSION", "DATASET_VERSION"])
async def test_a_new_consent_text_or_a_wider_data_set_stops_the_old_grants(
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    sessionmaker: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    version: str,
):
    await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)
    monkeypatch.setattr(connector, version, getattr(connector, version) + 1)
    assert not await accepted(sessionmaker, pair.access_token)
    with pytest.raises(ConnectorError, match="invalid_grant"):
        await refreshed(sessionmaker, pair.refresh_token)


async def test_the_app_gives_up_its_token_and_the_grant_ends(
    make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)
    async with sessionmaker() as session:
        scope_to_system(session)
        # Another app's revocation changes nothing (RFC 7009 answers it the same).
        await connector.revoke_token(session, pair.refresh_token, client_id="https://x.example")
        await session.commit()
    assert await accepted(sessionmaker, pair.access_token)
    async with sessionmaker() as session:
        scope_to_system(session)
        await connector.revoke_token(session, pair.refresh_token, client_id=CLIENT)
        await session.commit()
    assert not await accepted(sessionmaker, pair.access_token)
    assert await grants(owner_engine) == 0


# --- Ended wherever her login sessions end ------------------------------------------------


async def revoked_events(owner_engine: AsyncEngine) -> list[str]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT details->>'reason' FROM audit_events "
                "WHERE action = 'auth.connector_revoked' ORDER BY id"
            )
        )
        return [reason for (reason,) in rows]


async def test_a_new_password_ends_the_grant_and_the_log_says_why(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)
    await login(client, "anna@example.com")
    changed = await client.post(
        "/api/auth/change-password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert changed.status_code == 200, changed.text
    assert not await accepted(sessionmaker, pair.access_token)
    assert await grants(owner_engine) == 0
    assert await revoked_events(owner_engine) == ["password_changed"]
    # The browser that changed it stays signed in.
    assert (await client.get("/api/auth/me")).status_code == 200


async def test_turning_two_factor_off_ends_the_grant(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)
    await login(client, "anna@example.com")
    off = await client.post(
        "/api/auth/two-factor/disable",
        json={"password": PASSWORD, "code": CLOCK.next_code(TOTP_SECRET)},
    )
    assert off.status_code == 204, off.text
    assert not await accepted(sessionmaker, pair.access_token)
    assert await revoked_events(owner_engine) == ["two_factor_disabled"]


async def test_a_new_login_email_ends_the_grant(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    from app.core import mail

    mail.OUTBOX.clear()
    await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)
    await login(client, "anna@example.com")
    asked = await client.post(
        "/api/auth/email-change",
        json={"new_email": "anna.new@example.com", "current_password": PASSWORD},
    )
    assert asked.status_code == 200, asked.text
    code = re.search(r"\b(\d{6})\b", mail.OUTBOX[-1].text).group(1)
    confirmed = await client.post("/api/auth/email-change/confirm", json={"code": code})
    mail.OUTBOX.clear()
    assert confirmed.status_code == 200, confirmed.text
    assert not await accepted(sessionmaker, pair.access_token)
    assert await revoked_events(owner_engine) == ["email_changed"]


async def test_guessing_the_password_in_settings_locks_the_account_and_ends_the_grant(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)
    await login(client, "anna@example.com")
    for n in range(MAX_FAILED_LOGINS):
        await client.post(
            "/api/auth/change-password",
            json={"current_password": f"guess-{n:04d}-password", "new_password": NEW_PASSWORD},
        )
    assert not await accepted(sessionmaker, pair.access_token)
    assert await revoked_events(owner_engine) == ["account_locked"]


async def as_admin(client: AsyncClient, make_user: MakeUser) -> None:
    await make_user("root@example.com", role="admin")
    await login(client, "root@example.com")


@pytest.mark.parametrize(
    ("method", "path", "body", "reason"),
    [
        ("POST", "block", None, "workspace_blocked"),
        ("POST", "reset-password", None, "password_reset"),
        ("PATCH", "", {"modules": ["clients", "cases"]}, "module_off"),
    ],
    ids=["block", "temporary-password", "module-off"],
)
async def test_the_admin_ends_the_grant_by_blocking_resetting_or_taking_the_module(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    sessionmaker: Sessions,
    method: str,
    path: str,
    body: dict | None,
    reason: str,
):
    tenant_id = await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)
    await as_admin(client, make_user)
    url = f"/api/admin/specialists/{tenant_id}" + (f"/{path}" if path else "")
    response = await client.request(method, url, json=body)
    assert response.status_code == 200, response.text
    assert await grants(owner_engine) == 0
    assert not await accepted(sessionmaker, pair.access_token)
    assert await revoked_events(owner_engine) == [reason]


async def test_other_settings_of_the_workspace_leave_the_grant_alone(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    tenant_id = await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)
    await as_admin(client, make_user)
    renamed = await client.patch(f"/api/admin/specialists/{tenant_id}", json={"name": "Anna V."})
    assert renamed.status_code == 200, renamed.text
    assert await accepted(sessionmaker, pair.access_token)


async def test_the_command_line_resets_end_the_grant(
    make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions, master_key
):
    await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)
    await reset_user_two_factor("anna@example.com")
    assert not await accepted(sessionmaker, pair.access_token)

    async with owner_engine.begin() as conn:
        await conn.execute(text("UPDATE users SET totp_enabled_at = now()"))
    pair = await connect(sessionmaker)
    await rekey_after_leak()
    assert not await accepted(sessionmaker, pair.access_token)
    assert await revoked_events(owner_engine) == ["two_factor_reset", "rekey_after_leak"]


async def test_blocking_an_employee_ends_whatever_grant_they_hold(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    """An employee cannot connect Claude (3.20.2 refuses them); the one function that ends
    sign-ins ends a grant of theirs all the same."""
    tenant_id = await specialist(make_user, owner_engine)
    await make_user("olga@example.com", role="employee", tenant_id=tenant_id)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE users SET role = 'specialist', totp_enabled_at = now() "
                "WHERE email = 'olga@example.com'"
            )
        )
    await connect(sessionmaker, "olga@example.com")
    async with owner_engine.begin() as conn:
        employee = await conn.scalar(
            text("UPDATE users SET role = 'employee' WHERE email = 'olga@example.com' RETURNING id")
        )
    await login(client, "anna@example.com")
    blocked = await client.post(f"/api/employees/{employee}/block")
    assert blocked.status_code == 200, blocked.text
    assert await grants(owner_engine) == 0


async def test_erasing_the_workspace_takes_its_grants_and_the_log_says_why(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    from app.core.erase import erase_workspace

    tenant_id = await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)
    await login(client, "anna@example.com")
    erased = await client.post(
        "/api/workspace/erase", json={"password": PASSWORD, "code": CLOCK.next_code()}
    )
    assert erased.status_code == 204, erased.text
    assert await grants(owner_engine) == 0
    assert not await accepted(sessionmaker, pair.access_token)
    assert await revoked_events(owner_engine) == ["workspace_erased"]

    # The erasing itself takes whatever grant is left, too.
    await connect(sessionmaker)
    async with sessionmaker() as session:
        scope_to_tenant(session, tenant_id)
        await erase_workspace(session, tenant_id)
        await session.commit()
    assert await grants(owner_engine) == 0


async def test_dead_grants_are_cleared_at_the_next_login_or_connection(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    """A grant past its 90 days or made under an old text is never honoured again; it does
    not stay in the table either (and in the list of connected apps, 3.20.5)."""
    await specialist(make_user, owner_engine)
    await connect(sessionmaker)
    await connect(sessionmaker)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE connector_grants SET expires_at = now() - interval '1 second' "
                "WHERE id = (SELECT id FROM connector_grants ORDER BY created_at LIMIT 1)"
            )
        )
        await conn.execute(
            text(
                "UPDATE connector_grants SET consent_version = consent_version - 1 "
                "WHERE expires_at > now()"
            )
        )
    assert (await login(client, "anna@example.com")).status_code == 200
    assert await grants(owner_engine) == 0
    assert sorted(await revoked_events(owner_engine)) == ["expired", "outdated"]

    await connect(sessionmaker)
    async with owner_engine.begin() as conn:
        await conn.execute(text("UPDATE connector_grants SET dataset_version = 0"))
    await connect(sessionmaker)
    assert await grants(owner_engine) == 1
    assert sorted(await revoked_events(owner_engine)) == ["expired", "outdated", "outdated"]


async def test_ending_the_grant_while_claude_refreshes_does_not_deadlock(
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    sessionmaker: Sessions,
    monkeypatch: pytest.MonkeyPatch,
):
    """A revoke deletes the grant and then, by the cascade, its tokens. A refresh that took
    the token first and the grant second would wait for it while it waits for the refresh
    (40P01): the password change or block that revokes would fail."""
    await specialist(make_user, owner_engine)
    pair = await connect(sessionmaker)
    user = await user_of(sessionmaker, "anna@example.com")
    original = connector._still_usable
    revoking: list[asyncio.Task] = []

    async def revoke() -> None:
        async with sessionmaker() as session:
            scope_to_system(session)
            await connector.revoke_grants(
                session, reason="password_changed", actor=None, user_id=user.id
            )
            await session.commit()

    async def meanwhile(session: AsyncSession, grant, at: datetime) -> bool:
        revoking.append(asyncio.create_task(revoke()))
        await asyncio.sleep(0.3)  # the revoke reaches its lock and waits
        return await original(session, grant, at)

    monkeypatch.setattr(connector, "_still_usable", meanwhile)
    new = await refreshed(sessionmaker, pair.refresh_token)
    await asyncio.gather(*revoking)
    assert await grants(owner_engine) == 0
    assert not await accepted(sessionmaker, new.access_token)


# --- Who sees the grants -------------------------------------------------------------------


async def test_a_workspace_sees_only_its_own_grants_and_writes_none(
    make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions
):
    anna = await specialist(make_user, owner_engine)
    boris = await specialist(make_user, owner_engine, "boris@example.com")
    await make_user("olga@example.com", role="employee", tenant_id=anna)
    await connect(sessionmaker)
    await connect(sessionmaker, "boris@example.com")
    olga = (await user_of(sessionmaker, "olga@example.com")).id

    async def count(tenant: uuid.UUID, employee: uuid.UUID | None, table: str) -> int:
        async with sessionmaker() as session:
            scope_to_tenant(session, tenant, employee)
            return await session.scalar(text(f"SELECT count(*) FROM {table}"))

    for table in ("connector_grants", "connector_tokens"):
        assert await count(anna, None, table) == (1 if table == "connector_grants" else 3)
        assert await count(boris, None, table) == (1 if table == "connector_grants" else 3)
        assert await count(anna, olga, table) == 0

    # Only the system scope makes or changes one; the specialist may end hers.
    async with sessionmaker() as session:
        scope_to_tenant(session, anna)
        with pytest.raises(DBAPIError, match="row-level security"):
            await session.execute(text("UPDATE connector_grants SET expires_at = now()"))
    async with sessionmaker() as session:
        scope_to_tenant(session, anna, olga)
        gone = await session.execute(text("DELETE FROM connector_grants"))
        assert gone.rowcount == 0
    async with sessionmaker() as session:
        scope_to_tenant(session, anna)
        gone = await session.execute(text("DELETE FROM connector_grants"))
        assert gone.rowcount == 1
        await session.commit()
    assert await grants(owner_engine) == 1  # Boris's


PLANT = {
    "connector_grants": (
        "INSERT INTO connector_grants (id, tenant_id, user_id, client_id, redirect_uri, "
        "resource, scope, consent_version, consent_language, consent_hash, dataset_version, "
        "team_plan_confirmed, country_confirmed, clients_informed, created_at, expires_at) "
        "VALUES (gen_random_uuid(), :t, :u, 'c', 'r', 'x', 'crm.read', 1, 'ru', "
        "repeat('0', 64), 1, true, true, true, now(), now() + interval '90 days')"
    ),
    "connector_tokens": (
        "INSERT INTO connector_tokens (id, tenant_id, grant_id, kind, token_hash, expires_at, "
        "created_at) VALUES (gen_random_uuid(), :t, :g, 'access', md5(random()::text), "
        "now() + interval '1 hour', now())"
    ),
}
# A spent refresh token made good again, or a grant made longer: what would beat the
# detection of a stolen copy and the 90 days.
REVIVE = {
    "connector_grants": "UPDATE connector_grants SET expires_at = now() + interval '1 year'",
    "connector_tokens": "UPDATE connector_tokens SET used_at = NULL",
}


@pytest.mark.parametrize("table", sorted(PLANT))
async def test_only_the_system_scope_makes_or_changes_a_grant_or_a_token(
    make_user: MakeUser, owner_engine: AsyncEngine, sessionmaker: Sessions, table: str
):
    anna = await specialist(make_user, owner_engine)
    await make_user("olga@example.com", role="employee", tenant_id=anna)
    anna_id = (await user_of(sessionmaker, "anna@example.com")).id
    olga = (await user_of(sessionmaker, "olga@example.com")).id
    await connect(sessionmaker)
    async with sessionmaker() as session:  # a grant of the employee's own, made by hand
        scope_to_system(session)
        await session.execute(text(PLANT["connector_grants"]), {"t": anna, "u": olga})
        await session.commit()
    async with owner_engine.connect() as conn:
        given = {
            user: grant
            for user, grant in await conn.execute(text("SELECT user_id, id FROM connector_grants"))
        }

    for employee in (None, olga):
        for owner in (anna_id, olga):
            async with sessionmaker() as session:
                scope_to_tenant(session, anna, employee)
                with pytest.raises(DBAPIError, match="row-level security"):
                    await session.execute(
                        text(PLANT[table]), {"t": anna, "u": owner, "g": given[owner]}
                    )
    async with sessionmaker() as session:
        scope_to_tenant(session, anna)
        with pytest.raises(DBAPIError, match="row-level security"):
            await session.execute(text(REVIVE[table]))

    # The employee sees a grant of their own and cannot change it, and sees no tokens.
    async with sessionmaker() as session:
        scope_to_tenant(session, anna, olga)
        mine = await session.scalar(text(f"SELECT count(*) FROM {table}"))
    assert mine == (1 if table == "connector_grants" else 0)
    async with sessionmaker() as session:
        scope_to_tenant(session, anna, olga)
        if mine:
            with pytest.raises(DBAPIError, match="row-level security"):
                await session.execute(text(REVIVE[table]))
        else:
            assert (await session.execute(text(REVIVE[table]))).rowcount == 0
