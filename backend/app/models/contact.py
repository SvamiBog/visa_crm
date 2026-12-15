"""Contact (контакт): a person who came to the specialist. Lives longer than any case.

Spec: docs/clients-module.md → «Карточка контакта». Personal data: never in logs, URLs
or audit details (only ids there).
"""

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.user import account_fk


class DocumentKind(StrEnum):
    """A signed paper kept as a file in the contact's card."""

    CONSENT = "consent"  # consent to personal data processing
    CONTRACT = "contract"


class Messenger(StrEnum):
    """A messenger besides Telegram, for clients who are not there."""

    WHATSAPP = "whatsapp"
    VIBER = "viber"


def _same_tenant(table: str, column: str, parent: str, ondelete: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        [column, "tenant_id"],
        [f"{parent}.id", f"{parent}.tenant_id"],
        ondelete=ondelete,
        name=f"fk_{table}_{column}_same_tenant",
    )


class Contact(Base):
    __tablename__ = "contacts"
    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_contacts_id_tenant"),
        # A number may be on several cards, a family's (backlog 1.24): the duplicate warning
        # and the import look cards up by it.
        Index(
            "ix_contacts_tenant_phone",
            "tenant_id",
            "phone",
            postgresql_where=text("phone IS NOT NULL"),
        ),
        _same_tenant("contacts", "lead_channel_id", "lead_channels", "RESTRICT"),
        _same_tenant("contacts", "partner_id", "partners", "RESTRICT"),
        # The whole names are joined from the parts (app/core/names.py).
        CheckConstraint("last_name IS NOT NULL OR first_name IS NOT NULL", name="has_name"),
        CheckConstraint(
            "full_name = concat_ws(' ', last_name, first_name, middle_name)",
            name="full_name_joined",
        ),
        CheckConstraint(
            "full_name_latin IS NOT DISTINCT FROM "
            "nullif(concat_ws(' ', last_name_latin, first_name_latin), '')",
            name="full_name_latin_joined",
        ),
        account_fk("contacts", "created_by"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    # ФИО: the surname, the given name, the patronymic; the surname or the given name is
    # enough. full_name is the three joined: what lists show and the search looks in.
    last_name: Mapped[str | None] = mapped_column(String(200))
    first_name: Mapped[str | None] = mapped_column(String(200))
    middle_name: Mapped[str | None] = mapped_column(String(200))
    full_name: Mapped[str] = mapped_column(Text)
    # As in the passport, for forms: the surname and the given names, and the two joined.
    last_name_latin: Mapped[str | None] = mapped_column(String(200))
    first_name_latin: Mapped[str | None] = mapped_column(String(200))
    full_name_latin: Mapped[str | None] = mapped_column(Text)
    # E.164: "+" and 8–15 digits (app/core/phone.py).
    phone: Mapped[str | None] = mapped_column(String(16))
    # Username without "@" or a display name.
    telegram: Mapped[str | None] = mapped_column(String(64))
    messenger: Mapped[Messenger | None] = mapped_column(
        Enum(Messenger, name="messenger", values_callable=lambda e: [m.value for m in e])
    )
    messenger_contact: Mapped[str | None] = mapped_column(String(64))
    email: Mapped[str | None] = mapped_column(String(320))
    birth_date: Mapped[date | None] = mapped_column(Date)
    lead_channel_id: Mapped[uuid.UUID | None]
    partner_id: Mapped[uuid.UUID | None]
    # Consent to personal data processing and the contract: signed with every client who
    # needs them. A child needs neither, an adult of a family with one contract no contract
    # of their own: the specialist marks it, and the contract reminder does not come up
    # (backlog 1.15.20). A signed paper outweighs the mark.
    consent_signed_on: Mapped[date | None] = mapped_column(Date)
    contract_number: Mapped[str | None] = mapped_column(String(50))
    contract_signed_on: Mapped[date | None] = mapped_column(Date)
    consent_not_required: Mapped[bool] = mapped_column(server_default=text("false"))
    contract_not_required: Mapped[bool] = mapped_column(server_default=text("false"))
    # Consultation questionnaire answers and the passport (app/core/questionnaire.py).
    questionnaire: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # The home address and the occupation with the employer or school, for the Schengen
    # form (backlog 2.4.2, app/core/applicant_data.py): written only from a case's page and
    # gone with the client's last case. Apart from the questionnaire, so the card's answer
    # does not carry them; `applicant_data_at` is when they last changed or were removed.
    applicant_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    applicant_data_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The passport is removed a week after the decision (app/core/passport_purge.py), not
    # before this day: «Отложить» or the first run after the release.
    passport_kept_until: Mapped[date | None] = mapped_column(Date)
    # The first run only: its list shows from the release day, not two days before.
    passport_notice_from: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[uuid.UUID | None]
    # The client objected to the AI assistant (GDPR art. 21): the Claude connector gives out
    # neither them nor their cases (backlog 3.20.1; the card's switch is 3.20.8).
    not_for_claude: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ContactNote(Base):
    """A dated entry in the contact's timeline (лента заметок)."""

    __tablename__ = "contact_notes"
    __table_args__ = (
        _same_tenant("contact_notes", "contact_id", "contacts", "CASCADE"),
        Index("ix_contact_notes_contact_created", "contact_id", "created_at"),
        account_fk("contact_notes", "author_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    contact_id: Mapped[uuid.UUID]
    body: Mapped[str] = mapped_column(Text)
    author_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ContactDocument(Base):
    """A file of the consent or the contract (backlog 1.2). The row describes it; the content
    lives encrypted in the file storage under documents/<tenant>/<id> (app/core/documents.py).
    """

    __tablename__ = "contact_documents"
    __table_args__ = (
        _same_tenant("contact_documents", "contact_id", "contacts", "CASCADE"),
        Index("ix_contact_documents_contact_created", "contact_id", "created_at"),
        account_fk("contact_documents", "uploaded_by"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    contact_id: Mapped[uuid.UUID]
    kind: Mapped[DocumentKind] = mapped_column(
        Enum(DocumentKind, name="document_kind", values_callable=lambda e: [m.value for m in e])
    )
    # As uploaded, cleaned (app/core/documents.py → clean_file_name).
    file_name: Mapped[str] = mapped_column(String(200))
    # Found from the file's first bytes, not taken from the browser.
    content_type: Mapped[str] = mapped_column(String(50))
    # Of the file itself, before encryption.
    size_bytes: Mapped[int] = mapped_column(Integer)
    uploaded_by: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
