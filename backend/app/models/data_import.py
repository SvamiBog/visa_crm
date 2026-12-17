"""Import of the specialist's spreadsheets (backlog 1.14, 1.21): the runs with their
reports and which records each spreadsheet row became, so a repeated import updates them
instead of adding duplicates. The old import's remembered column mappings went with it
(migration 0049).

The file waiting for import and its sample, check and import as they run (backlog 4.1.3,
migration 0059) are rows too, so every copy of the web service and the worker see them;
what holds the clients' data is sealed with the workspace's key (app/core/import_uploads.py,
app/core/import_jobs.py).
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, deferred, mapped_column

from app.core.db import Base
from app.models.user import account_fk


class ImportKind(StrEnum):
    """What a spreadsheet becomes (docs/clients-module.md → «Импорт из текущих таблиц»)."""

    CONSULTATIONS = "consultations"  # contacts and their consultations
    CASES = "cases"  # «Клиенты в работе»: contacts and cases, accounts to the vault
    QUEUE = "queue"  # Poland, Latvia, Italy: waiting list entries
    ATTEMPTS = "attempts"  # France: windowed applications
    BOOKINGS = "bookings"  # Booking: hotel bookings of cases
    # The VisaCRM data format (backlog 1.21): one workbook with every sheet. The kinds
    # above are the old column-mapping import (1.14, 1.16), kept for its run history.
    WORKBOOK = "workbook"


def _kind_enum() -> Enum:
    return Enum(ImportKind, name="import_kind", values_callable=lambda e: [m.value for m in e])


class ImportRun(Base):
    """One import with its report: counts, skipped rows and warnings by row number and
    column header — no cell values."""

    __tablename__ = "import_runs"
    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_import_runs_id_tenant"),
        account_fk("import_runs", "created_by"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[ImportKind] = mapped_column(_kind_enum())
    file_name: Mapped[str] = mapped_column(String(200))
    sheet: Mapped[str | None] = mapped_column(String(100))
    rows: Mapped[int] = mapped_column(Integer)
    report: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ImportRow(Base):
    """A spreadsheet row seen before: its key (a hash of the kind, the person and what
    tells their rows apart) and the ids of the records it became."""

    __tablename__ = "import_rows"
    __table_args__ = (
        UniqueConstraint("tenant_id", "kind", "key", name="uq_import_rows_key"),
        ForeignKeyConstraint(
            ["run_id", "tenant_id"],
            ["import_runs.id", "import_runs.tenant_id"],
            ondelete="CASCADE",
            name="fk_import_rows_run_id_same_tenant",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[ImportKind] = mapped_column(_kind_enum())
    key: Mapped[str] = mapped_column(String(64))
    # The last run that wrote the row.
    run_id: Mapped[uuid.UUID] = mapped_column(index=True)
    entities: Mapped[dict[str, str]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ImportUpload(Base):
    """The workspace's file waiting for import (backlog 1.22, 4.1.3): one per workspace. The
    file, the cards, the check's report and the choices are sealed with the workspace's key;
    the name, the sheets and the count of clients are plain, as the history keeps them."""

    __tablename__ = "import_uploads"
    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_import_uploads_id_tenant"),
        UniqueConstraint("tenant_id", name="uq_import_uploads_tenant_id"),
        CheckConstraint("size >= 0 AND clients >= 0", name="counts"),
        CheckConstraint("jsonb_typeof(sheets) = 'array'", name="sheets_array"),
        CheckConstraint(
            "(cards IS NULL) = (report IS NULL) AND (cards IS NULL) = (choices IS NULL)",
            name="checked_whole",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    file_name: Mapped[str] = mapped_column(String(200))
    size: Mapped[int] = mapped_column(Integer)
    # [[sheet title, rows], …]
    sheets: Mapped[list[Any]] = mapped_column(JSONB)
    clients: Mapped[int] = mapped_column(Integer)
    # Sealed (app/core/import_uploads.py); read only when a run or a page needs them.
    content: Mapped[bytes] = deferred(mapped_column(LargeBinary, nullable=False))
    sample: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    cards: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    report: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    choices: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ImportJob(Base):
    """A sample, a check or an import of the waiting file, and how far it is (backlog 1.22,
    4.1.3). The worker runs it (the queue's kind import.run) and writes its progress; any
    copy of the web service reads it."""

    __tablename__ = "import_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["upload_id", "tenant_id"],
            ["import_uploads.id", "import_uploads.tenant_id"],
            ondelete="SET NULL (upload_id)",
            name="fk_import_jobs_upload_id_same_tenant",
        ),
        account_fk("import_jobs", "created_by"),
        CheckConstraint("kind IN ('sample', 'check', 'import')", name="kind_known"),
        CheckConstraint("status IN ('running', 'done', 'failed', 'stopped')", name="status_known"),
        CheckConstraint("rows_done >= 0 AND rows_total >= 0", name="rows_not_negative"),
        CheckConstraint("(status = 'running') = (finished_at IS NULL)", name="finished_when"),
        Index(
            "ix_import_jobs_finished",
            "finished_at",
            postgresql_where=text("status <> 'running'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    upload_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default="running")
    file_name: Mapped[str] = mapped_column(String(200))
    rows_done: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    rows_total: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    stop_requested: Mapped[bool] = mapped_column(Boolean, server_default=false())
    # An error code (errors.* in the locales), never the error's text.
    error: Mapped[str | None] = mapped_column(String(64))
    # The report it ended with, sealed.
    result: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    # The choices a check runs with, sealed: an import runs with those of the file.
    run_choices: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    created_by: Mapped[uuid.UUID | None]
    # The address of the request that started it, for the run's audit event.
    client_ip: Mapped[str | None] = mapped_column(String(45))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
