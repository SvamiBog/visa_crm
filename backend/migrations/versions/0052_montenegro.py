"""Montenegro joins the countries reference: Russians and Belarusians need a visa there

Since 1 November 2026 Montenegro asks citizens of Russia and Belarus for a visa, and the
specialist has clients going there: the consultation's «Куда планирует поездку» and the case
form offer every active country, so the row is all they need. Directions with their cities
are each workspace's own (backlog 1.20): she adds «Черногория × Беларусь» herself.

The passport rules are Montenegro's own and the same as Schengen's (gov.me, «Visas»): the
passport issued within the last ten years and valid three months after leaving. Montenegro
is not in the Schengen area, so its days do not count towards 90/180 (schengen_since NULL).

The admin may have added it through the admin panel before this deploy: then the row and
whatever the admin set stay as they are.

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-07

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0052"
down_revision: str | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The migration runs as the database owner, outside the app role: RLS does not apply.
    op.get_bind().execute(
        sa.text(
            "INSERT INTO countries (id, code, name_ru, name_en, consultation_minutes, "
            "passport_max_age_years, passport_valid_after_months) "
            "VALUES (gen_random_uuid(), 'ME', 'Черногория', 'Montenegro', 30, 10, 3) "
            "ON CONFLICT (code) DO NOTHING"
        )
    )


def downgrade() -> None:
    # The country stays: consultations, cases and directions may refer to it by now.
    pass
