"""Two copies of the web service start together (backlog 4.1.4): each runs the migrations
(backend/start.sh), and both must come up."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import asyncpg
from sqlalchemy import make_url

from tests.support.databases import TEST_DATABASE_URL, worker_database

BACKEND_DIR = Path(__file__).resolve().parents[1]


async def _recreate(server: str, database: str, *, drop_only: bool = False) -> None:
    conn = await asyncpg.connect(server)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        if not drop_only:
            await conn.execute(f'CREATE DATABASE "{database}"')
    finally:
        await conn.close()


async def _version(url: str) -> str:
    conn = await asyncpg.connect(url)
    try:
        return await conn.fetchval("SELECT version_num FROM alembic_version")
    finally:
        await conn.close()


def _head() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    return ScriptDirectory.from_config(config).get_current_head()


def test_two_copies_starting_at_once_both_migrate_an_empty_database():
    # Before the lock in migrations/env.py one of them stopped on «duplicate key value»
    # (both created the same tables), and that copy did not start.
    own = make_url(worker_database(TEST_DATABASE_URL, os.environ.get("PYTEST_XDIST_WORKER")))
    database = f"{own.database}_copies"
    url = own.set(database=database)
    server = own.set(drivername="postgresql", database="postgres").render_as_string(False)
    plain = url.set(drivername="postgresql").render_as_string(False)
    asyncio.run(_recreate(server, database))
    env = {
        **os.environ,
        "ENV": "local",
        "DATABASE_URL": url.render_as_string(hide_password=False),
    }
    try:
        copies = [
            subprocess.Popen(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=BACKEND_DIR,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(2)
        ]
        ends = [copy.communicate(timeout=300) for copy in copies]
        assert [copy.returncode for copy in copies] == [0, 0], [err[-2000:] for _, err in ends]
        assert asyncio.run(_version(plain)) == _head()
    finally:
        asyncio.run(_recreate(server, database, drop_only=True))
