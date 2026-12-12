"""Daily counters of the work in each workspace (backlog 3.9.1, EP-24a): how many events of
each action and kind of record the specialist or her employees wrote to the audit log on a
day. No email, IP, record id or name; employees are summed under one role.

A trigger on `audit_events` fills the table at commit (migration 0054); only the system scope
reads it and no session of the app writes it. «Delete all data» keeps it (app/core/erase.py):
it is the platform's data about the work, and goes with the workspace itself. Read by
app/api/overview.py through app/core/platform_pulse.py.
"""

import uuid
from datetime import date

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class WorkspaceActivityDay(Base):
    __tablename__ = "workspace_activity_days"
    __table_args__ = (
        CheckConstraint("role IN ('specialist', 'employee')", name="role_of_workspace"),
        CheckConstraint("events > 0", name="events_positive"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    # The day in the workspace's time zone; indexed for the reads across all workspaces.
    day: Mapped[date] = mapped_column(Date, primary_key=True, index=True)
    action: Mapped[str] = mapped_column(String(64), primary_key=True)
    # The kind of record (contact, country_rule, …); empty when the event names none.
    target_type: Mapped[str] = mapped_column(String(32), primary_key=True, server_default="")
    # specialist or employee: employees are summed.
    role: Mapped[str] = mapped_column(String(16), primary_key=True)
    events: Mapped[int] = mapped_column(Integer, server_default=text("1"))
