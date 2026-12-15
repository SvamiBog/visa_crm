"""the access a specialist gives her Claude, and the client's «do not send to Claude» mark

Backlog 3.20.1 (EP-49a, docs/decisions/claude-connector.md):

- `connector_grants`: one connection of one Claude app to one account — the rights chosen
  (crm.read, or crm.read crm.write), the version, language and hash of the consent text,
  the three confirmations (all true, held by a check too), the version of the data set and
  the 90-day limit. The account is named with (user_id, tenant_id), so it is always one of
  the workspace's own; removing the account removes its grants.
- `connector_tokens`: the authorization code, the access and the refresh tokens of a
  grant, as SHA-256 hashes only, with (grant_id, tenant_id) to their grant. Revoking a
  grant deletes it, and its tokens with it.
- Both are sign-in rows like the login sessions (0007, 0043): tenant_isolation as every
  table with tenant_id has, and over it a restrictive policy: only the system scope (the
  OAuth endpoints, the settings) makes or changes a row; the specialist's scope reaches
  the rows of her workspace to end them, an employee's only their own.
- `contacts.not_for_claude`: the client objected to the AI assistant (GDPR art. 21); the
  connector gives out neither them nor their cases. Off for every client; the card's
  switch is backlog 3.20.8.

Deploy: two new tables and a column with a constant default (no rewrite of contacts).

Downgrade: the tables and the column go; every connection must be made again, and every
client's objection (the «do not send to Claude» mark) is lost: export them first.

Revision ID: 0056
Revises: 0055
Create Date: 2026-12-15

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0056"
down_revision: str | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Kept inline (not imported from app code) so this migration never changes after merge.
SYSTEM = "current_setting('app.system', true) = 'on'"
SPECIALIST = "app_employee_id() IS NULL"
LOCK_TIMEOUT = "10s"
URL_LENGTH = 2048


def enable_tenant_rls(table: str) -> None:
    """Rows are visible only to their tenant (app.tenant_id) or to the system scope."""
    rule = f"{SYSTEM} OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({rule}) WITH CHECK ({rule})")


def sign_in_scope(table: str, reach: str) -> None:
    """On top of tenant_isolation, as for sessions (0043): only the system scope writes."""
    op.execute(
        f"CREATE POLICY sign_in_scope ON {table} AS RESTRICTIVE "
        f"USING ({SYSTEM} OR {reach}) WITH CHECK ({SYSTEM})"
    )


def upgrade() -> None:
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    op.create_table(
        "connector_grants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.String(length=URL_LENGTH), nullable=False),
        sa.Column("redirect_uri", sa.String(length=URL_LENGTH), nullable=False),
        sa.Column("resource", sa.String(length=URL_LENGTH), nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("consent_version", sa.SmallInteger(), nullable=False),
        sa.Column("consent_language", sa.String(length=2), nullable=False),
        sa.Column("consent_hash", sa.String(length=64), nullable=False),
        sa.Column("dataset_version", sa.SmallInteger(), nullable=False),
        sa.Column("team_plan_confirmed", sa.Boolean(), nullable=False),
        sa.Column("country_confirmed", sa.Boolean(), nullable=False),
        sa.Column("clients_informed", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "scope IN ('crm.read', 'crm.read crm.write')",
            name=op.f("ck_connector_grants_known_scope"),
        ),
        sa.CheckConstraint(
            "team_plan_confirmed AND country_confirmed AND clients_informed",
            name=op.f("ck_connector_grants_all_confirmed"),
        ),
        sa.CheckConstraint(
            "consent_language IN ('ru', 'en')", name=op.f("ck_connector_grants_known_language")
        ),
        sa.CheckConstraint(
            "consent_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_connector_grants_sha256_hash")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_connector_grants_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "tenant_id"],
            ["users.id", "users.tenant_id"],
            name="fk_connector_grants_user_id_same_tenant",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connector_grants")),
        sa.UniqueConstraint("id", "tenant_id", name="uq_connector_grants_id_tenant"),
    )
    op.create_index(
        op.f("ix_connector_grants_tenant_id"), "connector_grants", ["tenant_id"], unique=False
    )
    op.create_index(
        op.f("ix_connector_grants_user_id"), "connector_grants", ["user_id"], unique=False
    )

    op.create_table(
        "connector_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("grant_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("code_challenge", sa.String(length=128), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "kind IN ('code', 'access', 'refresh')", name=op.f("ck_connector_tokens_known_kind")
        ),
        sa.CheckConstraint(
            "(kind = 'code') = (code_challenge IS NOT NULL)",
            name=op.f("ck_connector_tokens_challenge_of_code"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_connector_tokens_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["grant_id", "tenant_id"],
            ["connector_grants.id", "connector_grants.tenant_id"],
            name="fk_connector_tokens_grant_id_same_tenant",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connector_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_connector_tokens_token_hash")),
    )
    op.create_index(
        op.f("ix_connector_tokens_tenant_id"), "connector_tokens", ["tenant_id"], unique=False
    )
    op.create_index(
        op.f("ix_connector_tokens_grant_id"), "connector_tokens", ["grant_id"], unique=False
    )

    enable_tenant_rls("connector_grants")
    sign_in_scope("connector_grants", f"{SPECIALIST} OR user_id = app_employee_id()")
    enable_tenant_rls("connector_tokens")
    sign_in_scope("connector_tokens", SPECIALIST)

    op.add_column(
        "contacts",
        sa.Column("not_for_claude", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.execute("SET LOCAL lock_timeout TO DEFAULT")


def downgrade() -> None:
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    op.drop_column("contacts", "not_for_claude")
    op.drop_index(op.f("ix_connector_tokens_grant_id"), table_name="connector_tokens")
    op.drop_index(op.f("ix_connector_tokens_tenant_id"), table_name="connector_tokens")
    op.drop_table("connector_tokens")
    op.drop_index(op.f("ix_connector_grants_user_id"), table_name="connector_grants")
    op.drop_index(op.f("ix_connector_grants_tenant_id"), table_name="connector_grants")
    op.drop_table("connector_grants")
    op.execute("SET LOCAL lock_timeout TO DEFAULT")
