"""The worker's side of a run of the waiting file: its sample cards, its check or its import
(backlog 4.1.3, EN-05b; app/core/import_jobs.py starts a run, app/core/import_uploads.py
keeps the file). The queue's job import.run names the run; `handle` runs it:

1. In a short transaction of its own it finds the run still to do and the workspace still
   able to import: active, with the clients module, its author still its owner (debt Д-70
   for the import). It opens the file and the choices the run is made with.
2. It reads the file in the parser process with no transaction open.
3. An import runs in the worker's session, which the worker commits together with the run
   marked done: an import broken off rolls back whole and is run again by the next worker,
   at most RESTARTS times in a row. A sample or a check runs in a session that rolls back;
   its cards are then written sealed with the file, unless the run was stopped meanwhile.
4. Meanwhile it writes how far it is every SYNC_EVERY seconds, from a session of its own,
   and reads there whether it is to stop: any copy of the web service answers the page.

A run that fails is not tried again: the error is in the file or in the code, and a second
try would end the same. The log gets the type and the frames of the error, never its text,
which may quote a value of the file.
"""

import asyncio
import logging
import uuid
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.core import import_jobs, import_uploads
from app.core.audit import client_ip, record
from app.core.base_currency import hold_base
from app.core.clock import today_in
from app.core.config import get_settings
from app.core.data_format import format_modules
from app.core.data_import import ImportStopped, Progress, WorkbookImport
from app.core.db import get_sessionmaker, scope_to_tenant
from app.core.import_cards import cards
from app.core.jobs import Job
from app.core.server_errors import frames
from app.core.vault import get_tenant_key
from app.core.workbook import Workbook, first_clients
from app.models import (
    AuditAction,
    ImportJob,
    ImportKind,
    ImportRun,
    ImportUpload,
    Tenant,
    User,
    UserRole,
)

logger = logging.getLogger(__name__)

# The clients whose cards are shown before the whole file is gone through.
SAMPLE_CLIENTS = 5
# Seconds between two writes of how far the run is.
SYNC_EVERY = 2
# Seconds a run may take; the queue's limit of the kind leaves WIND_UP more for its end to
# be written (app/worker.py → KINDS).
TIMEOUT = 3600
WIND_UP = 60
# Times a run broken off (its worker stopped or gone) starts again before it has failed.
RESTARTS = 3
# The module whose endpoints start a run (app/api/imports.py).
MODULE = "clients"
# Lines about what the file names and the format has not: a sheet, a column or a field.
_NAMED_BY_FILE = {"unknown_sheet", "unknown_column", "unknown_field", "unknown_section"}


@dataclass(frozen=True)
class _Run:
    """What a run needs once its transaction of preparing has ended."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    upload_id: uuid.UUID
    # import_jobs.Kind, as the table's CHECK keeps it.
    kind: str
    file_name: str
    created_by: uuid.UUID
    client_ip: str | None
    content: bytes
    choices: dict[str, dict[str, str]]


class _Sync:
    """Writes how far the run is every SYNC_EVERY seconds and tells the run to stop when
    the page asked for it, or when the run's row is gone (the workspace's data deleted)."""

    def __init__(self, run: _Run, progress: Progress) -> None:
        self._run = run
        self._progress = progress
        self._done = asyncio.Event()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        """No write after this returns: the run writes its end itself."""
        self._done.set()
        await self._task

    async def _loop(self) -> None:
        while True:
            with suppress(TimeoutError):
                await asyncio.wait_for(self._done.wait(), SYNC_EVERY)
            if self._done.is_set():
                return
            try:
                stop = await self._write()
            except Exception as error:  # the next round tries again
                logger.warning(
                    "Import run %s: progress not written: %s", self._run.id, type(error).__name__
                )
                continue
            if stop is not False:
                self._progress.stop = True

    async def _write(self) -> bool | None:
        async with get_sessionmaker()() as session:
            scope_to_tenant(session, self._run.tenant_id)
            # Read before the write: a read waits for no lock, so a stop is seen even while
            # a change that asked for it (the erasure) holds the run's row.
            running = ImportJob.id == self._run.id, ImportJob.status == "running"
            stop = await session.scalar(select(ImportJob.stop_requested).where(*running))
            if stop is False:
                await session.execute(
                    update(ImportJob)
                    .where(*running)
                    .values(
                        rows_done=self._progress.rows_done, rows_total=self._progress.rows_total
                    )
                )
            await session.commit()
        return stop


async def handle(session: AsyncSession, job: Job) -> None:
    """The handler of the queue's kind import.run, in the workspace's scope."""
    assert job.tenant_id is not None
    run = await _prepare(job.tenant_id, uuid.UUID(job.payload["run"]), job.attempts)
    if run is None:
        return
    progress = Progress()
    # The run's audit event names the address of the request that started it.
    address = client_ip.set(run.client_ip)
    sync = _Sync(run, progress)
    try:
        async with asyncio.timeout(TIMEOUT):
            book = await import_uploads.parse(run.content)
            if run.kind == "import":
                await _load(session, run, book, progress, sync)
            else:
                if run.kind == "sample":
                    book = first_clients(book, SAMPLE_CLIENTS)
                await _try(session, run, book, progress, sync)
    except ImportStopped:
        await sync.stop()
        await session.rollback()
        await _end(session, run.id, "stopped", progress)
    except Exception as error:
        await sync.stop()
        await session.rollback()
        # Where it was is the sheet's key and the row's number.
        logger.error(
            "Import run %s (%s) failed at %s row %s: %s\n%s",
            run.id,
            run.kind,
            progress.sheet,
            progress.row,
            type(error).__name__,
            frames(error),
        )
        await _end(session, run.id, "failed", progress, error="import_failed")
    finally:
        await sync.stop()
        client_ip.reset(address)


async def _prepare(tenant_id: uuid.UUID, run_id: uuid.UUID, attempts: int) -> _Run | None:
    """The run to do now, its file and choices opened; None when there is nothing to do,
    the end then written."""
    async with get_sessionmaker()() as session:
        scope_to_tenant(session, tenant_id)
        # No lock is taken before the last write: a start or a stop of the page waits for
        # none of this (the order of locks is in app/core/import_jobs.py).
        row = await session.scalar(select(ImportJob).where(ImportJob.id == run_id))
        if row is None or row.status != "running":
            return None
        if row.stop_requested:
            await _end(session, run_id, "stopped")
            await session.commit()
            return None
        refused = await _refused(session, row)
        if refused is not None or attempts > 1 + RESTARTS:
            logger.warning(
                "Import run %s (%s) not run: %s",
                run_id,
                row.kind,
                refused or f"broken off {attempts - 1} times",
            )
            await _end(session, run_id, "failed", error="import_failed")
            await session.commit()
            return None
        upload = (
            None
            if row.upload_id is None
            else await import_uploads.get(session, row.upload_id, tenant_id, touch=False)
        )
        choices = None if upload is None else await _choices(session, row, upload)
        if upload is None or choices is None:
            # The file is gone (cancelled, replaced, forgotten) or was never checked.
            await _end(session, run_id, "stopped")
            await session.commit()
            return None
        if attempts > 1:
            logger.info("Import run %s (%s) starts again, attempt %d", run_id, row.kind, attempts)
        assert row.created_by is not None
        prepared = _Run(
            id=row.id,
            tenant_id=tenant_id,
            upload_id=upload.id,
            kind=row.kind,
            file_name=row.file_name,
            created_by=row.created_by,
            client_ip=row.client_ip,
            content=await import_uploads.content(session, upload),
            choices=choices,
        )
        await session.execute(
            update(ImportJob)
            .where(ImportJob.id == run_id, ImportJob.status == "running")
            .values(rows_done=0, rows_total=0)
        )
        await session.commit()
    return prepared


async def _refused(session: AsyncSession, row: ImportJob) -> str | None:
    """Why the workspace may not import now (debt Д-70): the run may have waited in the
    queue while the admin blocked the workspace or took the module away, or the owner
    changed."""
    tenant = await session.get(Tenant, row.tenant_id)
    if tenant is None or not tenant.is_active:
        return "the workspace is blocked"
    if MODULE not in tenant.modules:
        return "the workspace has no clients module"
    author = None if row.created_by is None else await session.get(User, row.created_by)
    if author is None or not author.is_active or author.role != UserRole.SPECIALIST:
        return "its author is not the workspace's owner"
    return None


async def _choices(
    session: AsyncSession, row: ImportJob, upload: ImportUpload
) -> dict[str, dict[str, str]] | None:
    """A check runs with its own choices, an import with those of the file's check, a
    sample with none."""
    if row.kind == "sample":
        return {}
    key = await get_tenant_key(session, row.tenant_id)
    if row.kind == "check":
        await session.refresh(row, ["run_choices"])
        if row.run_choices is None:
            return None
        return import_uploads.unseal_json(
            key, row.tenant_id, row.id, "run_choices", row.run_choices
        )
    opened = await import_uploads.opened(session, upload)
    return opened.choices


async def _engine(
    session: AsyncSession, run: _Run, progress: Progress
) -> tuple[ImportRun, WorkbookImport]:
    """The import engine over the session, and the history's row of its run."""
    # Held to the end: the file's prices are read in this base currency (hold_base).
    tenant = await hold_base(session, run.tenant_id)
    history = ImportRun(
        id=uuid.uuid4(),
        tenant_id=run.tenant_id,
        kind=ImportKind.WORKBOOK,
        file_name=run.file_name,
        sheet=None,
        rows=0,
        report={},
        created_by=run.created_by,
    )
    session.add(history)
    await session.flush()
    modules = format_modules(tenant.modules, applicant_data=get_settings().applicant_data_enabled)
    engine = WorkbookImport(
        session,
        tenant=tenant,
        user_id=run.created_by,
        modules=list(modules),
        choices=run.choices,
        today=today_in(tenant.timezone),
        run_id=history.id,
        progress=progress,
    )
    return history, engine


async def _load(
    session: AsyncSession, run: _Run, book: Workbook, progress: Progress, sync: _Sync
) -> None:
    """The import, in the worker's session: the worker commits it with the run done."""
    history, engine = await _engine(session, run, progress)
    report = (await engine.run(book)).as_json()
    history.report = kept_report(report)
    history.rows = report["rows"]
    author = await session.get_one(User, run.created_by)
    record(
        session,
        AuditAction.IMPORT_COMPLETED,
        actor=author,
        target_type="import",
        target_id=history.id,
        details={
            "kind": ImportKind.WORKBOOK.value,
            "rows": history.rows,
            "imported": report["imported"],
            "skipped": report["skipped_count"],
            "created": report["created"],
            "updated": report["updated"],
        },
    )
    await sync.stop()
    if not await _still_running(session, run):
        # Its workspace's data were deleted meanwhile: nothing of it is kept.
        await session.rollback()
        return
    await session.flush()
    await session.refresh(history, ["created_at"])
    key = await get_tenant_key(session, run.tenant_id)
    result = import_uploads.seal_json(
        key, run.tenant_id, run.id, "result", report_of(history, report, saved=True)
    )
    await import_uploads.drop(session, run.upload_id)
    await _end(session, run.id, "done", progress, result=result)


async def _try(
    session: AsyncSession, run: _Run, book: Workbook, progress: Progress, sync: _Sync
) -> None:
    """The sample or the check: the engine runs in a session that rolls back, and the
    cards it would make are kept with the file."""
    async with get_sessionmaker()() as trial:
        scope_to_tenant(trial, run.tenant_id)
        history, engine = await _engine(trial, run, progress)
        report = (await engine.run(book)).as_json()
        found = [import_uploads.kept_card(card) for card in await cards(engine)]
        out = report_of(history, report, saved=False)
        await trial.rollback()
    await sync.stop()
    if not await _still_running(session, run):
        return
    upload = await session.scalar(
        select(ImportUpload).where(ImportUpload.id == run.upload_id).with_for_update()
    )
    stopped = await session.scalar(select(ImportJob.stop_requested).where(ImportJob.id == run.id))
    if upload is None or stopped:
        # Replaced or stopped while it made its cards: they are of the old choices, or of
        # a file that is no longer waiting.
        await _end(session, run.id, "stopped", progress)
        return
    key = await get_tenant_key(session, run.tenant_id)

    def sealed(field: import_uploads.Field, value: Any) -> bytes:
        return import_uploads.seal_json(key, run.tenant_id, upload.id, field, value)

    if run.kind == "sample":
        upload.sample = sealed("sample", found)
        await _end(session, run.id, "done", progress)
        return
    upload.cards = sealed("cards", found)
    upload.report = sealed("report", out)
    upload.choices = sealed("choices", run.choices)
    result = import_uploads.seal_json(key, run.tenant_id, run.id, "result", out)
    await _end(session, run.id, "done", progress, result=result)


async def _still_running(session: AsyncSession, run: _Run) -> bool:
    """Take the workspace's import lock, as a start or a stop does, and the run's row: the
    run is still to be ended here."""
    await import_jobs.lock(session, run.tenant_id)
    status = await session.scalar(
        select(ImportJob.status).where(ImportJob.id == run.id).with_for_update()
    )
    return status == "running"


async def _end(
    session: AsyncSession,
    run_id: uuid.UUID,
    status: import_jobs.Status,
    progress: Progress | None = None,
    *,
    error: str | None = None,
    result: bytes | None = None,
) -> None:
    values: dict[str, Any] = {
        "status": status,
        "error": error,
        "result": result,
        "finished_at": func.now(),
    }
    if progress is not None:
        values |= {"rows_done": progress.rows_done, "rows_total": progress.rows_total}
    await session.execute(
        update(ImportJob)
        .where(ImportJob.id == run_id, ImportJob.status == "running")
        .values(**values)
    )


def report_of(history: ImportRun, report: dict[str, Any], *, saved: bool) -> dict[str, Any]:
    """The report as the page gets it (app/api/imports.py → ReportOut): a check's has no
    run in the history."""
    return {
        "id": history.id if saved else None,
        "kind": history.kind,
        "file_name": history.file_name,
        "created_at": history.created_at if saved else None,
        **report,
    }


def kept_report(report: dict[str, Any]) -> dict[str, Any]:
    """The report the history keeps (backlog 1.27). Values unknown to the lists are for the
    check, where she chooses what becomes of them; the names the file gives to what the
    format has not are for putting the file right, and a field may be named after a person.
    The history keeps neither: such a line says why and how many, not what."""

    def line(issue: dict[str, Any]) -> dict[str, Any]:
        if issue["reason"] not in _NAMED_BY_FILE:
            return issue
        unnamed = issue | {"column": None}
        return unnamed | {"sheet": None} if issue["reason"] == "unknown_sheet" else unnamed

    return report | {
        "unknown": {},
        "unknown_more": {},
        "skipped": [line(i) for i in report["skipped"]],
        "warnings": [line(i) for i in report["warnings"]],
    }
