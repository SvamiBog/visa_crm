"""daily counters of the work in each workspace, for the admin's overview

Backlog 3.9.1 (EP-24a, docs/decisions/platform-analytics-and-admin.md): the admin sees which
workspaces work without reading what they hold. `workspace_activity_days` keeps, per
workspace and day (in the workspace's time zone), how many events of each action and kind
of record its specialist or her employees wrote to the audit log: no email, IP, record id or
name. Employees are summed under one role.

- Filled by a trigger on each INSERT into `audit_events`, in the transaction of the action
  itself: none of the hundred calls of `audit.record()` changes, and the log is never read
  for analytics. Not counted: events without an author of that workspace (the admin's
  actions on it, the system's runs) and the failed logins with the lockout after them.
- A deferred constraint trigger: the counter is written at COMMIT, after every statement of
  the action. Its row lock lasts microseconds, and two actions can no longer deadlock on a
  counter and a business row together (database review, 11.12.2026: an immediate trigger
  held the counter from the audit row to the commit).
- The trigger's function runs as its owner (SECURITY DEFINER, pg_temp last on its path), so
  no session of the app may write the table itself: the app role has no INSERT or UPDATE on
  it. A failure to count is a warning in the database's log and never stops the action it
  counts: the function's own block rolls back only the counter. That block is a
  subtransaction per counted event, so a bulk change writes one summary event, as the
  import does, not one per row.
- Only the system scope (the admin panel) reads it: tenant_isolation, as every table with
  tenant_id has, and over it a restrictive policy for the system scope alone. A workspace's
  own session sees no row of it, its own included.

Counting starts with this migration; the past is not rebuilt from the log. The counters are
the platform's data about the work, not the workspace's: «delete all data» keeps them
(app/core/erase.py → KEPT_TABLES); they go with the workspace itself (ON DELETE CASCADE),
and removing those older than 13 months is EN-07's. An index on the day serves the reads
across all workspaces (the last 28 days, the first day counted).

Deploy: CREATE TRIGGER locks audit_events; if the running version holds an audit insert
longer, the migration gives up after lock_timeout and the deploy is retried, instead of
every audited request queueing behind it.

Downgrade: the trigger, its function and the table go; the counters are lost.

Revision ID: 0054
Revises: 0053
Create Date: 2026-12-11

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0054"
down_revision: str | None = "0053"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Kept inline (not imported from app code) so this migration never changes after merge.
APP_ROLE = "visacrm_app"
TABLE = "workspace_activity_days"
SYSTEM = "current_setting('app.system', true) = 'on'"
FUNCTION = "count_workspace_activity()"
LOCK_TIMEOUT = "10s"
# A failed login is the security log's, not the workspace's work.
NOT_COUNTED = ("auth.login_failed", "auth.account_locked")


def enable_tenant_rls(table: str) -> None:
    """Rows are visible only to their tenant (app.tenant_id) or to the system scope."""
    rule = f"{SYSTEM} OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({rule}) WITH CHECK ({rule})")


def upgrade() -> None:
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    op.create_table(
        TABLE,
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=32), server_default="", nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("events", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.CheckConstraint(
            "role IN ('specialist', 'employee')", name=op.f(f"ck_{TABLE}_role_of_workspace")
        ),
        sa.CheckConstraint("events > 0", name=op.f(f"ck_{TABLE}_events_positive")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f(f"fk_{TABLE}_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "tenant_id", "day", "action", "target_type", "role", name=op.f(f"pk_{TABLE}")
        ),
    )
    op.create_index(op.f(f"ix_{TABLE}_day"), TABLE, ["day"])
    enable_tenant_rls(TABLE)
    op.execute(
        f"CREATE POLICY system_only ON {TABLE} AS RESTRICTIVE "
        f"USING ({SYSTEM}) WITH CHECK ({SYSTEM})"
    )
    op.execute(f"REVOKE INSERT, UPDATE ON {TABLE} FROM {APP_ROLE}")

    not_counted = ", ".join(f"'{action}'" for action in NOT_COUNTED)
    op.execute(
        f"""
        CREATE FUNCTION {FUNCTION} RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            who text;
            on_day date;
        BEGIN
            IF NEW.tenant_id IS NULL OR NEW.actor_id IS NULL
                OR NEW.action IN ({not_counted}) THEN
                RETURN NULL;
            END IF;
            -- An admin has no workspace (users.admin_has_no_tenant): no row here.
            SELECT u.role::text, (NEW.occurred_at AT TIME ZONE t.timezone)::date
              INTO who, on_day
              FROM users u JOIN tenants t ON t.id = u.tenant_id
             WHERE u.id = NEW.actor_id AND u.tenant_id = NEW.tenant_id;
            IF who IS NULL THEN
                RETURN NULL;
            END IF;
            INSERT INTO {TABLE} AS w (tenant_id, day, action, target_type, role)
            VALUES (NEW.tenant_id, on_day, NEW.action, coalesce(NEW.target_type, ''), who)
            ON CONFLICT (tenant_id, day, action, target_type, role)
            DO UPDATE SET events = w.events + 1;
            RETURN NULL;
        EXCEPTION WHEN OTHERS THEN
            -- The work goes on uncounted; the code alone, no data of the event.
            RAISE WARNING 'workspace activity not counted: %', SQLSTATE;
            RETURN NULL;
        END $$
        """
    )
    op.execute(f"REVOKE EXECUTE ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {APP_ROLE}")
    # The WHEN clause spares the uncounted events the function and its subtransaction; the
    # function checks the same again.
    op.execute(
        f"""
        CREATE CONSTRAINT TRIGGER audit_events_count_activity AFTER INSERT ON audit_events
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        WHEN (NEW.tenant_id IS NOT NULL AND NEW.actor_id IS NOT NULL
              AND NEW.action NOT IN ({not_counted}))
        EXECUTE FUNCTION {FUNCTION}
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER audit_events_count_activity ON audit_events")
    op.execute(f"DROP FUNCTION {FUNCTION}")
    op.drop_table(TABLE)
