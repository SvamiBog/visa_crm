"""the client's upload page goes: its tables, the login code and the controller details

Backlog 2.16 (docs/decisions.md → «Отмена формы загрузки документов клиентов», owner's
decision 2026-11-26): the form through which clients uploaded documents (2.9, migration
0047) is cancelled, and the CRM keeps no client files. The package keeps its marks and
dates (package_items, 2.3).

Upgrade first removes from the file storage the objects of every file at a checklist item
(package_files): only the test stands have any, production never had the page switched on.
An object that cannot be removed is logged by its key (ids only) and left: no row refers to
it, and it is ciphertext under the workspace's key. Then it drops the page's tables with
their policies and triggers (the links with the login code, the client sessions, the files,
the data notices and the client's marks), the trigger function, the five enum types and the
specialist's details as the data controller on `tenants`, which only the notice used.

Downgrade runs 0047's upgrade again: the same tables, keys, policies, trigger and columns,
empty. The removed files do not come back.

Deploy: the previous version still reads package_files when a workspace is erased, its key
is replaced, or the passport run counts a client's files. Asked in the moments between this
migration and the new version taking the traffic, they answer 500 (the passport run logs
the workspace and tries again in its next round) and work when asked again.

Revision ID: 0051
Revises: 0050 (the shared phone, backlog 1.24)
Create Date: 2026-11-26

"""

import importlib.util
import logging
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision: str = "0051"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# Children before parents.
TABLES = ("portal_consents", "portal_notices", "package_files", "client_sessions", "client_links")
ENUMS = (
    "code_channel",
    "package_file_source",
    "package_file_status",
    "package_file_return_reason",
    "consent_given_by",
)
CONTROLLER_COLUMNS = (
    "controller_name",
    "controller_address",
    "controller_email",
    "supervisory_authority",
)


def _remove_stored_files(bind: sa.Connection) -> None:
    """The files lie under the keys of the card's documents (app/core/documents.py →
    object_key): documents/<tenant_id>/<file_id>."""
    rows = bind.execute(sa.text("SELECT tenant_id, id FROM package_files")).all()
    if not rows:
        return
    # Only a database that has files needs the storage: a new one never imports it.
    from app.core import storage

    try:
        settings = storage._s3_settings()
    except storage.StorageNotConfigured:
        logger.warning("%d stored files of the client page: no storage to remove them", len(rows))
        return
    removed = 0
    for tenant_id, file_id in rows:
        key = f"documents/{tenant_id}/{file_id}"
        if settings is None:  # the in-memory store of local development and tests
            storage.MEMORY.pop(key, None)
            removed += 1
            continue
        try:
            storage._delete(settings, key)
            removed += 1
        except storage.StorageFailed:
            logger.warning("Object %s of the client page was not removed", key)
    logger.info("Removed %d of %d stored files of the client page", removed, len(rows))


def upgrade() -> None:
    bind = op.get_bind()
    _remove_stored_files(bind)
    for table in TABLES:
        op.drop_table(table)
    op.execute("DROP FUNCTION portal_proof_unchanged()")
    for enum in ENUMS:
        op.execute(f"DROP TYPE {enum}")
    for column in CONTROLLER_COLUMNS:
        op.drop_column("tenants", column)


def _revision_0047():
    path = Path(__file__).with_name("0047_client_portal.py")
    spec = importlib.util.spec_from_file_location("revision_0047_client_portal", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def downgrade() -> None:
    _revision_0047().upgrade()
