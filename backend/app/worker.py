"""The worker: runs the background jobs of the queue (backlog 4.1.1, EN-05a; the queue —
app/core/jobs.py). It also keeps the schedule of the platform's own jobs: the National
Bank's rates (4.1.2), the deletions by term of the retention register (app/core/retention.py,
3.16.1) and the cleanups, each a job with its kind as key, so however many workers run, each
runs once. Started as `python -m app.worker` from the same image as the web
service, or inside the web process itself (WORKER_IN_WEB, on by default, app/main.py): the
queue's locks make either safe, and both at once too.

A workspace's job runs in that workspace's scope, a platform's job in the system scope: the
handler gets a session scoped so, and the worker commits it when the handler returns. The
job's own row is changed apart from that, in the system scope. A handler of a scheduled
kind may return the seconds until its next run.

Stopping (a deploy sends SIGTERM): the worker takes no new job and waits up to GRACE seconds
for the ones in hand; a job still running then goes back to the queue.

A worker runs up to WORKER_SLOTS jobs at once (backlog 4.1.3), so an hour-long import does
not hold the rates and the other workspaces' runs. Each kind has a limit (`Kind.timeout`):
a handler that hangs counts as a failed run and frees its slot.
"""

import asyncio
import logging
import signal
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from functools import partial

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import (
    cleanups,
    import_jobs,
    import_runner,
    import_uploads,
    jobs,
    login_limit,
    logs,
    rates,
    retention,
    retention_log,
)
from app.core.config import get_settings
from app.core.db import get_engine, get_sessionmaker, scope_to_system, scope_to_tenant
from app.core.error_reports import start_error_reports
from app.core.jobs import Job
from app.core.server_errors import frames

# Named, not __name__: run as `python -m app.worker`, the module is __main__.
logger = logging.getLogger("app.worker")

# Seconds between two looks at the queue when it had nothing to do.
POLL = 2
# Seconds the worker waits for the job in hand when told to stop. Railway kills a stopping
# container when its draining time ends (RAILWAY_DEPLOYMENT_DRAINING_SECONDS, 30 for the
# worker service in docs/deploy.md); a job cut off sooner is taken again after its lease.
GRACE = 20
# Seconds between two extensions of a running job's lease.
HEARTBEAT = jobs.LEASE / 3
# Seconds to wait when the queue could not be read: the database restarts, or the table is
# not there yet while a deploy migrates.
PAUSE_AFTER_ERROR = 10
# Seconds between two checks that every scheduled kind is in the queue.
RESCHEDULE = 600
# Seconds between two cleanups of the queue's finished jobs.
CLEAN_EVERY = 24 * 3600
# Seconds between two cleanups of the imports' files and runs kept past their time.
IMPORTS_CLEAN_EVERY = 3600
# Seconds between two cleanups of the failed logins out of every window: hourly, so a
# crowd of addresses that each try once leaves little behind.
LOGINS_CLEAN_EVERY = 3600
# Seconds a handler may run unless its kind names another limit.
TIMEOUT = 600

Handler = Callable[[AsyncSession, Job], Awaitable[float | None]]


@dataclass(frozen=True)
class Kind:
    """A kind of job: its handler, whose it is, and how often it runs if scheduled."""

    handler: Handler
    # A platform's job runs in the system scope and has no workspace; a workspace's job
    # runs in its workspace's scope.
    platform: bool = False
    # Seconds between the runs of a scheduled job (a platform's job, one in the queue);
    # its handler may name another pause.
    every: float | None = None
    # Seconds a run may take: a handler still running then has failed.
    timeout: float = TIMEOUT


async def _refresh_rates(session: AsyncSession, job: Job) -> float:
    return await rates.refresh_on_schedule()


async def _run_retention(session: AsyncSession, job: Job) -> None:
    await retention.run_on_schedule()


# The cleanups below run in sessions of their own, each with its rows of the deletion log
# (app/core/retention_log.py); the handler's own session stays empty.


async def _clean_queue(session: AsyncSession, job: Job) -> None:
    await retention.run_cleanups(("job", jobs.clean))


async def _clean_logins(session: AsyncSession, job: Job) -> None:
    await retention.run_cleanups(("login_attempt", login_limit.clean))


async def _clean_imports(session: AsyncSession, job: Job) -> None:
    # The runs first, then the files, in the order requests lock them (app/core/import_jobs.py).
    await retention.run_cleanups(
        ("import_job", import_jobs.clean), ("import_upload", import_uploads.clean)
    )


async def _clean_daily(session: AsyncSession, job: Job) -> None:
    await retention.run_cleanups(
        ("session", cleanups.sessions),
        ("email_code", cleanups.email_codes),
        ("activity_counter", cleanups.activity_counters),
        ("retention_run", retention_log.clean),
    )


# Every kind the worker runs. A worker takes only the kinds it knows: during a deploy an
# older one leaves the newer kinds to the new one.
KINDS: dict[str, Kind] = {
    # The site keeps the National Bank's rates itself: requests never ask the bank.
    # The bank answers in seconds (each request has its own 5-second limit).
    "rates.refresh": Kind(_refresh_rates, platform=True, every=rates.REFRESH_EVERY, timeout=120),
    # The rules of the workspaces' data in the retention register (backlog 3.16.1): the
    # passport a week after the decision (2.8); a round goes through every workspace.
    retention.RUN_KIND: Kind(
        _run_retention, platform=True, every=retention.RUN_EVERY, timeout=1800
    ),
    "jobs.clean": Kind(_clean_queue, platform=True, every=CLEAN_EVERY, timeout=300),
    # A workspace's sample, check or import of its file (backlog 4.1.3); the handler ends a
    # run that takes longer itself, the extra minute is for that end to be written.
    import_jobs.JOB_KIND: Kind(
        import_runner.handle, timeout=import_runner.TIMEOUT + import_runner.WIND_UP
    ),
    # The files and runs of imports kept past their time.
    "imports.clean": Kind(_clean_imports, platform=True, every=IMPORTS_CLEAN_EVERY, timeout=300),
    # The failed logins of clients (backlog 4.1.4); each client's also go when it tries again.
    "logins.clean": Kind(_clean_logins, platform=True, every=LOGINS_CLEAN_EVERY, timeout=300),
    # The platform's daily cleanups of the retention register (backlog 3.16.2): the deletion
    # log past its term.
    retention.CLEAN_KIND: Kind(_clean_daily, platform=True, every=CLEAN_EVERY, timeout=600),
}


async def run_one(kinds: Mapping[str, Kind] | None = None) -> bool:
    """Take one due job and run it; False when there was none."""
    kinds = KINDS if kinds is None else kinds
    job = await _claim(kinds)
    if job is None:
        return False
    await _execute(job, kinds[job.kind])
    return True


async def _claim(kinds: Mapping[str, Kind]) -> Job | None:
    async with get_sessionmaker()() as session:
        scope_to_system(session)
        job = await jobs.claim(session, list(kinds))
        await session.commit()
    return job


async def _execute(job: Job, kind: Kind) -> None:
    """Run a job the worker took and write how it ended."""
    sessions = get_sessionmaker()
    if kind.platform != (job.tenant_id is None):
        # A workspace's job of a platform's kind would run with every workspace's rows.
        logger.warning("Background job %s (%s) is in the wrong scope: given up", job.id, job.kind)
        await _write_end(job, lambda session: jobs.give_up(session, job, "wrong_scope"))
        return
    if job.attempts > jobs.MAX_ATTEMPTS:
        # Its runs ended with no word, the last ones too: it may take its worker down each
        # time (out of memory), and the web process with it when the worker runs there.
        if kind.every is None:
            logger.warning(
                "Background job %s (%s) never ended its runs: given up", job.id, job.kind
            )
            await _write_end(job, lambda session: jobs.give_up(session, job, "lease_expired"))
        else:
            # A scheduled job is never given up: it gets one try after the longest pause.
            logger.warning(
                "Background job %s (%s) never ended its runs: held off", job.id, job.kind
            )
            await _write_end(job, lambda session: jobs.hold_off(session, job, "lease_expired"))
        return
    beat = asyncio.create_task(_keep_lease(job))
    try:
        try:
            async with sessions() as session:
                if job.tenant_id is None:
                    scope_to_system(session)
                else:
                    scope_to_tenant(session, job.tenant_id)
                again = await asyncio.wait_for(kind.handler(session, job), kind.timeout)
                await session.commit()
        finally:
            # No beat while the end is written: a late one would take the finished job for
            # one another worker took.
            beat.cancel()
            with suppress(asyncio.CancelledError):
                await beat
    except asyncio.CancelledError:
        # Stopped in the middle: the job goes back to the queue for the next worker.
        await _write_end(job, lambda session: jobs.release(session, job))
        raise
    except Exception as error:
        # The message may quote a value of a client (a database error quotes the row): the
        # log gets the type and the frames it went through, never the text.
        logger.error(
            "Background job %s (%s) failed on attempt %d: %s\n%s",
            job.id,
            job.kind,
            job.attempts,
            type(error).__name__,
            frames(error),
        )
        end = partial(jobs.fail, job=job, error=error, scheduled=kind.every is not None)
    else:
        again_in = None if kind.every is None else kind.every if again is None else again
        end = partial(jobs.finish, job=job, again_in=again_in)
    await _write_end(job, end)


async def schedule(kinds: Mapping[str, Kind] | None = None) -> None:
    """Put each scheduled kind in the queue unless it is already there: its name is its
    key, so however many workers start, it is there once. A retired kind's waiting job
    leaves the queue."""
    kinds = KINDS if kinds is None else kinds
    async with get_sessionmaker()() as session:
        scope_to_system(session)
        # A kind no worker runs any more would wait in the queue for good.
        await jobs.retire(session, retention.RETIRED_KINDS - kinds.keys())
        for name, kind in kinds.items():
            if kind.every is not None and kind.platform:
                await jobs.enqueue(session, name, key=name)
        await session.commit()


async def run(
    stop: asyncio.Event, kinds: Mapping[str, Kind] | None = None, slots: int | None = None
) -> None:
    """Run jobs, up to `slots` at once, until `stop` is set; the jobs in hand are finished
    first. Cancelled, it cancels them: they go back to the queue."""
    kinds = KINDS if kinds is None else kinds
    slots = get_settings().worker_slots if slots is None else slots
    logger.info("The worker runs: %s", ", ".join(sorted(kinds)) or "no kinds")
    platform_kinds = {name: kind for name, kind in kinds.items() if kind.platform}
    # One slot stays for the platform's jobs: imports of workspaces take up to an hour, and
    # the rates, the passport removal and the cleanups must not wait that long for a slot.
    for_workspaces = slots - 1 if slots > 1 else slots
    in_hand: set[asyncio.Task[None]] = set()
    of_workspaces: set[asyncio.Task[None]] = set()
    scheduled_at: float | None = None
    try:
        while not stop.is_set():
            pause = POLL
            try:
                if scheduled_at is None or time.monotonic() - scheduled_at >= RESCHEDULE:
                    await schedule(kinds)
                    scheduled_at = time.monotonic()
                while len(in_hand) < slots and not stop.is_set():
                    room = len(of_workspaces) < for_workspaces
                    job = await _claim(kinds if room else platform_kinds)
                    if job is None:
                        break
                    task = asyncio.create_task(_execute(job, kinds[job.kind]))
                    in_hand.add(task)
                    task.add_done_callback(in_hand.discard)
                    if job.tenant_id is not None:
                        of_workspaces.add(task)
                        task.add_done_callback(of_workspaces.discard)
            except Exception as error:  # the next round tries again
                logger.warning("The worker could not read the queue: %s", type(error).__name__)
                pause = PAUSE_AFTER_ERROR
            # Until told to stop, a slot frees, or the pause has passed.
            stopping = asyncio.create_task(stop.wait())
            try:
                await asyncio.wait(
                    {stopping, *in_hand}, timeout=pause, return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                stopping.cancel()
        await _finish_all(in_hand)
    finally:
        # Cancelled (or failed) with jobs in hand: they go back to the queue.
        for task in in_hand:
            task.cancel()
        await _finish_all(in_hand)


async def _finish_all(tasks: set[asyncio.Task[None]]) -> None:
    """Wait for the jobs in hand, even when the wait itself is cancelled: a job cancelled
    writes its return to the queue first (_write_end)."""
    while tasks:
        waiting = asyncio.gather(*tasks, return_exceptions=True)
        try:
            await asyncio.shield(waiting)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            await waiting
            raise


async def stopped(task: asyncio.Task[None], stop: asyncio.Event) -> None:
    """Tell the worker to stop and wait for the jobs in hand up to GRACE seconds; a job
    still running then goes back to the queue."""
    stop.set()
    try:
        await asyncio.wait_for(asyncio.shield(task), GRACE)
    except TimeoutError:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def log_purge_switch() -> None:
    """Say at start how the removal of passport data is switched in this process, the web
    service and the worker service alike: one that lacks the other's PASSPORT_PURGE_FROM
    would else remove nothing, or remove with no notice on the pages, without a word
    (docs/deploy.md)."""
    logger.info("Passport data removal: %s", purge_switch())


def purge_switch() -> str:
    """How the removal of passport data is switched in this process."""
    settings = get_settings()
    if settings.env != "production":
        return "on (a stand)"
    if settings.passport_purge_from is None:
        return "off (PASSPORT_PURGE_FROM is not set)"
    return f"on from {settings.passport_purge_from.isoformat()}"


async def _keep_lease(job: Job) -> None:
    """Extend the job's lease while it runs, so no other worker takes it."""
    while True:
        await asyncio.sleep(HEARTBEAT)
        try:
            async with get_sessionmaker()() as session:
                scope_to_system(session)
                held = await jobs.extend(session, job)
                await session.commit()
        except Exception as error:  # the next beat tries again, well within the lease
            logger.warning(
                "Background job %s: lease not extended: %s", job.id, type(error).__name__
            )
            continue
        if not held:
            logger.warning("Background job %s (%s) was taken by another worker", job.id, job.kind)
            return


async def _write_end(job: Job, change: Callable[[AsyncSession], Awaitable[object]]) -> None:
    """Write how the run ended even if the worker is stopped meanwhile: the write is
    finished first, then the stop goes on (else the process would exit in the middle and
    the job would wait for its lease)."""
    write = asyncio.ensure_future(_settle(job, change))
    try:
        await asyncio.shield(write)
    except asyncio.CancelledError:
        await write
        raise


async def _settle(job: Job, change: Callable[[AsyncSession], Awaitable[object]]) -> None:
    """Write how the run ended. If the database cannot be reached, the job stays as it is
    and is taken again once its lease runs out."""
    try:
        async with get_sessionmaker()() as session:
            scope_to_system(session)
            await change(session)
            await session.commit()
    except Exception as error:
        logger.warning("Background job %s: its end not written: %s", job.id, type(error).__name__)


async def _serve() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stop.set)
    log_purge_switch()
    task = asyncio.create_task(run(stop))
    waiting = asyncio.create_task(stop.wait())
    await asyncio.wait({task, waiting}, return_when=asyncio.FIRST_COMPLETED)
    waiting.cancel()
    await stopped(task, stop)
    await get_engine().dispose()
    logger.info("The worker stopped")


def main() -> None:
    """`python -m app.worker`: the worker as its own service (docs/deploy.md)."""
    logs.show()
    start_error_reports(get_settings())
    asyncio.run(_serve())


if __name__ == "__main__":
    main()
