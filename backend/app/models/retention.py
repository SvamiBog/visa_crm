"""The deletion log (backlog 3.16.2, EN-07; app/core/retention.py): a row per run of a rule
of the retention register in a workspace, or per run of a platform's cleanup. Counts and the
error's type only, never a client's name, id or value. Only the system scope writes it, no
row changes, a row goes only after its term, and the rows outlive the workspace: no foreign
key to tenants (migration 0060).
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, SmallInteger, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class RunOutcome(StrEnum):
    DONE = "done"
    # Some of what was due is still there (counted in `remaining`).
    PARTIAL = "partial"
    FAILED = "failed"


class RetentionRun(Base):
    __tablename__ = "retention_runs"
    __table_args__ = (
        CheckConstraint("rule ~ '^[a-z][a-z_]*$'", name="rule_plain"),
        CheckConstraint("rule_version > 0", name="version_positive"),
        CheckConstraint("outcome IN ('done', 'partial', 'failed')", name="outcome_known"),
        CheckConstraint("error IS NULL OR error ~ '^[A-Za-z_][A-Za-z0-9_]*$'", name="error_plain"),
        CheckConstraint("(outcome = 'failed') = (error IS NOT NULL)", name="error_when_failed"),
        CheckConstraint("ended_at >= started_at", name="ends_after"),
        CheckConstraint(
            "outcome = 'failed' OR (outcome = 'partial') = (remaining > 0)",
            name="partial_when_left",
        ),
        CheckConstraint(
            "due >= 0 AND removed >= 0 AND remaining >= 0 AND postponed >= 0",
            name="counts_not_negative",
        ),
        Index(
            "ix_retention_runs_tenant_rule_started", "tenant_id", "rule", text("started_at DESC")
        ),
        Index(
            "ix_retention_runs_tenant_rule_removed",
            "tenant_id",
            "rule",
            text("started_at DESC"),
            postgresql_where=text("removed > 0"),
        ),
        Index("ix_retention_runs_started_at", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # The rule's key and version in the register.
    rule: Mapped[str] = mapped_column(String(40))
    rule_version: Mapped[int] = mapped_column(SmallInteger)
    # The workspace; None for a platform's cleanup. Not a foreign key: the row stays after
    # the workspace goes.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column()
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str] = mapped_column(String(8))
    # The error's type (`RuntimeError`), never its text.
    error: Mapped[str | None] = mapped_column(String(80))
    # Due at the start of the run, removed by it, still there after it, put off by the
    # specialist («Отложить»).
    due: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    removed: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    remaining: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    postponed: Mapped[int] = mapped_column(Integer, server_default=text("0"))
