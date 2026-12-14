"""The engine of the import: loading the workspace, running the rows, undoing a row.

One part of the import (backlog 3.13.1): its rules are in app/core/data_import/__init__.py.
"""

import uuid
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import exists, func, inspect, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.data_format import ValueType
from app.core.data_import.report import (
    _CODED,
    CARD_LIMIT,
    FRESH,
    SHEET_ORDER,
    Progress,
    Report,
    SkipRow,
    _issue,
)
from app.core.data_import.rows import _around, _by_case, _Row, applicant_column, name_key
from app.core.data_values import normalize
from app.core.workbook import Issue, Place, Row, SheetData, Workbook
from app.models import (
    ApplicationAttempt,
    Booking,
    CaseExpense,
    CaseFinance,
    CasePayment,
    Consultation,
    Contact,
    ContactNote,
    Country,
    CountryRule,
    ImportKind,
    ImportRow,
    LeadChannel,
    Partner,
    Registrar,
    Tenant,
    VaultEntry,
    VaultSystem,
    VisaCase,
    VisaCenter,
    VisaPurpose,
    WaitingListEntry,
)
from app.models.vault import VaultSystemKind


class Engine:
    """The run: the workspace's records, the rows in order, a row's undo."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        tenant: Tenant,
        user_id: uuid.UUID,
        modules: list[str],
        choices: dict[str, dict[str, str]],
        today: date,
        run_id: uuid.UUID,
        progress: Progress | None = None,
    ) -> None:
        self.session = session
        self.progress = progress or Progress()
        self.tenant_id = tenant.id
        self.base = tenant.base_currency
        self.zone = ZoneInfo(tenant.timezone)
        self.user_id = user_id
        self.modules = set(modules)
        self.choices = choices
        self.today = today
        self.run_id = run_id
        self.report = Report()
        self.locked = False
        self.vault_key: bytes | None = None
        self.exported_at: datetime | None = None
        # The file's codes, by sheet: what each row became.
        self.codes: defaultdict[str, dict[str, uuid.UUID]] = defaultdict(dict)
        # Records made in this run: their changes later in the run are not «updated».
        self.made: set[uuid.UUID] = set()
        # Records of the CRM the run changed; a case's id stands for its finances too.
        self.changed: set[uuid.UUID] = set()
        # The clients the rows were about, in the file's order, with the report's lines of
        # their rows; None — the specialist's own accounts. The cards of a check.
        self.touched: dict[uuid.UUID | None, list[dict[str, Any]]] = {}
        # The lines past CARD_LIMIT, counted.
        self.touched_more: Counter[uuid.UUID | None] = Counter()
        # A JSON file's: the clients' numbers in it, the reader's lines about each client (an
        # own account) until its card takes them, how many records lie inside each record,
        # and the records that were not loaded.
        self.numbers: dict[uuid.UUID, int] = {}
        self.read_issues: defaultdict[tuple[str, int], list[Issue]] = defaultdict(list)
        self.inside: Counter[Place] = Counter()
        self.lost: set[Place] = set()
        # Cases a row of the file became: not adopted by another row.
        self.claimed: set[uuid.UUID] = set()
        # Cases made in this run without «Дата открытия»: they start at their earliest date.
        self.dated: set[uuid.UUID] = set()
        self.families: defaultdict[str, list[uuid.UUID]] = defaultdict(list)
        self.ungrouped: set[uuid.UUID] = set()
        self.occurrences: Counter[str] = Counter()
        # List entries the file added.
        self.added: set[uuid.UUID] = set()
        # Payments and expenses a row of the file became: equal rows are each their own.
        self.taken: set[uuid.UUID] = set()
        # The codes of the file's clients its case rows name, and the clients a row gave an
        # address or work, with the row (backlog 2.4.4).
        self.file_cases: set[str] = set()
        self.applicant_written: dict[uuid.UUID, _Row] = {}
        # Cards whose rows changed only that: undone, they are not counted as changed.
        self.only_applicant_data: set[uuid.UUID] = set()

    # --- Loading ------------------------------------------------------------------------

    async def load(self) -> None:
        """The workspace's records the import looks up, by the keys it looks them up by."""
        s = self.session
        if not self.locked:
            # As app/api/cases.py: numbers go on per workspace under a transaction lock,
            # taken before the cases are read: the next number is worked out from them.
            await s.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"visa_cases:{self.tenant_id}"},
            )
            self.locked = True
        self.contacts: dict[uuid.UUID, Contact] = {}
        # A number and a nick may be on several cards: a family shares them (backlog 1.24).
        self.by_phone: defaultdict[str, list[uuid.UUID]] = defaultdict(list)
        self.by_telegram: defaultdict[str, list[uuid.UUID]] = defaultdict(list)
        self.by_name: defaultdict[str, list[uuid.UUID]] = defaultdict(list)
        # Each card's place in the order the cards were made, the earliest first: a row that
        # fits several cards of a family goes to the earliest of them (_match). Cards this
        # run makes come after, in the order of their rows, and keep that order in the
        # database (clock_timestamp in _clients), so the next upload reads it back.
        self.made_order: dict[uuid.UUID, int] = {}
        cards = select(Contact).order_by(Contact.created_at, Contact.id)
        for contact in await s.scalars(cards, execution_options=FRESH):
            self._index_contact(contact)
        self.notes: set[tuple[uuid.UUID, str]] = set(
            (await s.execute(select(ContactNote.contact_id, ContactNote.body))).all()
        )

        self.lists: dict[ValueType, dict[str, uuid.UUID]] = {}
        for t, model in (
            (ValueType.CHANNEL, LeadChannel),
            (ValueType.PARTNER, Partner),
            (ValueType.PURPOSE, VisaPurpose),
            (ValueType.REGISTRAR, Registrar),
        ):
            rows = await s.execute(select(model.id, model.name))
            self.lists[t] = {normalize(name): item_id for item_id, name in rows}
        self.lists[ValueType.SYSTEM] = {}
        # Every system, switched off too: an export's row keeps its account where it is.
        self.system_names: dict[uuid.UUID, str] = {}
        self.system_kinds: dict[uuid.UUID, VaultSystemKind] = {}
        for item_id, name, kind, active in await s.execute(
            select(VaultSystem.id, VaultSystem.name, VaultSystem.kind, VaultSystem.is_active)
        ):
            self.system_names[item_id] = normalize(name)
            self.system_kinds[item_id] = kind
            if active:
                self.lists[ValueType.SYSTEM][normalize(name)] = item_id
        countries: dict[str, uuid.UUID] = {}
        self.country_codes: dict[uuid.UUID, str] = {}
        for cid, code, name_ru, name_en in await s.execute(
            select(Country.id, Country.code, Country.name_ru, Country.name_en)
        ):
            countries |= {code.casefold(): cid, normalize(name_ru): cid, normalize(name_en): cid}
            self.country_codes[cid] = code
        self.lists[ValueType.COUNTRY] = countries
        self.list_ids = {t: set(index.values()) for t, index in self.lists.items()}

        # Cities and windows of the workspace's directions «destination × where it is
        # submitted». A switched-off city still names old cases.
        self.centers: dict[tuple[uuid.UUID, uuid.UUID, str], uuid.UUID] = {}
        for center_id, destination, submission, city_ru, city_en in await s.execute(
            select(
                VisaCenter.id,
                CountryRule.destination_id,
                CountryRule.submission_id,
                VisaCenter.city_ru,
                VisaCenter.city_en,
            ).join(CountryRule, VisaCenter.rule_id == CountryRule.id)
        ):
            for city in filter(None, (city_ru, city_en)):  # the English name is optional
                self.centers[(destination, submission, normalize(city))] = center_id
        self.windows: dict[tuple[uuid.UUID, uuid.UUID], int | None] = {
            (destination, submission): window
            for destination, submission, window in await s.execute(
                select(
                    CountryRule.destination_id, CountryRule.submission_id, CountryRule.window_days
                )
            )
        }

        self.consultations: dict[uuid.UUID, Consultation] = {}
        self.consultations_of: defaultdict[uuid.UUID, list[Consultation]] = defaultdict(list)
        for c in await s.scalars(select(Consultation), execution_options=FRESH):
            self.consultations[c.id] = c
            self.consultations_of[c.contact_id].append(c)
        # A deleted case's number is not given again (app/api/cases.py → delete_case).
        self.max_deleted_number = (
            await s.scalar(
                select(Tenant.max_deleted_case_number).where(Tenant.id == self.tenant_id)
            )
            or 0
        )
        self.cases: dict[uuid.UUID, VisaCase] = {}
        self.cases_of: defaultdict[uuid.UUID, list[VisaCase]] = defaultdict(list)
        for case in await s.scalars(select(VisaCase), execution_options=FRESH):
            self.cases[case.id] = case
            self.cases_of[case.contact_id].append(case)
        self._index_cases()
        self.finances: dict[uuid.UUID, CaseFinance] = {
            f.case_id: f for f in await s.scalars(select(CaseFinance), execution_options=FRESH)
        }
        self.payments: dict[uuid.UUID, CasePayment] = {
            p.id: p for p in await s.scalars(select(CasePayment), execution_options=FRESH)
        }
        self.expenses: dict[uuid.UUID, CaseExpense] = {
            e.id: e for e in await s.scalars(select(CaseExpense), execution_options=FRESH)
        }
        self.entries: dict[uuid.UUID, WaitingListEntry] = {
            e.id: e for e in await s.scalars(select(WaitingListEntry), execution_options=FRESH)
        }
        self.attempts: dict[uuid.UUID, ApplicationAttempt] = {
            a.id: a for a in await s.scalars(select(ApplicationAttempt), execution_options=FRESH)
        }
        self.bookings: dict[uuid.UUID, Booking] = {
            b.id: b for b in await s.scalars(select(Booking), execution_options=FRESH)
        }
        # A case's records, looked up by the case: a file has thousands of rows.
        self.payments_of = _by_case(self.payments.values())
        self.expenses_of = _by_case(self.expenses.values())
        self.entries_of = _by_case(self.entries.values())
        self.attempts_of = _by_case(self.attempts.values())
        self.bookings_of = _by_case(self.bookings.values())
        self.vault: dict[uuid.UUID, VaultEntry] = {}
        self.accounts: dict[tuple[uuid.UUID | None, uuid.UUID, str], uuid.UUID] = {}
        self.logins: defaultdict[str, list[uuid.UUID]] = defaultdict(list)
        if "vault" in self.modules:
            for v in await s.scalars(select(VaultEntry), execution_options=FRESH):
                self._index_account(v)
        self.memory: dict[str, ImportRow] = {
            r.key: r
            for r in await s.scalars(
                select(ImportRow).where(ImportRow.kind == ImportKind.WORKBOOK),
                execution_options=FRESH,
            )
        }
        self.claimed |= {
            uuid.UUID(r.entities["case"]) for r in self.memory.values() if "case" in r.entities
        }
        # The key of a client's row is worked out from the person's name: once the card is
        # deleted, its row is forgotten too.
        for gone in [
            r
            for r in self.memory.values()
            if "contact" in r.entities and uuid.UUID(r.entities["contact"]) not in self.contacts
        ]:
            del self.memory[gone.key]
            await s.delete(gone)

    def _index_cases(self) -> None:
        """What is worked out from the cases: the consultations that became one, and the
        next number (the lock is held, and the owner's run sees every case), past the
        numbers of deleted cases."""
        self.with_case = {c.consultation_id for c in self.cases.values() if c.consultation_id}
        self.next_number = (
            max([self.max_deleted_number, *(c.number for c in self.cases.values())]) + 1
        )

    def _index_contact(self, contact: Contact) -> None:
        self.contacts[contact.id] = contact
        # Indexed again after a skipped row (_undo), a card keeps its place.
        self.made_order.setdefault(contact.id, len(self.made_order))
        self._index_phone(contact)
        self._index_telegram(contact)
        self.by_name[name_key(contact.full_name)].append(contact.id)

    def _index_phone(self, contact: Contact, was: str | None = None) -> None:
        """The card under its number; `was`, the number a row has just taken off it."""
        old = self.by_phone.get(was, []) if was and was != contact.phone else []
        if contact.id in old:
            old.remove(contact.id)
        if contact.phone and contact.id not in (cards := self.by_phone[contact.phone]):
            cards.append(contact.id)

    def _index_telegram(self, contact: Contact) -> None:
        if contact.telegram and contact.id not in (
            cards := self.by_telegram[contact.telegram.casefold()]
        ):
            cards.append(contact.id)

    def _index_account(self, entry: VaultEntry) -> None:
        self.vault[entry.id] = entry
        login = entry.login.casefold()
        self.accounts[(entry.contact_id, entry.system_id, login)] = entry.id
        # A booking names its account by the login (_account).
        if entry.id not in (ids := self.logins[login]):
            ids.append(entry.id)

    # --- Running ------------------------------------------------------------------------

    async def run(self, book: Workbook) -> Report:
        if (at := book.exported_at) is not None:
            # A JSON export keeps its offset (backlog 1.29); a cell of XLSX keeps the time in
            # the workspace's zone.
            self.exported_at = (at if at.tzinfo else at.replace(tzinfo=self.zone)).astimezone(UTC)
        for issue in book.skipped:
            self.report.skip(issue)
            if issue.row is not None:
                self.report.rows += 1 + (issue.records or 0)
        for issue in book.warnings:
            self.report.warn(issue)
        self.report.rows += book.skipped_more
        self.report.skipped_count += book.skipped_more
        self.report.warnings_count += book.warnings_more
        self._places(book)
        if (cases := book.sheets.get("cases")) is not None and cases.spec.module in self.modules:
            self.file_cases = {code for row in cases.rows if (code := row.values.get("client"))}
        await self.load()
        progress = self.progress
        progress.rows_total = sum(len(sheet.rows) for sheet in book.sheets.values())
        for key in SHEET_ORDER:
            sheet = book.sheets.get(key)
            if sheet is None:
                continue
            if sheet.spec.module not in self.modules:
                self._switched_off(sheet)
                continue
            self._drop_disabled_columns(sheet)
            handler = getattr(self, f"_{key}")
            for row in sheet.rows:
                progress.check()
                progress.sheet, progress.row = key, row.number
                if self._is_lost(row):
                    self.report.rows += 1
                else:
                    await self._row(sheet, row, handler)
                progress.rows_done += 1
            if key == "cases":
                progress.row = None
                await self._families(sheet)
        progress.sheet = progress.row = None
        await self._forget_without_case()
        return self.report

    async def _forget_without_case(self) -> None:
        """A client a row gave an address or work and who has no case now: the file's case
        rows for them failed, or their last case in the CRM was deleted while the file was
        loading. What the row kept goes (a client without a case has none,
        app/core/applicant_data.py), and the report says so at the client's row; a card the
        row changed in nothing else is not counted as changed."""
        if not self.applicant_written:
            return
        await self.session.flush()
        has_case = exists().where(VisaCase.contact_id == Contact.id)
        lone = set(
            await self.session.scalars(
                select(Contact.id).where(Contact.id.in_(self.applicant_written), ~has_case)
            )
        )
        for contact_id in lone:
            r = self.applicant_written[contact_id]
            contact = self.contacts.get(contact_id)
            if contact is None or not contact.applicant_data:
                continue
            contact.applicant_data, contact.applicant_data_at = {}, func.now()
            issue = r.issue("no_case", applicant_column(r))
            self.report.warn(issue)
            self._touch(r, [issue])
            if contact_id in self.only_applicant_data and contact_id in self.changed:
                self.changed.discard(contact_id)
                self.report.updated["contacts"] -= 1
                if self.report.updated["contacts"] <= 0:
                    del self.report.updated["contacts"]
        await self.session.flush()

    def _places(self, book: Workbook) -> None:
        """What the places of a JSON file's records say before the run (backlog 1.27)."""
        for issue in (*book.skipped, *book.warnings, *book.card_notes):
            if issue.place:
                self.read_issues[issue.place[0]].append(issue)
        for sheet in book.sheets.values():
            for row in sheet.rows:
                self.inside.update(_around(row))

    def _is_lost(self, row: Row) -> bool:
        """The record lies in one that was not loaded: the line of that one counts it."""
        return bool(self.lost) and not self.lost.isdisjoint(_around(row))

    def _switched_off(self, sheet: SheetData) -> None:
        """A sheet of a module the workspace has not is one line. A JSON file's counts the
        records, with what lies inside them: that is not loaded either."""
        self.report.rows += len(sheet.rows)
        self.progress.rows_done += len(sheet.rows)
        issue = sheet.issue("module_disabled")
        if sheet.json:
            off = [row.place for row in sheet.rows if row.place and not self._is_lost(row)]
            if not off:
                return
            more = len(off) - 1 + sum(self.inside[place] for place in off)
            issue = replace(issue, records=more or None)
            self.lost.update(off)
        self.report.skip(issue)

    def _drop_disabled_columns(self, sheet: SheetData) -> None:
        """A column of a module the workspace has not is passed by, with a warning."""
        off = [
            c.key
            for c in sheet.spec.columns
            if c.module and c.module not in self.modules and c.key in sheet.headers
        ]
        for key in off:
            self.report.warn(sheet.issue("module_disabled", column=sheet.headers.pop(key)))
            for row in sheet.rows:
                row.values.pop(key, None)
                row.blank.discard(key)
                row.invalid.discard(key)

    async def _row(self, sheet: SheetData, row: Row, handler: Any) -> None:
        self.report.rows += 1
        r = _Row(sheet, row)
        try:
            async with self.session.begin_nested():
                await handler(r)
                await self.session.flush()
        except SkipRow as skip:
            self._skip(r, r.issue(skip.reason, skip.column))
            if r.wrote:
                await self._undo(r)
            return
        except SQLAlchemyError:
            # The database refused the row (a rule the checks here do not know).
            self._skip(r, r.issue("row_error"))
            await self._undo(r)
            return
        for t, key, entry in r.new_entries:
            self.lists[t][key] = entry.id
            self.list_ids[t].add(entry.id)
            self.added.add(entry.id)
        self.report.imported += 1
        self.report.created.update(r.created)
        self.report.updated.update(r.updated)
        for issue in r.warnings:
            self.report.warn(issue)
        self._touch(r, r.warnings)
        if (code := row.values.get("code")) is not None and r.sheet.spec.key in _CODED:
            self.codes[r.sheet.spec.key][code] = self._made_id

    def _skip(self, r: _Row, issue: Issue) -> None:
        """The row is not loaded, and of a JSON file neither are the records inside it."""
        place = r.row.place
        if place is not None and (inside := self.inside[place]):
            issue = replace(issue, records=inside)
            self.lost.add(place)
        self.report.skip(issue)
        self._touch(r, [issue])

    async def _undo(self, r: _Row) -> None:
        """Take a skipped row back from the memory. The rollback of its savepoint removed
        the records it made and expired the ones it changed: the first are forgotten, the
        second read again, and what is looked up by their values is indexed anew."""
        for obj in reversed(r.made):
            self._forget(obj)
        self.taken.difference_update(r.took)
        for obj in list(self.session.identity_map.values()):
            if inspect(obj).expired:
                await self.session.refresh(obj)
        contacts = list(self.contacts.values())
        self.contacts, self.by_phone = {}, defaultdict(list)
        self.by_telegram, self.by_name = defaultdict(list), defaultdict(list)
        for contact in contacts:
            self._index_contact(contact)
        entries = list(self.vault.values())
        self.vault, self.accounts, self.logins = {}, {}, defaultdict(list)
        for entry in entries:
            self._index_account(entry)
        self._index_cases()

    def _forget(self, obj: Any) -> None:
        """A record the skipped row made is not looked up any more."""

        def drop(records: dict[uuid.UUID, Any], of: dict[uuid.UUID, list[Any]], key: Any) -> None:
            records.pop(obj.id, None)
            if obj in of.get(key, []):
                of[key].remove(obj)

        match obj:
            case Contact():
                self.contacts.pop(obj.id, None)
            case ContactNote():
                self.notes.discard((obj.contact_id, obj.body))
            case Consultation():
                drop(self.consultations, self.consultations_of, obj.contact_id)
            case VisaCase():
                drop(self.cases, self.cases_of, obj.contact_id)
            case CaseFinance():
                self.finances.pop(obj.case_id, None)
            case CasePayment():
                drop(self.payments, self.payments_of, obj.case_id)
            case CaseExpense():
                drop(self.expenses, self.expenses_of, obj.case_id)
            case WaitingListEntry():
                drop(self.entries, self.entries_of, obj.case_id)
            case ApplicationAttempt():
                drop(self.attempts, self.attempts_of, obj.case_id)
            case Booking():
                drop(self.bookings, self.bookings_of, obj.case_id)
            case VaultEntry():
                self.vault.pop(obj.id, None)
            case ImportRow():
                self.memory.pop(obj.key, None)

    def _touch(self, r: _Row, issues: list[Issue]) -> None:
        """The row's card: a check shows it with the lines of its rows."""
        if r.client is None and not r.own:
            return
        if r.row.place:
            home = r.row.place[0]
            issues = [*self.read_issues.pop(home, ()), *issues]
            if r.client is not None and home[0] == "clients":
                self.numbers.setdefault(r.client, home[1])
        kept = self.touched.setdefault(r.client, [])
        room = CARD_LIMIT - len(kept)
        kept.extend(_issue(issue) for issue in issues[:room])
        self.touched_more[r.client] += len(issues[room:])
