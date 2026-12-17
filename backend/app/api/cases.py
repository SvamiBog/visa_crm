"""Cases (backlog 1.4): one visa for one applicant, submission groups, the stage and the
structured visa result. «Создать кейс» from a consultation creates a case for every
applicant and joins them in a submission group.

Closed by the «clients» and «cases» modules: cases live in the client's card. Audit
events carry ids and the names of changed fields only. What the clients and queues
routers share with this one is in app/api/case_common.py and app/core/case_deletion.py
(backlog 3.13.2).
"""

import uuid
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import (
    ColumnElement,
    Date,
    and_,
    any_,
    cast,
    func,
    or_,
    select,
    text,
    true,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.case_common import (
    CaseContents,
    CaseOut,
    GroupMember,
    Member,
    case_contents,
    cases_out,
    load_case,
    sources_of,
)
from app.api.client_status import Tab, latest_consultation, tab_of
from app.api.deps import (
    CurrentUser,
    TenantSession,
    require_module,
    require_specialist,
    workspace_today,
)
from app.core.audit import record, record_case
from app.core.case_deletion import delete_cases, refuse_while_importing, remove_from_group
from app.core.cases import (
    PLACE_FIELDS,
    RESULT_FIELDS,
    VISA_DETAILS,
    ResultPeriod,
    advance,
    by_dates,
    cleared_by_outcome,
    for_group_member,
    result_window,
)
from app.core.days import Day
from app.core.employee_limits import LimitKind, open_card, watch
from app.core.import_jobs import ImportRunning
from app.core.names import NAME_PARTS, NamePart, name_fields, tidy
from app.models import (
    AuditAction,
    CaseStage,
    Consultation,
    Contact,
    ContactTemplate,
    Country,
    CountryRule,
    Decision,
    EmailOwner,
    Registrar,
    SubmissionGroup,
    Tenant,
    UserRole,
    VaultEntry,
    VisaCase,
    VisaCenter,
    VisaEntries,
    VisaOutcome,
    VisaPurpose,
)
from app.models.dictionaries import Hall

router = APIRouter(
    tags=["cases"],
    dependencies=[Depends(require_module("clients")), Depends(require_module("cases"))],
)

# A case given to an employee opens its whole submission group to them
# (employee_sees_case, migration 0031), so who joins which group is the specialist's
# call, like the ticks themselves (app/api/case_access.py).
Specialist = Annotated[CurrentUser, Depends(require_specialist)]

MAX_APPLICANTS = 30
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
# Board (backlog 1.5): the «Результат» column shows the decisions of the period the
# specialist picks (app/core/cases.py → result_window, a month by default), the
# «Консультация» column leads of three months after their latest consultation.
RECENT_LEAD_DAYS = 90
BOARD_LIMIT = 500


# --- Schemas -------------------------------------------------------------------------


class ApplicantIn(BaseModel):
    """An existing contact, or a new one by name: a family member without a card yet,
    their surname, given name and patronymic apart as on the card (the surname or the
    given name is enough). Who they are to the client is not asked: clients are not
    linked to each other (backlog 1.15.11), the specialist notes it if she needs to."""

    contact_id: uuid.UUID | None = None
    last_name: NamePart | None = None
    first_name: NamePart | None = None
    middle_name: NamePart | None = None

    _name_parts = field_validator(*NAME_PARTS)(tidy)

    @model_validator(mode="after")
    def one_of(self) -> "ApplicantIn":
        named = self.last_name is not None or self.first_name is not None
        if self.contact_id is not None and (named or self.middle_name is not None):
            raise ValueError("an applicant is either an existing contact or a new name")
        if self.contact_id is None and not named:
            raise ValueError("a new applicant needs the surname or the given name")
        return self


class CaseCreate(BaseModel):
    consultation_id: uuid.UUID | None = None
    # Filing again: the case this one repeats. It belongs to one of the applicants, whose
    # new case is linked to it.
    previous_case_id: uuid.UUID | None = None
    destination_id: uuid.UUID
    submission_country_id: uuid.UUID
    purpose_id: uuid.UUID | None = None
    visa_center_id: uuid.UUID | None = None
    registrar_id: uuid.UUID | None = None
    hall: Hall | None = None
    submission_on: Day | None = None
    applicants: Annotated[list[ApplicantIn], Field(min_length=1, max_length=MAX_APPLICANTS)]


class CaseUpdate(BaseModel):
    """Only the fields sent are changed; null clears an optional field."""

    destination_id: uuid.UUID | None = None
    submission_country_id: uuid.UUID | None = None
    purpose_id: uuid.UUID | None = None
    visa_center_id: uuid.UUID | None = None
    registrar_id: uuid.UUID | None = None
    hall: Hall | None = None
    stage: CaseStage | None = None
    submission_on: Day | None = None
    questionnaire_due_on: Day | None = None
    questionnaire_received_on: Day | None = None
    # «Документы до»: the day the client is to bring the documents (question 26).
    documents_due_on: Day | None = None
    outcome: VisaOutcome | None = None
    decided_on: Day | None = None
    visa_entries: VisaEntries | None = None
    visa_valid_from: Day | None = None
    visa_valid_to: Day | None = None
    stay_days: int | None = Field(default=None, ge=1, le=3660)
    after_appeal: bool | None = None
    vac_number: Annotated[str, Field(max_length=64)] | None = None
    application_email: Annotated[str, Field(max_length=320, pattern=EMAIL)] | None = None
    application_email_owner: EmailOwner | None = None
    # Fill the number and the email in for the rest of the submission group where they
    # are empty (owner's decision 2026-11-04); a member's own value is kept.
    fill_group: bool = False
    # The same change for the rest of the group, apart from the result (owner's decision
    # 2026-11-15, app/core/cases.py → for_group_member).
    apply_to_group: bool = False
    # The result entered or changed here goes into the group's cases without a result
    # (pilot fix 7, owner's decision 2026-11-19); cases with a result are left alone.
    result_to_group: bool = False

    @field_validator("vac_number", "application_email", mode="before")
    @classmethod
    def blank_is_none(cls, value: object) -> object:
        """Trimmed before the email pattern is checked; an empty field clears it."""
        if isinstance(value, str):
            return value.strip() or None
        return value


class GroupIn(BaseModel):
    case_id: uuid.UUID


# --- Helpers -------------------------------------------------------------------------


async def _open_card_of(session: AsyncSession, user: CurrentUser, case: VisaCase) -> None:
    """An answer with the case opens its client's card for an employee's daily limit
    (Т.14): the card lists the case, so from the card it costs nothing more."""
    await watch(
        session, user, LimitKind.CARDS, "contact", case.contact_id, AuditAction.CONTACT_VIEWED
    )


async def _check_refs(session: AsyncSession, fields: dict[str, Any]) -> None:
    """Purposes and registrars must be this workspace's (RLS), countries must exist."""
    for field, model in (
        ("destination_id", Country),
        ("submission_country_id", Country),
        ("purpose_id", VisaPurpose),
        ("registrar_id", Registrar),
        ("visa_center_id", VisaCenter),
    ):
        if fields.get(field) is not None and await session.get(model, fields[field]) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")


async def _check_place(
    session: AsyncSession,
    destination_id: uuid.UUID,
    submission_country_id: uuid.UUID,
    visa_center_id: uuid.UUID | None,
) -> None:
    """A visa is applied for in another country, at a center of the rule for this pair."""
    if destination_id == submission_country_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "same_country")
    if visa_center_id is None:
        return
    pair = await session.scalar(
        select(CountryRule.id)
        .join(VisaCenter, VisaCenter.rule_id == CountryRule.id)
        .where(
            VisaCenter.id == visa_center_id,
            CountryRule.destination_id == destination_id,
            CountryRule.submission_id == submission_country_id,
        )
    )
    if pair is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "visa_center_mismatch")


async def _next_numbers(session: AsyncSession, tenant_id: uuid.UUID, count: int) -> list[int]:
    """Case numbers go on per workspace (№1, №2, …). The transaction lock makes two
    cases created at the same moment wait for each other instead of taking one number."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"visa_cases:{tenant_id}"},
    )
    # Counted past the employee's view: they do not see every case (migration 0031), and
    # past the deleted ones (migration 0038).
    last = max(
        await session.scalar(select(func.last_case_number())) or 0,
        await session.scalar(select(Tenant.max_deleted_case_number).where(Tenant.id == tenant_id))
        or 0,
    )
    return [last + i for i in range(1, count + 1)]


async def _one_out(session: AsyncSession, case: VisaCase) -> CaseOut:
    await session.refresh(case)
    return (await cases_out(session, [case]))[0]


async def _new_contact(
    session: AsyncSession, user: CurrentUser, anchor: Contact, applicant: ApplicantIn
) -> Contact:
    """A family member gets their own card. They came the same way as the client the case
    was started from, so the channel and the partner are copied; the family itself is the
    submission group of their cases."""
    contact = Contact(
        tenant_id=user.tenant_id,
        **name_fields(applicant.last_name, applicant.first_name, applicant.middle_name),
        lead_channel_id=anchor.lead_channel_id,
        partner_id=anchor.partner_id,
        created_by=user.id,
    )
    session.add(contact)
    await session.flush()
    record(
        session,
        AuditAction.CONTACT_CREATED,
        actor=user,
        target_type="contact",
        target_id=contact.id,
    )
    return contact


async def _cases_in_work(
    session: AsyncSession, contact_ids: list[uuid.UUID]
) -> JSONResponse | None:
    """409 when an applicant already has a case in work: a second one is most likely a
    duplicate (pilot fix 8), so the specialist confirms it. Only the cases the user sees."""
    rows = (
        await session.execute(
            select(VisaCase.contact_id, Contact.full_name, VisaCase.number, VisaCase.destination_id)
            .join(Contact, Contact.id == VisaCase.contact_id)
            .where(VisaCase.contact_id.in_(contact_ids), VisaCase.stage != CaseStage.RESULT)
            .order_by(VisaCase.number)
        )
    ).all()
    if not rows:
        return None
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "detail": "case_in_work",
            "cases": [
                {
                    "contact_id": str(contact_id),
                    "full_name": name,
                    "number": number,
                    "destination_id": str(destination_id),
                }
                for contact_id, name, number, destination_id in rows
            ],
        },
    )


# --- Endpoints -----------------------------------------------------------------------


@router.post(
    "/contacts/{contact_id}/cases",
    status_code=status.HTTP_201_CREATED,
    response_model=list[CaseOut],
)
async def create_cases(
    contact_id: uuid.UUID,
    body: CaseCreate,
    user: Member,
    session: TenantSession,
    allow_case_in_work: bool = False,
) -> Any:
    """One case per applicant; two or more applicants form a submission group. From a
    consultation the decision becomes «yes». An applicant who already has a case in work
    is asked about first (409 `case_in_work` with those cases; pilot fix 8): the form
    confirms and sends `allow_case_in_work`."""
    anchor = await session.get(Contact, contact_id)
    if anchor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    consultation: Consultation | None = None
    if body.consultation_id is not None:
        consultation = await session.get(Consultation, body.consultation_id)
        if consultation is None or consultation.contact_id != anchor.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    fields = body.model_dump(exclude={"applicants", "consultation_id", "previous_case_id"})
    await _check_refs(session, fields)
    await _check_place(
        session, body.destination_id, body.submission_country_id, body.visa_center_id
    )
    existing = [a.contact_id for a in body.applicants if a.contact_id is not None]
    if len(existing) != len(set(existing)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "duplicate_applicant")
    previous: VisaCase | None = None
    if body.previous_case_id is not None:
        previous = await session.get(VisaCase, body.previous_case_id)
        if previous is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
        if previous.contact_id not in existing:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "validation")
    if existing:
        found = set(await session.scalars(select(Contact.id).where(Contact.id.in_(existing))))
        if set(existing) - found:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    # The answer (the new cases, or the cases in work asked about) is on the cards of the
    # client and of each applicant already in the CRM: it opens them (Т.14).
    for opened in dict.fromkeys([anchor.id, *existing]):
        await open_card(session, user, opened)
    if existing and not allow_case_in_work and (asked := await _cases_in_work(session, existing)):
        return asked

    applicant_ids = [
        a.contact_id
        if a.contact_id is not None
        else (await _new_contact(session, user, anchor, a)).id
        for a in body.applicants
    ]
    group: SubmissionGroup | None = None
    if len(applicant_ids) > 1:
        group = SubmissionGroup(tenant_id=user.tenant_id)
        session.add(group)
        await session.flush()
    numbers = await _next_numbers(session, user.tenant_id, len(applicant_ids))
    stage = advance(CaseStage.WAITING, fields)
    cases = [
        VisaCase(
            tenant_id=user.tenant_id,
            number=number,
            contact_id=applicant_id,
            group_id=group.id if group else None,
            consultation_id=consultation.id if consultation else None,
            previous_case_id=(
                previous.id if previous and previous.contact_id == applicant_id else None
            ),
            stage=stage,
            created_by=user.id,
            **fields,
        )
        for number, applicant_id in zip(numbers, applicant_ids, strict=True)
    ]
    session.add_all(cases)
    await session.flush()
    for case in cases:
        linked = {"previous": str(case.previous_case_id)} if case.previous_case_id else None
        record_case(session, AuditAction.CASE_CREATED, user, case, linked)
    if consultation is not None and consultation.decision != Decision.YES:
        consultation.decision = Decision.YES
        record(
            session,
            AuditAction.CONSULTATION_UPDATED,
            actor=user,
            target_type="consultation",
            target_id=consultation.id,
            details={"contact": str(anchor.id), "fields": "decision"},
        )
    await session.commit()
    for case in cases:
        await session.refresh(case)
    return await cases_out(session, cases)


# --- Board (client index, backlog 1.5) ------------------------------------------------


class BoardVia(BaseModel):
    contact_id: uuid.UUID
    full_name: str


class BoardCase(BaseModel):
    id: uuid.UUID
    number: int
    contact_id: uuid.UUID
    full_name: str
    group_id: uuid.UUID | None
    destination_id: uuid.UUID
    purpose_id: uuid.UUID | None
    registrar_id: uuid.UUID | None
    stage: CaseStage
    outcome: VisaOutcome | None
    submission_on: date | None
    decided_on: date | None
    # Whose consultation it came from, when that is someone else (pilot fix 2).
    via: BoardVia | None = None


class BoardLead(BaseModel):
    """A client in the «Консультация» column: no case in work yet."""

    contact_id: uuid.UUID
    full_name: str
    tab: Tab
    held_on: date | None
    decision: Decision | None
    destination_ids: list[uuid.UUID]


class Board(BaseModel):
    cases: list[BoardCase]
    leads: list[BoardLead]


class StageIn(BaseModel):
    """Drag and drop on the board: a case, or a submission group moved together."""

    case_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_APPLICANTS)]
    stage: CaseStage


@router.get("/cases/board")
async def board(
    user: Member,
    session: TenantSession,
    country_id: Annotated[uuid.UUID | None, Query()] = None,
    channel_id: Annotated[uuid.UUID | None, Query()] = None,
    registrar_id: Annotated[uuid.UUID | None, Query()] = None,
    result_period: Annotated[ResultPeriod, Query()] = ResultPeriod.MONTH,
    result_from: Annotated[Day | None, Query()] = None,
    result_to: Annotated[Day | None, Query()] = None,
) -> Board:
    """Kanban of the client index: cases in work by stage, results decided in
    `result_period` (a month by default; with `dates`, from `result_from` to `result_to`,
    both days included, either end open), and clients after a consultation without a case
    in work."""
    if result_from is not None and result_to is not None and result_from > result_to:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "dates_order")
    today = await workspace_today(session, user.tenant_id)
    first, last = result_window(result_period, today, result_from, result_to)
    decided = func.coalesce(VisaCase.decided_on, cast(VisaCase.updated_at, Date))
    shown = []
    if first is not None:
        shown.append(decided >= first)
    if last is not None:
        shown.append(decided <= last)
    is_result = VisaCase.stage == CaseStage.RESULT
    query = (
        select(VisaCase, Contact.full_name)
        .join(Contact, Contact.id == VisaCase.contact_id)
        .where(or_(~is_result, and_(true(), *shown)))
    )
    if country_id is not None:
        query = query.where(VisaCase.destination_id == country_id)
    if channel_id is not None:
        query = query.where(Contact.lead_channel_id == channel_id)
    if registrar_id is not None:
        query = query.where(VisaCase.registrar_id == registrar_id)
    # Cases in work first: however many results the period holds, they never push a case
    # in work off the board.
    rows = (
        await session.execute(query.order_by(is_result, VisaCase.number.desc()).limit(BOARD_LIMIT))
    ).all()
    cases = [
        BoardCase(
            id=c.id,
            number=c.number,
            contact_id=c.contact_id,
            full_name=name,
            group_id=c.group_id,
            destination_id=c.destination_id,
            purpose_id=c.purpose_id,
            registrar_id=c.registrar_id,
            stage=c.stage,
            outcome=c.outcome,
            submission_on=c.submission_on,
            decided_on=c.decided_on,
        )
        for c, name in rows
    ]
    # One card per case: the applicant's, «через …» when it came from someone else's
    # consultation; that contact goes with the case, not to «Консультация» (pilot fix 2).
    sources = await sources_of(session, [c for c, _ in rows])
    for out in cases:
        source = sources.get(out.id)
        if source is not None and source.contact_id != out.contact_id:
            out.via = BoardVia(contact_id=source.contact_id, full_name=source.full_name)

    leads: list[BoardLead] = []
    if registrar_id is None:  # leads have no registrar yet
        latest = latest_consultation()
        tab = tab_of(latest)
        since = func.coalesce(latest.c.held_on, cast(Contact.created_at, Date))
        lead_query = (
            select(Contact.id, Contact.full_name, tab, latest.c.held_on, latest.c.decision)
            .add_columns(latest.c.destination_ids)
            .outerjoin(latest, true())
            .where(
                tab.in_([Tab.CONSULT.value, Tab.THINKING.value]),
                since >= today - timedelta(days=RECENT_LEAD_DAYS),
            )
        )
        if country_id is not None:
            lead_query = lead_query.where(any_(latest.c.destination_ids) == country_id)
        if channel_id is not None:
            lead_query = lead_query.where(Contact.lead_channel_id == channel_id)
        for contact_id, name, lead_tab, held_on, decision, destinations in await session.execute(
            lead_query.order_by(since.desc()).limit(BOARD_LIMIT)
        ):
            leads.append(
                BoardLead(
                    contact_id=contact_id,
                    full_name=name,
                    tab=Tab(lead_tab),
                    held_on=held_on,
                    decision=decision,
                    destination_ids=destinations or [],
                )
            )
    return Board(cases=cases, leads=leads)


@router.post("/cases/stage", status_code=status.HTTP_204_NO_CONTENT)
async def move_cases(body: StageIn, user: Member, session: TenantSession) -> Response:
    """Move cases to a stage by hand (the board's drag and drop)."""
    ids = set(body.case_ids)
    cases = list(await session.scalars(select(VisaCase).where(VisaCase.id.in_(ids))))
    if len(cases) != len(ids):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    # «Результат» needs each case's own result (CRM audit 2026-11-18): the board opens
    # the case form for it instead.
    if body.stage == CaseStage.RESULT and any(case.outcome is None for case in cases):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "outcome_required")
    for case in cases:
        if case.stage != body.stage:
            case.stage = body.stage
            record_case(session, AuditAction.CASE_UPDATED, user, case, {"fields": "stage"})
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/cases/{case_id}")
async def get_case(case_id: uuid.UUID, user: Member, session: TenantSession) -> CaseOut:
    case = await load_case(session, case_id)
    # An employee's open counts against their daily limit and goes to the log (Т.14).
    await watch(session, user, LimitKind.CARDS, "case", case.id, AuditAction.CASE_VIEWED)
    return await _one_out(session, case)


@router.patch("/cases/{case_id}")
async def update_case(
    case_id: uuid.UUID, body: CaseUpdate, user: Member, session: TenantSession
) -> CaseOut:
    case = await load_case(session, case_id)
    await _open_card_of(session, user, case)
    changes = body.model_dump(
        exclude_unset=True, exclude={"fill_group", "apply_to_group", "result_to_group"}
    )
    for required in ("destination_id", "submission_country_id", "stage", "after_appeal"):
        if changes.get(required, ...) is None:
            changes.pop(required)  # null means «leave as is» for required fields
    await _check_refs(session, changes)
    if "outcome" in changes:
        changes = {**cleared_by_outcome(changes["outcome"]), **changes}
    if "stage" not in changes:
        # Only a new date or result moves the case: a form that sends the saved values
        # again leaves a case the specialist moved back by hand where it is.
        new = {f: v for f, v in changes.items() if getattr(case, f) != v}
        changes["stage"] = advance(case.stage, new)
        # A result taken away: «Результат» needs one, the dates say where the case is.
        if changes["stage"] == CaseStage.RESULT and "outcome" in new and new["outcome"] is None:
            submission_on = changes.get("submission_on", case.submission_on)
            today = await workspace_today(session, user.tenant_id)
            changes["stage"] = by_dates(submission_on, today)
    # A move into «Результат», or a result cleared there, needs the result; a case closed
    # without one before this rule keeps its stage while edited.
    if (
        changes["stage"] == CaseStage.RESULT
        and changes.get("outcome", case.outcome) is None
        and (case.stage != CaseStage.RESULT or case.outcome is not None)
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "outcome_required")
    changed = sorted(f for f, v in changes.items() if getattr(case, f) != v)
    stage_before = case.stage
    for field, value in changes.items():
        setattr(case, field, value)
    # Before anything is looked up: a query sends the case to the database, where a
    # wrong result fails the table's checks instead of being answered here.
    invalid_result = (
        (
            case.outcome != VisaOutcome.VISA
            and any(getattr(case, f) is not None for f in VISA_DETAILS)
        )
        or (case.decided_on is not None and case.outcome is None)
        or (case.after_appeal and case.outcome not in (VisaOutcome.VISA, VisaOutcome.REFUSAL))
        or (
            case.visa_valid_from is not None
            and case.visa_valid_to is not None
            and case.visa_valid_to < case.visa_valid_from
        )
    )
    if invalid_result:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "validation")
    await _check_place(
        session, case.destination_id, case.submission_country_id, case.visa_center_id
    )
    if changed:
        record_case(session, AuditAction.CASE_UPDATED, user, case, {"fields": ",".join(changed)})
    if body.fill_group and case.group_id is not None:
        await _fill_group(session, user, case)
    shared = {f: changes[f] for f in changed} if body.apply_to_group else {}
    # Only a result entered or changed here goes on: the form sent again copies nothing.
    result = (
        {f: getattr(case, f) for f in RESULT_FIELDS}
        if body.result_to_group
        and case.outcome is not None
        and any(f in RESULT_FIELDS for f in changed)
        else None
    )
    if case.group_id is not None and (shared or result):
        await _apply_to_group(session, user, case, shared, stage_before, result)
    await session.commit()
    return await _one_out(session, case)


async def _apply_to_group(
    session: AsyncSession,
    user: CurrentUser,
    case: VisaCase,
    changed: dict[str, Any],
    stage_before: CaseStage,
    result: dict[str, Any] | None,
) -> None:
    """The family is filed together: what the case changed goes to the rest of its group,
    apart from the result (owner's decision 2026-11-15), and the result goes into the
    cases without one when asked (pilot fix 7). The place and the result are the case's,
    already checked, so the members need no check of their own. Only the cases the user
    sees are read, so an employee reaches only those (`employee_scope`)."""
    place = {f: getattr(case, f) for f in PLACE_FIELDS}
    members = await session.scalars(
        select(VisaCase).where(VisaCase.group_id == case.group_id, VisaCase.id != case.id)
    )
    for member in members:
        taken = for_group_member(changed, place, stage_before, member.stage, member.outcome, result)
        fields = sorted(f for f, v in taken.items() if getattr(member, f) != v)
        for field in fields:
            setattr(member, field, taken[field])
        if fields:
            record_case(
                session, AuditAction.CASE_UPDATED, user, member, {"fields": ",".join(fields)}
            )


async def _fill_group(session: AsyncSession, user: CurrentUser, case: VisaCase) -> None:
    """The visa-centre number and the application email (with whose it is) go to the
    other members of the group that have none yet."""
    members = await session.scalars(
        select(VisaCase).where(VisaCase.group_id == case.group_id, VisaCase.id != case.id)
    )
    for member in members:
        changed = []
        if case.vac_number is not None and member.vac_number is None:
            member.vac_number = case.vac_number
            changed.append("vac_number")
        if case.application_email is not None and member.application_email is None:
            member.application_email = case.application_email
            member.application_email_owner = case.application_email_owner
            changed += ["application_email", "application_email_owner"]
        if changed:
            record_case(
                session, AuditAction.CASE_UPDATED, user, member, {"fields": ",".join(changed)}
            )


# --- Submission groups ---------------------------------------------------------------


@router.get("/cases/{case_id}/group-candidates")
async def group_candidates(
    case_id: uuid.UUID, contact_id: uuid.UUID, user: Member, session: TenantSession
) -> list[GroupMember]:
    """The cases of the client the specialist found by name (`contact_id`, an id only)
    that can join this case's group. Clients are not linked to each other (backlog
    1.15.11), so the family member is looked up, not offered. The case's own client is
    never offered: one person is not filed twice in a family. The answer lists that
    client's cases, so it opens their card (Т.14)."""
    case = await load_case(session, case_id)
    if await session.get(Contact, contact_id) is not None:  # an unknown id finds nothing
        await open_card(session, user, contact_id)
    query = (
        select(VisaCase, Contact.full_name)
        .join(Contact, Contact.id == VisaCase.contact_id)
        .where(VisaCase.contact_id == contact_id, VisaCase.contact_id != case.contact_id)
        .order_by(VisaCase.number.desc())
    )
    if case.group_id is not None:
        query = query.where((VisaCase.group_id.is_(None)) | (VisaCase.group_id != case.group_id))
    rows = await session.execute(query)
    return [
        GroupMember(
            case_id=c.id,
            number=c.number,
            contact_id=c.contact_id,
            full_name=name,
            destination_id=c.destination_id,
            stage=c.stage,
            outcome=c.outcome,
        )
        for c, name in rows
    ]


@router.post("/cases/{case_id}/group")
async def join_group(
    case_id: uuid.UUID, body: GroupIn, user: Specialist, session: TenantSession
) -> CaseOut:
    """Put two cases in one submission group. A case already in another group leaves it
    first (the specialist does it explicitly), so groups are never merged by accident.
    The specialist only: an employee moving a given case into a group would see the
    group's other cases she never gave them."""
    if body.case_id == case_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "self_link")
    case = await load_case(session, case_id)
    other = await load_case(session, body.case_id)
    await _open_card_of(session, user, case)
    if case.group_id is not None and case.group_id == other.group_id:
        return await _one_out(session, case)
    if case.group_id is not None and other.group_id is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "in_another_group")
    group_id = case.group_id or other.group_id
    if group_id is None:
        group = SubmissionGroup(tenant_id=user.tenant_id)
        session.add(group)
        await session.flush()
        group_id = group.id
    for member in (case, other):
        if member.group_id != group_id:
            member.group_id = group_id
            record_case(session, AuditAction.CASE_GROUPED, user, member, {"group": str(group_id)})
    await session.commit()
    return await _one_out(session, case)


@router.delete("/cases/{case_id}/group", status_code=status.HTTP_204_NO_CONTENT)
async def leave_group(case_id: uuid.UUID, user: Specialist, session: TenantSession) -> Response:
    """The case leaves its group; a group left with one case is dissolved. The specialist
    only (see join_group)."""
    case = await load_case(session, case_id)
    if case.group_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    await remove_from_group(session, user, case)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Deleting a case -----------------------------------------------------------------


class CaseDeletion(CaseContents):
    """What goes with one case and what stays."""

    # The other cases of its submission group: they stay, the case leaves the group.
    group_members: int
    # Given to the client for this case: they stay with the client.
    vault_entries: int
    templates: int
    # The client's last case: the home address and the work of the page «Для анкеты» go
    # with it (backlog 2.4.2).
    applicant_data: bool


async def _deletable(session: AsyncSession, user: CurrentUser, case_id: uuid.UUID) -> VisaCase:
    """Another workspace's case is not found; an employee may not delete one."""
    case = await load_case(session, case_id)
    if user.role != UserRole.SPECIALIST:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "forbidden")
    return case


@router.get("/cases/{case_id}/deletion")
async def case_deletion(case_id: uuid.UUID, user: Member, session: TenantSession) -> CaseDeletion:
    """What the question before a case is deleted names: what goes with it and what stays."""
    case = await _deletable(session, user, case_id)
    contents = await case_contents(session, VisaCase.id == case.id)

    async def count(*where: ColumnElement[bool]) -> int:
        return await session.scalar(select(func.count()).where(*where)) or 0

    group_members = 0
    if case.group_id is not None:
        group_members = await count(VisaCase.group_id == case.group_id, VisaCase.id != case.id)
    kept = await session.scalar(select(Contact.applicant_data).where(Contact.id == case.contact_id))
    last = not await count(VisaCase.contact_id == case.contact_id, VisaCase.id != case.id)
    return CaseDeletion(
        **contents.model_dump(),
        group_members=group_members,
        vault_entries=await count(VaultEntry.case_id == case.id),
        templates=await count(ContactTemplate.case_id == case.id),
        applicant_data=last and bool(kept),
    )


@router.delete("/cases/{case_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_case(case_id: uuid.UUID, user: Member, session: TenantSession) -> Response:
    """A case goes at once with everything it holds, its money too (pilot fix 1; owner's
    decision 2026-11-24 → «Удаление кейса и карточки со всем содержимым»). The specialist
    only; the question before it names all of it (case_deletion). A group the case was in
    is rebuilt without it."""
    case = await _deletable(session, user, case_id)
    assert user.tenant_id is not None
    try:
        await refuse_while_importing(session, user.tenant_id)
    except ImportRunning as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "import_running") from error
    await delete_cases(session, user, [case])
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
