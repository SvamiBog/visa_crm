"""The clients and notes sheets of the import.

One part of the import (backlog 3.13.1): its rules are in app/core/data_import/__init__.py.
"""

import hashlib
import uuid
from datetime import date
from typing import Any

from sqlalchemy import func

from app.core.applicant_data import Address, ApplicantData, Work
from app.core.data_format import APPLICANT_DATA, ValueType
from app.core.data_import.report import (
    ADDRESS,
    BIRTH_YEARS_FROM,
    PAPER_MARKS,
    PASSPORT,
    WORK,
    SkipRow,
)
from app.core.data_import.rows import _midnight, _Row, applicant_column, name_key
from app.core.data_values import normalize
from app.core.names import joined, latin_fields, name_fields
from app.models import (
    Contact,
    ContactNote,
)
from app.models.contact import Messenger

# What a group cannot be kept without, as the page's windows ask it.
ADDRESS_NEEDS = ("home_country", "home_city")
WORK_NEEDS = ("occupation",)


class ClientSheets:
    """The clients sheet (finding the client, the passport) and notes."""

    # --- Clients ------------------------------------------------------------------------

    def _client_key(self, v: dict[str, Any]) -> str | None:
        """A client row's identity across files: the name, the phone and the nick as the row
        has them, and which such row it is. Namesakes without a phone are told apart by it,
        as a case row by its own (backlog A5)."""
        name = joined(v.get("last_name"), v.get("first_name"), v.get("middle_name"))
        if name is None:
            return None
        nick = (v.get("telegram") or "").casefold()
        base = f"clients|{name_key(name)}|{v.get('phone') or ''}|{nick}"
        self.occurrences[base] += 1
        return hashlib.sha256(f"{base}|{self.occurrences[base]}".encode()).hexdigest()

    def _match(self, v: dict[str, Any], key: str | None) -> uuid.UUID | None:
        """The card of a person: among the cards of the phone, then of the Telegram nick,
        one whose given name fits (a family shares them, backlog 1.24); else the card the
        same row became before; else by a unique name, unless that card has another phone
        or nick than the row. Never a card born on another day. A row that fits several
        cards of a family (no date of birth) goes to the card it became before, else to the
        earliest made: a repeated file does not move it. A row without a name that fits
        several is none of them: it could be anyone of the family."""
        phone, nick = v.get("phone"), (v.get("telegram") or "").casefold() or None
        remembered = self._remembered(key)
        for cards in (
            self.by_phone.get(phone, []) if phone else [],
            self.by_telegram.get(nick, []) if nick else [],
        ):
            if not (same := [c for c in cards if self._fits(v, c)]):
                continue
            if remembered in same:
                return remembered
            if len(same) > 1 and not (v.get("last_name") or v.get("first_name")):
                return None
            return min(same, key=self.made_order.__getitem__)
        if remembered is not None and self._fits(v, remembered):
            return remembered
        name = joined(v.get("last_name"), v.get("first_name"), v.get("middle_name"))
        if name is None:
            return None
        same = [
            c
            for c in self.by_name.get(name_key(name), [])
            if not (phone and self.contacts[c].phone and self.contacts[c].phone != phone)
            and not (
                nick and self.contacts[c].telegram and self.contacts[c].telegram.casefold() != nick  # type: ignore[union-attr]
            )
            and self._born(v, c)
        ]
        return same[0] if len(same) == 1 else None

    def _remembered(self, key: str | None) -> uuid.UUID | None:
        """The card the same client row became in an earlier upload, if it is still here."""
        row = self.memory.get(key) if key else None
        if row is None or "contact" not in row.entities:
            return None
        cid = uuid.UUID(row.entities["contact"])
        return cid if cid in self.contacts else None

    def _fits(self, v: dict[str, Any], contact_id: uuid.UUID) -> bool:
        return self._given(v, contact_id) and self._born(v, contact_id)

    def _given(self, v: dict[str, Any], contact_id: uuid.UUID) -> bool:
        """A family shares a phone and a Telegram account: the row of a person with another
        given name is not their card (owner's decisions 2026-11-16 and 2026-11-18). A
        surname changes, and a card or a row may be without a given name."""
        mine, theirs = v.get("first_name"), self.contacts[contact_id].first_name
        return not (mine and theirs) or normalize(mine) == normalize(theirs)

    def _born(self, v: dict[str, Any], contact_id: uuid.UUID) -> bool:
        """People born on different days are different people, whatever joins them:
        namesakes, a father and a son with one phone (owner's decision 2026-11-18). A date
        the import does not take (a year typed wrong) is not compared."""
        mine, theirs = self._in_years(v.get("birth_date")), self.contacts[contact_id].birth_date
        return mine is None or theirs is None or mine == theirs

    def _in_years(self, born: date | None) -> date | None:
        """The date of birth, if it is within the years the import takes."""
        if born is None or not date(BIRTH_YEARS_FROM, 1, 1) <= born <= self.today:
            return None
        return born

    async def _clients(self, r: _Row) -> None:
        v = r.values
        contact: Contact | None = self._own(r, self.contacts)
        key = None
        if contact is None:
            key = self._client_key(v)
            if (cid := self._match(v, key)) is not None:
                contact = self.contacts[cid]
        if contact is None and not (v.get("last_name") or v.get("first_name")):
            raise SkipRow("no_name")
        channel = self._lookup(r, ValueType.CHANNEL, "channel")
        partner = self._lookup(r, ValueType.PARTNER, "partner")
        await self._parents(r)

        made = contact is None
        if contact is None:
            contact = Contact(
                id=uuid.uuid4(),
                tenant_id=self.tenant_id,
                **name_fields(v.get("last_name"), v.get("first_name"), v.get("middle_name")),
                created_by=self.user_id,
                # The moment of the row, not of the run's transaction: the cards of one run
                # keep the order of their rows (made_order in load).
                created_at=func.clock_timestamp(),
            )
            self._write(r, contact, "contacts")
            self._index_contact(contact)
        r.wrote = True
        r.client = contact.id
        changed = False
        if r.snapshot:
            changed |= self._names(r, contact)
        fields: dict[str, tuple[str, Any]] = {
            # A family's number goes on each of its cards (backlog 1.24).
            "phone": ("phone", v.get("phone")),
            "telegram": ("telegram", v.get("telegram")),
            "messenger": ("messenger", Messenger(v["messenger"]) if "messenger" in v else None),
            "messenger_contact": ("messenger_contact", v.get("messenger_contact")),
            "email": ("email", v.get("email")),
            "birth_date": ("birth_date", self._birth_date(r)),
            "lead_channel_id": ("channel", channel),
            "partner_id": ("partner", partner),
            "consent_signed_on": ("consent_signed_on", v.get("consent_signed_on")),
            "contract_number": ("contract_number", v.get("contract_number")),
            "contract_signed_on": ("contract_signed_on", v.get("contract_signed_on")),
        }
        if not r.snapshot and not made:
            # A file from the AI only fills what the card does not have yet.
            fields = {a: f for a, f in fields.items() if getattr(contact, a) is None}
        was = contact.phone
        changed |= self._assign(r, contact, fields)
        self._index_phone(contact, was)
        self._index_telegram(contact)
        changed |= self._latin(r, contact, made)
        changed |= self._passport(r, contact, made)
        changed |= self._marks(r, contact)
        if self._applicant_data(r, contact, made):
            if not changed:
                self.only_applicant_data.add(contact.id)
            changed = True
        if not made:
            self._changed(r, contact, "contacts", changed)
        if key is not None:
            self._remember(r, key, {"contact": str(contact.id)})
        self._made_id = contact.id

    def _names(self, r: _Row, contact: Contact) -> bool:
        """A snapshot row's name; a card is never left without a surname or a given name."""
        v, parts = r.values, {}
        for key in ("last_name", "first_name", "middle_name"):
            parts[key] = v.get(key) or (None if r.blank(key) else getattr(contact, key))
        if not (parts["last_name"] or parts["first_name"]):
            r.warn("last_name", "no_name")
            return False
        names = name_fields(parts["last_name"], parts["first_name"], parts["middle_name"])
        if all(getattr(contact, k) == value for k, value in names.items()):
            return False
        old = name_key(contact.full_name)
        for k, value in names.items():
            setattr(contact, k, value)
        if contact.id in self.by_name.get(old, []):
            self.by_name[old].remove(contact.id)
        self.by_name[name_key(contact.full_name)].append(contact.id)
        return True

    def _latin(self, r: _Row, contact: Contact, made: bool) -> bool:
        v = r.values
        last, first = v.get("last_name_latin"), v.get("first_name_latin")
        if r.snapshot:
            last = last or (None if r.blank("last_name_latin") else contact.last_name_latin)
            first = first or (None if r.blank("first_name_latin") else contact.first_name_latin)
        elif not made and contact.full_name_latin is not None or last is None and first is None:
            return False
        names = latin_fields(last, first)
        if all(getattr(contact, k) == value for k, value in names.items()):
            return False
        for k, value in names.items():
            setattr(contact, k, value)
        return True

    @staticmethod
    def _marks(r: _Row, contact: Contact) -> bool:
        """«Договор не требуется», «Согласие не требуется» (backlog 1.15.21): a snapshot row
        sets a mark with «да» and takes it off with «нет» or an empty cell; a file from the AI
        only sets one. A file without the column leaves the mark as it is."""
        changed = False
        for key in PAPER_MARKS:
            value = r.values.get(key)
            if r.snapshot:
                if value is None and not r.blank(key):
                    continue
                value = bool(value)
            elif value is not True:
                continue
            if getattr(contact, key) != value:
                setattr(contact, key, value)
                changed = True
        return changed

    def _applicant_data(self, r: _Row, contact: Contact, made: bool) -> bool:
        """The home address and the work for the visa form (backlog 2.4.4), as the page's
        windows keep them: a group whole or not at all, the address with its country and
        city, the work with the occupation. A snapshot row sets a group and clears it with
        empty cells; a file from the AI only fills a group the card does not have yet. They
        are kept only while the client has a case: one in the CRM, or one the file makes
        (else the report says so, without the values; a case row that fails takes them
        back at the end of the run, _forget_without_case)."""
        if APPLICANT_DATA not in self.modules:
            return False
        kept = ApplicantData.of(contact.applicant_data)
        address = self._group(r, kept.address, ADDRESS, Address, made, ADDRESS_NEEDS)
        work = self._group(r, kept.work, WORK, Work, made, WORK_NEEDS)
        data = ApplicantData(address=address, work=work)
        if data == kept:
            return False
        if not data.empty:
            if not self.cases_of.get(contact.id) and r.values.get("code") not in self.file_cases:
                r.warn(applicant_column(r), "no_case")
                return False
            # Checked against the database at the end of the run (_forget_without_case):
            # the file's case may fail, or the CRM's be deleted meanwhile.
            self.applicant_written[contact.id] = r
        contact.applicant_data = data.stored()
        # A removal is stamped too: a window opened before it is refused.
        contact.applicant_data_at = func.now()
        return True

    def _group[M: (Address, Work)](
        self,
        r: _Row,
        kept: M | None,
        columns: dict[str, str],
        model: type[M],
        made: bool,
        required: tuple[str, ...],
    ) -> M | None:
        """One group as the row leaves it: the kept one where the row says nothing of it or
        cannot be taken (an unknown country, a part the group needs is missing)."""
        v = r.values
        if not any(key in v or r.blank(key) for key in columns):
            return kept
        if not r.snapshot and kept is not None and not made:
            if (other := self._said_otherwise(r, kept, columns)) is not None:
                r.warn(other, "kept_other")
            return kept
        parts: dict[str, object] = {}
        for key, part in columns.items():
            value = v.get(key)
            if value is None and r.snapshot and not r.blank(key):
                value = getattr(kept, part, None)
            elif key == "home_country" and value is not None:
                if (country := self._country(r, key)) is None:
                    return kept
                value = self.country_codes[country]
            parts[part] = value
        if not any(parts.values()):
            return None
        for key in required:
            if parts[columns[key]] is None:
                r.warn_missing(key, "required")
                return kept
        return model.model_validate(parts)

    def _said_otherwise(self, r: _Row, kept: Address | Work, columns: dict[str, str]) -> str | None:
        """The first column where a file from the AI says otherwise than the group the card
        keeps (owner's decision 2026-12-15): it is not replaced, the report names the column.
        Case, spaces and punctuation are not a difference; a part the file leaves out says
        nothing, and a country it names unknown is not compared."""
        for key, part in columns.items():
            value = r.values.get(key)
            if value is None:
                continue
            if key == "home_country":
                found = self._find(ValueType.COUNTRY, value)
                if found is None:
                    continue
                value = self.country_codes[found]
            mine = getattr(kept, part)
            if mine is None or normalize(str(value)) != normalize(mine):
                return key
        return None

    def _birth_date(self, r: _Row) -> date | None:
        born = r.values.get("birth_date")
        if born is not None and self._in_years(born) is None:
            r.warn("birth_date", "out_of_range")
            return None
        return born

    def _passport(self, r: _Row, contact: Contact, made: bool) -> bool:
        """The passport page: kept on the card's questionnaire, as the card form keeps it."""
        v, current = r.values, dict(contact.questionnaire or {})
        updated = dict(current)
        for key in PASSPORT:
            value = v.get(key)
            if key == "nationality" and value is not None:
                country = self._country(r, key)
                value = self.country_codes[country] if country else None
            if isinstance(value, date):
                value = value.isoformat()
            if value is None:
                # The card keeps the passport page whole, its empty fields as null: the
                # export's empty cell clears a value, an empty field stays as it is.
                if r.blank(key) and current.get(key) is not None:
                    updated.pop(key, None)
                continue
            if not r.snapshot and not made and current.get(key) is not None:
                continue
            updated[key] = value
        if updated == current:
            return False
        contact.questionnaire = updated
        return True

    async def _notes(self, r: _Row) -> None:
        contact = self._client_of(r)
        assert contact is not None
        body = r.values["body"]
        self._made_id = contact.id
        if (contact.id, body) in self.notes:
            return
        note = ContactNote(
            id=uuid.uuid4(),
            tenant_id=self.tenant_id,
            contact_id=contact.id,
            body=body,
            author_id=self.user_id,
        )
        if (written := r.values.get("written_on")) is not None:
            note.created_at = _midnight(written)
        self._write(r, note, "notes")
        self.notes.add((contact.id, body))
