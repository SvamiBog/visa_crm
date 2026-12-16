"""The queue of background jobs and the worker (backlog 4.1.1, EN-05a): a job is added in the
transaction of its action, runs once in its workspace's scope, is tried again when it fails
and given up after the last attempt; a vanished worker's job is taken again after its lease,
a working one's is not. A workspace sees and adds only its own jobs (migration 0057)."""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app import main as web
from app import worker
from app.core import db, jobs
from app.core.db import get_sessionmaker, scope_to_system, scope_to_tenant
from app.core.erase import erase_workspace
from app.core.jobs import Job
from app.models import BackgroundJob, User

A, B = uuid.UUID(int=0xA1), uuid.UUID(int=0xB1)


@pytest.fixture
async def queue(owner_engine: AsyncEngine) -> AsyncIterator[AsyncEngine]:
    """Workspaces A and B with one account each, and the app's engine of this test's loop
    (the worker opens its sessions through it). Yields the owner's engine, which sees and
    changes the queue past the policies."""
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO tenants (id, name) VALUES (:a, 'Anna'), (:b, 'Boris')"),
            {"a": A, "b": B},
        )
        await conn.execute(
            text(
                "INSERT INTO users (id, tenant_id, email, role, password_hash) VALUES "
                "(gen_random_uuid(), :a, 'anna@example.com', 'specialist', 'hash-a'), "
                "(gen_random_uuid(), :b, 'boris@example.com', 'specialist', 'hash-b')"
            ),
            {"a": A, "b": B},
        )
    db.get_sessionmaker.cache_clear()
    db.get_engine.cache_clear()
    yield owner_engine
    await db.get_engine().dispose()
    db.get_sessionmaker.cache_clear()
    db.get_engine.cache_clear()


class Recorder:
    """A handler that notes each run: whose it was and which accounts its session saw."""

    def __init__(self, *, fails: bool = False, again_in: float | None = None) -> None:
        self.runs: list[tuple[Job, list[str]]] = []
        self.fails = fails
        self.again_in = again_in
        self.hold: asyncio.Event | None = None
        self.started = asyncio.Event()

    async def __call__(self, session: AsyncSession, job: Job) -> float | None:
        seen = sorted(await session.scalars(select(User.email)))
        self.runs.append((job, seen))
        self.started.set()
        if self.hold is not None:
            await self.hold.wait()
        if self.fails:
            raise RuntimeError("a value of a client")  # its text must not reach the log
        return self.again_in


async def add(
    kind: str,
    tenant_id: uuid.UUID | None = None,
    *,
    key: str | None = None,
    payload: dict | None = None,
) -> bool:
    """Add a job as the action that needs it would: in its workspace's own session."""
    async with get_sessionmaker()() as session:
        if tenant_id is None:
            scope_to_system(session)
        else:
            scope_to_tenant(session, tenant_id)
        added = await jobs.enqueue(session, kind, tenant_id=tenant_id, key=key, payload=payload)
        await session.commit()
    return added


async def rows(engine: AsyncEngine) -> list[dict]:
    async with engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT kind, tenant_id, key, state, attempts, error, "
                "run_after - now() AS wait, locked_until, finished_at "
                "FROM background_jobs ORDER BY created_at"
            )
        )
        return [dict(row._mapping) for row in result]


async def lease_held_again(engine: AsyncEngine) -> None:
    """Wait until the running job's lease reaches into the future again."""
    query = text(
        "SELECT bool_and(locked_until > now()) FROM background_jobs WHERE state = 'running'"
    )
    while True:
        async with engine.connect() as conn:
            if await conn.scalar(query):
                return
        await asyncio.sleep(0.05)


async def due_now(engine: AsyncEngine) -> None:
    """Time passes: every waiting job is due, every lease has run out."""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE background_jobs SET run_after = now() - interval '1 second', "
                "locked_until = CASE WHEN locked_until IS NULL THEN NULL "
                "ELSE now() - interval '1 second' END"
            )
        )


async def test_a_job_runs_once_in_its_workspace_and_sees_only_its_rows(queue: AsyncEngine):
    handler = Recorder()
    kinds = {"note": worker.Kind(handler)}
    assert await add("note", A, payload={"case_id": "7"})

    assert await worker.run_one(kinds) is True
    assert await worker.run_one(kinds) is False

    [(job, seen)] = handler.runs
    assert (job.kind, job.tenant_id, job.payload, job.attempts) == ("note", A, {"case_id": "7"}, 1)
    assert seen == ["anna@example.com"]
    [row] = await rows(queue)
    assert (row["state"], row["finished_at"] is not None, row["locked_until"]) == (
        "done",
        True,
        None,
    )


async def test_a_platform_job_runs_in_the_system_scope(queue: AsyncEngine):
    handler = Recorder()
    assert await add("rates")

    assert await worker.run_one({"rates": worker.Kind(handler, platform=True)})

    [(job, seen)] = handler.runs
    assert job.tenant_id is None
    assert seen == ["anna@example.com", "boris@example.com"]


async def test_the_job_of_an_action_that_rolled_back_never_runs(queue: AsyncEngine):
    handler = Recorder()
    async with get_sessionmaker()() as session:
        scope_to_tenant(session, A)
        assert await jobs.enqueue(session, "note", tenant_id=A)
        await session.rollback()

    assert await worker.run_one({"note": worker.Kind(handler)}) is False
    assert handler.runs == [] and await rows(queue) == []


async def test_two_workers_never_take_the_same_job(queue: AsyncEngine):
    handler = Recorder()
    handler.hold = asyncio.Event()
    kinds = {"note": worker.Kind(handler)}
    assert await add("note", A)

    first = asyncio.create_task(worker.run_one(kinds))
    await asyncio.wait_for(handler.started.wait(), 5)
    # The first worker holds the job: the second finds nothing to do.
    assert await worker.run_one(kinds) is False
    handler.hold.set()
    assert await first is True

    assert len(handler.runs) == 1


async def test_a_failed_job_is_tried_again_later_and_given_up_after_the_fifth_attempt(
    queue: AsyncEngine, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    # Building the test database ran alembic's logging setup, which turns off the loggers
    # that existed then.
    monkeypatch.setattr(logging.getLogger("app.worker"), "disabled", False)
    handler = Recorder(fails=True)
    kinds = {"note": worker.Kind(handler)}
    assert await add("note", A)

    waits = []
    for attempt in range(1, jobs.MAX_ATTEMPTS):
        assert await worker.run_one(kinds)
        [row] = await rows(queue)
        assert (row["state"], row["attempts"], row["error"]) == ("queued", attempt, "RuntimeError")
        waits.append(round(row["wait"].total_seconds() / 60))
        # Not due yet: nothing runs.
        assert await worker.run_one(kinds) is False
        await due_now(queue)
    assert waits == [1, 5, 30, 120]

    assert await worker.run_one(kinds)
    [row] = await rows(queue)
    assert (row["state"], row["attempts"], row["error"]) == ("failed", 5, "RuntimeError")
    assert row["finished_at"] is not None
    await due_now(queue)
    assert await worker.run_one(kinds) is False
    assert len(handler.runs) == jobs.MAX_ATTEMPTS
    # The log names the kind and the error's type, never its text.
    assert "RuntimeError" in caplog.text and "note" in caplog.text
    assert "a value of a client" not in caplog.text


async def test_a_vanished_workers_job_is_taken_after_its_lease_and_a_working_ones_is_not(
    queue: AsyncEngine, monkeypatch: pytest.MonkeyPatch
):
    handler = Recorder()
    kinds = {"note": worker.Kind(handler)}
    assert await add("note", A)
    # A worker took the job and vanished: it never finished it.
    async with get_sessionmaker()() as session:
        scope_to_system(session)
        assert await jobs.claim(session, ["note"]) is not None
        await session.commit()

    assert await worker.run_one(kinds) is False  # its lease still holds
    await due_now(queue)
    assert await worker.run_one(kinds) is True
    [(job, _)] = handler.runs
    assert job.attempts == 2

    # A worker that keeps running its job keeps extending its lease.
    monkeypatch.setattr(worker, "HEARTBEAT", 0.05)
    long = Recorder()
    long.hold = asyncio.Event()
    kinds = {"long": worker.Kind(long)}
    assert await add("long", A)
    running = asyncio.create_task(worker.run_one(kinds))
    await asyncio.wait_for(long.started.wait(), 5)
    await due_now(queue)  # as if the lease had nearly run out
    await asyncio.wait_for(lease_held_again(queue), 5)
    assert await worker.run_one(kinds) is False
    long.hold.set()
    assert await running is True
    assert len(long.runs) == 1


async def test_a_run_taken_over_by_another_worker_is_not_finished_by_the_first(
    queue: AsyncEngine,
):
    assert await add("note", A)
    sessions = get_sessionmaker()
    async with sessions() as session:
        scope_to_system(session)
        first = await jobs.claim(session, ["note"])
        await session.commit()
    await due_now(queue)
    async with sessions() as session:
        scope_to_system(session)
        second = await jobs.claim(session, ["note"])
        await session.commit()
    assert first is not None and second is not None and second.attempts == 2

    async with sessions() as session:
        scope_to_system(session)
        assert await jobs.extend(session, first) is False
        await jobs.finish(session, first)
        await session.commit()
    [row] = await rows(queue)
    assert (row["state"], row["attempts"]) == ("running", 2)


async def test_one_live_job_per_key(queue: AsyncEngine):
    handler = Recorder()
    assert await add("note", A, key="contact:1")
    assert await add("note", A, key="contact:1") is False
    assert await add("note", A, key="contact:2")
    assert len(await rows(queue)) == 2

    assert await worker.run_one({"note": worker.Kind(handler)})
    assert await worker.run_one({"note": worker.Kind(handler)})
    # Done jobs free their key.
    assert await add("note", A, key="contact:1")


async def test_a_worker_takes_only_the_kinds_it_knows(queue: AsyncEngine):
    assert await add("newer", A)

    assert await worker.run_one({}) is False

    [row] = await rows(queue)
    assert (row["state"], row["attempts"]) == ("queued", 0)


async def test_a_job_in_the_wrong_scope_is_given_up_without_running(queue: AsyncEngine):
    handler = Recorder()
    kinds = {"rates": worker.Kind(handler, platform=True), "note": worker.Kind(handler)}
    async with queue.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO background_jobs (id, kind, tenant_id) VALUES "
                "(gen_random_uuid(), 'rates', :a), (gen_random_uuid(), 'note', NULL)"
            ),
            {"a": A},
        )

    assert await worker.run_one(kinds) and await worker.run_one(kinds)

    assert handler.runs == []
    assert {(r["kind"], r["state"], r["error"]) for r in await rows(queue)} == {
        ("rates", "failed", "wrong_scope"),
        ("note", "failed", "wrong_scope"),
    }


async def test_a_workspace_sees_and_adds_only_its_own_fresh_jobs(queue: AsyncEngine):
    assert await add("note", A)
    assert await add("note", B)
    assert await add("rates")
    sessions = get_sessionmaker()

    async with sessions() as session:
        scope_to_tenant(session, A)
        mine = (await session.scalars(select(BackgroundJob))).all()
        assert [job.tenant_id for job in mine] == [A]
        # It cannot change its job: only the worker does.
        changed = await session.execute(
            text("UPDATE background_jobs SET state = 'done', attempts = 3")
        )
        assert changed.rowcount == 0
        await session.commit()

    refused = [
        (B, "queued", 0, "now()"),  # another workspace's job
        (None, "queued", 0, "now()"),  # a platform's job
        (A, "queued", 4, "now()"),  # a job that pretends to have been tried
        (A, "queued", 0, "'-infinity'"),  # or to be due before everyone else's
    ]
    for tenant_id, state, attempts, run_after in refused:
        async with sessions() as session:
            scope_to_tenant(session, A)
            with pytest.raises(DBAPIError):
                await session.execute(
                    text(
                        "INSERT INTO background_jobs "
                        "(id, kind, tenant_id, state, attempts, run_after) "
                        f"VALUES (gen_random_uuid(), 'note', :t, :s, :n, {run_after})"
                    ),
                    {"t": tenant_id, "s": state, "n": attempts},
                )

    # «Delete all data» takes the workspace's waiting jobs with it.
    async with sessions() as session:
        scope_to_tenant(session, A)
        await erase_workspace(session, A)
        await session.commit()
    assert {(r["kind"], r["tenant_id"]) for r in await rows(queue)} == {
        ("note", B),
        ("rates", None),
    }


async def test_old_finished_jobs_are_removed_and_recent_ones_stay(queue: AsyncEngine):
    async with queue.begin() as conn:
        for kind, state, age in [
            ("old_done", "done", 8),
            ("new_done", "done", 6),
            ("old_failed", "failed", 31),
            ("new_failed", "failed", 29),
            ("waiting", "queued", 40),
        ]:
            await conn.execute(
                text(
                    "INSERT INTO background_jobs (id, kind, state, created_at, finished_at) "
                    "VALUES (gen_random_uuid(), :k, :s, now() - CAST(:age AS interval), "
                    "now() - CAST(:finished AS interval))"
                ),
                {
                    "k": kind,
                    "s": state,
                    "age": timedelta(days=age),
                    "finished": None if state == "queued" else timedelta(days=age),
                },
            )
    async with get_sessionmaker()() as session:
        scope_to_system(session)
        assert await jobs.clean(session) == 2
        await session.commit()

    assert sorted(r["kind"] for r in await rows(queue)) == ["new_done", "new_failed", "waiting"]


async def test_a_scheduled_job_waits_for_its_next_run_and_exists_once(queue: AsyncEngine):
    handler = Recorder()
    kinds = {
        "tick": worker.Kind(handler, platform=True, every=3600),
        "tock": worker.Kind(Recorder(again_in=600), platform=True, every=3600),
    }
    await worker.schedule(kinds)
    await worker.schedule(kinds)  # a second worker starts
    assert sorted((r["kind"], r["key"]) for r in await rows(queue)) == [
        ("tick", "tick"),
        ("tock", "tock"),
    ]

    assert await worker.run_one(kinds) and await worker.run_one(kinds)
    assert await worker.run_one(kinds) is False

    waits = {r["kind"]: round(r["wait"].total_seconds() / 60) for r in await rows(queue)}
    assert waits == {"tick": 60, "tock": 10}  # the handler may name its own pause
    assert {(r["state"], r["attempts"]) for r in await rows(queue)} == {("queued", 0)}


async def test_a_failing_scheduled_job_is_never_given_up(queue: AsyncEngine):
    handler = Recorder(fails=True)
    kinds = {"tick": worker.Kind(handler, platform=True, every=3600)}
    await worker.schedule(kinds)

    for _ in range(jobs.MAX_ATTEMPTS + 1):
        assert await worker.run_one(kinds)
        await due_now(queue)

    assert len(handler.runs) == jobs.MAX_ATTEMPTS + 1  # each try ran
    [row] = await rows(queue)
    assert (row["state"], row["attempts"], row["error"]) == (
        "queued",
        jobs.MAX_ATTEMPTS - 1,
        "RuntimeError",
    )


async def test_a_scheduled_job_whose_runs_never_end_gets_a_try_after_the_longest_pause(
    queue: AsyncEngine,
):
    handler = Recorder()
    kinds = {"tick": worker.Kind(handler, platform=True, every=3600)}
    await worker.schedule(kinds)
    # Five runs took the worker down with them: none of them ended.
    for _ in range(jobs.MAX_ATTEMPTS):
        async with get_sessionmaker()() as session:
            scope_to_system(session)
            assert await jobs.claim(session, ["tick"]) is not None
            await session.commit()
        await due_now(queue)

    assert await worker.run_one(kinds)

    assert handler.runs == []
    [row] = await rows(queue)
    assert (row["state"], row["attempts"], row["error"]) == (
        "queued",
        jobs.MAX_ATTEMPTS - 1,
        "lease_expired",
    )
    assert round(row["wait"].total_seconds() / 60) == jobs.RETRY_AFTER[-1] // 60
    await due_now(queue)
    assert await worker.run_one(kinds)
    assert len(handler.runs) == 1
    [row] = await rows(queue)
    assert (row["state"], row["attempts"], row["error"]) == ("queued", 0, None)


async def test_a_run_past_its_kinds_limit_has_failed(queue: AsyncEngine):
    handler = Recorder()
    handler.hold = asyncio.Event()  # never set: the handler hangs
    kinds = {"note": worker.Kind(handler, timeout=0.2)}
    assert await add("note", A)

    assert await asyncio.wait_for(worker.run_one(kinds), 5) is True

    [row] = await rows(queue)
    assert (row["state"], row["attempts"], row["error"], row["locked_until"]) == (
        "queued",
        1,
        "TimeoutError",
        None,
    )
    # No kind holds a slot for long: the longest is the import's hour (backlog 4.1.3).
    assert all(kind.timeout <= 3600 + 60 for kind in worker.KINDS.values())


async def test_a_stopped_worker_finishes_the_job_in_hand_and_takes_no_more(queue: AsyncEngine):
    handler = Recorder()
    handler.hold = asyncio.Event()
    kinds = {"note": worker.Kind(handler)}
    assert await add("note", A)
    assert await add("note", B)
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop, kinds, slots=1))
    await asyncio.wait_for(handler.started.wait(), 5)

    stopping = asyncio.create_task(worker.stopped(task, stop))
    await asyncio.sleep(0.1)
    handler.hold.set()
    await asyncio.wait_for(stopping, 5)

    assert len(handler.runs) == 1
    assert sorted(r["state"] for r in await rows(queue)) == ["done", "queued"]


async def test_a_worker_runs_as_many_jobs_at_once_as_it_has_slots(queue: AsyncEngine):
    """A long import does not hold the others (backlog 4.1.3): with three slots two jobs of
    workspaces run at once (the third slot is the platform's), the third waits."""
    started: list[uuid.UUID] = []
    two, go = asyncio.Event(), asyncio.Event()

    async def slow(session: AsyncSession, job: Job) -> None:
        started.append(job.id)
        if len(started) == 2:
            two.set()
        await go.wait()

    for tenant_id in (A, B, A):
        assert await add("slow", tenant_id)
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop, {"slow": worker.Kind(slow)}, slots=3))
    await asyncio.wait_for(two.wait(), 5)
    await asyncio.sleep(worker.POLL + 0.5)  # a round of the worker with both slots taken
    assert len(started) == 2

    go.set()
    for _ in range(100):
        if sorted(r["state"] for r in await rows(queue)) == ["done"] * 3:
            break
        await asyncio.sleep(0.1)
    await asyncio.wait_for(worker.stopped(task, stop), 5)
    assert len(started) == 3
    assert sorted(r["state"] for r in await rows(queue)) == ["done"] * 3


@pytest.mark.parametrize(
    ("job", "check"),
    [
        # Ids only go in a payload (Д-69): a client's file or text would not fit.
        ({"kind": "note", "payload": {"text": "x" * 5000}}, "ck_background_jobs_payload_small"),
        ({"kind": "note", "key": "Rates refresh"}, "ck_background_jobs_key_plain"),
        ({"kind": "note", "key": "client:Иванов"}, "ck_background_jobs_key_plain"),
    ],
)
async def test_the_queue_refuses_a_large_payload_and_a_key_that_is_not_a_plain_name(
    queue: AsyncEngine, job: dict, check: str
):
    with pytest.raises(DBAPIError, match=check):
        await add(tenant_id=A, **job)
    assert await rows(queue) == []


async def test_the_jobs_the_site_queues_fit_the_checks(queue: AsyncEngine):
    assert await add("import.run", A, payload={"run": str(uuid.uuid4())})
    for name, kind in worker.KINDS.items():
        if kind.platform:
            assert await add(name, key=name)
    assert len(await rows(queue)) == 1 + sum(k.platform for k in worker.KINDS.values())


async def test_one_slot_stays_for_the_platform_while_workspaces_wait(queue: AsyncEngine):
    """Imports of workspaces take up to an hour: they never take the last slot, so the
    rates and the cleanups run on time (backlog 4.1.3)."""
    started: list[str] = []
    go = asyncio.Event()

    async def slow(session: AsyncSession, job: Job) -> None:
        started.append(f"slow {job.tenant_id}")
        await go.wait()

    async def tick(session: AsyncSession, job: Job) -> None:
        started.append("tick")

    assert await add("slow", A)
    assert await add("slow", B)
    assert await add("tick")
    kinds = {"slow": worker.Kind(slow), "tick": worker.Kind(tick, platform=True)}
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop, kinds, slots=2))
    for _ in range(50):
        if "tick" in started:
            break
        await asyncio.sleep(0.1)
    await asyncio.sleep(worker.POLL + 0.5)  # a round of the worker with a slot free
    assert started == [f"slow {A}", "tick"]

    go.set()
    for _ in range(100):
        if len(started) == 3:
            break
        await asyncio.sleep(0.1)
    await asyncio.wait_for(worker.stopped(task, stop), 5)
    assert started == [f"slow {A}", "tick", f"slow {B}"]


async def test_a_cancelled_worker_returns_every_job_in_hand_to_the_queue(
    queue: AsyncEngine, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(worker, "GRACE", 0.2)
    handler = Recorder()
    handler.hold = asyncio.Event()  # never set
    assert await add("note", A)
    assert await add("note", B)
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop, {"note": worker.Kind(handler)}, slots=3))
    for _ in range(50):
        if len(handler.runs) == 2:
            break
        await asyncio.sleep(0.1)

    await asyncio.wait_for(worker.stopped(task, stop), 5)

    assert [(r["state"], r["attempts"]) for r in await rows(queue)] == [("queued", 0)] * 2


async def test_a_job_still_running_when_the_grace_ends_goes_back_to_the_queue(
    queue: AsyncEngine, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(worker, "GRACE", 0.2)
    handler = Recorder()
    handler.hold = asyncio.Event()  # never set: the job outlasts the grace
    assert await add("note", A)
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop, {"note": worker.Kind(handler)}))
    await asyncio.wait_for(handler.started.wait(), 5)

    await asyncio.wait_for(worker.stopped(task, stop), 5)

    [row] = await rows(queue)
    assert (row["state"], row["attempts"], row["locked_until"]) == ("queued", 0, None)
    assert row["wait"] <= timedelta(0)


async def test_a_stop_that_comes_while_the_end_is_written_waits_for_it(
    queue: AsyncEngine, monkeypatch: pytest.MonkeyPatch
):
    kinds = {"note": worker.Kind(Recorder())}
    assert await add("note", A)
    writing, go = asyncio.Event(), asyncio.Event()
    finish = jobs.finish

    async def slow_finish(session: AsyncSession, job: Job, **values) -> None:
        writing.set()
        await go.wait()
        await finish(session, job, **values)

    monkeypatch.setattr(jobs, "finish", slow_finish)
    running = asyncio.create_task(worker.run_one(kinds))
    await asyncio.wait_for(writing.wait(), 5)

    running.cancel()  # the grace ran out just as the run ended
    asyncio.get_running_loop().call_later(0.1, go.set)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(running, 5)

    [row] = await rows(queue)
    assert (row["state"], row["locked_until"]) == ("done", None)


async def test_the_web_service_runs_the_worker_unless_told_not_to(
    queue: AsyncEngine, environment, monkeypatch: pytest.MonkeyPatch
):
    started: list[bool] = []

    async def run(stop: asyncio.Event, kinds=None) -> None:
        started.append(True)
        await stop.wait()

    monkeypatch.setattr(worker, "run", run)
    app = web.create_app()

    environment(WORKER_IN_WEB=None)
    async with web.lifespan(app):
        await asyncio.sleep(0)
    environment(WORKER_IN_WEB="false")
    async with web.lifespan(app):
        await asyncio.sleep(0)

    assert started == [True]


async def test_a_job_is_added_again_and_again_on_one_connection(queue: AsyncEngine):
    # The database plans a statement anew after five runs on one connection: the lookup of
    # a key must still find its index then.
    async with get_sessionmaker()() as session:
        scope_to_tenant(session, A)
        for n in range(8):
            assert await jobs.enqueue(session, "note", tenant_id=A)
            assert await jobs.enqueue(session, "note", tenant_id=A, key=f"contact:{n}")
            assert await jobs.enqueue(session, "note", tenant_id=A, key=f"contact:{n}") is False
        await session.commit()

    assert len(await rows(queue)) == 16


async def test_each_workspace_and_the_platform_have_keys_of_their_own(queue: AsyncEngine):
    # A workspace's job keyed like a scheduled kind of the platform does not stop it.
    assert await add("note", A, key="tick")
    assert await add("note", A, key="contact:1")
    assert await add("note", B, key="contact:1")

    await worker.schedule({"tick": worker.Kind(Recorder(), platform=True, every=3600)})

    assert sorted((r["tenant_id"] or uuid.UUID(int=0), r["key"]) for r in await rows(queue)) == [
        (uuid.UUID(int=0), "tick"),
        (A, "contact:1"),
        (A, "tick"),
        (B, "contact:1"),
    ]


async def test_a_stale_worker_never_touches_a_later_run_of_the_job(queue: AsyncEngine):
    kinds = {"tick": worker.Kind(Recorder(), platform=True, every=3600)}
    await worker.schedule(kinds)
    sessions = get_sessionmaker()
    # One worker took the run and stalled past its lease; another took it and finished it.
    async with sessions() as session:
        scope_to_system(session)
        stale = await jobs.claim(session, ["tick"])
        await session.commit()
    await due_now(queue)
    assert await worker.run_one(kinds)
    await due_now(queue)
    # The next run is taken, and counts its attempts from the start again.
    async with sessions() as session:
        scope_to_system(session)
        current = await jobs.claim(session, ["tick"])
        await session.commit()
    assert stale is not None and current is not None
    assert stale.attempts == current.attempts == 1

    async with sessions() as session:
        scope_to_system(session)
        assert await jobs.extend(session, stale) is False
        await jobs.finish(session, stale, again_in=0)
        await session.commit()

    [row] = await rows(queue)
    assert (row["state"], row["attempts"]) == ("running", 1)
    async with sessions() as session:
        scope_to_system(session)
        assert await jobs.extend(session, current)
        await session.commit()


async def test_a_job_whose_runs_never_end_is_given_up(queue: AsyncEngine):
    handler = Recorder()
    kinds = {"note": worker.Kind(handler)}
    assert await add("note", A)
    # Five runs took the worker down with them: none of them ended.
    for _ in range(jobs.MAX_ATTEMPTS):
        async with get_sessionmaker()() as session:
            scope_to_system(session)
            assert await jobs.claim(session, ["note"]) is not None
            await session.commit()
        await due_now(queue)

    assert await worker.run_one(kinds)

    assert handler.runs == []
    [row] = await rows(queue)
    assert (row["state"], row["error"]) == ("failed", "lease_expired")


async def test_an_employee_session_has_no_jobs(queue: AsyncEngine):
    olga = uuid.uuid4()
    async with queue.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO users (id, tenant_id, email, role, password_hash) "
                "VALUES (:o, :a, 'olga@example.com', 'employee', 'hash-o')"
            ),
            {"o": olga, "a": A},
        )
    assert await add("note", A)

    async with get_sessionmaker()() as session:
        scope_to_tenant(session, A, olga)
        assert (await session.scalars(select(BackgroundJob))).all() == []
        assert (await session.execute(text("DELETE FROM background_jobs"))).rowcount == 0
        with pytest.raises(DBAPIError):
            await jobs.enqueue(session, "note", tenant_id=A)
    assert len(await rows(queue)) == 1
