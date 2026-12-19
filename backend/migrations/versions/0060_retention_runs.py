"""retention: the deletion log (backlog 3.16.2, EN-07)

Every run of a rule of the retention register (app/core/retention.py) writes a row: which
rule and its version, the workspace (empty for the platform's cleanups), when it started
and ended, how it ended («done», «partial», «failed» with the error's type, never its text)
and how many rows or clients were due, removed, left and put off. No client's name, id or
value: the log is the proof that the terms are kept (GDPR art. 5(2), 28(3)(h); decision
«Реестр сроков хранения и журнал удалений»).

- Only the system scope writes it (a restrictive policy on INSERT), with times of now: a
  row dated in the past would else be deletable at once. Nobody changes a row (UPDATE
  revoked from visacrm_app, and a trigger that holds for the owner too, short of dropping
  it), and a row may go only once its term is over: the end of the fifth year after the
  UTC year its run started (the same trigger, and a restrictive policy for the system
  scope on DELETE).
- A workspace reads its own rows (tenant_isolation); an employee's session reads none
  (employee_scope), the specialist's block is the owner's only. The platform's rows have no
  workspace and only the system scope sees them.
- No foreign key to tenants: the rows stay after «delete all data» (app/core/erase.py →
  KEPT_TABLES) and after the workspace itself goes (EP-23b), or nothing would show it went.

Deploy: a new table nobody reads yet; the old worker writes nothing to it.

Downgrade: the table, its trigger and function go, and the log with them.

Revision ID: 0060
Revises: 0059
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0060"
down_revision: str | None = "0059"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Kept inline (not imported from app code) so this migration never changes after merge.
TABLE = "retention_runs"
SYSTEM = "current_setting('app.system', true) = 'on'"
NO_EMPLOYEE = "app_employee_id() IS NULL"
# A row is kept to the end of the fifth year after the UTC year its run started.
TERM_OVER = (
    "date_trunc('year', {row}.started_at AT TIME ZONE 'UTC') + interval '6 years' "
    "<= now() AT TIME ZONE 'UTC'"
)
LOCK_TIMEOUT = "10s"


def enable_tenant_rls(table: str) -> None:
    """Rows are visible only to their tenant (app.tenant_id) or to the system scope."""
    rule = f"{SYSTEM} OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({rule}) WITH CHECK ({rule})")


def upgrade() -> None:
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("rule", sa.String(length=40), nullable=False),
        sa.Column("rule_version", sa.SmallInteger(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outcome", sa.String(length=8), nullable=False),
        sa.Column("error", sa.String(length=80), nullable=True),
        sa.Column("due", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("removed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("remaining", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("postponed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint("rule ~ '^[a-z][a-z_]*$'", name=op.f("ck_retention_runs_rule_plain")),
        sa.CheckConstraint("rule_version > 0", name=op.f("ck_retention_runs_version_positive")),
        sa.CheckConstraint(
            "outcome IN ('done', 'partial', 'failed')", name=op.f("ck_retention_runs_outcome_known")
        ),
        # The error's type, never its text: a database error quotes the row.
        sa.CheckConstraint(
            "error IS NULL OR error ~ '^[A-Za-z_][A-Za-z0-9_]*$'",
            name=op.f("ck_retention_runs_error_plain"),
        ),
        sa.CheckConstraint(
            "(outcome = 'failed') = (error IS NOT NULL)",
            name=op.f("ck_retention_runs_error_when_failed"),
        ),
        sa.CheckConstraint("ended_at >= started_at", name=op.f("ck_retention_runs_ends_after")),
        # «partial» is exactly a run that left something due; a failed one may have too.
        sa.CheckConstraint(
            "outcome = 'failed' OR (outcome = 'partial') = (remaining > 0)",
            name=op.f("ck_retention_runs_partial_when_left"),
        ),
        sa.CheckConstraint(
            "due >= 0 AND removed >= 0 AND remaining >= 0 AND postponed >= 0",
            name=op.f("ck_retention_runs_counts_not_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_retention_runs")),
    )
    # The last runs of a rule in a workspace (the blocks of 3.16.2), the platform's (tenant_id
    # IS NULL is the same index), and a workspace's whole log (EP-23b). Under RLS the planner
    # takes the latest run for one row and scans the pair: the reads bound it by time.
    op.create_index(
        "ix_retention_runs_tenant_rule_started",
        TABLE,
        ["tenant_id", "rule", sa.text("started_at DESC")],
    )
    # «Последнее удаление»: the latest run that removed something, whenever it was.
    op.create_index(
        "ix_retention_runs_tenant_rule_removed",
        TABLE,
        ["tenant_id", "rule", sa.text("started_at DESC")],
        postgresql_where=sa.text("removed > 0"),
    )
    # The daily cleanup of rows past their term.
    op.create_index("ix_retention_runs_started_at", TABLE, ["started_at"])

    enable_tenant_rls(TABLE)
    op.execute(
        f"CREATE POLICY system_inserts ON {TABLE} AS RESTRICTIVE FOR INSERT WITH CHECK ({SYSTEM})"
    )
    op.execute(
        f"CREATE POLICY system_deletes ON {TABLE} AS RESTRICTIVE FOR DELETE USING ({SYSTEM})"
    )
    op.execute(
        f"CREATE POLICY employee_scope ON {TABLE} AS RESTRICTIVE "
        f"USING ({NO_EMPLOYEE}) WITH CHECK ({NO_EMPLOYEE})"
    )
    op.execute(f"REVOKE UPDATE, TRUNCATE ON {TABLE} FROM visacrm_app")
    term_over = TERM_OVER.format(row="OLD")
    op.execute(
        f"""
        CREATE FUNCTION retention_runs_kept() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                -- The clock, not now(): a cleanup writes its row at the end of the
                -- transaction that removed the data, which may run for minutes.
                IF NEW.started_at < clock_timestamp() - interval '1 day'
                    OR NEW.ended_at > clock_timestamp() + interval '1 minute' THEN
                    RAISE EXCEPTION 'retention_runs takes runs of now only';
                END IF;
                RETURN NEW;
            END IF;
            IF TG_OP = 'DELETE' AND {term_over} THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'retention_runs keeps its rows until their term is over';
        END
        $$
        """
    )
    op.execute(
        f"CREATE TRIGGER retention_runs_no_change BEFORE INSERT OR UPDATE OR DELETE ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION retention_runs_kept()"
    )
    op.execute(
        f"CREATE TRIGGER retention_runs_no_truncate BEFORE TRUNCATE ON {TABLE} "
        "FOR EACH STATEMENT EXECUTE FUNCTION retention_runs_kept()"
    )
    op.execute("SET LOCAL lock_timeout TO DEFAULT")


def downgrade() -> None:
    op.drop_table(TABLE)
    op.execute("DROP FUNCTION retention_runs_kept()")
