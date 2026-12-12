"""The case's page «Для анкеты» (backlog 2.4.1): the 32 fields of the Schengen visa form with
what the CRM keeps for them (app/core/schengen_form.py), for the specialist to copy into the
consulate's site field by field.

Behind the `FORM_AUTOFILL` flag (off: «not found», as if there were no such page) and the
«clients», «cases» and «form_autofill» modules. The page shows the client's card, so it
opens the card for an employee's daily limit before anything is read, and so it does for
each member of the group whose hotels field 30 borrows. An employee sees the cases given to
them and the rest of their submission groups (employee_scope, migration 0031). Nothing of
the values is logged or written to the audit log beyond the cards' own «opened».
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.consultations import visa_history_of
from app.api.deps import CurrentUser, TenantSession, require_module
from app.core.config import get_settings
from app.core.employee_limits import open_card
from app.core.questionnaire import Questionnaire
from app.core.schengen_form import (
    Applicant,
    Fill,
    FormBooking,
    FormCase,
    Note,
    Part,
    RowKind,
    ValueKind,
    is_listed_hotel,
    schengen_form,
)
from app.core.visa_history import HistoryVisa
from app.models import (
    Booking,
    BookingKind,
    BookingStatus,
    Contact,
    Country,
    VisaCase,
    VisaPurpose,
)


def _switched_on() -> None:
    """Off, the page and its API are not there at all."""
    if not get_settings().form_autofill_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")


router = APIRouter(
    tags=["application-form"],
    # The flag first: while it is off, nobody learns more than «not found».
    dependencies=[
        Depends(_switched_on),
        Depends(require_module("clients")),
        Depends(require_module("cases")),
    ],
)

Member = Annotated[CurrentUser, Depends(require_module("form_autofill"))]


class FormValueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: ValueKind
    # Text, a date, a country's ISO code, the sex (M, F, X) or the purpose's name; null:
    # empty, and `fill` says where to enter it.
    value: str | date | None
    fill: Fill | None
    # Not in Latin letters where the form asks for them: `fill` says where to fix it.
    not_latin: bool
    part: Part | None
    detail: str | None
    starts_on: date | None
    ends_on: date | None
    case_id: uuid.UUID | None
    case_number: int | None
    full_name: str | None


class FormRowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    num: int
    kind: RowKind
    filled: bool
    values: list[FormValueOut]
    notes: list[Note]


class GroupCaseOut(BaseModel):
    """Another applicant of the case's submission group, for a link to their page."""

    case_id: uuid.UUID
    number: int
    full_name: str


class ApplicationFormOut(BaseModel):
    case_id: uuid.UUID
    number: int
    contact_id: uuid.UUID
    full_name: str
    # The case's country (ISO code) and the specialist's purpose.
    destination: str
    purpose: str | None
    group: list[GroupCaseOut]
    filled: int
    kept: int
    rows: list[FormRowOut]


@router.get("/cases/{case_id}/application-form")
async def application_form(
    case_id: uuid.UUID, user: Member, session: TenantSession
) -> ApplicationFormOut:
    # RLS hides other workspaces' cases and an employee's cases not given to them.
    case = await session.get(VisaCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    await open_card(session, user, case.contact_id)
    contact = await session.get(Contact, case.contact_id)
    destination = await session.scalar(
        select(Country.code).where(Country.id == case.destination_id)
    )
    # A case's client is under the same scope as the case, and its country is a reference.
    if contact is None or destination is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    purpose = await session.get(VisaPurpose, case.purpose_id) if case.purpose_id else None
    group = await _group_of(session, case)
    own = await _bookings(session, [case.id])
    # The group's hotels only for a case with none of its own to list.
    borrowed = (
        []
        if any(is_listed_hotel(b.kind, b.status) for b in own)
        else await _group_hotels(session, user, group)
    )
    visas = [
        HistoryVisa(**line.model_dump())
        for line in await visa_history_of(session, contact, with_cases=True)
    ]
    built = schengen_form(
        Applicant(
            last_name_latin=contact.last_name_latin,
            first_name_latin=contact.first_name_latin,
            birth_date=contact.birth_date,
            email=contact.email,
            phone=contact.phone,
            # The questionnaire keeps the passport's fields among its answers.
            passport=Questionnaire.model_validate(contact.questionnaire),
        ),
        FormCase(
            destination=destination,
            purpose_name=purpose.name if purpose else None,
            purpose_kind=purpose.kind if purpose else None,
            case_id=case.id,
        ),
        visas=visas,
        bookings=own,
        group_bookings=borrowed,
    )
    return ApplicationFormOut(
        case_id=case.id,
        number=case.number,
        contact_id=contact.id,
        full_name=contact.full_name,
        destination=destination,
        purpose=purpose.name if purpose else None,
        group=[g for g, _ in group],
        filled=built.filled,
        kept=built.kept,
        rows=[FormRowOut.model_validate(row) for row in built.rows],
    )


async def _group_of(session: AsyncSession, case: VisaCase) -> list[tuple[GroupCaseOut, uuid.UUID]]:
    """The other cases of the case's group by number, with their clients' ids."""
    if case.group_id is None:
        return []
    rows = await session.execute(
        select(VisaCase.id, VisaCase.number, Contact.full_name, Contact.id)
        .join(Contact, Contact.id == VisaCase.contact_id)
        .where(VisaCase.group_id == case.group_id, VisaCase.id != case.id)
        .order_by(VisaCase.number)
    )
    return [
        (GroupCaseOut(case_id=id_, number=number, full_name=name), contact_id)
        for id_, number, name, contact_id in rows
    ]


async def _group_hotels(
    session: AsyncSession, user: CurrentUser, group: list[tuple[GroupCaseOut, uuid.UUID]]
) -> list[FormBooking]:
    """The hotels of the group's other cases. The card of each client whose hotels are shown
    is opened first, by group number, as a family's queue entry does (decisions.md → «Что
    тратит дневной лимит карточек»); a member with no hotel to show costs nothing."""
    if not group:
        return []
    # The same bookings as schengen_form.is_listed_hotel.
    with_hotels = set(
        await session.scalars(
            select(Booking.case_id).where(
                Booking.case_id.in_([g.case_id for g, _ in group]),
                Booking.kind == BookingKind.HOTEL,
                Booking.status != BookingStatus.CANCELLED,
            )
        )
    )
    shown = [(g, contact_id) for g, contact_id in group if g.case_id in with_hotels]
    for _, contact_id in shown:
        await open_card(session, user, contact_id)
    return await _bookings(session, [g.case_id for g, _ in shown], [g for g, _ in shown])


async def _bookings(
    session: AsyncSession, case_ids: list[uuid.UUID], group: list[GroupCaseOut] | None = None
) -> list[FormBooking]:
    """The bookings of these cases; of other cases of the group, marked with whose they are."""
    if not case_ids:
        return []
    whose = {g.case_id: g for g in group or []}
    found = await session.scalars(select(Booking).where(Booking.case_id.in_(case_ids)))
    return [
        FormBooking(
            kind=b.kind,
            status=b.status,
            place=b.place,
            starts_on=b.starts_on,
            ends_on=b.ends_on,
            case_id=b.case_id if b.case_id in whose else None,
            case_number=whose[b.case_id].number if b.case_id in whose else None,
            full_name=whose[b.case_id].full_name if b.case_id in whose else None,
        )
        for b in found
    ]
