"""Steps the sheets of the import share.

One part of the import (backlog 3.13.1): its rules are in app/core/data_import/__init__.py.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from app.core.data_format import CREATABLE, ValueType
from app.core.data_import.report import NEW, SkipRow
from app.core.data_import.rows import _Counted, _Row, _uuid, name_key
from app.core.data_values import normalize
from app.core.finance import to_base
from app.core.rates import RateUnavailable, rate_to_base
from app.models import (
    Contact,
    LeadChannel,
    Partner,
    Registrar,
    RegistrarKind,
    VisaCase,
    VisaPurpose,
)


class Steps:
    """Steps the sheets share: a row's record, list values, rates, dates."""

    # --- Shared steps -------------------------------------------------------------------

    def _write(self, r: _Row, obj: Any, counter: str) -> None:
        """A new record of the row."""
        r.wrote = True
        self.session.add(obj)
        self.made.add(obj.id)
        r.made.append(obj)
        r.created[counter] += 1

    def _changed(self, r: _Row, obj: Any, counter: str, changed: bool) -> None:
        if changed and obj.id not in self.made:
            r.updated[counter] += 1
            self.changed.add(obj.id)

    def _own(self, r: _Row, records: dict[uuid.UUID, Any]) -> Any:
        """The record of the row's own code when it is the CRM's (a row of an export); a
        record changed in the CRM after the export is not overwritten by it."""
        record = records.get(_uuid(r.values.get("code")))  # type: ignore[arg-type]
        if record is None:
            return None
        if self.exported_at is not None:
            r.snapshot = True
            changed = [getattr(record, "updated_at", None)]
            if isinstance(record, VisaCase) and record.id in self.finances:
                changed.append(self.finances[record.id].updated_at)
            if any(at is not None and at > self.exported_at for at in changed):
                raise SkipRow("changed_after_export")
        return record

    def _resolve(self, sheet: str, code: str, records: dict[uuid.UUID, Any]) -> Any:
        """A record by a code: the file's own (a row above made it) or the CRM's."""
        if code in self.codes[sheet]:
            return records.get(self.codes[sheet][code])
        return records.get(_uuid(code))  # type: ignore[arg-type]

    def _client_of(self, r: _Row, *, required: bool = True) -> Contact | None:
        code = r.values.get("client")
        if code is None:
            if required:
                raise SkipRow("unknown_code", "client")
            return None
        contact = self._resolve("clients", code, self.contacts)
        if contact is None:
            raise SkipRow("unknown_code", "client")
        self._same_person(r, contact)
        r.client = contact.id
        return contact

    def _case_of(self, r: _Row) -> VisaCase:
        case = self._resolve("cases", r.values["case"], self.cases)
        if case is None:
            raise SkipRow("unknown_code", "case")
        self._same_person(r, self.contacts[case.contact_id])
        r.client = case.contact_id
        return case

    @staticmethod
    def _same_person(r: _Row, contact: Contact) -> None:
        """«Клиент» next to a code is the code's person: a shifted code is caught."""
        name = r.values.get("client_name")
        if name is not None and name_key(name) != name_key(contact.full_name):
            raise SkipRow("client_mismatch", "client_name")

    def _assign(self, r: _Row, obj: Any, fields: dict[str, tuple[str, Any]]) -> bool:
        """Set the given values; a snapshot row also clears the fields of its empty cells.
        Fields: attribute → (column key, value or None)."""
        changed = False
        for attr, (key, value) in fields.items():
            if value is None:
                if r.blank(key) and getattr(obj, attr) is not None:
                    setattr(obj, attr, None)
                    changed = True
                continue
            if getattr(obj, attr) != value:
                setattr(obj, attr, value)
                changed = True
        return changed

    def _lookup(self, r: _Row, t: ValueType, key: str) -> uuid.UUID | None:
        """An id in a list by name. An unknown value is added to the workspace's list
        unless the specialist chose otherwise (an entry of the list, or none); a country,
        a city or a system is only looked up."""
        value = r.values.get(key)
        if value is None:
            return None
        found = self._find(t, value)
        name = normalize(value)
        if found is not None:
            if found in self.added:
                # Added by an earlier row of this file: still an unknown value of it.
                self.report.seen_unknown(t, name, value)
            return found
        self.report.seen_unknown(t, name, value)
        choice = self.choices.get(t.value, {}).get(name, NEW)
        if (chosen := _uuid(choice)) is not None and chosen in self.list_ids.get(t, set()):
            return chosen
        if choice != NEW or t not in CREATABLE:
            r.warn(key, "unknown_value")
            return None
        for new_t, new_key, entry in r.new_entries:
            if (new_t, new_key) == (t, name):
                return entry.id
        common = {"id": uuid.uuid4(), "tenant_id": self.tenant_id}
        if t == ValueType.CHANNEL:
            entry: Any = LeadChannel(**common, name=value[:100], sort_order=100)
        elif t == ValueType.PURPOSE:
            entry = VisaPurpose(**common, name=value[:100], sort_order=100)
        elif t == ValueType.PARTNER:
            entry = Partner(**common, name=value[:200])
        else:
            entry = Registrar(
                **common, name=value[:200], kind=RegistrarKind.INDIVIDUAL, currency=self.base
            )
        r.new_entries.append((t, name, entry))
        self._write(r, entry, t.value)
        return entry.id

    async def _parents(self, r: _Row) -> None:
        """List entries the row adds are written before the records that refer to them:
        the models have no relationships for the flush to order them by."""
        if r.new_entries:
            await self.session.flush()

    def _find(self, t: ValueType, value: str) -> uuid.UUID | None:
        return self.lists[t].get(normalize(value)) or self.lists[t].get(value.casefold())

    def _country(self, r: _Row, key: str) -> uuid.UUID | None:
        value = r.values.get(key)
        if value is None:
            return None
        found = self._find(ValueType.COUNTRY, value)
        if found is None:
            self.report.seen_unknown(ValueType.COUNTRY, normalize(value), value)
            r.warn(key, "unknown_value")
        return found

    async def _rate(self, r: _Row, currency: str, given: Decimal | None) -> Decimal:
        if currency == self.base:
            return Decimal("1")
        if given is not None:
            return given
        try:
            return await rate_to_base(currency, self.base)
        except RateUnavailable as error:
            raise SkipRow("rate_unavailable") from error

    async def _in_base(
        self,
        r: _Row,
        amount: Decimal,
        currency: str,
        given: Decimal | None,
        was: _Counted | None = None,
    ) -> tuple[Decimal, Decimal]:
        """The rate of a sum and the sum in the base currency. A record found in the CRM
        (`was`) keeps its own while the file gives no rate and changes neither its sum nor
        its currency: the site's latest rate is for what is new. Otherwise every repeated
        upload would move the money of past months to the rate of the day and undo a rate
        corrected by hand (backlog A4)."""
        kept = (
            given is None and was is not None and (was.amount, was.currency) == (amount, currency)
        )
        if kept and was.rate is not None and was.base is not None:
            return was.rate, was.base
        rate = await self._rate(r, currency, given)
        return rate, to_base(amount, rate)

    def _starts(self, case: VisaCase, day: date | None) -> None:
        """A case made in this run without «Дата открытия» starts at its earliest date: its
        queue, its France attempts, its payments and expenses move it back, never forward."""
        if day is None or case.id not in self.dated:
            return
        if (at := self._opened_at(day)) < case.created_at:
            case.created_at = at
