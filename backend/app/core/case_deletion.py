"""Deleting cases with everything they hold (pilot fix 1; owner's decision 2026-11-24 →
«Удаление кейса и карточки со всем содержимым») for the cases and the clients routers
(backlog 3.13.2). No HTTP here: an import writing cards now is import_jobs.ImportRunning,
which the routers answer with 409 «import_running».

The client's home address and work for the Schengen form are kept only while the client
has a case (backlog 2.4.2): the deletion of the last one takes them too.
"""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import import_jobs
from app.core.applicant_data import GROUPS, ApplicantData
from app.core.audit import record, record_case
from app.models import AuditAction, Contact, SubmissionGroup, Tenant, VisaCase

if TYPE_CHECKING:
    from app.api.deps import CurrentUser


async def refuse_while_importing(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    """An import writing cards now could put back what a deletion takes away, or stop on a
    case deleted under it."""
    if await import_jobs.importing(session, tenant_id):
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


async def delete_cases(
    session: AsyncSession,
    user: "CurrentUser",
    cases: list[VisaCase],
    *,
    clients_go: bool = False,
) -> None:
    """Delete the cases with everything they hold, by the foreign keys (ON DELETE CASCADE):
    payments, expenses, the finances with the talon and the partner payout, attempts, the
    waiting list, package marks, bookings, employees' grants. Vault accounts and templates
    given for them stay with the client (SET NULL); none of the rows that go holds a
    stored file. Each case leaves its group and is logged; the highest number is kept, so
    it is never given again (migration 0038). A client left without cases loses the
    address and the work of the page «Для анкеты», unless the clients themselves go next
    (`clients_go`, delete_contact, which has locked its card already)."""
    if not cases:
        return
    contact_ids = sorted({case.contact_id for case in cases})
    if not clients_go:
        # The clients first, as a write of the address or the work locks the client before
        # its case (app/api/applicant_data.py): one waits for the other, and a write that
        # comes second finds the case gone. FOR NO KEY UPDATE: the clients stay. It does not
        # wait for a case being added for the client at this moment (the foreign key only
        # takes KEY SHARE), so such a race clears the address and the work: accepted, they are
        # typed again and nothing leaks.
        await session.execute(
            select(Contact.id)
            .where(Contact.id.in_(contact_ids))
            .order_by(Contact.id)
            .with_for_update(key_share=True)
        )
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
    if not clients_go:
        await _forget_applicant_data(session, user, contact_ids)


async def _forget_applicant_data(
    session: AsyncSession, user: "CurrentUser", contact_ids: list[uuid.UUID]
) -> None:
    """The address and the work of the clients left without a case go; the log names which
    of the two went, never their values."""
    has_case = select(VisaCase.id).where(VisaCase.contact_id == Contact.id).exists()
    contacts = await session.scalars(
        select(Contact)
        .where(Contact.id.in_(contact_ids), ~has_case, Contact.applicant_data != {})
        .execution_options(populate_existing=True)
    )
    for contact in contacts:
        data = ApplicantData.of(contact.applicant_data)
        groups = [group for group in GROUPS if getattr(data, group) is not None]
        contact.applicant_data = {}
        contact.applicant_data_at = func.now()
        record(
            session,
            AuditAction.APPLICANT_DATA_DELETED,
            actor=user,
            target_type="contact",
            target_id=contact.id,
            details={"groups": ",".join(groups), "reason": "last_case"},
        )
