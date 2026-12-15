"""the queue of background jobs

Backlog 4.1.1 (EN-05a, docs/decisions/platform-and-stack.md → «Фоновые задачи: очередь в
Postgres и воркер»): background work ran inside the web process (the rates, the passport
purge) or in its memory (the import), so the site could run only one copy of itself and a
restart lost what ran. `background_jobs` is the queue: a job is added in the transaction of
the action that needs it, and the worker (app/worker.py) takes it with FOR UPDATE SKIP
LOCKED, so two workers never take the same one.

- tenant_id is the workspace the job runs for, in that workspace's scope; empty for the
  platform's own jobs. ON DELETE CASCADE: a removed workspace leaves no jobs.
- One live job per key in each workspace and among the platform's jobs (a partial unique
  index over (tenant_id, key) of the queued and running ones, NULLS NOT DISTINCT): a
  scheduled job exists once however many workers start, and no workspace's key can take
  the platform's or another workspace's.
- lease_id names the run that holds a running job: only that run finishes or extends it.
  Checks tie the state to its columns: a running job has a lease, a finished one a time.
- The payload holds ids and short technical facts only, as the audit log's details do.
- RLS: tenant_isolation, as every table with tenant_id has, so a workspace sees and adds
  only its own jobs, and deletes them («delete all data», app/core/erase.py, finds its
  tables by tenant_id). Over it, restrictive policies: only the system scope (the worker)
  changes a row; a workspace adds a job only as a fresh one, waiting from now on, never
  tried, unlocked; an employee's session has no rows here at all (as with the
  subscription payments, migration 0043): a job runs with the whole workspace's rows. A
  platform job (empty tenant_id) is the system scope's alone.

Deploy: the table is new and nothing reads it yet. The FK to tenants takes a short lock on
it; lock_timeout makes the migration give up and the deploy retry rather than queue every
login behind it.

Downgrade: the table and whatever jobs wait in it go.

Revision ID: 0056
Revises: 0055
Create Date: 2026-12-15

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0056"
down_revision: str | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Kept inline (not imported from app code) so this migration never changes after merge.
TABLE = "background_jobs"
SYSTEM = "current_setting('app.system', true) = 'on'"
FRESH = (
    "state = 'queued' AND attempts = 0 AND locked_until IS NULL AND lease_id IS NULL "
    "AND error IS NULL AND finished_at IS NULL AND run_after >= now()"
)
NO_EMPLOYEE = "app_employee_id() IS NULL"
KEY_TAKEN = "key IS NOT NULL AND state IN ('queued', 'running')"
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
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("key", sa.String(length=128), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("state", sa.String(length=16), server_default="queued", nullable=False),
        sa.Column(
            "run_after", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_id", sa.Uuid(), nullable=True),
        sa.Column("error", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'done', 'failed')",
            name=op.f("ck_background_jobs_state_known"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_background_jobs_attempts_not_negative")),
        sa.CheckConstraint(
            "(state = 'running') = (locked_until IS NOT NULL) "
            "AND (state = 'running') = (lease_id IS NOT NULL)",
            name=op.f("ck_background_jobs_running_holds_lease"),
        ),
        sa.CheckConstraint(
            "(state IN ('done', 'failed')) = (finished_at IS NOT NULL)",
            name=op.f("ck_background_jobs_finished_when"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(payload) = 'object'", name=op.f("ck_background_jobs_payload_object")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_background_jobs_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_background_jobs")),
    )
    op.create_index(op.f("ix_background_jobs_tenant_id"), TABLE, ["tenant_id"])
    op.create_index(
        "uq_background_jobs_key",
        TABLE,
        ["tenant_id", "key"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text(KEY_TAKEN),
    )
    op.create_index(
        "ix_background_jobs_due",
        TABLE,
        ["run_after"],
        postgresql_where=sa.text("state = 'queued'"),
    )
    op.create_index(
        "ix_background_jobs_lease",
        TABLE,
        ["locked_until"],
        postgresql_where=sa.text("state = 'running'"),
    )
    enable_tenant_rls(TABLE)
    op.execute(
        f"CREATE POLICY system_update ON {TABLE} AS RESTRICTIVE FOR UPDATE "
        f"USING ({SYSTEM}) WITH CHECK ({SYSTEM})"
    )
    op.execute(
        f"CREATE POLICY fresh_insert ON {TABLE} AS RESTRICTIVE FOR INSERT "
        f"WITH CHECK ({SYSTEM} OR ({FRESH}))"
    )
    op.execute(
        f"CREATE POLICY employee_scope ON {TABLE} AS RESTRICTIVE "
        f"USING ({NO_EMPLOYEE}) WITH CHECK ({NO_EMPLOYEE})"
    )
    op.execute("SET LOCAL lock_timeout TO DEFAULT")


def downgrade() -> None:
    op.drop_table(TABLE)
