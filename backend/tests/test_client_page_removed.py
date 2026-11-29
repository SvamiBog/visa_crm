"""The client's upload page of backlog 2.9 is gone (2.16, docs/decisions.md → «Отмена формы
загрузки документов клиентов»): the CRM keeps no client files, the package keeps its marks
and dates (2.3). Migration 0051 removes what 2.9 added to the database."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.reminders import ReminderKind

PORTAL_TABLES = {
    "client_links",
    "client_sessions",
    "package_files",
    "portal_notices",
    "portal_consents",
}
CONTROLLER_COLUMNS = {
    "controller_name",
    "controller_address",
    "controller_email",
    "supervisory_authority",
}


async def test_the_database_has_no_client_page_left(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        tables = set(
            await conn.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
        )
        columns = set(
            await conn.scalars(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'tenants'"
                )
            )
        )
        types = set(await conn.scalars(text("SELECT typname FROM pg_type")))
        functions = set(await conn.scalars(text("SELECT proname FROM pg_proc")))
    assert not tables & PORTAL_TABLES
    assert not columns & CONTROLLER_COLUMNS
    assert "package_items" in tables  # the marks and dates stay (2.3)
    assert not types & {
        "code_channel",
        "package_file_source",
        "package_file_status",
        "package_file_return_reason",
        "consent_given_by",
    }
    assert "portal_proof_unchanged" not in functions


def test_needs_attention_has_no_client_uploads() -> None:
    assert "portal_uploads" not in {kind.value for kind in ReminderKind}
