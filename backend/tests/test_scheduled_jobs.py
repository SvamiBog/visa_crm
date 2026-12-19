"""The worker's schedule (backlog 4.1.2, EN-05a; 3.16.1, EN-07): the National Bank's rates,
the deletions by term of the retention register and the queue's own cleanup are jobs of the
queue with a key each, so two workers, or the web process and a worker, never run them
twice. The web process reads the latest rate from the database again every few minutes: a
worker in another process writes the new ones."""

import asyncio
import logging
import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import worker
from app.core import db, rates, retention
from tests.conftest import FAKE_RATES

RATES, PURGE, CLEAN = "rates.refresh", "retention.run", "jobs.clean"
IMPORTS_CLEAN, LOGINS_CLEAN, DAILY = "imports.clean", "logins.clean", "retention.clean"


@pytest.fixture
async def queue(owner_engine: AsyncEngine, environment: Callable[..., None]):
    """The app's engine of this test's loop, a site in the real calendar (no STAND_TODAY)."""
    environment(STAND_TODAY=None)
    db.get_sessionmaker.cache_clear()
    db.get_engine.cache_clear()
    yield owner_engine
    await db.get_engine().dispose()
    db.get_sessionmaker.cache_clear()
    db.get_engine.cache_clear()


class Bank:
    """The National Bank as the tests see it: which currencies the site asked for; it gives
    all but the missing ones."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.missing: set[str] = set()

    def fetch(self, currency: str, day: date) -> Decimal:
        self.asked.append(currency)
        if currency in self.missing:
            raise rates.RateUnavailable(currency)
        return Decimal(FAKE_RATES[currency])


@pytest.fixture
def bank(monkeypatch: pytest.MonkeyPatch) -> Bank:
    fake = Bank()
    monkeypatch.setattr(rates, "_fetch", fake.fetch)
    return fake


@pytest.fixture
def purges(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    runs: list[int] = []

    async def run_on_schedule() -> None:
        runs.append(1)

    monkeypatch.setattr(retention, "run_on_schedule", run_on_schedule)
    return runs


async def scheduled(engine: AsyncEngine) -> dict[str, tuple[str, int, int]]:
    """Each scheduled job: its state, attempts and the minutes until its next run."""
    async with engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT kind, state, attempts, "
                "round(extract(epoch FROM run_after - now()) / 60) AS minutes "
                "FROM background_jobs"
            )
        )
        return {row.kind: (row.state, row.attempts, int(row.minutes)) for row in result}


async def drain() -> int:
    """Run jobs until none is due; returns how many ran."""
    ran = 0
    while await worker.run_one():
        ran += 1
    return ran


async def test_two_workers_run_the_rates_the_purge_and_the_cleanups_once_each(
    queue: AsyncEngine, bank: Bank, purges: list[int]
):
    await asyncio.gather(worker.schedule(), worker.schedule())  # two workers start

    ran = await asyncio.gather(drain(), drain())

    assert sum(ran) == 6
    assert sorted(bank.asked) == sorted(rates.KEPT)
    assert purges == [1]
    assert await scheduled(queue) == {
        RATES: ("queued", 0, 180),
        PURGE: ("queued", 0, 360),
        CLEAN: ("queued", 0, 1440),
        IMPORTS_CLEAN: ("queued", 0, 60),
        LOGINS_CLEAN: ("queued", 0, 60),
        DAILY: ("queued", 0, 1440),
    }


async def test_the_old_job_of_the_passport_leaves_the_queue_when_the_register_takes_over(
    queue: AsyncEngine, bank: Bank, purges: list[int]
):
    # Before the register (3.16.1) the passport had its own scheduled job; one still waits,
    # and one was taken by a worker that is gone (its lease ran out).
    async with queue.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO background_jobs (id, kind, key, state, run_after, locked_until) "
                "VALUES (gen_random_uuid(), 'passport.purge', 'passport.purge', 'queued', "
                "now(), NULL)"
            )
        )
        await conn.execute(
            text(
                "INSERT INTO background_jobs (id, kind, state, run_after, locked_until, "
                "lease_id, attempts) VALUES (gen_random_uuid(), 'passport.purge', 'running', "
                "now(), now() - interval '1 minute', gen_random_uuid(), 1)"
            )
        )

    await asyncio.gather(worker.schedule(), worker.schedule())
    await drain()

    assert purges == [1]
    assert "passport.purge" not in await scheduled(queue)
    assert (await scheduled(queue))[PURGE] == ("queued", 0, 360)


async def test_a_currency_the_bank_did_not_give_is_asked_again_in_ten_minutes(
    queue: AsyncEngine, bank: Bank, purges: list[int]
):
    bank.missing = {"PLN"}
    await worker.schedule()

    await drain()

    assert (await scheduled(queue))[RATES] == ("queued", 0, 10)


async def test_a_stand_with_a_fixed_date_does_not_ask_the_bank(
    queue: AsyncEngine, bank: Bank, purges: list[int], environment: Callable[..., None]
):
    environment(STAND_TODAY="2026-11-15")
    await worker.schedule()

    await drain()

    assert bank.asked == []
    assert (await scheduled(queue))[RATES] == ("queued", 0, 180)


async def test_the_web_reads_a_rate_another_process_wrote(
    queue: AsyncEngine, monkeypatch: pytest.MonkeyPatch
):
    old = (date(2026, 10, 1), Decimal("3.400000"))
    monkeypatch.setattr(rates, "_latest", {"EUR": old})
    # The worker, in another process, wrote the next day's rate.
    async with queue.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO exchange_rates (currency, on_date, rate) "
                "VALUES ('EUR', '2026-10-02', 3.5)"
            )
        )

    # Read a moment ago: the web process trusts its copy.
    monkeypatch.setattr(rates, "_read_at", {"EUR": time.monotonic()})
    assert await rates.latest("EUR") == old
    # Read longer ago than the pause: it reads the database again.
    monkeypatch.setattr(rates, "_read_at", {"EUR": time.monotonic() - rates.REREAD_AFTER - 1})
    assert await rates.latest("EUR") == (date(2026, 10, 2), Decimal("3.500000"))


async def test_the_web_keeps_its_rate_when_the_database_has_none_newer(
    queue: AsyncEngine, monkeypatch: pytest.MonkeyPatch
):
    held = (date(2026, 10, 1), Decimal("3.400000"))
    monkeypatch.setattr(rates, "_latest", {"EUR": held})
    monkeypatch.setattr(rates, "_read_at", {})

    assert await rates.latest("EUR") == held


async def test_the_web_keeps_its_rate_when_the_database_does_not_answer(
    queue: AsyncEngine, monkeypatch: pytest.MonkeyPatch
):
    held = (date(2026, 10, 1), Decimal("3.400000"))
    monkeypatch.setattr(rates, "_latest", {"EUR": held})
    monkeypatch.setattr(rates, "_read_at", {})

    def down() -> Callable[[], object]:
        def session() -> object:
            raise OSError("connection refused")

        return session

    monkeypatch.setattr(rates, "get_sessionmaker", down)

    assert await rates.latest("EUR") == held
    assert "EUR" not in rates._read_at  # the next request reads again
    monkeypatch.setattr(rates, "_latest", {})
    with pytest.raises(OSError):  # with no copy, the request fails as it did
        await rates.latest("EUR")


async def test_one_request_reads_the_rate_and_the_others_take_the_copy_meanwhile(
    queue: AsyncEngine, monkeypatch: pytest.MonkeyPatch
):
    held = (date(2026, 10, 1), Decimal("3.400000"))
    monkeypatch.setattr(rates, "_latest", {"EUR": held})
    monkeypatch.setattr(rates, "_read_at", {})
    async with queue.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO exchange_rates (currency, on_date, rate) "
                "VALUES ('EUR', '2026-10-02', 3.5)"
            )
        )
    reads: list[str] = []
    answer = asyncio.Event()

    def slow() -> Callable[[], object]:
        sessions = db.get_sessionmaker()

        @asynccontextmanager
        async def session() -> AsyncIterator[object]:
            reads.append("EUR")
            await answer.wait()
            async with sessions() as opened:
                yield opened

        return session

    monkeypatch.setattr(rates, "get_sessionmaker", slow)
    reading = asyncio.create_task(rates.latest("EUR"))
    while not reads:
        await asyncio.sleep(0)

    # Served the copy at once, with no read of its own.
    assert await asyncio.wait_for(rates.latest("EUR"), 5) == held
    answer.set()
    assert await reading == (date(2026, 10, 2), Decimal("3.500000"))
    assert reads == ["EUR"]
    assert await rates.latest("EUR") == (date(2026, 10, 2), Decimal("3.500000"))


async def test_the_web_service_no_longer_runs_loops_of_its_own(
    queue: AsyncEngine, monkeypatch: pytest.MonkeyPatch, environment: Callable[..., None]
):
    from app import main as web

    started: list[str] = []

    async def run(stop: asyncio.Event, kinds=None) -> None:
        started.append("worker")
        await stop.wait()

    monkeypatch.setattr(worker, "run", run)
    environment(WORKER_IN_WEB="false")
    before = set(asyncio.all_tasks())
    async with web.lifespan(web.create_app()):
        assert set(asyncio.all_tasks()) == before  # nothing runs in the background
    assert started == []


async def test_the_web_and_the_worker_say_at_start_whether_they_remove_passport_data(
    queue: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    environment: Callable[..., None],
    caplog: pytest.LogCaptureFixture,
):
    from app import main as web

    # Alembic's logging setup in the tests turns the app's loggers off.
    monkeypatch.setattr(logging.getLogger("app.worker"), "disabled", False)
    caplog.set_level(logging.INFO, logger="app.worker")
    environment(WORKER_IN_WEB="false")  # the worker runs as its own service
    async with web.lifespan(web.create_app()):
        pass
    assert "Passport data removal: on (a stand)" in caplog.text

    production = {"ENV": "production", "SECRET_KEY": "test-only-server-key-0123456789abcdef"}
    # A reference to the web's deleted variable is empty: off, and the worker still starts.
    environment(**production, PASSPORT_PURGE_FROM="")
    assert worker.purge_switch() == "off (PASSPORT_PURGE_FROM is not set)"
    environment(**production, PASSPORT_PURGE_FROM="2026-12-20")
    assert worker.purge_switch() == "on from 2026-12-20"


def test_the_web_under_uvicorn_writes_the_apps_lines_to_its_log():
    # uvicorn sets up only its own loggers: before, the web's INFO lines were dropped, the
    # switch of the passport removal among them. Run as `uvicorn app.main:app` starts it.
    code = (
        "import asyncio, uvicorn\n"
        "uvicorn.Config('app.main:app')  # sets up the logging as the server does\n"
        "from app import main\n"
        "async def start():\n"
        "    async with main.lifespan(main.create_app()):\n"
        "        pass\n"
        "asyncio.run(start())\n"
    )
    variables = {**os.environ, "ENV": "local", "WORKER_IN_WEB": "false", "STAND_TODAY": ""}
    started = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        env=variables,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert "INFO app.worker: Passport data removal: on (a stand)" in started.stderr
