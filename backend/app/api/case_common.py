"""What the cases, clients and queues routers share about cases (backlog 3.13.2): access
to the cases module, a case read by its id, the case as the API gives it and what cases hold
before they are deleted. It lives outside the routers, so that no router takes code from
another and editing one cannot break the others unseen. The rules of deleting cases are in
app/core/case_deletion.py.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.appointments import AttemptOut, QueueEntryOut, appointments_of, average_waits
from app.api.bookings import BookingOut, bookings_of
from app.api.deps import CurrentUser, require_module, workspace_today
from app.core.cases import appeal_until
from app.core.finance import money
from app.models import (
    ApplicationAttempt,
    Booking,
    BookingType,
    CaseExpense,
    CaseFinance,
    CasePayment,
    CaseStage,
    Consultation,
    Contact,
    CountryRule,
    EmailOwner,
    EmployeeCase,
    PackageItem,
    PartnerTermsType,
    VacIdentifierType,
    VisaCase,
    VisaEntries,
    VisaOutcome,
    WaitingListEntry,
)
from app.models.dictionaries import Hall

# A user of the cases module. app/api/contacts.py has its own Member, of the clients module.
Member = Annotated[CurrentUser, Depends(require_module("cases"))]


class GroupMember(BaseModel):
    case_id: uuid.UUID
    number: int
    contact_id: uuid.UUID
    full_name: str
    destination_id: uuid.UUID
    stage: CaseStage
    # The member's own result: the case form offers the same result only to those
    # without one (pilot fix 7).
    outcome: VisaOutcome | None = None


class CaseSource(BaseModel):
    """The consultation a case was opened from and whose it was (pilot fix 2)."""

    consultation_id: uuid.UUID
    held_on: date
    contact_id: uuid.UUID
    full_name: str


class CaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    number: int
    contact_id: uuid.UUID
    group_id: uuid.UUID | None
    consultation_id: uuid.UUID | None
    previous_case_id: uuid.UUID | None
    destination_id: uuid.UUID
    purpose_id: uuid.UUID | None
    submission_country_id: uuid.UUID
    visa_center_id: uuid.UUID | None
    registrar_id: uuid.UUID | None
    hall: Hall | None
    stage: CaseStage
    submission_on: date | None
    questionnaire_due_on: date | None
    questionnaire_received_on: date | None
    documents_due_on: date | None
    outcome: VisaOutcome | None
    decided_on: date | None
    visa_entries: VisaEntries | None
    visa_valid_from: date | None
    visa_valid_to: date | None
    stay_days: int | None
    after_appeal: bool
    created_at: datetime
    # The other cases of the submission group.
    group: list[GroupMember] = []
    # Its consultation, when the user sees whose it was.
    source: CaseSource | None = None
    # From the country rules: does the consulate accept appeals (None: not known), and
    # the last day to appeal a refusal.
    appeals_accepted: bool | None = None
    appeal_until: date | None = None
    # Number and email the visa center knows the client by.
    vac_number: str | None
    application_email: str | None
    application_email_owner: EmailOwner | None
    # From the country rule: how the appointment is got and what the number is.
    booking_type: BookingType | None = None
    identifier_type: VacIdentifierType | None = None
    window_days: int | None = None
    queue_entries: list[QueueEntryOut] = []
    attempts: list[AttemptOut] = []
    # Average days from the queue to the letter for this country, city and purpose.
    average_wait_days: int | None = None
    # Hotels and the flight booking for the document package.
    bookings: list[BookingOut] = []


async def load_case(session: AsyncSession, case_id: uuid.UUID) -> VisaCase:
    """RLS hides other workspaces' rows, so their ids are simply not found."""
    case = await session.get(VisaCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    return case


async def sources_of(session: AsyncSession, cases: list[VisaCase]) -> dict[uuid.UUID, CaseSource]:
    """The consultation each case was opened from, with whose it was (pilot fix 2). RLS
    hides a consultation and a card an employee does not see: then there is no source,
    so a name never reaches them through the link."""
    ids = {c.consultation_id for c in cases if c.consultation_id is not None}
    if not ids:
        return {}
    found = {
        consultation_id: CaseSource(
            consultation_id=consultation_id, held_on=held_on, contact_id=contact_id, full_name=name
        )
        for consultation_id, held_on, contact_id, name in await session.execute(
            select(
                Consultation.id, Consultation.held_on, Consultation.contact_id, Contact.full_name
            )
            .join(Contact, Contact.id == Consultation.contact_id)
            .where(Consultation.id.in_(ids))
        )
    }
    return {
        c.id: found[c.consultation_id]
        for c in cases
        if c.consultation_id is not None and c.consultation_id in found
    }


async def cases_out(session: AsyncSession, cases: list[VisaCase]) -> list[CaseOut]:
    """Cases with their group members and the appeal rules of their country pair."""
    group_ids = {c.group_id for c in cases if c.group_id is not None}
    members: dict[uuid.UUID, list[GroupMember]] = {}
    if group_ids:
        rows = await session.execute(
            select(VisaCase, Contact.full_name)
            .join(Contact, Contact.id == VisaCase.contact_id)
            .where(VisaCase.group_id.in_(group_ids))
            .order_by(VisaCase.number)
        )
        for member, name in rows:
            assert member.group_id is not None
            members.setdefault(member.group_id, []).append(
                GroupMember(
                    case_id=member.id,
                    number=member.number,
                    contact_id=member.contact_id,
                    full_name=name,
                    destination_id=member.destination_id,
                    stage=member.stage,
                    outcome=member.outcome,
                )
            )
    pairs = {(c.destination_id, c.submission_country_id) for c in cases}
    rules: dict[tuple[uuid.UUID, uuid.UUID], CountryRule] = {}
    if pairs:
        for rule in await session.scalars(
            select(CountryRule).where(
                tuple_(CountryRule.destination_id, CountryRule.submission_id).in_(list(pairs))
            )
        ):
            rules[(rule.destination_id, rule.submission_id)] = rule

    today = await workspace_today(session, cases[0].tenant_id) if cases else None
    appointments = await appointments_of(session, cases, today) if today else {}
    bookings = await bookings_of(session, cases, today) if today else {}
    waits = await average_waits(session) if cases else {}
    sources = await sources_of(session, cases)

    result = []
    for case in cases:
        out = CaseOut.model_validate(case)
        if case.group_id is not None:
            out.group = [m for m in members[case.group_id] if m.case_id != case.id]
        out.queue_entries, out.attempts = appointments.get(case.id, ([], []))
        out.bookings = bookings.get(case.id, [])
        out.source = sources.get(case.id)
        wait = waits.get((case.destination_id, case.visa_center_id, case.purpose_id))
        out.average_wait_days = wait[0] if wait else None
        rule = rules.get((case.destination_id, case.submission_country_id))
        if rule is not None:
            out.booking_type = rule.booking_type
            out.identifier_type = rule.identifier_type
            out.window_days = rule.window_days
            out.appeals_accepted = rule.appeals_accepted
            out.appeal_until = appeal_until(
                case.outcome,
                case.decided_on,
                case.after_appeal,
                rule.appeal_deadline_days if rule.appeals_accepted else None,
            )
        result.append(out)
    return result


async def cases_of(session: AsyncSession, contact_id: uuid.UUID) -> list[CaseOut]:
    """A contact's cases for the card, newest first."""
    cases = list(
        await session.scalars(
            select(VisaCase)
            .where(VisaCase.contact_id == contact_id)
            .order_by(VisaCase.number.desc())
        )
    )
    return await cases_out(session, cases)


class CaseContents(BaseModel):
    """What cases hold, for the question before they are deleted: they go at once with all
    of it (owner's decision 2026-11-24). Counts; the payments' sum is in the workspace's
    base currency."""

    payments: int
    payments_total: Decimal
    expenses: int
    # Talons a registrar charged: his balance changes when they go.
    talons: int
    # Partner payouts marked as paid.
    partner_payouts: int
    attempts: int
    queue_entries: int
    package_items: int
    bookings: int
    outcomes: int
    employees: int
    # Cases with a price, a prepayment, a consultation credit or the partner's terms and no
    # money moved: they go too, and the client's balance with them (backlog 1.15.12).
    terms: int


async def case_contents(session: AsyncSession, cases: ColumnElement[bool]) -> CaseContents:
    """What the cases matching `cases` hold (one case, or all of a client's)."""
    ids = select(VisaCase.id).where(cases)

    async def count(model: Any, *where: ColumnElement[bool]) -> int:
        query = select(func.count()).select_from(model).where(model.case_id.in_(ids), *where)
        return await session.scalar(query) or 0

    total = await session.scalar(
        select(func.sum(CasePayment.amount_base)).where(CasePayment.case_id.in_(ids))
    )
    outcomes = await session.scalar(
        select(func.count()).select_from(VisaCase).where(cases, VisaCase.outcome.is_not(None))
    )
    return CaseContents(
        payments=await count(CasePayment),
        payments_total=money(total or Decimal(0)),
        expenses=await count(CaseExpense),
        talons=await count(CaseFinance, CaseFinance.registrar_fee_amount.is_not(None)),
        partner_payouts=await count(CaseFinance, CaseFinance.partner_paid_on.is_not(None)),
        attempts=await count(ApplicationAttempt),
        queue_entries=await count(WaitingListEntry),
        package_items=await count(PackageItem),
        bookings=await count(Booking),
        outcomes=outcomes or 0,
        employees=await count(EmployeeCase),
        terms=await count(
            CaseFinance,
            or_(
                CaseFinance.price.is_not(None),
                CaseFinance.prepayment.is_not(None),
                CaseFinance.consultation_credit > 0,
                CaseFinance.partner_terms.in_([PartnerTermsType.PERCENT, PartnerTermsType.FIXED]),
            ),
        ),
    )
