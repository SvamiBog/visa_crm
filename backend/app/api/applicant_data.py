"""The windows of the page «Для анкеты» that write what the CRM did not keep before (backlog
2.4.2, decisions.md → «Данные для анкет»): the client's home address and work, and the
case's trip dates. The page itself is app/api/application_form.py.

Behind the APPLICANT_DATA flag on top of FORM_AUTOFILL (off: «not found») and the same
modules and access as the page: an employee writes for the cases given to them and the
rest of their groups (employee_scope), and each write opens the client's card for the
daily limit before anything is read. The address and the work are the person's and are
written only through one of their cases, so a client without a case never has them; the
deletion of the last case removes them (app/core/case_deletion.py). The audit log names
the parts that changed, never their values; nothing of them is logged.
"""

import uuid
from collections.abc import Mapping
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, TenantSession, require_module
from app.core.applicant_data import (
    ADDRESS_FIELDS,
    GROUPS,
    WORK_FIELDS,
    Address,
    ApplicantData,
    Work,
    changed_fields,
)
from app.core.audit import record, record_case
from app.core.cases import for_group_member
from app.core.config import get_settings
from app.core.days import Day
from app.core.employee_limits import open_card
from app.models import AuditAction, Contact, Country, VisaCase


def _switched_on() -> None:
    """Off, the windows' API is not there at all; the page shows the rows of 2.4.1."""
    if not get_settings().applicant_data_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")


router = APIRouter(
    tags=["applicant-data"],
    # The flag first: while it is off, nobody learns more than «not found».
    dependencies=[
        Depends(_switched_on),
        Depends(require_module("clients")),
        Depends(require_module("cases")),
    ],
)

Member = Annotated[CurrentUser, Depends(require_module("form_autofill"))]


def _strip(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def _blank_is_none(value: object) -> object:
    return (value.strip() or None) if isinstance(value, str) else value


class _Seen(BaseModel):
    # The page's `applicant_data_at` when the window was opened (null: nothing was kept).
    seen: AwareDatetime | None = None


class AddressIn(_Seen):
    country: Annotated[str, Field(pattern=r"^[A-Z]{2}$")]
    city: Annotated[str, Field(min_length=1, max_length=100)]
    postcode: Annotated[str, Field(max_length=20)] | None = None
    street: Annotated[str, Field(max_length=200)] | None = None
    house: Annotated[str, Field(max_length=20)] | None = None
    flat: Annotated[str, Field(max_length=20)] | None = None

    _required = field_validator("country", "city", mode="before")(_strip)
    _optional = field_validator("postcode", "street", "house", "flat", mode="before")(
        _blank_is_none
    )


class WorkIn(_Seen):
    occupation: Annotated[str, Field(min_length=1, max_length=100)]
    employer: Annotated[str, Field(max_length=200)] | None = None
    employer_address: Annotated[str, Field(max_length=300)] | None = None
    # As the client wrote it, with an extension or two numbers: text, not a phone number.
    employer_phone: Annotated[str, Field(max_length=40)] | None = None

    _required = field_validator("occupation", mode="before")(_strip)
    _optional = field_validator("employer", "employer_address", "employer_phone", mode="before")(
        _blank_is_none
    )


class TripIn(BaseModel):
    arrival_on: Day
    departure_on: Day
    # «Те же даты у всех в группе»: the group's cases without a result take them too.
    same_for_group: bool = False


async def _client_of(
    session: AsyncSession, user: CurrentUser, case_id: uuid.UUID, *, group: bool = False
) -> tuple[VisaCase, Contact]:
    """The case (RLS: another workspace's or a case not given to the employee is not found)
    and its client, both locked to the commit after the card is opened for the limit. The
    client is locked first, as a card's deletion locks it, and so does the deletion of
    cases (app/core/case_deletion.py): a write and the deletion of the client's last case
    take turns, and the address never outlives the cases. With `group`, every case of the
    group the user sees is locked with it, in the order of their ids: two writes of «те же
    даты» in one family take turns instead of deadlocking. FOR NO KEY UPDATE: a row that
    only points at the client or the case (a note, a payment) is not held up."""
    case = await session.get(VisaCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    contact_id = case.contact_id
    # May commit: the locks are taken after it.
    await open_card(session, user, contact_id)
    contact = await session.scalar(
        select(Contact)
        .where(Contact.id == contact_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    mine = VisaCase.id == case_id
    if group and case.group_id is not None:
        mine = or_(mine, VisaCase.group_id == case.group_id)
    locked = await session.scalars(
        select(VisaCase)
        .where(mine)
        .order_by(VisaCase.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    case = next((c for c in locked if c.id == case_id), None)
    # Deleted meanwhile.
    if contact is None or case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    return case, contact


def _check_seen(contact: Contact, seen: AwareDatetime | None) -> None:
    """A window opened before the address or the work changed or were removed would put back
    what it was opened with: it is refused, and the page shows what is kept now."""
    if seen != contact.applicant_data_at:
        raise HTTPException(status.HTTP_409_CONFLICT, "applicant_data_changed")


def _save(
    session: AsyncSession,
    user: CurrentUser,
    case: VisaCase,
    contact: Contact,
    data: ApplicantData,
    group: str,
    fields: list[str],
) -> None:
    if not fields:
        return
    contact.applicant_data = data.stored()
    contact.applicant_data_at = func.now()
    record(
        session,
        AuditAction.APPLICANT_DATA_UPDATED,
        actor=user,
        target_type="contact",
        target_id=contact.id,
        details={"case": str(case.id), "group": group, "fields": ",".join(fields)},
    )


@router.get("/cases/{case_id}/application-form/group-address/{member_id}")
async def group_address(
    case_id: uuid.UUID, member_id: uuid.UUID, user: Member, session: TenantSession
) -> Address:
    """«Взять у …» of the address window (owner's decision 2026-12-15): the address of
    another applicant of the case's group, to start the window from; nothing is written.
    Asked for one member at a time, it opens that member's card for the daily limit, as
    their hotels on the page do. Not found: a case the user does not see, a member outside
    the case's group, or one without an address."""
    case = await session.get(VisaCase, case_id)
    member = await session.get(VisaCase, member_id)
    if (
        case is None
        or member is None
        or member.id == case.id
        or case.group_id is None
        or member.group_id != case.group_id
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    await open_card(session, user, member.contact_id)
    contact = await session.get(Contact, member.contact_id)
    address = ApplicantData.of(contact.applicant_data).address if contact else None
    if address is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    return address


@router.put("/cases/{case_id}/application-form/address", status_code=status.HTTP_204_NO_CONTENT)
async def save_address(
    case_id: uuid.UUID, body: AddressIn, user: Member, session: TenantSession
) -> Response:
    """«Домашний адрес» (field 19): the person's, seen on the pages of all their cases."""
    case, contact = await _client_of(session, user, case_id)
    _check_seen(contact, body.seen)
    if await session.scalar(select(Country.id).where(Country.code == body.country)) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown_country")
    data = ApplicantData.of(contact.applicant_data)
    address = Address(**body.model_dump(exclude={"seen"}))
    fields = changed_fields(data.address, address, ADDRESS_FIELDS)
    data.address = address
    _save(session, user, case, contact, data, "address", fields)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/cases/{case_id}/application-form/work", status_code=status.HTTP_204_NO_CONTENT)
async def save_work(
    case_id: uuid.UUID, body: WorkIn, user: Member, session: TenantSession
) -> Response:
    """«Работа или учёба» (fields 21–22): the person's, like the address."""
    case, contact = await _client_of(session, user, case_id)
    _check_seen(contact, body.seen)
    data = ApplicantData.of(contact.applicant_data)
    work = Work(**body.model_dump(exclude={"seen"}))
    fields = changed_fields(data.work, work, WORK_FIELDS)
    data.work = work
    _save(session, user, case, contact, data, "work", fields)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/cases/{case_id}/application-form/applicant-data", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_applicant_data(
    case_id: uuid.UUID, user: Member, session: TenantSession
) -> Response:
    """«Удалить адрес и работу»: both go, the card, the passport and the trip's dates stay.
    The specialist or an employee with the client's case, like any change on the page."""
    case, contact = await _client_of(session, user, case_id)
    data = ApplicantData.of(contact.applicant_data)
    groups = [group for group in GROUPS if getattr(data, group) is not None]
    if groups:
        contact.applicant_data = {}
        contact.applicant_data_at = func.now()
        record(
            session,
            AuditAction.APPLICANT_DATA_DELETED,
            actor=user,
            target_type="contact",
            target_id=contact.id,
            details={"case": str(case.id), "groups": ",".join(groups)},
        )
        await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _set(
    session: AsyncSession, user: CurrentUser, case: VisaCase, values: Mapping[str, object]
) -> None:
    """The dates that differ, logged by name."""
    fields = [field for field, value in values.items() if getattr(case, field) != value]
    for field in fields:
        setattr(case, field, values[field])
    if fields:
        record_case(session, AuditAction.CASE_UPDATED, user, case, {"fields": ",".join(fields)})


@router.put("/cases/{case_id}/application-form/trip", status_code=status.HTTP_204_NO_CONTENT)
async def save_trip(
    case_id: uuid.UUID, body: TripIn, user: Member, session: TenantSession
) -> Response:
    """«Даты поездки» (field 27): the case's own. With «Те же даты у всех в группе» they go to
    the group's cases without a result, as a result goes (pilot fix 7); only the cases the
    user sees are read, so an employee reaches only those."""
    if body.departure_on < body.arrival_on:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "departure_before_arrival")
    case, _ = await _client_of(session, user, case_id, group=body.same_for_group)
    changed = {"trip_arrival_on": body.arrival_on, "trip_departure_on": body.departure_on}
    _set(session, user, case, changed)
    if body.same_for_group and case.group_id is not None:
        members = await session.scalars(
            select(VisaCase)
            .where(VisaCase.group_id == case.group_id, VisaCase.id != case.id)
            .order_by(VisaCase.number)
        )
        for member in members:
            # Not into a case with a result: its trip is over.
            _set(
                session,
                user,
                member,
                for_group_member(changed, {}, member.stage, member.stage, member.outcome),
            )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
