"""Databases of a test run (backlog 3.11.1).

A run in several processes (`uv run pytest -n 4`, pytest-xdist) gives each process a database
of its own, so their tests never see each other's rows. The migrations are checked once per
run: up, down and up again (a broken downgrade fails the run), then `alembic check`, then a
snapshot of the shared reference tables — all in a template database. Every process then
copies the template (`CREATE DATABASE … TEMPLATE`), which takes about a second instead of a
migration cycle. A run in one process works the same way and keeps the database name it was
given, so `uv run pytest` and `-k` behave as before.

The first process to get the lock builds the template for the run; the others wait and copy
it. A run of its own (another TEST_DATABASE_URL) has its own template and lock.
"""

import asyncio
import os
import re
import uuid
from collections.abc import Callable

import asyncpg
from sqlalchemy import make_url

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://visacrm:visacrm@localhost:5432/visacrm_test"
)
# All processes of one xdist run share this id; a run in one process gets its own.
RUN_ID = os.environ.get("PYTEST_XDIST_TESTRUNUID") or uuid.uuid4().hex
# It goes into SQL as a comment on the template (COMMENT takes no parameters).
if not RUN_ID.isalnum():
    raise RuntimeError("unexpected test run id")
# A run drops the database it is given, its template and the workers' copies: only a test
# database, with a name SQL takes as it is and Postgres does not cut (63 bytes).
TEST_NAME = re.compile(r"(?:[a-z0-9]+_)*test(?:_[a-z0-9]+)*")
NAME_LIMIT = 63


def worker_database(url: str, worker: str | None) -> str:
    """The database a process of the run tests against: its own under pytest-xdist
    (`visacrm_test_gw0`, …), the given one in a run of one process."""
    if not worker:
        return url
    target = make_url(url)
    return target.set(database=f"{target.database}_{worker}").render_as_string(hide_password=False)


def template_name(url: str) -> str:
    """The database migrated once per run that every process copies."""
    return f"{make_url(url).database}_template"


def _server(url: str, database: str = "postgres") -> str:
    target = make_url(url).set(drivername="postgresql", database=database)
    return target.render_as_string(hide_password=False)


def prepare(url: str, worker: str | None, build: Callable[[str], None]) -> str:
    """Make this process's database a fresh copy of the run's template and return its URL.
    `build(template_url)` migrates and checks an empty template; it runs once per run."""
    template = template_name(url)
    template_url = make_url(url).set(database=template).render_as_string(hide_password=False)
    own = worker_database(url, worker)
    for name in (make_url(own).database or "", template):
        if not TEST_NAME.fullmatch(name) or len(name) > NAME_LIMIT:
            raise ValueError(
                "TEST_DATABASE_URL: a test database is dropped and made again on every run; "
                f"its name needs «test», only a-z, 0-9 and _, and room for «_template» ({name!r})"
            )
    # The lock is held on a connection of its own loop while `build` runs Alembic, which
    # starts loops of its own (asyncio.run) in this thread: this loop is not running then.
    loop = asyncio.new_event_loop()
    try:
        conn = loop.run_until_complete(asyncpg.connect(_server(url)))
        try:
            loop.run_until_complete(conn.execute("SELECT pg_advisory_lock(hashtext($1))", template))
            built_for = loop.run_until_complete(
                conn.fetchval(
                    "SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                    "WHERE datname = $1",
                    template,
                )
            )
            if built_for != RUN_ID:
                loop.run_until_complete(_recreate(conn, template))
                build(template_url)
                # Marked last: a template whose build failed is built again by the next run.
                loop.run_until_complete(
                    conn.execute(f"COMMENT ON DATABASE \"{template}\" IS '{RUN_ID}'")
                )
            loop.run_until_complete(_recreate(conn, make_url(own).database, template))
        finally:
            loop.run_until_complete(conn.close())
    finally:
        loop.close()
    return own


async def _recreate(conn: asyncpg.Connection, database: str, template: str | None = None) -> None:
    await conn.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
    copy = f' TEMPLATE "{template}"' if template else ""
    await conn.execute(f'CREATE DATABASE "{database}"{copy}')
