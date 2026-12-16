"""Failed logins from one client (audit N6, h01.7; backlog 4.1.4): a client with `limit` of
them in the last `window` waits until the oldest is older, whatever accounts they named.

The tries are rows of `login_client_tries` (migration 0059), so every copy of the web service
counts the same tries and a restart forgets none. A try counts when it starts, under a lock
on its client, so tries sent at once cannot outrun the limit; one that turns out right is
given back. The client is kept as an HMAC of its address with the site's SECRET_KEY: the
database holds no address, and a copy of it cannot be matched to addresses without the key.
Only the system scope reads and writes the table.
"""

import hashlib
import hmac
import uuid
from datetime import timedelta

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import LoginClientTry

# Tries older than this are out of any window a caller counts in (the login's is 15
# minutes, app/api/auth.py → CLIENT_WINDOW): the hourly cleanup removes them
# (logins.clean in app/worker.py), so a try is kept two hours at most.
KEEP = timedelta(hours=1)


def client_key(address: str) -> bytes:
    """The client as the table keeps it."""
    secret = get_settings().secret_key.encode()
    return hmac.new(secret, b"login-client:" + address.encode(), hashlib.sha256).digest()


async def take(
    session: AsyncSession, client: bytes, *, limit: int, window: timedelta
) -> uuid.UUID | None:
    """Count a try in a transaction of its own, committed here, and return its mark for
    give_back; None, counting nothing, when the client has used up the window. The session
    is in the system scope with no transaction open."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": "login-client:" + client.hex()},
    )
    since = func.now() - window
    # The client's tries out of the window are of no use any more.
    await session.execute(
        delete(LoginClientTry).where(
            LoginClientTry.client == client, LoginClientTry.tried_at <= since
        )
    )
    tries = await session.scalar(
        select(func.count()).where(LoginClientTry.client == client, LoginClientTry.tried_at > since)
    )
    if tries >= limit:
        await session.commit()
        return None
    mark = uuid.uuid4()
    session.add(LoginClientTry(id=mark, client=client))
    await session.commit()
    return mark


async def give_back(session: AsyncSession, mark: uuid.UUID) -> None:
    """The try was not a failure; the caller commits."""
    await session.execute(delete(LoginClientTry).where(LoginClientTry.id == mark))


async def clean(session: AsyncSession) -> int:
    """Remove the tries older than KEEP, of every client (the system scope)."""
    removed = await session.execute(
        delete(LoginClientTry).where(LoginClientTry.tried_at <= func.now() - KEEP)
    )
    return removed.rowcount
