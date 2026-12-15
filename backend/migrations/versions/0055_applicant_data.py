"""the address, the work and the trip's dates for the Schengen form

Backlog 2.4.2 (EP-16b, decisions.md → «Данные для анкет»): the form's fields 19, 21–22 and 27
had no place in the CRM. The home address and the occupation with the employer or school
are the person's: one column of the client's card, `applicant_data`, apart from the
consultation's `questionnaire` that the card's answer carries, with the moment it last
changed (`applicant_data_at`, so a window opened before a removal cannot put the data
back). The trip's arrival and departure are the case's: two dates, the departure not
before the arrival.

Existing rows: nothing kept, nothing changes. A constant default adds the JSONB column
without rewriting the table; the dates and the stamp are NULL.

Downgrade: the columns go, and with them whatever addresses, work and dates were entered.

contacts and visa_cases already have RLS and the employee scope; new columns change no
policy.

Revision ID: 0055
Revises: 0054
Create Date: 2026-12-14

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "contacts",
        sa.Column(
            "applicant_data",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "contacts", sa.Column("applicant_data_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("visa_cases", sa.Column("trip_arrival_on", sa.Date(), nullable=True))
    op.add_column("visa_cases", sa.Column("trip_departure_on", sa.Date(), nullable=True))
    op.create_check_constraint(
        op.f("ck_visa_cases_trip_dates_order"),
        "visa_cases",
        "trip_arrival_on IS NULL OR trip_departure_on IS NULL "
        "OR trip_departure_on >= trip_arrival_on",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_visa_cases_trip_dates_order"), "visa_cases", type_="check")
    op.drop_column("visa_cases", "trip_departure_on")
    op.drop_column("visa_cases", "trip_arrival_on")
    op.drop_column("contacts", "applicant_data_at")
    op.drop_column("contacts", "applicant_data")
