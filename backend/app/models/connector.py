"""The access a specialist gives her Claude to her workspace (backlog 3.20.1, EP-49a;
docs/decisions/claude-connector.md).

A grant is one connection of one Claude app to one account: the rights she chose, the
version and hash of the text she read, her three confirmations and how long it may live.
Its tokens — the one-time authorization code, the hour's access token and the refresh
token — are kept only as SHA-256 hashes. Revoking a grant deletes it, its tokens with it;
the audit log keeps that it was given and when it ended (auth.connector_granted,
auth.connector_revoked).

Like login sessions (migrations 0007, 0043): only the system scope (the OAuth endpoints,
the settings) makes or changes a row; the specialist's scope reaches her workspace's
rows to end them, an employee's scope only their own.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

# A URL Claude names itself or returns to: the OAuth documents allow long ones.
URL_LENGTH = 2048


class TokenKind(StrEnum):
    CODE = "code"  # the authorization code: once, for 60 seconds
    ACCESS = "access"  # sent with every call to /mcp: one hour
    REFRESH = "refresh"  # buys the next pair: 30 days, once


class ConnectorGrant(Base):
    __tablename__ = "connector_grants"
    __table_args__ = (
        # Target of the tokens' (grant_id, tenant_id) key.
        UniqueConstraint("id", "tenant_id", name="uq_connector_grants_id_tenant"),
        # The account is one of the workspace's own; removing it removes its grants.
        ForeignKeyConstraint(
            ["user_id", "tenant_id"],
            ["users.id", "users.tenant_id"],
            ondelete="CASCADE",
            name="fk_connector_grants_user_id_same_tenant",
        ),
        CheckConstraint("scope IN ('crm.read', 'crm.read crm.write')", name="known_scope"),
        # «Разрешить» stays off until all three are ticked; the database holds it too.
        CheckConstraint(
            "team_plan_confirmed AND country_confirmed AND clients_informed",
            name="all_confirmed",
        ),
        CheckConstraint("consent_language IN ('ru', 'en')", name="known_language"),
        CheckConstraint("consent_hash ~ '^[0-9a-f]{64}$'", name="sha256_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(index=True)
    # The app: the URL of its client metadata document (CIMD), where it came back to, and
    # the address of the resource (/mcp) its tokens are for.
    client_id: Mapped[str] = mapped_column(String(URL_LENGTH))
    redirect_uri: Mapped[str] = mapped_column(String(URL_LENGTH))
    resource: Mapped[str] = mapped_column(String(URL_LENGTH))
    # "crm.read", or "crm.read crm.write" when she allowed edits.
    scope: Mapped[str] = mapped_column(String(32))
    # The text of the screen she allowed it on (app/core/notices/): its version, language
    # and the SHA-256 of the file; and the version of the data set the tools give out.
    consent_version: Mapped[int] = mapped_column(SmallInteger)
    consent_language: Mapped[str] = mapped_column(String(2))
    consent_hash: Mapped[str] = mapped_column(String(64))
    dataset_version: Mapped[int] = mapped_column(SmallInteger)
    team_plan_confirmed: Mapped[bool]
    country_confirmed: Mapped[bool]
    clients_informed: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # 90 days from the connection at most, however often its tokens are refreshed.
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The first token was issued: until then the grant is only a code waiting for Claude.
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The last call with its access token, kept to the minute.
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConnectorToken(Base):
    __tablename__ = "connector_tokens"
    __table_args__ = (
        ForeignKeyConstraint(
            ["grant_id", "tenant_id"],
            ["connector_grants.id", "connector_grants.tenant_id"],
            ondelete="CASCADE",
            name="fk_connector_tokens_grant_id_same_tenant",
        ),
        CheckConstraint("kind IN ('code', 'access', 'refresh')", name="known_kind"),
        # PKCE belongs to the code alone.
        CheckConstraint("(kind = 'code') = (code_challenge IS NOT NULL)", name="challenge_of_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    grant_id: Mapped[uuid.UUID] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(String(8))
    # SHA-256 of the token; the token itself is given out once and never kept.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # The code's PKCE challenge (S256, base64url of a SHA-256: 43 characters).
    code_challenge: Mapped[str | None] = mapped_column(String(128))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # A code exchanged or a refresh token rotated: shown again, it ends the whole grant.
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
