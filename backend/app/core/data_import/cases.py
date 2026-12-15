"""The consultations and cases sheets of the import.

One part of the import (backlog 3.13.1): its rules are in app/core/data_import/__init__.py.
"""

import hashlib
import uuid
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from app.core import finance_hints
from app.core.cases import by_dates, cleared_by_outcome
from app.core.data_format import ValueType
from app.core.data_import.report import (
    APPLICANTS,
    DEFAULT_SUBMISSION,
    STAGE_ORDER,
    STAY_DAYS,
    SkipRow,
)
from app.core.data_import.rows import _Counted, _midnight, _price_in_base, _Row, _uuid
from app.core.data_values import normalize
from app.core.workbook import SheetData
from app.models import (
    CaseFinance,
    CaseStage,
    Consultation,
    Contact,
    Decision,
    EmailOwner,
    ImportKind,
    ImportRow,
    PartnerTermsType,
    SubmissionGroup,
    VisaCase,
    VisaEntries,
    VisaOutcome,
)
from app.models.dictionaries import Hall


class CaseSheets:
    """The consultations and cases sheets: a case's finances, outcome, stage and family."""

    # --- Consultations ------------------------------------------------------------------

    async def _consultations(self, r: _Row) -> None:
        v = r.values
        contact = self._client_of(r)
        assert contact is not None
        consultation: Consultation | None = self._own(r, self.consultations)
        if consultation is not None and consultation.contact_id != contact.id:
            raise SkipRow("code_mismatch", "client")
        held_on: date = v["held_on"]
        mine = self.consultations_of[contact.id]
        if consultation is None:
            consultation = next((c for c in mine if c.held_on == held_on), None)
        destinations = []
        for name in v.get("destinations", []):
            if (found := self._find(ValueType.COUNTRY, name)) is not None:
                destinations.append(found)
            else:
                self.report.seen_unknown(ValueType.COUNTRY, normalize(name), name)
                r.warn("destinations", "unknown_value")
        channel = self._lookup(r, ValueType.CHANNEL, "channel")
        await self._parents(r)
        made = consultation is None
        if consultation is None:
            consultation = Consultation(
                id=uuid.uuid4(),
                tenant_id=self.tenant_id,
                contact_id=contact.id,
                held_on=held_on,
                lead_channel_id=contact.lead_channel_id,
                fee_paid=False,
                created_by=self.user_id,
            )
            self._write(r, consultation, "consultations")
            self.consultations[consultation.id] = consultation
            mine.append(consultation)
        r.wrote = True
        applicants = v.get("applicants")
        if applicants is not None and applicants not in APPLICANTS:
            r.warn("applicants", "out_of_range")
            applicants = None
        decision = Decision(v["decision"]) if "decision" in v else None
        if consultation.id in self.with_case and consultation.decision == Decision.YES:
            # The client came to work: «думает» in the file no longer holds.
            decision = None
        fee = v.get("fee_amount")
        if fee is not None and fee <= 0:
            # A free consultation has no fee: «0» is the empty cell.
            fee = None
            if r.snapshot:
                r.row.blank.add("fee_amount")
        if fee is not None and "fee_currency" in r.row.invalid:
            # «Валюта» is written and not understood: not a fee in the base currency.
            r.warn("fee_amount", "currency")
            fee = None
        currency = v.get("fee_currency") or (self.base if fee is not None else None)
        if fee is None and consultation.fee_amount is None:
            # A currency alone is not a fee.
            currency = None
        changed = self._assign(
            r,
            consultation,
            {
                "held_on": ("held_on", held_on),
                "decision": ("decision", decision),
                "lead_channel_id": ("channel", channel),
                "trip_planned_on": ("trip_planned_on", v.get("trip_planned_on")),
                "follow_up_on": ("follow_up_on", v.get("follow_up_on")),
                "fee_amount": ("fee_amount", fee),
                "fee_currency": ("fee_amount", currency),
                "fee_paid_on": ("fee_paid_on", v.get("fee_paid_on")),
                "notes": ("notes", v.get("notes")),
            },
        )
        if applicants is not None and consultation.applicants != applicants:
            consultation.applicants = applicants
            changed = True
        if destinations and consultation.destination_ids != destinations:
            consultation.destination_ids = destinations
            changed = True
        paid = v.get("fee_paid")
        if paid is None and r.blank("fee_paid"):
            paid = False
        turned_paid = False
        if paid is not None and consultation.fee_paid != paid:
            consultation.fee_paid = paid
            turned_paid = paid
            changed = True
        if turned_paid and consultation.fee_paid_on is None:
            # Paid in this row and not dated: on the consultation's day. A paid one without
            # a date, as the card allows, stays so: loading an export back changes nothing.
            consultation.fee_paid_on = held_on
        elif not consultation.fee_paid and consultation.fee_paid_on is not None:
            consultation.fee_paid_on = None
            changed = True
        if not made:
            self._changed(r, consultation, "consultations", changed)
        self._made_id = consultation.id

    # --- Cases --------------------------------------------------------------------------

    def _memory_key(self, r: _Row, contact: Contact, destination: uuid.UUID) -> str:
        """A case row's identity across files: the person, the country, its source and
        which such row it is. The source keeps the years apart: Подача25 and Подача26."""
        source = normalize(r.values.get("source") or "")
        base = f"cases|{contact.id}|{destination}|{source}"
        self.occurrences[base] += 1
        return hashlib.sha256(f"{base}|{self.occurrences[base]}".encode()).hexdigest()

    async def _cases(self, r: _Row) -> None:
        v = r.values
        contact = self._client_of(r)
        assert contact is not None
        destination = self._country(r, "destination")
        if destination is None:
            raise SkipRow("unknown_country", "destination")
        case: VisaCase | None = self._own(r, self.cases)
        if case is not None and case.contact_id != contact.id:
            raise SkipRow("code_mismatch", "client")
        key = None
        if case is None:
            key = self._memory_key(r, contact, destination)
            remembered = self.memory.get(key)
            case = self.cases.get(_uuid(remembered.entities.get("case")) if remembered else None)  # type: ignore[arg-type]
            if case is not None and case.contact_id != contact.id:
                case = None
        if case is None:
            # The person's case for this country entered by hand: open ones first, the
            # newest first, not one another row became.
            candidates = sorted(
                (c for c in self.cases_of[contact.id] if c.destination_id == destination),
                key=lambda c: (c.outcome is not None, -c.number),
            )
            case = next((c for c in candidates if c.id not in self.claimed), None)
        submission = self._country(r, "submission_country") if "submission_country" in v else None
        submission = submission or (case.submission_country_id if case else None)
        submission = submission or self._find(ValueType.COUNTRY, DEFAULT_SUBMISSION)
        assert submission is not None
        consultation = self._consultation_of(r)
        purpose = self._lookup(r, ValueType.PURPOSE, "purpose")
        registrar = self._lookup(r, ValueType.REGISTRAR, "registrar")
        center = None
        if (city := v.get("city")) is not None:
            center = self.centers.get((destination, submission, normalize(city)))
            if center is None:
                self.report.seen_unknown(ValueType.CITY, normalize(city), city)
                r.warn("city", "unknown_value")
        await self._parents(r)

        made = case is None
        if case is None:
            case = self._new_case(r, contact, destination, submission, consultation)
        r.wrote = True
        self.claimed.add(case.id)
        changed = self._assign(
            r,
            case,
            {
                "purpose_id": ("purpose", purpose),
                "visa_center_id": ("city", center),
                "hall": ("hall", Hall(v["hall"]) if "hall" in v else None),
                "registrar_id": ("registrar", registrar),
                "vac_number": ("vac_number", v.get("vac_number")),
                "application_email": ("application_email", v.get("application_email")),
                "application_email_owner": (
                    "application_email_owner",
                    EmailOwner(v["application_email_owner"])
                    if "application_email_owner" in v
                    else None,
                ),
                "questionnaire_due_on": ("questionnaire_due_on", v.get("questionnaire_due_on")),
                "questionnaire_received_on": (
                    "questionnaire_received_on",
                    v.get("questionnaire_received_on"),
                ),
                "submission_on": ("submission_on", v.get("submission_on")),
            },
        )
        changed |= self._trip(r, case)
        if not made and "submission_country" in v and case.submission_country_id != submission:
            case.submission_country_id = submission
            changed = True
        changed |= self._outcome(r, case)
        changed |= self._stage(r, case)
        # «Дата открытия» is the day in the specialist's time zone, as the export writes
        # it: a case opened at 22:30 UTC is already the next day in Minsk, and keeps its time.
        opened = v.get("opened_on")
        if opened is not None and case.created_at.astimezone(self.zone).date() != opened:
            case.created_at = self._opened_at(opened)
            self.dated.discard(case.id)
            changed = True
        if (family := v.get("family")) is not None:
            self.families[family].append(case.id)
        elif r.blank("family") and case.group_id is not None:
            self.ungrouped.add(case.id)
        await self.session.flush()
        await self._finance(r, case)
        if not made:
            self._changed(r, case, "cases", changed)
        if key is not None:
            self._remember(r, key, {"case": str(case.id)})
        self._made_id = case.id

    def _trip(self, r: _Row, case: VisaCase) -> bool:
        """The trip's dates for the visa form (backlog 2.4.4). A departure before the arrival
        is not taken: the table's check would refuse the whole row."""
        v = r.values
        arrival = v.get("arrival_on") or (None if r.blank("arrival_on") else case.trip_arrival_on)
        departure = v.get("departure_on") or (
            None if r.blank("departure_on") else case.trip_departure_on
        )
        if arrival is not None and departure is not None and departure < arrival:
            # At the date the file gave: the other may be the CRM's.
            r.warn("departure_on" if "departure_on" in v else "arrival_on", "date_order")
            return False
        return self._assign(
            r,
            case,
            {
                "trip_arrival_on": ("arrival_on", v.get("arrival_on")),
                "trip_departure_on": ("departure_on", v.get("departure_on")),
            },
        )

    def _opened_at(self, day: date) -> datetime:
        """«Дата открытия» as a moment: midnight UTC, as the import has always put it, unless
        that is still the day before in the specialist's time zone (west of UTC): then her
        own midnight, so the same file finds the same day again."""
        at = _midnight(day)
        if at.astimezone(self.zone).date() == day:
            return at
        return datetime.combine(day, time.min, self.zone).astimezone(UTC)

    def _consultation_of(self, r: _Row) -> Consultation | None:
        """The consultation the case came from; a family's cases share the consultation
        of the one who came, as when cases are opened from it by hand."""
        code = r.values.get("consultation")
        if code is None:
            return None
        consultation = self._resolve("consultations", code, self.consultations)
        if consultation is None:
            r.warn("consultation", "unknown_code")
        return consultation

    def _new_case(
        self,
        r: _Row,
        contact: Contact,
        destination: uuid.UUID,
        submission: uuid.UUID,
        consultation: Consultation | None,
    ) -> VisaCase:
        """A case started from the given consultation, else from the person's last one
        before it; a consultation that was «thinking» becomes «yes», as when a case is
        opened by hand. It starts on «Дата открытия», else on its earliest date, and never
        after today: a submission ahead is a plan, and «Анкета до» a deadline (backlog A5)."""
        v = r.values
        dates = [v.get(k) for k in ("submission_on", "decided_on")]
        started = min((d for d in dates if d is not None), default=self.today)
        started = min(started, self.today)
        if consultation is None:
            consultation = max(
                (c for c in self.consultations_of[contact.id] if c.held_on <= started),
                key=lambda c: c.held_on,
                default=None,
            )
        case = VisaCase(
            id=uuid.uuid4(),
            tenant_id=self.tenant_id,
            number=self.next_number,
            contact_id=contact.id,
            consultation_id=consultation.id if consultation else None,
            destination_id=destination,
            submission_country_id=submission,
            stage=CaseStage.WAITING,
            outcome=None,
            created_by=self.user_id,
        )
        self.next_number += 1
        if consultation is not None:
            started = min(started, consultation.held_on)
        case.created_at = self._opened_at(started)
        if "opened_on" not in v:
            self.dated.add(case.id)
        if consultation is not None:
            if consultation.decision in (None, Decision.THINKING):
                consultation.decision = Decision.YES
            self.with_case.add(consultation.id)
        self._write(r, case, "cases")
        self.cases[case.id] = case
        self.cases_of[contact.id].append(case)
        return case

    def _outcome(self, r: _Row, case: VisaCase) -> bool:
        """The result, and what goes with it: the entries and the visa's dates only with a
        visa, the decision day and the appeal only with a decision."""
        v = r.values
        changed = False
        if "outcome" in v or r.blank("outcome"):
            outcome = VisaOutcome(v["outcome"]) if "outcome" in v else None
            if case.outcome != outcome:
                case.outcome = outcome
                for name, value in cleared_by_outcome(outcome).items():
                    setattr(case, name, value)
                changed = True
        visa = case.outcome == VisaOutcome.VISA
        decided = case.outcome in (VisaOutcome.VISA, VisaOutcome.REFUSAL)
        details: dict[str, tuple[str, Any]] = {}
        for key, allowed in (
            ("visa_entries", visa),
            ("visa_valid_from", visa),
            ("visa_valid_to", visa),
            ("decided_on", case.outcome is not None),
            ("stay_days", visa),
        ):
            value = v.get(key)
            if value is not None and not allowed:
                r.warn(key, "needs_outcome")
                value = None
            if key == "visa_entries" and value is not None:
                value = VisaEntries(value)
            details[key] = (key, value)
        start = details["visa_valid_from"][1] or case.visa_valid_from
        end = details["visa_valid_to"][1] or case.visa_valid_to
        if start and end and end < start:
            r.warn("visa_valid_to", "date_order")
            details["visa_valid_to"] = ("visa_valid_to", None)
        if (stay := details["stay_days"][1]) is not None and stay not in STAY_DAYS:
            r.warn("stay_days", "out_of_range")
            details["stay_days"] = ("stay_days", None)
        changed |= self._assign(r, case, details)
        appeal = v.get("after_appeal")
        if appeal is None and r.blank("after_appeal"):
            appeal = False
        if appeal and not decided:
            r.warn("after_appeal", "needs_outcome")
            appeal = None
        if appeal is not None and case.after_appeal != appeal:
            case.after_appeal = appeal
            changed = True
        return changed

    def _stage(self, r: _Row, case: VisaCase) -> bool:
        """The stage from the file, else from the data: a result ends the case, a
        submission in the past puts it under review, one ahead — documents are collected.
        Worked out, the stage only moves on. «Результат» needs a result (CRM audit
        2026-11-18): asked for without one, the stage is worked out."""
        stage = CaseStage(r.values["stage"]) if "stage" in r.values else None
        if stage == CaseStage.RESULT and case.outcome is None:
            r.warn("stage", "needs_outcome")
            stage = None
        if stage is None:
            if case.outcome is not None:
                stage = CaseStage.RESULT
            else:
                stage = by_dates(case.submission_on, self.today)
            if STAGE_ORDER.index(stage) <= STAGE_ORDER.index(case.stage):
                return False
        if case.stage == stage:
            return False
        case.stage = stage
        return True

    def _remember(self, r: _Row, key: str, entities: dict[str, str]) -> None:
        """What the row of this key became: a case, or a client's card."""
        record = self.memory.get(key)
        if record is None:
            record = ImportRow(
                id=uuid.uuid4(),
                tenant_id=self.tenant_id,
                kind=ImportKind.WORKBOOK,
                key=key,
                run_id=self.run_id,
                entities=entities,
            )
            self.session.add(record)
            r.made.append(record)
            self.memory[key] = record
        elif record.entities != entities:
            record.entities = entities
            record.run_id = self.run_id

    async def _finance(self, r: _Row, case: VisaCase) -> bool:
        """The case's money: the price, the talon to the registrar (in its currency, at
        the National Bank rate on its day unless a rate is given) and the partner's
        payout."""
        v = r.values
        keys = [c.key for c in r.sheet.spec.columns if c.module == "finances"]
        if not any(k in v or r.blank(k) for k in keys):
            return False
        finance = self.finances.get(case.id)
        made = finance is None
        if finance is None:
            # As the database starts one: an export's empty cells of a case without money
            # then change nothing, and no empty finances are made.
            finance = CaseFinance(
                case_id=case.id,
                tenant_id=self.tenant_id,
                currency=self.base,
                rate=Decimal(1),
                consultation_credit=Decimal(0),
            )
        held = finance_hints.held(finance)
        # The file has the price in the base currency (docs/data-format.md): a case priced
        # in another one is compared in the base currency, and goes back to it only when
        # the file changes its price.
        priced_in = _price_in_base(finance, self.base)
        prepayment = v.get("prepayment")
        if prepayment is not None and prepayment <= 0:
            prepayment = None
        changed = self._assign(
            r,
            finance,
            {"price": ("price", v.get("price")), "prepayment": ("prepayment", prepayment)},
        )
        credit = v.get("consultation_credit")
        if credit is None and r.blank("consultation_credit"):
            credit = Decimal(0)
        if credit is not None and finance.consultation_credit != credit:
            finance.consultation_credit = credit
            changed = True
        if not changed:
            priced_in.restore()
        changed |= await self._talon(r, case, finance)
        changed |= self._partner(r, finance)
        # What the export's empty cells took off is not filled in again from the lists in
        # the case finances; what the file sets is not taken off (backlog 1.15.12).
        finance_hints.note(finance, held - finance_hints.held(finance))
        if made:
            if not changed:
                return False
            self.session.add(finance)
            r.made.append(finance)
            self.finances[case.id] = finance
            r.created["finances"] += 1
        elif changed:
            r.updated["finances"] += 1
        if changed and case.id not in self.made:
            self.changed.add(case.id)
        return changed

    async def _talon(self, r: _Row, case: VisaCase, finance: CaseFinance) -> bool:
        v = r.values
        amount = v.get("registrar_fee")
        if amount is None:
            if not r.blank("registrar_fee") or finance.registrar_fee_amount is None:
                return False
            for name in ("amount", "currency", "rate", "base", "on"):
                setattr(finance, f"registrar_fee_{name}", None)
            finance.registrar_fee_settled = False
            return True
        if case.registrar_id is None:
            # A talon is paid to the registrar: the case has none.
            r.warn("registrar_fee", "talon_without_registrar")
            return False
        if "registrar_fee_currency" in r.row.invalid:
            # «Валюта талона» is written and not understood: not a talon in the base currency.
            r.warn("registrar_fee", "currency")
            return False
        currency = v.get("registrar_fee_currency") or self.base
        day = v.get("registrar_fee_on") or finance.registrar_fee_on or case.submission_on
        day = day or self.today
        was = _Counted(
            finance.registrar_fee_amount,
            finance.registrar_fee_currency,
            finance.registrar_fee_rate,
            finance.registrar_fee_base,
        )
        try:
            rate, base = await self._in_base(r, amount, currency, v.get("registrar_fee_rate"), was)
        except SkipRow:
            r.warn("registrar_fee", "rate_unavailable")
            return False
        changes = {
            "registrar_fee_amount": amount,
            "registrar_fee_currency": currency,
            "registrar_fee_rate": rate,
            "registrar_fee_base": base,
            "registrar_fee_on": day,
        }
        if "registrar_fee_settled" in v:
            changes["registrar_fee_settled"] = v["registrar_fee_settled"]
        changed = False
        for name, value in changes.items():
            if getattr(finance, name) != value:
                setattr(finance, name, value)
                changed = True
        return changed

    def _partner(self, r: _Row, finance: CaseFinance) -> bool:
        """The partner's terms of the case; a percent or a sum without terms says them."""
        v = r.values
        terms = PartnerTermsType(v["partner_terms"]) if "partner_terms" in v else None
        percent, fixed = v.get("partner_percent"), v.get("partner_fixed")
        if terms is None:
            terms = (
                PartnerTermsType.PERCENT
                if percent is not None
                else PartnerTermsType.FIXED
                if fixed is not None
                else None
            )
        if terms is None and not r.blank("partner_terms"):
            if not any(k in v for k in ("partner_paid_on",)):
                return False
            terms = finance.partner_terms
        if percent is not None and terms != PartnerTermsType.PERCENT:
            r.warn("partner_percent", "partner_terms")
            percent = None
        if fixed is not None and terms != PartnerTermsType.FIXED:
            r.warn("partner_fixed", "partner_terms")
            fixed = None
        paid_on = v.get("partner_paid_on")
        if paid_on is not None and terms not in (PartnerTermsType.PERCENT, PartnerTermsType.FIXED):
            r.warn("partner_paid_on", "partner_terms")
            paid_on = None
        wanted = {
            "partner_terms": terms,
            "partner_percent": percent if terms == PartnerTermsType.PERCENT else None,
            "partner_fixed": fixed if terms == PartnerTermsType.FIXED else None,
            "partner_paid_on": paid_on,
        }
        if not r.snapshot:
            # Values the file leaves out stay as they are, when the terms allow them.
            for name in ("partner_percent", "partner_fixed", "partner_paid_on"):
                if wanted[name] is None and terms == finance.partner_terms:
                    wanted[name] = getattr(finance, name)
        changed = False
        for name, value in wanted.items():
            if getattr(finance, name) != value:
                setattr(finance, name, value)
                changed = True
        return changed

    async def _families(self, sheet: SheetData) -> None:
        """Cases with one «Семья» code apply together: one submission group. A group the
        cases already have is kept; one case alone is not grouped."""
        try:
            async with self.session.begin_nested():
                # A case of a row that was skipped after all is not there any more.
                for case_id in self.ungrouped & self.cases.keys():
                    self.cases[case_id].group_id = None
                    if case_id not in self.made:
                        self.report.updated["cases"] += 1
                        self.changed.add(case_id)
                for members in self.families.values():
                    cases = [self.cases[i] for i in dict.fromkeys(members) if i in self.cases]
                    if not cases:
                        continue
                    groups = [c.group_id for c in cases if c.group_id is not None]
                    if len(cases) < 2 and not groups:
                        continue
                    if groups:
                        group_id = groups[0]
                    else:
                        group = SubmissionGroup(id=uuid.uuid4(), tenant_id=self.tenant_id)
                        self.session.add(group)
                        await self.session.flush()
                        self.report.created["groups"] += 1
                        group_id = group.id
                    for case in cases:
                        if case.group_id != group_id:
                            case.group_id = group_id
                            if case.id not in self.made:
                                self.report.updated["cases"] += 1
                                self.changed.add(case.id)
                await self.session.flush()
        except SQLAlchemyError:
            self.report.skip(sheet.issue("row_error"))
            await self.load()
        self.families.clear()
        self.ungrouped.clear()
