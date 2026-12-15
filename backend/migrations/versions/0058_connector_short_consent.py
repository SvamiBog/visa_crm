"""the short screen of the Claude connector: no confirmations kept with a grant

The owner's choice of 15.12.2026 (docs/decisions/claude-connector.md → «Короткий экран
подключения»): the consent screen asks only for the rights and a code from the
authenticator app. The plan (Team or Enterprise), the country and the clients' notice are
terms of the specialist's agreement with VisaCRM, checked by the admin before the module
is turned on, so a grant no longer keeps three ticks: the check `all_confirmed` and its
columns go. What she allowed it on stays: the text's version, language and hash, and the
version of the data set.

Existing rows: the grants made under text version 1 lose their three ticks (all true, as
the check held them); the audit log keeps them (`confirmed` in auth.connector_granted).
The code of this revision honours only text version 2, so those grants are refused at their
next use and revoked as `outdated` at her next login or new connection.

Deploy: a constraint and three columns dropped from a small table; no rewrite.

Downgrade: the columns come back, true for the grants of text version 1 (the only ones the
old check let in) and false for the others; the check comes back NOT VALID, so it holds for
every new grant but leaves those rows be. The old code refuses them at their next use and
revokes them as `outdated` at her next login.

Revision ID: 0058
Revises: 0057
Create Date: 2026-12-15

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0058"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOCK_TIMEOUT = "10s"
CONFIRMATIONS = ("team_plan_confirmed", "country_confirmed", "clients_informed")


def upgrade() -> None:
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    op.drop_constraint(op.f("ck_connector_grants_all_confirmed"), "connector_grants", type_="check")
    for column in CONFIRMATIONS:
        op.drop_column("connector_grants", column)
    op.execute("SET LOCAL lock_timeout TO DEFAULT")


def downgrade() -> None:
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    for column in CONFIRMATIONS:
        op.add_column(
            "connector_grants",
            sa.Column(column, sa.Boolean(), server_default=sa.false(), nullable=False),
        )
    op.execute(
        "UPDATE connector_grants SET team_plan_confirmed = true, country_confirmed = true, "
        "clients_informed = true WHERE consent_version = 1"
    )
    for column in CONFIRMATIONS:
        op.alter_column("connector_grants", column, server_default=None)
    op.execute(
        "ALTER TABLE connector_grants ADD CONSTRAINT ck_connector_grants_all_confirmed "
        "CHECK (team_plan_confirmed AND country_confirmed AND clients_informed) NOT VALID"
    )
    op.execute("SET LOCAL lock_timeout TO DEFAULT")
