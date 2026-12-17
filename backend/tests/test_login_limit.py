"""Failed logins of a client counted in the database (backlog 4.1.4): every copy of the
web service counts the same tries, the table keeps no address, old tries go."""

import asyncio
import hashlib
import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app import worker
from app.api import auth
from app.api.auth import MAX_CLIENT_FAILURES
from app.core import login_limit
from app.core.config import get_settings
from app.core.db import scope_to_tenant
from app.main import create_app
from app.models import LoginClientTry
from tests.support.helpers import MakeUser, login

ANNA = "anna@example.com"
ADDRESS = "203.0.113.7"


@asynccontextmanager
async def another_copy(client: AsyncClient, ip: str = "127.0.0.1") -> AsyncIterator[AsyncClient]:
    """A second copy of the site on the same database: an app of its own, as a second
    replica of the web service would be, with nothing in memory shared with the first."""
    transport = ASGITransport(app=create_app(), client=(ip, 50000))
    async with AsyncClient(transport=transport, base_url=client.base_url) as http:
        yield http


def from_address(client: AsyncClient, ip: str) -> AsyncClient:
    transport = ASGITransport(app=client._transport.app, client=(ip, 50000))
    return AsyncClient(transport=transport, base_url=client.base_url)


async def tries(owner_engine: AsyncEngine) -> list[tuple[bytes, object]]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(text("SELECT client, tried_at FROM login_client_tries"))
        return [(bytes(client), tried_at) for client, tried_at in rows]


async def test_two_copies_of_the_site_count_the_same_failed_logins(
    client: AsyncClient, make_user: MakeUser
):
    # Half the misses through one copy, half through the other: the client has used up its
    # window on both, as if it had sent them all to one.
    await make_user(ANNA, two_factor=False)
    half = MAX_CLIENT_FAILURES // 2
    async with another_copy(client) as other:
        for n in range(half):
            assert (await login(client, f"guess-{n}@example.com")).status_code == 401
        for n in range(half, MAX_CLIENT_FAILURES):
            assert (await login(other, f"guess-{n}@example.com")).status_code == 401
        assert (await login(client, ANNA)).status_code == 429
        assert (await login(other, ANNA)).status_code == 429


async def test_tries_sent_at_once_to_two_copies_do_not_outrun_the_limit(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    # A limit that is not a multiple of the connections the copies hold at once: tries
    # that came in together and counted together would all pass it.
    limit = 7
    monkeypatch.setattr(auth, "MAX_CLIENT_FAILURES", limit)
    burst = 3 * limit
    async with another_copy(client) as other:
        answers = await asyncio.gather(
            *(login((client, other)[n % 2], f"guess-{n}@example.com") for n in range(burst))
        )
    statuses = [a.status_code for a in answers]
    assert statuses.count(401) == limit
    assert statuses.count(429) == burst - limit


async def test_a_right_password_gives_its_try_back_on_every_copy(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await make_user(ANNA, two_factor=False)
    for n in range(MAX_CLIENT_FAILURES - 1):
        await login(client, f"guess-{n}@example.com")
    async with another_copy(client) as other:
        for _ in range(3):
            assert (await login(other, ANNA)).status_code == 200
        assert len(await tries(owner_engine)) == MAX_CLIENT_FAILURES - 1
        assert (await login(client, "ghost@example.com")).status_code == 401
        assert (await login(other, ANNA)).status_code == 429


async def test_the_table_keeps_a_keyed_hash_of_the_address_not_the_address(
    client: AsyncClient, owner_engine: AsyncEngine
):
    async with from_address(client, ADDRESS) as other:
        assert (await login(other, "ghost@example.com")).status_code == 401
    [(kept, _)] = await tries(owner_engine)
    secret = get_settings().secret_key.encode()
    assert kept == hmac.new(secret, b"login-client:" + ADDRESS.encode(), hashlib.sha256).digest()
    assert ADDRESS.encode() not in kept
    # Nor can a later change put an address there: the column takes 32 bytes only.
    async with owner_engine.connect() as conn:
        with pytest.raises(DBAPIError, match="ck_login_client_tries_client_is_a_hash"):
            await conn.execute(
                text("INSERT INTO login_client_tries (id, client) VALUES (gen_random_uuid(), :c)"),
                {"c": ADDRESS.encode()},
            )


async def test_a_workspace_neither_sees_nor_adds_login_tries(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
):
    await make_user(ANNA)
    async with owner_engine.connect() as conn:
        workspace = await conn.scalar(text("SELECT tenant_id FROM users"))
    assert (await login(client, "ghost@example.com")).status_code == 401
    async with sessionmaker() as session:
        scope_to_tenant(session, workspace)
        assert await session.scalar(select(func.count()).select_from(LoginClientTry)) == 0
        session.add(LoginClientTry(client=b"\0" * 32))
        with pytest.raises(DBAPIError, match="row-level security"):
            await session.flush()
    assert len(await tries(owner_engine)) == 1


async def test_tries_out_of_every_window_are_removed(
    client: AsyncClient, owner_engine: AsyncEngine
):
    for ip in ("127.0.0.1", ADDRESS):
        async with from_address(client, ip) as other:
            assert (await login(other, "ghost@example.com")).status_code == 401
    async with owner_engine.begin() as conn:
        await conn.execute(text("UPDATE login_client_tries SET tried_at = now() - interval '2h'"))
    # A client's own old tries go when it tries again; another client's stay for now.
    assert (await login(client, "ghost@example.com")).status_code == 401
    assert len(await tries(owner_engine)) == 2
    # The hourly cleanup takes the rest, of every client.
    cleanup = {"logins.clean": worker.KINDS["logins.clean"]}
    await worker.schedule(cleanup)
    assert await worker.run_one(cleanup)
    # The one left is the first client's fresh try.
    [(kept, _)] = await tries(owner_engine)
    assert kept == login_limit.client_key("127.0.0.1")
