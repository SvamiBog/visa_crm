"""a client may need no contract or consent of their own: the specialist marks it

Pilot (backlog 1.15.20, owner's request 2026-12-10): a child needs neither paper, an adult
of a family with one contract for all needs no contract of their own but gives consent
themselves. The card keeps two marks, «Договор не требуется» and «Согласие на обработку
данных не требуется»: with the first the «Договор не подписан» reminder does not come up,
and the card shows «не требуется» instead of the orange «нет договора» / «не подписано».
Existing rows: no marks, nothing changes. A constant default adds the columns without
rewriting the table.

Downgrade: the columns go; every client is reminded of the contract as before.

contacts already has RLS; the new columns change no policy.

Revision ID: 0053
Revises: 0052
Create Date: 2026-12-10

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0053"
down_revision: str | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = ("contract_not_required", "consent_not_required")


def upgrade() -> None:
    for column in COLUMNS:
        op.add_column(
            "contacts",
            sa.Column(column, sa.Boolean(), server_default=sa.text("false"), nullable=False),
        )


def downgrade() -> None:
    for column in reversed(COLUMNS):
        op.drop_column("contacts", column)
