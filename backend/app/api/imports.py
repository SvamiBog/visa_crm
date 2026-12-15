"""Импорт в формате VisaCRM (backlog 1.21, 1.22, docs/data-format.md): the specialist downloads
the template and the prompt, has an AI turn her spreadsheets into one workbook of the format
and uploads it. The file waits on the server (app/core/import_uploads.py): first a few sample
cards, then the check of the whole file with every card it will make, and only once she has
looked through them and confirmed it is the file loaded into the CRM. Only the workspace
owner imports.

The sample, the check and the import run in the background (app/core/import_jobs.py): the
request starts the run and answers at once; the page asks /imports/jobs/{id} how far it is.

The export gives the workspace back in the same format, a file the import reads again
(app/core/data_export.py). The owner confirms every export with her account's password, and
one with the vault's passwords, with two-factor login on, also with a code from the app.

The readers are app/core/workbook.py (XLSX) and app/core/data_json.py (JSON, backlog 1.27:
only while the IMPORT_JSON flag is on). With the flag on, the page offers the guide to the JSON
file instead of the template (backlog 1.28, app/core/format_guide.py): the prompt with the
workspace's lists, the field description and an example, for «только основное» or «всё».
The visa form's address, work and trip dates (backlog 2.4.4) are in the files, the template,
the guide and the prompts only of a workspace with «Данные для анкет» while APPLICANT_DATA is
on (_modules). The engine is app/core/data_import/, the cards app/core/import_cards.py; the
rules are in docs/decisions.md → «Формат данных VisaCRM», «Карточки до загрузки» and «Формат
данных VisaCRM, версия 2: JSON».
"""

import json
import unicodedata
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import Base64Bytes, BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import check_current_password, reject_wrong_secret
from app.api.deps import (
    CurrentUser,
    SystemSession,
    TenantSession,
    effective_modules,
    require_module,
    require_specialist,
    workspace_today,
)
from app.core import import_jobs, import_uploads
from app.core.audit import record
from app.core.base_currency import hold_base
from app.core.config import get_settings
from app.core.data_export import FileFormat, export, template, workspace_lists
from app.core.data_format import APPLICANT_DATA, CREATABLE, format_modules
from app.core.data_import import MAX_CHOICES, NEW, SKIP, Progress, WorkbookImport
from app.core.data_json import read_file
from app.core.db import get_sessionmaker, scope_to_tenant
from app.core.documents import content_disposition
from app.core.format_guide import (
    LIST_TITLES,
    GuideLists,
    Volume,
    counts_france_window,
    example,
    guide,
    guide_lists,
    lists_of,
    rules,
    values,
)
from app.core.import_cards import Card, cards, render, summary
from app.core.import_jobs import ImportJob, ImportRunning
from app.core.import_prompt import import_prompt, json_prompt
from app.core.import_uploads import Upload
from app.core.security import MAX_PASSWORD_LENGTH
from app.core.two_factor import looks_like_recovery_code, unseal_secret, verify_totp
from app.core.workbook import (
    Workbook,
    WorkbookError,
    first_clients,
    parse_upload,
    read_workbook,
)
from app.models import AuditAction, ImportKind, ImportRun, Tenant, User

router = APIRouter(
    prefix="/imports", tags=["imports"], dependencies=[Depends(require_module("clients"))]
)
Specialist = Annotated[CurrentUser, Depends(require_specialist)]

HISTORY_LIMIT = 50
# The clients whose cards are shown before the whole file is gone through.
SAMPLE_CLIENTS = 5
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
Language = Literal["ru", "en"]
# Unicode categories a file's name may not have: control characters and halves of surrogate
# pairs.
_UNSTORABLE = {"Cc", "Cs"}


class UploadIn(BaseModel):
    file_name: Annotated[str, Field(min_length=1, max_length=200)]
    content: Base64Bytes

    @field_validator("file_name")
    @classmethod
    def storable_name(cls, value: str) -> str:
        """The name is kept with the file and its runs: the database takes no NUL, and a
        control character has no place in a name shown on the page (backlog S23)."""
        if any(unicodedata.category(c) in _UNSTORABLE for c in value):
            raise ValueError("invalid_file_name")
        return value


class ChoicesIn(BaseModel):
    # An unknown list value: type → normalized value → "new", "skip" or an entry's id.
    choices: Annotated[dict[str, dict[str, str]], Field(max_length=len(CREATABLE))] = {}

    @field_validator("choices")
    @classmethod
    def known_choices(cls, value: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
        types = {t.value for t in CREATABLE}
        for kind, choices in value.items():
            if kind not in types or len(choices) > MAX_CHOICES:
                raise ValueError("invalid_choices")
            for key, choice in choices.items():
                if len(key) > 200 or not _choice(choice):
                    raise ValueError("invalid_choices")
        return value


def _choice(choice: str) -> bool:
    if choice in (NEW, SKIP):
        return True
    try:
        uuid.UUID(choice)
    except ValueError:
        return False
    return True


def _chosen(choices: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """The choices that say something: «new» is what an unknown value gets anyway."""
    kept = {
        kind: {key: choice for key, choice in values.items() if choice != NEW}
        for kind, values in choices.items()
    }
    return {kind: values for kind, values in kept.items() if values}


def _absent(value: object) -> bool:
    return value is None


# Lines about what the file names and the format has not: a sheet, a column or a field.
_NAMED_BY_FILE = {"unknown_sheet", "unknown_column", "unknown_field", "unknown_section"}


def _kept(report: dict[str, Any]) -> dict[str, Any]:
    """The report a run keeps (backlog 1.27). Values unknown to the lists are for the check,
    where she chooses what becomes of them; the names the file gives to what the format has
    not are for putting the file right, and a field may be named after a person. The history
    keeps neither: such a line says why and how many, not what."""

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


class IssueOut(BaseModel):
    # Runs of the old import (1.14, 1.16) had one sheet: no sheet, a row always.
    sheet: str | None = None
    row: int | None
    column: str | None = None
    reason: str
    # A JSON file's record, from the client inwards, and how many records more the line is
    # about (app/core/workbook.py → Issue). Not in the lines of an XLSX file.
    place: list[tuple[str, int]] | None = Field(default=None, exclude_if=_absent)
    records: int | None = Field(default=None, exclude_if=_absent)


class UnknownOut(BaseModel):
    key: str
    value: str
    rows: int


class ReportOut(BaseModel):
    id: uuid.UUID | None
    kind: ImportKind
    file_name: str
    created_at: datetime | None
    rows: int
    imported: int
    skipped: list[IssueOut]
    skipped_count: int
    warnings: list[IssueOut]
    warnings_count: int
    created: dict[str, int]
    updated: dict[str, int]
    unknown: dict[str, list[UnknownOut]]
    # How many values more each list has unknown: the report names the first MAX_CHOICES.
    # Not in reports kept before backlog S23.
    unknown_more: dict[str, int] = {}


class RunSummary(BaseModel):
    id: uuid.UUID
    kind: ImportKind
    file_name: str
    rows: int
    imported: int
    skipped_count: int
    warnings_count: int
    created_by: str | None
    created_at: datetime


class JobOut(BaseModel):
    """A sample, a check or an import running in the background, and the report of a
    check or an import once it is done."""

    id: uuid.UUID
    kind: import_jobs.Kind
    file_name: str
    upload_id: uuid.UUID | None
    status: import_jobs.Status
    rows_done: int
    rows_total: int
    report: ReportOut | None
    error: str | None


class SheetOut(BaseModel):
    title: str
    rows: int


class UploadOut(BaseModel):
    """The file waiting on the server, and how far the specialist has come with it."""

    id: uuid.UUID
    file_name: str
    size: int
    sheets: list[SheetOut]
    clients: int
    sampled: bool
    checked: bool
    report: ReportOut | None
    # The choices of the check: the page opened again goes on with them.
    choices: dict[str, dict[str, str]]


class FieldOut(BaseModel):
    key: str
    # The format's header in the language.
    label: str
    type: Literal["text", "date", "money", "number", "bool", "secret"]
    value: str | bool


class RecordOut(BaseModel):
    change: Literal["new", "updated"] | None
    fields: list[FieldOut]
    # A case's payments, expenses, queue, applications, bookings and accounts.
    sections: list["SectionOut"]


class SectionOut(BaseModel):
    sheet: str
    title: str
    records: list[RecordOut]


RecordOut.model_rebuild()


class CardOut(BaseModel):
    """A client as the CRM will have them once the file is loaded."""

    n: int
    # The client's number in a JSON file.
    number: int | None
    status: Literal["new", "updated", "same"]
    # None: the specialist's own accounts.
    name: str | None
    phone: str | None
    sections: list[SectionOut]
    issues: list[IssueOut]
    # How many more there are: a card keeps the first of them.
    more_issues: int


class CardSummaryOut(BaseModel):
    n: int
    number: int | None
    status: Literal["new", "updated", "same"]
    name: str | None
    phone: str | None
    consultations: int
    cases: int
    issues: int


class PromptOut(BaseModel):
    text: str


class FieldLineOut(BaseModel):
    fields: list[str]
    required: list[str]
    extra: bool
    what: str
    how: str


class SectionOut(BaseModel):
    name: str
    title: str
    what: str
    where: str
    extra: bool
    lines: list[FieldLineOut]


class ValueOut(BaseModel):
    kind: str
    how: str
    example: str


class DirectionOut(BaseModel):
    country: str
    code: str
    submission: str
    cities: list[str]


class ListOut(BaseModel):
    name: str
    title: str
    values: list[str]


class FormatOut(BaseModel):
    """The description of the JSON file for the volume: its rules, sections, how values are
    written, the fields and the workspace's lists. Texts in backticks are names of the file."""

    rules: list[str]
    sections: list[SectionOut]
    values: list[ValueOut]
    currency: str
    directions: list[DirectionOut]
    lists: list[ListOut]


class ExportIn(BaseModel):
    """The export of the workspace, confirmed with the account's password: the file holds
    every client's data (the owner's decision on PR #162). With the vault's passwords and
    two-factor login on, also a current code from the app (recovery codes do not export)."""

    language: Language = "ru"
    # JSON (backlog 1.29) loads back; it is there only with IMPORT_JSON on.
    format: FileFormat = "xlsx"
    with_passwords: bool = False
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    code: str | None = Field(default=None, max_length=32)


# --- Helpers --------------------------------------------------------------------------


async def _parse(content: bytes) -> Workbook:
    """With the flag off a JSON file is what it was before it: a file that is not a workbook."""
    json_too = get_settings().import_json_enabled
    return await parse_upload(content, read_file if json_too else read_workbook)


async def _read(content: bytes) -> Workbook:
    try:
        return await _parse(content)
    except WorkbookError as error:
        code = (
            status.HTTP_413_CONTENT_TOO_LARGE
            if error.code in ("file_too_large", "too_many_rows")
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(code, error.code) from error


def _json_only() -> None:
    """The guide to the JSON file is there only while JSON loads (backlog 1.28)."""
    if not get_settings().import_json_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")


async def _modules(session: AsyncSession, user: CurrentUser) -> set[str]:
    """The modules whose columns the workspace's files have: with «Данные для анкет» also the
    visa form's address, work and trip dates while APPLICANT_DATA is on (backlog 2.4.4)."""
    modules = await effective_modules(session, user)
    return format_modules(modules, applicant_data=get_settings().applicant_data_enabled)


async def _applicant_data(session: AsyncSession, user: CurrentUser) -> bool:
    """The guide names the visa form's fields only to a workspace that loads them."""
    return APPLICANT_DATA in await _modules(session, user)


async def _guide_lists(session: AsyncSession, user: CurrentUser, language: str) -> GuideLists:
    assert user.tenant_id is not None
    tenant = await session.get_one(Tenant, user.tenant_id)
    return await guide_lists(session, language, tenant.base_currency)


def _upload(upload_id: uuid.UUID, user: CurrentUser) -> Upload:
    """The workspace's file waiting on the server; another workspace's, or one the server
    lost in a restart or forgot, is not found."""
    assert user.tenant_id is not None
    upload = import_uploads.get(upload_id, user.tenant_id)
    if upload is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "import_upload_not_found")
    return upload


def _checked(upload: Upload) -> list[Any]:
    if upload.cards is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "import_not_checked")
    return upload.cards


async def _import(
    book: Workbook,
    file_name: str,
    choices: dict[str, dict[str, str]],
    user: CurrentUser,
    session: AsyncSession,
    *,
    save: bool,
    progress: Progress,
) -> tuple[ImportRun, dict[str, Any], WorkbookImport]:
    """Run the import in the session; the caller commits it or lets it roll back."""
    assert user.tenant_id is not None
    # Held to the end: the file's prices are read in this base currency (hold_base).
    tenant = await hold_base(session, user.tenant_id)
    run = ImportRun(
        id=uuid.uuid4(),
        tenant_id=user.tenant_id,
        kind=ImportKind.WORKBOOK,
        file_name=file_name,
        sheet=None,
        rows=0,
        report={},
        created_by=user.id,
    )
    session.add(run)
    await session.flush()
    engine = WorkbookImport(
        session,
        tenant=tenant,
        user_id=user.id,
        modules=list(await _modules(session, user)),
        choices=choices,
        today=await workspace_today(session, user.tenant_id),
        run_id=run.id,
        progress=progress,
    )
    report = (await engine.run(book)).as_json()
    run.report = _kept(report)
    run.rows = report["rows"]
    if save:
        record(
            session,
            AuditAction.IMPORT_COMPLETED,
            actor=user,
            target_type="import",
            target_id=run.id,
            details={
                "kind": ImportKind.WORKBOOK.value,
                "rows": run.rows,
                "imported": report["imported"],
                "skipped": report["skipped_count"],
                "created": report["created"],
                "updated": report["updated"],
            },
        )
    return run, report, engine


def _report_out(run: ImportRun, report: dict[str, Any], *, saved: bool) -> ReportOut:
    return ReportOut(
        id=run.id if saved else None,
        kind=run.kind,
        file_name=run.file_name,
        created_at=run.created_at if saved else None,
        **report,
    )


def _start(
    upload: Upload,
    user: CurrentUser,
    kind: import_jobs.Kind,
    choices: dict[str, dict[str, str]],
) -> JobOut:
    """Run the sample, the check or the import of the file in the background, in a session
    of its own: the request's closes when it answers. The sample and the check keep their
    cards with the file and roll back; the import commits and forgets the file."""
    assert user.tenant_id is not None
    tenant_id = user.tenant_id

    async def work(progress: Progress) -> ReportOut | None:
        book = await _parse(upload.content)
        if kind == "sample":
            book = first_clients(book, SAMPLE_CLIENTS)
        async with get_sessionmaker()() as session:
            scope_to_tenant(session, tenant_id)
            run, report, engine = await _import(
                book,
                upload.file_name,
                choices,
                user,
                session,
                save=kind == "import",
                progress=progress,
            )
            if kind == "import":
                await session.commit()
                await session.refresh(run)
                import_uploads.drop(upload)
                return _report_out(run, report, saved=True)
            found = await cards(engine)
            out = _report_out(run, report, saved=False)
            await session.rollback()
        # Replaced while it made its cards: they are of the old choices, or of a file
        # that is no longer waiting.
        progress.check()
        if kind == "sample":
            upload.sample = found
            return None
        upload.cards, upload.report, upload.choices = found, out, choices
        return out

    try:
        job = import_jobs.start(
            tenant_id, kind=kind, file_name=upload.file_name, work=work, upload_id=upload.id
        )
    except ImportRunning as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "import_running") from error
    if kind == "check":
        # The cards of an older check no longer hold until this one is done.
        upload.cards = upload.report = upload.choices = None
    return _job_out(job)


def _job_out(job: ImportJob) -> JobOut:
    p = job.progress
    return JobOut(
        id=job.id,
        kind=job.kind,
        file_name=job.file_name,
        upload_id=job.upload_id,
        status=job.status,
        rows_done=p.rows_done,
        rows_total=p.rows_total,
        report=job.result,
        error=job.error,
    )


def _upload_out(upload: Upload) -> UploadOut:
    return UploadOut(
        id=upload.id,
        file_name=upload.file_name,
        size=len(upload.content),
        sheets=[SheetOut(title=title, rows=rows) for title, rows in upload.sheets],
        clients=upload.clients,
        sampled=upload.sample is not None,
        checked=upload.cards is not None,
        report=upload.report,
        choices=upload.choices or {},
    )


def _card_out(card: Card, n: int, language: Language) -> CardOut:
    return CardOut(n=n, number=card.number, more_issues=card.more_issues, **render(card, language))


async def _confirm(system: AsyncSession, user: CurrentUser, body: ExportIn) -> None:
    """The owner herself asks for the file: her account's password, and for the vault's
    passwords, with two-factor login on, a code from the app. Misses count with wrong
    logins (app/api/auth.py), so a stolen session cannot guess them."""
    owner = await system.get_one(User, user.id, with_for_update=True)
    await check_current_password(system, owner, body.password, "export_password")
    if (
        body.with_passwords
        and owner.totp_enabled_at is not None
        and owner.totp_secret_encrypted is not None
    ):
        code = body.code or ""
        step = (
            None
            if not code or looks_like_recovery_code(code)
            else verify_totp(
                unseal_secret(owner.id, owner.totp_secret_encrypted), code, owner.totp_last_step
            )
        )
        if step is None:
            await reject_wrong_secret(system, owner, "export_code", "invalid_code")
        owner.totp_last_step = step
    await system.commit()


# --- Endpoints ------------------------------------------------------------------------


@router.post("/uploads", status_code=status.HTTP_201_CREATED)
async def upload_file(body: UploadIn, user: Specialist) -> UploadOut:
    """Take the workbook to wait on the server in place of the one waiting; nothing goes
    into the CRM yet. A file that cannot be read is refused at once."""
    assert user.tenant_id is not None
    try:
        import_jobs.stop(user.tenant_id)
    except ImportRunning as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "import_running") from error
    book = await _read(body.content)
    clients = book.sheets.get("clients")
    upload = import_uploads.put(
        user.tenant_id,
        file_name=body.file_name,
        content=body.content,
        sheets=[(sheet.title, len(sheet.rows)) for sheet in book.sheets.values()],
        clients=len(clients.rows) if clients else 0,
    )
    return _upload_out(upload)


@router.get("/uploads/current")
async def current_upload(user: Specialist) -> UploadOut | None:
    """The file waiting: the page opened again goes on where it was."""
    assert user.tenant_id is not None
    upload = import_uploads.current(user.tenant_id)
    return _upload_out(upload) if upload else None


@router.delete("/uploads/{upload_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_upload(upload_id: uuid.UUID, user: Specialist) -> Response:
    """«Отменить»: the file and its cards are forgotten, the CRM is as it was."""
    assert user.tenant_id is not None
    upload = _upload(upload_id, user)
    try:
        import_jobs.stop(user.tenant_id)
    except ImportRunning as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "import_running") from error
    import_uploads.drop(upload)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/uploads/{upload_id}/sample", status_code=status.HTTP_202_ACCEPTED)
async def start_sample(upload_id: uuid.UUID, user: Specialist) -> JobOut:
    """Start making the cards of the file's first clients, without writing anything."""
    return _start(_upload(upload_id, user), user, "sample", {})


@router.get("/uploads/{upload_id}/sample")
async def sample_cards(
    upload_id: uuid.UUID, user: Specialist, language: Annotated[Language, Query()] = "ru"
) -> list[CardOut]:
    upload = _upload(upload_id, user)
    if upload.sample is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    return [_card_out(card, n, language) for n, card in enumerate(upload.sample)]


@router.post("/uploads/{upload_id}/check", status_code=status.HTTP_202_ACCEPTED)
async def start_check(upload_id: uuid.UUID, body: ChoicesIn, user: Specialist) -> JobOut:
    """Start finding what loading the whole file would do, and every card it would make,
    without writing anything."""
    return _start(_upload(upload_id, user), user, "check", body.choices)


@router.get("/uploads/{upload_id}/cards")
async def list_cards(upload_id: uuid.UUID, user: Specialist) -> list[CardSummaryOut]:
    """The cards of the check, a line each: the specialist opens any of them."""
    found = _checked(_upload(upload_id, user))
    return [CardSummaryOut(number=card.number, **summary(card, n)) for n, card in enumerate(found)]


@router.get("/uploads/{upload_id}/cards/{n}")
async def get_card(
    upload_id: uuid.UUID,
    n: int,
    user: Specialist,
    language: Annotated[Language, Query()] = "ru",
) -> CardOut:
    """One card of the check by its place in the list: no client's data in the address."""
    found = _checked(_upload(upload_id, user))
    if not 0 <= n < len(found):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    return _card_out(found[n], n, language)


@router.post("/uploads/{upload_id}/import", status_code=status.HTTP_202_ACCEPTED)
async def start_import(upload_id: uuid.UUID, body: ChoicesIn, user: Specialist) -> JobOut:
    """Load the checked file into the CRM: the specialist has looked through its cards."""
    upload = _upload(upload_id, user)
    if upload.cards is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "import_not_checked")
    if _chosen(body.choices) != _chosen(upload.choices or {}):
        # The cards she looked through were made with other choices: checked again first.
        raise HTTPException(status.HTTP_409_CONFLICT, "import_choices_changed")
    return _start(upload, user, "import", upload.choices or {})


@router.get("/jobs")
async def running_jobs(user: Specialist) -> list[JobOut]:
    """The workspace's run still going: the page shows it after a reload."""
    assert user.tenant_id is not None
    return [_job_out(job) for job in import_jobs.running(user.tenant_id)]


@router.get("/jobs/{job_id}")
async def get_job(job_id: uuid.UUID, user: Specialist) -> JobOut:
    """How far a run is, with its report once done. Another workspace's run, or one the
    server lost in a restart, is not found."""
    assert user.tenant_id is not None
    job = import_jobs.get(job_id, user.tenant_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "import_job_not_found")
    return _job_out(job)


@router.get("")
async def list_runs(user: Specialist, session: TenantSession) -> list[RunSummary]:
    rows = await session.execute(
        select(ImportRun, User.email)
        .outerjoin(User, User.id == ImportRun.created_by)
        .order_by(ImportRun.created_at.desc())
        .limit(HISTORY_LIMIT)
    )
    return [
        RunSummary(
            id=run.id,
            kind=run.kind,
            file_name=run.file_name,
            rows=run.rows,
            imported=run.report.get("imported", 0),
            skipped_count=run.report.get("skipped_count", 0),
            warnings_count=run.report.get("warnings_count", 0),
            created_by=email,
            created_at=run.created_at,
        )
        for run, email in rows
    ]


@router.get("/template")
async def download_template(
    user: Specialist, session: TenantSession, language: Language = "ru"
) -> Response:
    """The empty workbook of the format with the workspace's lists, for the AI."""
    assert user.tenant_id is not None
    tenant = await session.get(Tenant, user.tenant_id)
    assert tenant is not None
    content = template(
        await workspace_lists(session, language),
        language=language,
        workspace=tenant.name,
        base_currency=tenant.base_currency,
        applicant_data=await _applicant_data(session, user),
    )
    name = "VisaCRM-шаблон.xlsx" if language == "ru" else "VisaCRM-template.xlsx"
    return Response(
        content, media_type=XLSX, headers={"Content-Disposition": content_disposition(name)}
    )


@router.post("/export")
async def export_data(
    body: ExportIn, user: Specialist, system: SystemSession, session: TenantSession
) -> Response:
    """The workspace in one file of the format (docs/data-format.md → «Выгрузка»): a copy
    to keep, to check the CRM against, or to load back. Only the owner, with her account's
    password; the request is a POST, so nothing of it is in an address. The log gets one
    event with the counts, and the export with passwords one more: how many were shown."""
    assert user.tenant_id is not None
    if body.format == "json":
        # Before the password: with the flag off there is nothing to confirm.
        _json_only()
    await _confirm(system, user, body)
    tenant = await session.get_one(Tenant, user.tenant_id)
    made = await export(
        session,
        tenant=tenant,
        modules=await _modules(session, user),
        language=body.language,
        with_passwords=body.with_passwords,
        file_format=body.format,
    )
    record(
        session,
        AuditAction.DATA_EXPORTED,
        actor=user,
        details={"rows": made.rows, "with_passwords": body.with_passwords, "format": body.format},
    )
    if body.with_passwords:
        record(
            session,
            AuditAction.VAULT_PASSWORDS_EXPORTED,
            actor=user,
            details={"count": made.passwords},
        )
    await session.commit()
    day = (await workspace_today(session, user.tenant_id)).isoformat()
    if body.language == "ru":
        kind = "выгрузка-с-паролями" if body.with_passwords else "выгрузка"
    else:
        kind = "export-with-passwords" if body.with_passwords else "export"
    return Response(
        made.content,
        media_type=XLSX if body.format == "xlsx" else "application/json",
        headers={
            "Content-Disposition": content_disposition(f"VisaCRM-{kind}-{day}.{body.format}"),
            # The file holds every client's data: no browser or proxy keeps a copy.
            "Cache-Control": "no-store",
        },
    )


@router.get("/prompt")
async def get_prompt(
    user: Specialist,
    session: TenantSession,
    language: Annotated[Language, Query()] = "ru",
    volume: Annotated[Volume, Query()] = "main",
) -> PromptOut:
    """The universal prompt (docs/import-prompt.md) in the interface's language. With JSON on,
    the one for a JSON file of the volume, with the workspace's lists; otherwise the one for the
    template."""
    if not get_settings().import_json_enabled:
        on = await _applicant_data(session, user)
        return PromptOut(text=import_prompt(language, applicant_data=on))
    lists = await _guide_lists(session, user, language)
    on = await _applicant_data(session, user)
    return PromptOut(text=json_prompt(language, volume, lists, applicant_data=on))


@router.get("/format")
async def get_format(
    user: Specialist,
    session: TenantSession,
    language: Annotated[Language, Query()] = "ru",
    volume: Annotated[Volume, Query()] = "main",
) -> FormatOut:
    """The description of the JSON file (docs/data-format.md → «Версия 2») for the volume, as
    the page shows it to the specialist or her own script's author."""
    _json_only()
    lists = await _guide_lists(session, user, language)
    on = await _applicant_data(session, user)
    titles = {name: title for name, title, _ in LIST_TITLES}
    return FormatOut(
        rules=rules(language),
        sections=[
            SectionOut(
                name=s.name,
                title=s.title,
                what=s.what,
                where=s.where,
                extra=s.extra,
                lines=[
                    FieldLineOut(
                        fields=list(line.fields),
                        required=list(line.required),
                        extra=line.extra,
                        what=line.what,
                        how=line.how,
                    )
                    for line in s.lines
                ],
            )
            for s in guide(volume, language, applicant_data=on)
        ],
        values=[ValueOut(kind=k, how=h, example=e) for k, h, e in values(language)],
        currency=lists.currency,
        directions=[
            DirectionOut(country=d.country, code=d.code, submission=d.submission, cities=d.cities)
            for d in lists.directions
        ],
        lists=[
            ListOut(name=name, title=titles[name][0 if language == "ru" else 1], values=items)
            for name, items in lists_of(lists, volume)
        ],
    )


@router.get("/example")
async def download_example(
    user: Specialist,
    session: TenantSession,
    language: Annotated[Language, Query()] = "ru",
    volume: Annotated[Volume, Query()] = "main",
) -> Response:
    """A JSON file of the format with invented clients, for the volume: what a file looks like
    for the AI or a script to follow. It loads into an empty workspace without a mistake."""
    _json_only()
    made = example(
        volume,
        language,
        applicant_data=await _applicant_data(session, user),
        france_window=await counts_france_window(session),
    )
    content = json.dumps(made, ensure_ascii=False, indent=2) + "\n"
    words = {"ru": ("пример", "основное", "всё"), "en": ("example", "main", "all")}[language]
    name = f"VisaCRM-{words[0]}-{words[1] if volume == 'main' else words[2]}.json"
    return Response(
        content.encode(),
        media_type="application/json",
        headers={"Content-Disposition": content_disposition(name)},
    )


@router.get("/{run_id}")
async def get_run(run_id: uuid.UUID, user: Specialist, session: TenantSession) -> ReportOut:
    run = await session.get(ImportRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    return _report_out(run, run.report, saved=True)
