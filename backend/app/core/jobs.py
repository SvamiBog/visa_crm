"""The queue of background jobs (backlog 4.1.1, EN-05a; docs/decisions/platform-and-stack.md
→ «Фоновые задачи: очередь в Postgres и воркер»): a table of the same database
(`background_jobs`, migration 0057), not a separate service.

A job is added in the transaction of the action that needs it (`enqueue`): if the action
rolls back, so does the job. The worker (app/worker.py) takes a due job with FOR UPDATE SKIP
LOCKED (`claim`), so two workers never take the same one, and holds it for a lease it keeps
extending while the job runs (`extend`). A worker that dies leaves its job to be taken again
once the lease runs out. A failed job is tried again later, and given up after the last
attempt (`fail`).

A job runs at least once: one that was taken again after its worker vanished may have done
part of its work, so a handler must be safe to run twice.

Each take of a job gets a new lease id: a worker finishes or extends a job only while it
still holds the run it took, never one taken again by another worker since.

The payload holds ids and short technical facts only, as the audit log's details do.
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, delete, func, literal_column, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import scoped_tenant
from app.models import BackgroundJob, JobState
from app.models.job import KEY_TAKEN

# Seconds a worker holds a job it took; it extends the lease while the job runs.
LEASE = 600
# Seconds to wait before each next attempt of a failed job: after the 1st, 2nd, 3rd and 4th.
RETRY_AFTER = (60, 300, 1800, 7200)
# A job that failed this many times is given up.
MAX_ATTEMPTS = len(RETRY_AFTER) + 1
# Days a finished job stays in the queue, for a look into what ran.
KEEP_DONE_DAYS = 7
KEEP_FAILED_DAYS = 30
# The states as literal SQL in the worker's lookup, so the database uses the partial
# indexes of migration 0057 however it plans the statement.
_QUEUED = literal_column("'queued'")
_RUNNING = literal_column("'running'")
_DONE = literal_column("'done'")
_FAILED = literal_column("'failed'")


@dataclass(frozen=True)
class Job:
    """A job a worker took: what to do, for whom, and which run of it this is."""

    id: uuid.UUID
    kind: str
    tenant_id: uuid.UUID | None
    attempts: int
    # This run's hold on the job.
    lease: uuid.UUID
    key: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)


async def enqueue(
    session: AsyncSession,
    kind: str,
    *,
    tenant_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
    key: str | None = None,
    delay: float = 0,
) -> bool:
    """Add a job in the session's transaction, due in `delay` seconds. False when a job with
    the same key still waits or runs: then nothing is added.

    An employee's session cannot add a job (the `employee_scope` policy of migration 0057):
    an action an employee may take adds its job in a session of its own. A workspace's
    session adds only its own workspace's jobs (debt Д-70): a caller that passes another
    workspace's id is a bug, refused before anything is written."""
    scope = scoped_tenant(session)
    if scope is not None and tenant_id != scope:
        raise ValueError("a workspace's session adds only its own workspace's jobs")
    added = await session.execute(
        insert(BackgroundJob)
        .values(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            kind=kind,
            key=key,
            payload=payload or {},
            run_after=func.now() + timedelta(seconds=delay),
        )
        .on_conflict_do_nothing(
            index_elements=[BackgroundJob.tenant_id, BackgroundJob.key],
            index_where=text(KEY_TAKEN),
        )
        .returning(BackgroundJob.id)
    )
    return added.first() is not None


async def claim(session: AsyncSession, kinds: Collection[str]) -> Job | None:
    """Take the next due job of one of these kinds, or one whose worker's lease ran out, in
    the system scope; the caller commits. None when there is nothing to do."""
    if not kinds:
        return None
    due = or_(
        and_(BackgroundJob.state == _QUEUED, BackgroundJob.run_after <= func.now()),
        and_(BackgroundJob.state == _RUNNING, BackgroundJob.locked_until < func.now()),
    )
    found = await session.scalar(
        select(BackgroundJob.id)
        .where(due, BackgroundJob.kind.in_(kinds))
        .order_by(BackgroundJob.run_after)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if found is None:
        return None
    row = (
        await session.execute(
            update(BackgroundJob)
            .where(BackgroundJob.id == found)
            .values(
                state=JobState.RUNNING,
                attempts=BackgroundJob.attempts + 1,
                locked_until=_lease(),
                lease_id=uuid.uuid4(),
            )
            .returning(
                BackgroundJob.id,
                BackgroundJob.kind,
                BackgroundJob.tenant_id,
                BackgroundJob.attempts,
                BackgroundJob.lease_id,
                BackgroundJob.key,
                BackgroundJob.payload,
            )
        )
    ).one()
    return Job(
        id=row.id,
        kind=row.kind,
        tenant_id=row.tenant_id,
        attempts=row.attempts,
        lease=row.lease_id,
        key=row.key,
        payload=row.payload,
    )


async def extend(session: AsyncSession, job: Job) -> bool:
    """Hold the job for another lease; False when it is no longer this run's."""
    return await _change(session, job, locked_until=_lease())


async def finish(session: AsyncSession, job: Job, *, again_in: float | None = None) -> None:
    """The run went well: the job is done, or, for a scheduled one, waits `again_in` seconds
    for its next run."""
    if again_in is None:
        await _change(
            session,
            job,
            state=JobState.DONE,
            locked_until=None,
            lease_id=None,
            error=None,
            finished_at=func.now(),
        )
    else:
        await _change(session, job, **_waiting(again_in), attempts=0, error=None)


async def fail(
    session: AsyncSession, job: Job, error: BaseException, *, scheduled: bool = False
) -> None:
    """The run failed: the job waits for its next attempt, or is given up after the last. A
    scheduled job is never given up: it tries again, at the longest pause at worst."""
    reason = type(error).__name__[:64]
    if job.attempts >= MAX_ATTEMPTS and not scheduled:
        await give_up(session, job, reason)
        return
    pause = RETRY_AFTER[min(job.attempts, len(RETRY_AFTER)) - 1]
    # A scheduled job's count stops short of the last attempt: more than that is left only
    # by runs that ended with no word (`hold_off`).
    attempts = min(job.attempts, MAX_ATTEMPTS - 1)
    await _change(session, job, **_waiting(pause), attempts=attempts, error=reason)


async def give_up(session: AsyncSession, job: Job, reason: str) -> None:
    """The job cannot run at all (a workspace's job of a platform's kind): it fails now."""
    await _change(
        session,
        job,
        state=JobState.FAILED,
        locked_until=None,
        lease_id=None,
        error=reason,
        finished_at=func.now(),
    )


async def hold_off(session: AsyncSession, job: Job, reason: str) -> None:
    """A scheduled job whose runs keep ending with no word (each may take its worker down):
    it waits the longest pause, and its next run is its last attempt before the next one."""
    await _change(
        session, job, **_waiting(RETRY_AFTER[-1]), attempts=MAX_ATTEMPTS - 1, error=reason
    )


async def release(session: AsyncSession, job: Job) -> None:
    """The worker stops in the middle of the run: the job goes back to the queue at once,
    and the interrupted run does not count as an attempt."""
    await _change(session, job, **_waiting(0), attempts=job.attempts - 1)


async def clean(session: AsyncSession) -> int:
    """Remove the jobs that finished long enough ago; returns how many."""
    old = or_(
        and_(
            BackgroundJob.state == _DONE,
            BackgroundJob.finished_at < func.now() - timedelta(days=KEEP_DONE_DAYS),
        ),
        and_(
            BackgroundJob.state == _FAILED,
            BackgroundJob.finished_at < func.now() - timedelta(days=KEEP_FAILED_DAYS),
        ),
    )
    removed = await session.execute(delete(BackgroundJob).where(old))
    return removed.rowcount


async def retire(session: AsyncSession, kinds: Collection[str]) -> int:
    """Remove the jobs of kinds no worker runs any more (a scheduled kind replaced by
    another): waiting, or held by a worker whose lease ran out. A job still running ends
    and waits again; the next call removes it. Returns how many."""
    if not kinds:
        return 0
    gone = or_(
        BackgroundJob.state == _QUEUED,
        and_(BackgroundJob.state == _RUNNING, BackgroundJob.locked_until < func.now()),
    )
    removed = await session.execute(
        delete(BackgroundJob).where(BackgroundJob.kind.in_(kinds), gone)
    )
    return removed.rowcount


def _lease():
    return func.now() + timedelta(seconds=LEASE)


def _waiting(seconds: float) -> dict[str, Any]:
    return {
        "state": JobState.QUEUED,
        "run_after": func.now() + timedelta(seconds=seconds),
        "locked_until": None,
        "lease_id": None,
    }


async def _change(session: AsyncSession, job: Job, **values: Any) -> bool:
    """Change the job while this run still holds it; False when another run took it since."""
    changed = await session.execute(
        update(BackgroundJob)
        .where(
            BackgroundJob.id == job.id,
            BackgroundJob.state == _RUNNING,
            BackgroundJob.lease_id == job.lease,
        )
        .values(**values)
    )
    return changed.rowcount == 1
