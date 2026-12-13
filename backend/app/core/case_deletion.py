"""Deleting cases with everything they hold (pilot fix 1; owner's decision 2026-11-24 →
«Удаление кейса и карточки со всем содержимым») for the cases and the clients routers
(backlog 3.13.2). No HTTP here: an import writing cards now is import_jobs.ImportRunning,
which the routers answer with 409 «import_running».
"""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import import_jobs
from app.core.audit import record_case
from app.models import AuditAction, SubmissionGroup, Tenant, VisaCase

if TYPE_CHECKING:
    from app.api.deps import CurrentUser


def refuse_while_importing(tenant_id: uuid.UUID | None) -> None:
    """An import writing cards now could put back what a deletion takes away, or stop on a
    case deleted under it."""
    if any(job.kind == "import" for job in import_jobs.running(tenant_id)):
        raise import_jobs.ImportRunning


async def remove_from_group(session: AsyncSession, user: "CurrentUser", case: VisaCase) -> None:
    """The case leaves its group; a group left with one case is dissolved. Only the
    specialist gets here (leave_group, and delete_cases for delete_case and delete_contact)."""
    group_id = case.group_id
    case.group_id = None
    record_case(session, AuditAction.CASE_UNGROUPED, user, case, {"group": str(group_id)})
    await session.flush()
    # The specialist's session sees every case of the group, so this is its real
    # membership: deleting the group clears group_id of every member through the foreign
    # key, past Row-Level Security, and each of them is logged below.
    remaining = list(await session.scalars(select(VisaCase).where(VisaCase.group_id == group_id)))
    if len(remaining) <= 1:
        for member in remaining:
            member.group_id = None
            record_case(session, AuditAction.CASE_UNGROUPED, user, member, {"group": str(group_id)})
        await session.flush()
        group = await session.get(SubmissionGroup, group_id)
        if group is not None:
            await session.delete(group)


async def delete_cases(session: AsyncSession, user: "CurrentUser", cases: list[VisaCase]) -> None:
    """Delete the cases with everything they hold, by the foreign keys (ON DELETE CASCADE):
    payments, expenses, the finances with the talon and the partner payout, attempts, the
    waiting list, package marks, bookings, employees' grants. Vault accounts and templates
    given for them stay with the client (SET NULL); none of the rows that go holds a
    stored file. Each case leaves its group and is logged; the highest number is kept, so
    it is never given again (migration 0038)."""
    if not cases:
        return
    for case in cases:
        group_id = case.group_id
        if group_id is not None:
            await remove_from_group(session, user, case)
        record_case(
            session,
            AuditAction.CASE_DELETED,
            user,
            case,
            {"number": case.number} | ({"group": str(group_id)} if group_id else {}),
        )
    highest = max(case.number for case in cases)
    await session.execute(
        update(Tenant)
        .where(Tenant.id == user.tenant_id)
        .values(max_deleted_case_number=func.greatest(Tenant.max_deleted_case_number, highest))
    )
    await session.execute(delete(VisaCase).where(VisaCase.id.in_([case.id for case in cases])))
