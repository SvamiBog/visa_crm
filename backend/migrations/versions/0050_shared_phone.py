"""a phone may be on several cards of a workspace: a family shares one number

The specialist's answer to question 33 and the owner's decision of 2026-11-26
(docs/decisions.md → «Ответы визовика (2026-11-26)», backlog 1.24): a number another card
already has is a warning with a choice, as a shared Telegram nick is, instead of «one phone,
one card». The unique index uq_contacts_tenant_phone (0012) goes; a plain index on the same
columns stays for the duplicate check and the import's lookup by number. The table keeps its
RLS and employee_scope policies; contact_phone_taken (0031) needs no change.

Deploy: in the moments between this migration and the new version taking the traffic, the
previous version still refuses a shared number (its check reads the cards, not the index),
so nothing breaks.

Downgrade puts the unique index back. Once two cards of a workspace share a number it
cannot: it would have to take the phone off a client's card. Then it stops with an error
that says how many numbers are shared and changes nothing; give those cards their own
numbers (or clear one) first, in the card's form. Their ids, without the numbers, are

    SELECT tenant_id, array_agg(id ORDER BY created_at) FROM contacts
    WHERE phone IS NOT NULL GROUP BY tenant_id, phone HAVING count(*) > 1

Revision ID: 0050
Revises: 0049
Create Date: 2026-11-28

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0050"
down_revision: str | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HAS_PHONE = sa.text("phone IS NOT NULL")


def upgrade() -> None:
    op.drop_index("uq_contacts_tenant_phone", table_name="contacts", postgresql_where=HAS_PHONE)
    op.create_index(
        "ix_contacts_tenant_phone", "contacts", ["tenant_id", "phone"], postgresql_where=HAS_PHONE
    )


def downgrade() -> None:
    # No card is written between the check and the unique index: a duplicate slipping in
    # would fail the index with the number itself in the error. Only a count goes into the
    # message, never a number or a client.
    op.execute("LOCK TABLE contacts IN SHARE MODE")
    op.execute(
        """
DO $$
DECLARE shared integer;
BEGIN
    SELECT count(*) INTO shared FROM (
        SELECT 1 FROM contacts WHERE phone IS NOT NULL
        GROUP BY tenant_id, phone HAVING count(*) > 1
    ) AS numbers;
    IF shared > 0 THEN
        RAISE EXCEPTION 'cannot downgrade 0050: % phone numbers are on several cards', shared
            USING HINT = 'Give each of those cards its own number or clear it first '
                         '(the query is in the docstring of 0050_shared_phone.py).';
    END IF;
END
$$
"""
    )
    op.drop_index("ix_contacts_tenant_phone", table_name="contacts", postgresql_where=HAS_PHONE)
    op.create_index(
        "uq_contacts_tenant_phone",
        "contacts",
        ["tenant_id", "phone"],
        unique=True,
        postgresql_where=HAS_PHONE,
    )
