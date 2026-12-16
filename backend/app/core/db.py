"""The database: the engine, the base class of the models and the scope of a session
(backlog 0.3, CLAUDE.md → «Мультиарендность с первого дня»).

Every transaction switches to the role `visacrm_app`, which cannot bypass Row-Level
Security, and names whose rows it may see: one workspace (scope_to_tenant, with the
employee when one is signed in) or the system (scope_to_system: login and the admin
panel). A session without a scope sees no rows. The limits on the app's connections are
backlog S6.
"""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy import Connection, MetaData, event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session, SessionTransaction
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

# Database role the application switches to in every transaction. It has no BYPASSRLS,
# so Row-Level Security applies even when the connection itself logs in as a superuser
# (Railway, docker-compose). Created by the first migration.
APP_ROLE = "visacrm_app"

_SCOPE_KEY = "rls_scope"
_EMPLOYEE_KEY = "rls_employee"
_SYSTEM = "system"
# Seconds one attempt to reach the database may take (wait_for_database).
CONNECT_TIMEOUT = 5
# The largest number a BIGINT column takes and asyncpg sends: a larger one from a client
# fails in the driver, so the schema refuses it first.
BIGINT_MAX = 2**63 - 1
# Limits on every connection of the app (audit M6, h19.2); migrations have an engine of
# their own and wait as long as they need. One process serves every workspace from one
# pool, and a request that waits holds its connection: without the limits, requests
# queued behind one long transaction would hold the whole pool, and others would get none.
# A statement that waits for a lock longer than this fails. Locks are normally held for
# milliseconds and at most a few seconds (a password check under the user's row, a large
# check of an import file making its cards before a change of the base currency gets the
# row): 10 s leaves room for those and is well under the pool's 30 s wait for a connection.
# A write that would wait for an import to end (its case numbers, the rows it changed)
# fails after it instead of waiting up to the whole run.
LOCK_TIMEOUT = "10s"
# A transaction idle this long is ended and its locks released: a session left open by
# a bug. The longest legitimate pause inside a transaction is a call to the file storage
# (5 s to connect, 30 s to read, 3 attempts, about two minutes at worst) or to the mail
# server (15 s a step). An import is not idle: it reads its file before its transaction
# begins and then sends statement after statement, however long the run.
IDLE_IN_TRANSACTION_TIMEOUT = "5min"


class Base(DeclarativeBase):
    """Base class for all ORM models. Business tables must carry tenant_id (see CLAUDE.md)."""

    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


@lru_cache
def get_engine() -> AsyncEngine:
    # A database error would otherwise quote every value of the statement («[parameters:
    # …]»): names, phones, the search text.
    return create_async_engine(
        get_settings().async_database_url,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "server_settings": {
                "lock_timeout": LOCK_TIMEOUT,
                "idle_in_transaction_session_timeout": IDLE_IN_TRANSACTION_TIMEOUT,
            }
        },
    )


async def wait_for_database(url: str, *, timeout: float, pause: float = 2) -> bool:
    """Whether the database answers within `timeout` seconds, asked every `pause` seconds.
    A new stand's app may start before its database: its name does not resolve yet, or the
    server is still starting (start.sh runs this before the migrations)."""
    deadline = time.monotonic() + timeout
    engine = create_async_engine(
        url, poolclass=NullPool, hide_parameters=True, connect_args={"timeout": CONNECT_TIMEOUT}
    )
    try:
        while True:
            try:
                async with engine.connect() as conn:
                    await conn.execute(text("SELECT 1"))
                return True
            except (OSError, TimeoutError, SQLAlchemyError):
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                await asyncio.sleep(min(pause, left))
    finally:
        await engine.dispose()


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """Unscoped session: sees no tenant rows until scope_to_tenant / scope_to_system is called."""
    async with get_sessionmaker()() as session:
        yield session


def scope_to_tenant(
    session: AsyncSession, tenant_id: uuid.UUID, employee_id: uuid.UUID | None = None
) -> None:
    """Limit the session to one tenant's rows. Call before the first query. An employee's
    session also sees only their cases and clients (policy employee_scope, migration 0031)."""
    _set_scope(session, tenant_id)
    session.info[_EMPLOYEE_KEY] = employee_id


def scope_to_system(session: AsyncSession) -> None:
    """Let the session see all tenants: login, admin panel. Call before the first query."""
    _set_scope(session, _SYSTEM)


def scoped_tenant(session: AsyncSession) -> uuid.UUID | None:
    """The workspace the session is limited to; None for the system scope or none."""
    scope = session.info.get(_SCOPE_KEY)
    return scope if isinstance(scope, uuid.UUID) else None


def _set_scope(session: AsyncSession, scope: uuid.UUID | str) -> None:
    if session.in_transaction():
        raise RuntimeError("Set the RLS scope before the session runs its first query")
    session.info[_SCOPE_KEY] = scope


@event.listens_for(Session, "after_begin")
def _apply_rls_scope(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    # SET LOCAL lasts until the transaction ends, so this runs at the start of every
    # transaction, including the ones after commit(). No scope means no tenant rows.
    scope = session.info.get(_SCOPE_KEY)
    employee = session.info.get(_EMPLOYEE_KEY)
    connection.execute(text(f"SET LOCAL ROLE {APP_ROLE}"))
    connection.execute(
        text(
            "SELECT set_config('app.tenant_id', :tenant_id, true), "
            "set_config('app.system', :system, true), "
            "set_config('app.employee_id', :employee, true)"
        ),
        {
            "tenant_id": str(scope) if isinstance(scope, uuid.UUID) else "",
            "system": "on" if scope == _SYSTEM else "off",
            "employee": str(employee) if employee is not None else "",
        },
    )
