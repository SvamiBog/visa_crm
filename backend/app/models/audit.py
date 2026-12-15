"""The audit log (журнал действий, backlog 0.8): the events the app records and the
table they are kept in.

Insert-only: a trigger refuses UPDATE, DELETE and TRUNCATE (migration 0005). Written
through app/core/audit.py in the transaction of the action itself. A new event is a value
of AuditAction and its text `audit.action.*` in both locales; `details` holds ids and
short technical facts, never a client's data.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import BigInteger, DateTime, Identity, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class AuditAction(StrEnum):
    LOGIN = "auth.login"
    LOGIN_FAILED = "auth.login_failed"
    ACCOUNT_LOCKED = "auth.account_locked"
    LOGOUT = "auth.logout"
    PASSWORD_CHANGED = "auth.password_changed"
    TWO_FACTOR_ENABLED = "auth.two_factor_enabled"
    TWO_FACTOR_RESET = "auth.two_factor_reset"
    TWO_FACTOR_DISABLED = "auth.two_factor_disabled"
    EMAIL_CHANGE_REQUESTED = "auth.email_change_requested"
    EMAIL_CHANGED = "auth.email_changed"
    # The specialist's Claude got access to her workspace, or lost it (backlog 3.20.1,
    # 3.20.2): details carry the grant's rights, the consent text's version and hash and
    # the reason it ended, never a token.
    CONNECTOR_GRANTED = "auth.connector_granted"
    CONNECTOR_REVOKED = "auth.connector_revoked"
    ADMIN_CREATED = "admin.admin_created"
    SPECIALIST_CREATED = "admin.specialist_created"
    SPECIALIST_BLOCKED = "admin.specialist_blocked"
    SPECIALIST_UNBLOCKED = "admin.specialist_unblocked"
    SPECIALIST_PASSWORD_RESET = "admin.specialist_password_reset"
    SPECIALIST_UPDATED = "admin.specialist_updated"
    # The CRM subscription (roadmap 3.8): tariffs are platform-wide, the rest is logged
    # under the workspace.
    TARIFF_CREATED = "admin.tariff_created"
    TARIFF_UPDATED = "admin.tariff_updated"
    SUBSCRIPTION_UPDATED = "admin.subscription_updated"
    SUBSCRIPTION_PAYMENT_RECORDED = "admin.subscription_payment_recorded"
    SUBSCRIPTION_PAYMENT_DELETED = "admin.subscription_payment_deleted"
    EMPLOYEE_CREATED = "employees.created"
    EMPLOYEE_UPDATED = "employees.updated"
    EMPLOYEE_BLOCKED = "employees.blocked"
    EMPLOYEE_UNBLOCKED = "employees.unblocked"
    EMPLOYEE_PASSWORD_RESET = "employees.password_reset"
    EMPLOYEE_LIMIT_REACHED = "employees.limit_reached"
    # Client data: details carry ids only, never names, phones or note text.
    CONTACT_CREATED = "contacts.created"
    # Opens by an employee, once a card a day (app/core/employee_limits.py).
    CONTACT_VIEWED = "contacts.viewed"
    CONTACT_UPDATED = "contacts.updated"
    # An empty duplicate card removed by the specialist; the id stays in the log.
    CONTACT_DELETED = "contacts.deleted"
    CONTACT_NOTE_ADDED = "contacts.note_added"
    CONTACT_NOTE_EDITED = "contacts.note_edited"
    CONTACT_NOTE_DELETED = "contacts.note_deleted"
    # Links between clients are gone (backlog 1.15.11) and no longer written; the values
    # stay so that the log still reads its old entries.
    CONTACT_LINKED = "contacts.linked"
    CONTACT_UNLINKED = "contacts.unlinked"
    # A file of the consent or the contract: details carry its id and kind, not its name.
    CONTACT_DOCUMENT_ADDED = "contacts.document_added"
    CONTACT_DOCUMENT_OPENED = "contacts.document_opened"
    CONTACT_DOCUMENT_DELETED = "contacts.document_deleted"
    # «Договор / согласие не требуется» marked or cleared (backlog 1.15.20): details carry
    # the paper's kind only.
    CONTACT_PAPER_NOT_REQUIRED = "contacts.paper_not_required"
    CONTACT_PAPER_REQUIRED = "contacts.paper_required"
    CONTACT_TEMPLATE_ADDED = "contacts.template_added"
    CONTACT_TEMPLATE_OPENED = "contacts.template_opened"
    CONTACT_TEMPLATE_REMOVED = "contacts.template_removed"
    QUESTIONNAIRE_UPDATED = "contacts.questionnaire_updated"
    # The passport's data removed after the decision (backlog 2.8): by the daily run (no
    # actor), by «Удалить сейчас», or put off by «Отложить»; details: field names, a date.
    PASSPORT_PURGED = "contacts.passport_purged"
    PASSPORT_PURGED_MANUALLY = "contacts.passport_purged_manually"
    PASSPORT_PURGE_POSTPONED = "contacts.passport_purge_postponed"
    # The client's home address or work for the Schengen form saved, or both removed
    # (backlog 2.4.2): details carry the case, the group and the names of the parts, never
    # their values; a removal with the client's last case says so.
    APPLICANT_DATA_UPDATED = "contacts.applicant_data_updated"
    APPLICANT_DATA_DELETED = "contacts.applicant_data_deleted"
    # A trip for the 90/180 calculator: details carry ids, not countries or dates.
    TRIP_ADDED = "contacts.trip_added"
    TRIP_UPDATED = "contacts.trip_updated"
    TRIP_DELETED = "contacts.trip_deleted"
    CONSULTATION_CREATED = "consultations.created"
    CONSULTATION_UPDATED = "consultations.updated"
    CASE_CREATED = "cases.created"
    CASE_VIEWED = "cases.viewed"
    CASE_UPDATED = "cases.updated"
    CASE_GROUPED = "cases.grouped"
    CASE_UNGROUPED = "cases.ungrouped"
    # A case opened by mistake (pilot fix 1): details carry the contact, number and group.
    CASE_DELETED = "cases.deleted"
    CASE_ACCESS_UPDATED = "cases.access_updated"
    CASE_QUEUED = "cases.queued"
    CASE_QUEUE_UPDATED = "cases.queue_updated"
    CASE_ATTEMPT_SENT = "cases.attempt_sent"
    CASE_ATTEMPT_UPDATED = "cases.attempt_updated"
    BOOKING_ADDED = "cases.booking_added"
    BOOKING_UPDATED = "cases.booking_updated"
    BOOKING_DELETED = "cases.booking_deleted"
    PACKAGE_ITEM_MARKED = "cases.package_item_marked"
    FINANCE_UPDATED = "finances.updated"
    PAYMENT_ADDED = "finances.payment_added"
    PAYMENT_UPDATED = "finances.payment_updated"
    PAYMENT_DELETED = "finances.payment_deleted"
    EXPENSE_ADDED = "finances.expense_added"
    EXPENSE_UPDATED = "finances.expense_updated"
    EXPENSE_DELETED = "finances.expense_deleted"
    TALON_CHARGED = "finances.talon_charged"
    REGISTRAR_PAYMENT_ADDED = "finances.registrar_payment_added"
    REGISTRAR_PAYMENT_UPDATED = "finances.registrar_payment_updated"
    REGISTRAR_PAYMENT_DELETED = "finances.registrar_payment_deleted"
    REMINDER_SETTINGS_UPDATED = "reminders.settings_updated"
    # A spreadsheet import: counts only (app/api/imports.py).
    IMPORT_COMPLETED = "imports.completed"
    # The workspace exported to a file of the format: rows by sheet only.
    DATA_EXPORTED = "imports.exported"
    VAULT_ENTRY_CREATED = "vault.entry_created"
    VAULT_ENTRY_UPDATED = "vault.entry_updated"
    VAULT_ENTRY_DELETED = "vault.entry_deleted"
    VAULT_PASSWORD_REVEALED = "vault.password_revealed"
    # The passwords of the vault written to an export: how many, never which.
    VAULT_PASSWORDS_EXPORTED = "vault.passwords_exported"
    # Reference data; target_type names the reference (country, vac_operator, …).
    REFERENCE_CREATED = "reference.created"
    REFERENCE_UPDATED = "reference.updated"
    # Only a workspace's own direction or city no case uses (backlog 1.20).
    REFERENCE_DELETED = "reference.deleted"
    TEMPLATE_UPLOADED = "templates.uploaded"
    TEMPLATE_UPDATED = "templates.updated"
    TEMPLATE_DELETED = "templates.deleted"
    # All the workspace's data deleted by the specialist (app/core/erase.py): the number of
    # files only.
    WORKSPACE_ERASED = "workspace.erased"
    # The base currency changed and what is kept in it counted again
    # (app/core/base_currency.py): the two currency codes and row counts only.
    BASE_CURRENCY_CHANGED = "workspace.base_currency_changed"


class AuditEvent(Base):
    """Who did what and when. Append-only: the app role cannot update or delete rows,
    and a trigger rejects UPDATE, DELETE and TRUNCATE for everyone (migration 0005)."""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_tenant_id_id", "tenant_id", "id"),
        # An employee's opens of today, counted against their limits (Т.14).
        Index("ix_audit_events_actor_action_time", "actor_id", "action", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Whose workspace the event belongs to; NULL for platform-level events (admins).
    tenant_id: Mapped[uuid.UUID | None]
    actor_id: Mapped[uuid.UUID | None]
    # Copied at the time of the event: the log stays readable if the user changes later.
    actor_email: Mapped[str | None] = mapped_column(String(320))
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))
    # No client personal data here: ids and short technical facts only.
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    ip: Mapped[str | None] = mapped_column(String(45))
