"""Checks and imports of a workbook that run in the background (backlog 1.21, 1.22, 4.1.3;
docs/data-format.md → «Пробные карточки, проверка и загрузка»). A request held open while a
whole history loads was cut by the hosting's proxy (Railway closes a request that sends
nothing for five minutes) and by phones going to sleep, and the page said «нет связи с
сервером». So the request only starts the run; the page asks how far it is. A run is the
sample cards of a file, its check or its import.

A run is a row of `import_jobs` (migration 0059) and a job of the queue (kind import.run,
app/core/jobs.py) that the worker runs (app/core/import_runner.py) and writes its progress
into, so any copy of the web service answers the page and a restart loses nothing: an
import broken off starts again. A workspace has one run at a time: a new sample or check
stops one still running, a running import refuses a new run, and the workspace's import lock
(a transaction-level advisory lock) makes two requests take turns at deciding that. A
finished run is kept KEEP_FINISHED for the page to collect.

Requests and the worker take locks in one order, so they never wait for each other in a
circle: the workspace's import lock, the run rows, the file's row, the workspace's row
(get_tenant_key). A request that starts or stops a run takes the import lock before it reads
the file, since that read writes the file's last use; the worker takes it before its last
write (app/core/import_runner.py). Two rare changes take the workspace's row first: a new
workspace key (`rekey-after-leak`, app/core/vault.py) and «удалить все данные»
(app/core/erase.py). Meeting a running sample or check, one side may be ended by the
database as a deadlock: the command is run again, the check fails (debt Д-79).
"""

import logging
import uuid
from datetime import timedelta
from typing import Any, Literal

from sqlalchemy import String, cast, delete, exists, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import import_uploads, jobs
from app.core.audit import client_ip
from app.core.db import get_sessionmaker, scope_to_tenant
from app.core.vault import get_tenant_key
from app.models import BackgroundJob, ImportJob, ImportUpload, JobState

logger = logging.getLogger(__name__)

# The queue's kind of a run (app/worker.py → KINDS).
JOB_KIND = "import.run"
KEEP_FINISHED = 3600  # seconds

Status = Literal["running", "done", "failed", "stopped"]
# Only an import writes: the sample and the check roll back what they did.
Kind = Literal["sample", "check", "import"]


class ImportRunning(RuntimeError):
    """The workspace's import is still running: a new run waits for it."""


async def lock(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    """The workspace's import lock, to the end of the transaction: who starts, stops or
    replaces a run takes turns."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"import:{tenant_id}"},
    )


async def running(session: AsyncSession, tenant_id: uuid.UUID) -> list[ImportJob]:
    return list(
        await session.scalars(
            select(ImportJob)
            .where(ImportJob.tenant_id == tenant_id, ImportJob.status == "running")
            .order_by(ImportJob.created_at)
        )
    )


async def importing(session: AsyncSession, tenant_id: uuid.UUID) -> bool:
    """An import of the workspace waits or runs: it may write cards at any moment."""
    found = await session.scalar(
        select(ImportJob.id)
        .where(
            ImportJob.tenant_id == tenant_id,
            ImportJob.status == "running",
            ImportJob.kind == "import",
        )
        .limit(1)
    )
    return found is not None


async def stop(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Stop the workspace's sample or check still running: its file is replaced or
    forgotten. Raises ImportRunning while its import runs: that file stays as it is. Takes
    the workspace's import lock."""
    await lock(session, tenant_id)
    if await importing(session, tenant_id):
        raise ImportRunning
    await session.execute(
        update(ImportJob)
        .where(ImportJob.tenant_id == tenant_id, ImportJob.status == "running")
        .values(stop_requested=True)
        .execution_options(synchronize_session=False)
    )


async def stop_now(tenant_id: uuid.UUID) -> None:
    """stop() in a transaction of its own, committed at once: for a change that then waits
    for the rows a sample or a check holds (the base currency, «удалить все данные»). The
    run reads the mark within import_runner.SYNC_EVERY seconds and lets them go; marked in
    the caller's transaction, it would not see the mark before the caller's wait ran out."""
    async with get_sessionmaker()() as session:
        scope_to_tenant(session, tenant_id)
        await stop(session, tenant_id)
        await session.commit()


async def start(
    session: AsyncSession,
    upload: ImportUpload,
    *,
    kind: Kind,
    created_by: uuid.UUID,
    choices: dict[str, dict[str, str]] | None = None,
) -> ImportJob:
    """Start a run of the waiting file: the row and its job in the session's transaction,
    which the caller commits. A check keeps the choices it runs with, sealed; an import runs
    with those of the file's check. Raises ImportRunning while the workspace's import runs."""
    tenant_id = upload.tenant_id
    await stop(session, tenant_id)
    run_id = uuid.uuid4()
    run_choices = None
    if kind == "check":
        key = await get_tenant_key(session, tenant_id)
        run_choices = import_uploads.seal_json(key, tenant_id, run_id, "run_choices", choices or {})
        # The cards of an older check no longer hold until this one is done.
        await import_uploads.forget_check(session, upload.id)
    run = ImportJob(
        id=run_id,
        tenant_id=tenant_id,
        upload_id=upload.id,
        kind=kind,
        status="running",
        file_name=upload.file_name,
        rows_done=0,
        rows_total=0,
        stop_requested=False,
        run_choices=run_choices,
        created_by=created_by,
        client_ip=client_ip.get(),
    )
    session.add(run)
    await session.flush()
    await jobs.enqueue(session, JOB_KIND, tenant_id=tenant_id, payload={"run": str(run_id)})
    return run


async def get(session: AsyncSession, run_id: uuid.UUID, tenant_id: uuid.UUID) -> ImportJob | None:
    """The workspace's run; another workspace's is not found."""
    return await session.scalar(
        select(ImportJob).where(ImportJob.id == run_id, ImportJob.tenant_id == tenant_id)
    )


async def result(session: AsyncSession, run: ImportJob) -> dict[str, Any] | None:
    """The report the run ended with, opened."""
    await session.refresh(run, ["result"])
    if run.result is None:
        return None
    key = await get_tenant_key(session, run.tenant_id)
    return import_uploads.unseal_json(key, run.tenant_id, run.id, "result", run.result)


async def clean(session: AsyncSession) -> int:
    """Remove the runs finished KEEP_FINISHED ago (the system scope: every workspace's).

    First end the runs left «running» with no job of the queue to finish them: their job was
    given up without a word from the handler (it never ended its runs, or the end could not
    be written). Left so, an import would refuse deletions and «delete all data» for good."""
    orphans = await session.execute(
        update(ImportJob)
        .where(
            ImportJob.status == "running",
            ~exists().where(
                BackgroundJob.kind == JOB_KIND,
                BackgroundJob.tenant_id == ImportJob.tenant_id,
                BackgroundJob.state.in_((JobState.QUEUED, JobState.RUNNING)),
                BackgroundJob.payload["run"].astext == cast(ImportJob.id, String),
            ),
        )
        .values(status="failed", error="import_failed", finished_at=func.now())
        .returning(ImportJob.id)
    )
    for run_id in orphans.scalars():
        logger.warning("Import run %s had no job left to end it: failed", run_id)
    removed = await session.execute(
        delete(ImportJob).where(
            ImportJob.status != "running",
            ImportJob.finished_at <= func.now() - timedelta(seconds=KEEP_FINISHED),
        )
    )
    return removed.rowcount


__all__ = [
    "JOB_KIND",
    "KEEP_FINISHED",
    "ImportRunning",
    "Kind",
    "Status",
    "clean",
    "get",
    "importing",
    "lock",
    "result",
    "running",
    "start",
    "stop",
    "stop_now",
]
