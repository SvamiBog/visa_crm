"""the file waiting for import and its runs in the database

Backlog 4.1.3 (EN-05b; docs/decisions/clients-and-cases.md → «Файл импорта ждёт в базе,
зашифрованный ключом кабинета»): the file a specialist uploads for import, its sample and
check, and how far a run has come lived in the memory of the one web process, so a restart
lost them and the site could not run two copies. Now they are rows the worker and every
copy of the web service read.

- import_uploads: the workspace's file waiting for import, one per workspace (a unique
  index on tenant_id). The file, its cards, the check's report and the choices made for
  unknown values hold the clients' data: they are stored sealed with the workspace's key
  (AES-GCM, app/core/import_uploads.py); only the file's name, its sheets with their rows
  and the number of clients are plain, as the import history keeps them.
- import_jobs: a sample, a check or an import of a file and how far it is. The report it
  ends with and the choices a check runs with are sealed too; client_ip is the address of
  the request that started it, for the audit event the run records (as audit_events.ip).
  upload_id is cleared when the file goes (loaded, cancelled, replaced); the run stays for
  the page to collect.
- RLS: tenant_isolation, as every table with tenant_id has, so «delete all data»
  (app/core/erase.py) takes them too; over it employee_scope as in migration 0057: only
  the workspace's owner imports, an employee's session has no rows here.

background_jobs (debt Д-69, the import being the first job of a workspace): the payload
stays small (ids only) and the key a plain name, by CHECK, whatever a caller passes.

login_client_tries (backlog 4.1.4): the failed logins of each client's address, counted
in the database instead of the memory of the one web process, so every copy of the web
service counts the same tries. The address is an HMAC with the site's SECRET_KEY, never
the address itself. No workspace: only the system scope (the login) reads and writes it.

Deploy: the tables are new and nothing reads them yet; the two checks validate the few
rows of the queue. lock_timeout makes the migration give up and the deploy retry rather
than queue the workspace's writes behind it. A file waiting in the memory of the old web
process is lost this one last time: the page asks for it again.

Downgrade: the tables and whatever waits in them go, with every import.run job; the
checks go. The counts of failed logins go too: a client starts again from none.

Revision ID: 0059
Revises: 0058
Create Date: 2026-12-16

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0059"
down_revision: str | None = "0058"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Kept inline (not imported from app code) so this migration never changes after merge.
UPLOADS = "import_uploads"
RUNS = "import_jobs"
SYSTEM = "current_setting('app.system', true) = 'on'"
NO_EMPLOYEE = "app_employee_id() IS NULL"
LOCK_TIMEOUT = "10s"
TRIES = "login_client_tries"
PAYLOAD_LIMIT = 4096
KEY_PATTERN = "^[a-z0-9_.:-]+$"


def enable_tenant_rls(table: str) -> None:
    """Rows are visible only to their tenant (app.tenant_id) or to the system scope."""
    rule = f"{SYSTEM} OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({rule}) WITH CHECK ({rule})")
    op.execute(
        f"CREATE POLICY employee_scope ON {table} AS RESTRICTIVE "
        f"USING ({NO_EMPLOYEE}) WITH CHECK ({NO_EMPLOYEE})"
    )


def upgrade() -> None:
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    # First, before the new tables' keys lock tenants and users: a wait here for the queue
    # holds no login.
    op.create_check_constraint(
        op.f("ck_background_jobs_payload_small"),
        "background_jobs",
        f"pg_column_size(payload) <= {PAYLOAD_LIMIT}",
    )
    op.create_check_constraint(
        op.f("ck_background_jobs_key_plain"),
        "background_jobs",
        f"key IS NULL OR key ~ '{KEY_PATTERN}'",
    )
    op.create_table(
        UPLOADS,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("file_name", sa.String(length=200), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("sheets", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("clients", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("sample", sa.LargeBinary(), nullable=True),
        sa.Column("cards", sa.LargeBinary(), nullable=True),
        sa.Column("report", sa.LargeBinary(), nullable=True),
        sa.Column("choices", sa.LargeBinary(), nullable=True),
        sa.Column(
            "used_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("size >= 0 AND clients >= 0", name=op.f("ck_import_uploads_counts")),
        sa.CheckConstraint(
            "jsonb_typeof(sheets) = 'array'", name=op.f("ck_import_uploads_sheets_array")
        ),
        sa.CheckConstraint(
            "(cards IS NULL) = (report IS NULL) AND (cards IS NULL) = (choices IS NULL)",
            name=op.f("ck_import_uploads_checked_whole"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_import_uploads_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_uploads")),
        sa.UniqueConstraint("id", "tenant_id", name="uq_import_uploads_id_tenant"),
        sa.UniqueConstraint("tenant_id", name="uq_import_uploads_tenant_id"),
    )
    op.create_table(
        RUNS,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("upload_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="running", nullable=False),
        sa.Column("file_name", sa.String(length=200), nullable=False),
        sa.Column("rows_done", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rows_total", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("stop_requested", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("error", sa.String(length=64), nullable=True),
        sa.Column("result", sa.LargeBinary(), nullable=True),
        sa.Column("run_choices", sa.LargeBinary(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("client_ip", sa.String(length=45), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind IN ('sample', 'check', 'import')", name=op.f("ck_import_jobs_kind_known")
        ),
        sa.CheckConstraint(
            "status IN ('running', 'done', 'failed', 'stopped')",
            name=op.f("ck_import_jobs_status_known"),
        ),
        sa.CheckConstraint(
            "rows_done >= 0 AND rows_total >= 0", name=op.f("ck_import_jobs_rows_not_negative")
        ),
        sa.CheckConstraint(
            "(status = 'running') = (finished_at IS NULL)",
            name=op.f("ck_import_jobs_finished_when"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_import_jobs_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["upload_id", "tenant_id"],
            ["import_uploads.id", "import_uploads.tenant_id"],
            name="fk_import_jobs_upload_id_same_tenant",
            ondelete="SET NULL (upload_id)",
        ),
        sa.ForeignKeyConstraint(
            ["created_by", "tenant_id"],
            ["users.id", "users.tenant_id"],
            name="fk_import_jobs_created_by_same_tenant",
            ondelete="SET NULL (created_by)",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_jobs")),
    )
    op.create_index(op.f("ix_import_jobs_tenant_id"), RUNS, ["tenant_id"])
    op.create_index(op.f("ix_import_jobs_upload_id"), RUNS, ["upload_id"])
    op.create_index(
        "ix_import_jobs_finished",
        RUNS,
        ["finished_at"],
        postgresql_where=sa.text("status <> 'running'"),
    )
    enable_tenant_rls(UPLOADS)
    enable_tenant_rls(RUNS)

    op.create_table(
        TRIES,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("client", sa.LargeBinary(), nullable=False),
        sa.Column(
            "tried_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "octet_length(client) = 32", name=op.f("ck_login_client_tries_client_is_a_hash")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_login_client_tries")),
    )
    op.create_index("ix_login_client_tries_client_tried_at", TRIES, ["client", "tried_at"])
    op.create_index("ix_login_client_tries_tried_at", TRIES, ["tried_at"])
    op.execute(f"ALTER TABLE {TRIES} ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY system_only ON {TRIES} USING ({SYSTEM}) WITH CHECK ({SYSTEM})")

    op.execute("SET LOCAL lock_timeout TO DEFAULT")


def downgrade() -> None:
    # The older code knows no import.run: its jobs would wait in the queue for good.
    op.execute("DELETE FROM background_jobs WHERE kind = 'import.run'")
    op.drop_constraint(op.f("ck_background_jobs_key_plain"), "background_jobs", type_="check")
    op.drop_constraint(op.f("ck_background_jobs_payload_small"), "background_jobs", type_="check")
    op.drop_table(TRIES)
    op.drop_table(RUNS)
    op.drop_table(UPLOADS)
