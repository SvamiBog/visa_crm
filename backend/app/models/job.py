"""Background jobs (backlog 4.1.1, EN-05a; docs/decisions/platform-and-stack.md → «Фоновые
задачи: очередь в Postgres и воркер»). A job is put in the queue in the transaction of the
action that needs it and runs outside the request, in the worker (app/worker.py, the queue
itself in app/core/jobs.py).

A workspace's job runs in that workspace's scope; tenant_id is empty for the platform's own
jobs (the rates, the passport purge, the queue's cleanup). The payload holds ids and short
technical facts only, as the audit log's details do: never a client's data.

Only the system scope changes a row; a workspace adds its jobs, reads and deletes them
(migration 0057).
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class JobState(StrEnum):
    QUEUED = "queued"  # waits for its run_after
    RUNNING = "running"  # a worker holds it until locked_until
    DONE = "done"
    FAILED = "failed"  # gave up after the last attempt


# When a job holds its key: one such job per key and scope. Literal SQL, also in the
# queries that name the index: a bound parameter there fails once the database plans the
# statement generically (after five runs on one connection).
KEY_TAKEN = "key IS NOT NULL AND state IN ('queued', 'running')"
# The most a payload may take in bytes, and what a key may be made of.
PAYLOAD_LIMIT = 4096
KEY_PATTERN = "^[a-z0-9_.:-]+$"


class BackgroundJob(Base):
    __tablename__ = "background_jobs"
    __table_args__ = (
        CheckConstraint("state IN ('queued', 'running', 'done', 'failed')", name="state_known"),
        CheckConstraint("attempts >= 0", name="attempts_not_negative"),
        # A running job is held by one run until its lease ends; a finished one says when.
        CheckConstraint(
            "(state = 'running') = (locked_until IS NOT NULL) "
            "AND (state = 'running') = (lease_id IS NOT NULL)",
            name="running_holds_lease",
        ),
        CheckConstraint(
            "(state IN ('done', 'failed')) = (finished_at IS NOT NULL)", name="finished_when"
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        # Ids and short facts only (migration 0059, debt Д-69): a payload past this, or a
        # key that is more than a plain name, is refused whatever the caller passes.
        CheckConstraint(f"pg_column_size(payload) <= {PAYLOAD_LIMIT}", name="payload_small"),
        CheckConstraint(f"key IS NULL OR key ~ '{KEY_PATTERN}'", name="key_plain"),
        # One live job per key in each workspace, and one among the platform's own jobs: a
        # scheduled job exists once however many workers start, and no workspace's key
        # touches the platform's or another workspace's.
        Index(
            "uq_background_jobs_key",
            "tenant_id",
            "key",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text(KEY_TAKEN),
        ),
        # The worker's two questions: what is due, and whose lease ran out.
        Index("ix_background_jobs_due", "run_after", postgresql_where=text("state = 'queued'")),
        Index(
            "ix_background_jobs_lease", "locked_until", postgresql_where=text("state = 'running'")
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # Empty for the platform's own jobs.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(64))
    key: Mapped[str | None] = mapped_column(String(128))
    # Ids and short technical facts only.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    state: Mapped[str] = mapped_column(String(16), server_default=JobState.QUEUED.value)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Runs started so far; a scheduled job counts from 0 again after each good run, and its
    # failures keep the count below MAX_ATTEMPTS (app/core/jobs.py), so it does not tell how
    # long the job has been failing.
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The run that holds the job, new at each take: only that run finishes or extends it.
    lease_id: Mapped[uuid.UUID | None]
    # The type of the last error (KeyError, TimeoutError), never its text.
    error: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
