"""Reading a JSON file of the VisaCRM data format, version 2 (backlog 1.27, docs/data-format.md →
«Версия 2»). A client's records lie inside the client and a case's inside the case. The reader
turns them into the rows of the same Workbook an XLSX file becomes (app/core/workbook.py), so
the import (app/core/data_import.py), its rules and its memory of earlier files are one for
both: codes made here link the rows, as the specialist's codes link the sheets.

The file comes from the user and is read in the parser process (workbook.parse_upload). Python
reads more than the format allows, and what it reads is not always safe to pass on: UTF-16,
NaN, one name written twice (the last silently wins), a number of a billion digits, a text the
database refuses. All of it is stopped here.

A value is read strictly (app/core/data_values.py does the rest). The report names the record
by its place — «client 12, case 1, payment 2» — and the field, never the value.
"""

import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import MAXYEAR, MINYEAR, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.data_format import (
    BY_KEY,
    JSON_ABOUT,
    JSON_FORMAT,
    JSON_VERSION,
    SECTIONS,
    SHEETS,
    TOP_SECTIONS,
    Column,
    Sheet,
    ValueType,
)
from app.core.data_values import CellError, parse_date
from app.core.workbook import (
    LOOKUP_LENGTH,
    MAX_BYTES,
    Issue,
    Place,
    Row,
    RowCounter,
    SheetData,
    Workbook,
    WorkbookError,
    parse_value,
    read_workbook,
    reading,
    shown_name,
)

# Names the format does not know, each a line of the report (cut by shown_name).
MAX_UNKNOWN = 50
# Lines of the report kept, of either kind: a file of 10 MB may have half a million mistakes, and
# what the reader finds goes to the web process. The rest are counted.
MAX_ISSUES = 20_000
# No field of the format is longer; a text is not even looked through past this.
MAX_TEXT = 10_000
MAX_COUNTRIES = 100
# A number longer than this, or with more digits before or after the dot, is no sum.
MAX_NUMBER = 30
MAX_DIGITS = 20

_JSON_START = re.compile(rb"(?:\xef\xbb\xbf)?[ \t\r\n]*\{")
# An id as the CRM writes it.
_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# An address, a phone or a document's number in the name of a field is somebody's data: such a
# field is not named. Digits are counted whatever stands between them.
_PHONE_DIGITS = 9
_DOCUMENT_NUMBER = re.compile(r"\d{6}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_DECIMAL = re.compile(r"[0-9]+(?:\.[0-9]+)?")
# Control characters and halves of surrogate pairs: an XLSX file cannot hold them, the
# database and the API's answers do not take them.
UNSTORABLE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]")
_NUMBERS = {
    ValueType.INT: "number",
    ValueType.MONEY: "money",
    ValueType.RATE: "rate",
    ValueType.PERCENT: "percent",
}
# Sections whose records other records point to: each needs a code of its own.
_POINTED_TO = {c.points_to for sheet in SHEETS for c in sheet.columns if c.points_to}
# The column that links a record to the client or the case it lies in.
_LINKS = {"clients": "client", "cases": "case"}
_TOP_FIELDS = {"format", "version", *JSON_ABOUT, *TOP_SECTIONS}
# A record's fields and its sections.
_KNOWN = {
    sheet.key: {"id", *(c.name for c in sheet.fields), *SECTIONS.get(sheet.key, ())}
    for sheet in SHEETS
}
# In an export (backlog 1.29) also its reference fields, passed by without a word. In any
# other file they are named: money in a case's «paid» is not loaded.
_KNOWN_IN_EXPORT = {
    key: known | {c.name for c in BY_KEY[key].references} for key, known in _KNOWN.items()
}


def read_file(data: bytes) -> Workbook:
    """A file of either version, told by its content: JSON begins with «{»."""
    return read_json(data) if _JSON_START.match(data) else read_workbook(data)


def read_json(data: bytes) -> Workbook:
    """Every record of the file, parsed; raises WorkbookError for a file that cannot be read
    at all or is not one of the format."""
    if len(data) > MAX_BYTES:
        raise WorkbookError("file_too_large")
    with reading():
        root = json.loads(
            data.decode("utf-8-sig"),
            object_pairs_hook=_object,
            parse_float=_number,
            parse_int=_number,
            parse_constant=_refuse,
        )
    if (
        not isinstance(root, _Record)
        or root.repeated & {"format", "version"}
        or root.get("format") != JSON_FORMAT
        or root.get("version") != JSON_VERSION
    ):
        raise WorkbookError("file_not_visacrm")
    return _Reader().read(root)


class _Record(dict[str, Any]):
    """An object of the file, and the names written in it more than once."""

    __slots__ = ("repeated",)
    repeated: frozenset[str]


def _object(pairs: list[tuple[str, Any]]) -> _Record:
    record = _Record(pairs)
    record.repeated = frozenset()
    if len(record) < len(pairs):
        counts = Counter(name for name, _ in pairs)
        record.repeated = frozenset(name for name, count in counts.items() if count > 1)
    return record


# A number the CRM has no use for: it fits no field.
_NO_NUMBER = object()


def _number(text: str) -> Any:
    """Every number is a Decimal: a float is not money, and an int of a billion digits is
    counted before anyone asks for it."""
    if len(text) > MAX_NUMBER:
        return _NO_NUMBER
    try:
        number = Decimal(text)
    except InvalidOperation:
        return _NO_NUMBER
    return number if abs(number.adjusted()) <= MAX_DIGITS else _NO_NUMBER


def _refuse(constant: str) -> None:
    raise ValueError("NaN and Infinity are not JSON")


def _empty(raw: Any) -> bool:
    return raw is None or (isinstance(raw, str) and not raw.strip()) or raw == [] or raw == {}


class _Skipped(Exception):
    """The record is not loaded: the reason, and the field it is about."""

    def __init__(self, reason: str, field: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.field = field


class _Reader:
    def __init__(self) -> None:
        self.book = Workbook()
        self.counter = RowCounter()
        # Records of each section gone through: a record's number there.
        self.numbers: Counter[str] = Counter()
        # Fields of each section the file has: key → name, as a sheet's headers.
        self.headers: defaultdict[str, dict[str, str]] = defaultdict(dict)
        self.ids: defaultdict[str, set[str]] = defaultdict(set)
        # «code» of a consultation → the code of its row.
        self.consultations: dict[str, str] = {}
        # What the format has no place for: section and name → the records that have it.
        self.unknown: Counter[tuple[str, str]] = Counter()
        self.unnamed = 0

    def read(self, root: _Record) -> Workbook:
        book = self.book
        self._note_unknown("", root, _TOP_FIELDS, None)
        book.exported_at = self._exported_at(root)
        for key in TOP_SECTIONS:
            self._section(key, "", root, (), {})
        # A case may name the consultation of a client further on.
        for row in book.sheets["cases"].rows if "cases" in book.sheets else ():
            if (code := row.values.get("consultation")) is not None:
                # A code of no consultation in the file may be the CRM's own, else nobody's.
                row.values["consultation"] = self.consultations.get(code, _crm_id(code) or "")
        book.sheets = {s.key: book.sheets[s.key] for s in SHEETS if s.key in book.sheets}
        # First: these are what the specialist enters by hand.
        book.warnings = [*self._unknown_lines(), *book.warnings]
        return book

    def _exported_at(self, root: _Record) -> datetime | None:
        """When an export was made (backlog 1.29): a moment with its offset, so a change of
        the workspace's time zone does not move it. Its records are then snapshots, and one
        changed in the CRM since is not loaded over. Without the offset it is naive, read in
        the workspace's zone as «Выгружено» of an XLSX export. Unreadable, the file is no
        export: the report says so, its records are found by their ids and fill only what
        they have."""
        raw = root.get("exported_at")
        if _empty(raw):
            return None
        moment = None
        if isinstance(raw, str) and "exported_at" not in root.repeated:
            try:
                moment = datetime.fromisoformat(raw)
            except ValueError:
                moment = None
        # At the first or the last year of the calendar a moment cannot be moved to UTC.
        if moment is None or not MINYEAR < moment.year < MAXYEAR:
            self._warn(Issue("date", "", None, "exported_at", ()))
            return None
        return moment

    def _section(
        self, key: str, owner_key: str, owner: _Record, place: Place, links: dict[str, str]
    ) -> None:
        """The records of a section of the file, of a client or of a case."""
        raw = owner.get(key)
        if key in owner.repeated or not (isinstance(raw, list) or _empty(raw)):
            reason = "repeated_field" if key in owner.repeated else "list"
            self._skip(Issue(reason, owner_key, None, key, place))
            return
        for number, record in enumerate(raw or (), 1):
            self._record(BY_KEY[key], record, (*place, (key, number)), links)

    def _record(self, spec: Sheet, raw: Any, place: Place, links: dict[str, str]) -> None:
        self.counter.add()
        self.numbers[spec.key] += 1
        row = Row(self.numbers[spec.key], place=place)
        if not isinstance(raw, _Record):
            self._skip(Issue("record", spec.key, row.number, None, place))
            return
        known = _KNOWN_IN_EXPORT if self.book.exported_at is not None else _KNOWN
        self._note_unknown(spec.key, raw, known[spec.key], row)
        try:
            self._fields(spec, raw, row)
            code = self._code(spec, raw, row)
        except _Skipped as skipped:
            inside = self._inside(spec, raw)
            self._skip(
                Issue(skipped.reason, spec.key, row.number, skipped.field, place, inside or None)
            )
            return
        row.values |= links
        sheet = self.book.sheets.get(spec.key)
        if sheet is None:
            sheet = SheetData(spec, spec.key, self.headers[spec.key], json=True)
            self.book.sheets[spec.key] = sheet
        sheet.rows.append(row)
        for key in SECTIONS.get(spec.key, ()):
            assert code is not None  # a section with sections inside is pointed to
            self._section(key, spec.key, raw, place, {_LINKS[spec.key]: code})

    def _skip(self, issue: Issue) -> None:
        if len(self.book.skipped) < MAX_ISSUES:
            self.book.skipped.append(issue)
        elif issue.row is not None:
            self.book.skipped_more += 1 + (issue.records or 0)

    def _warn(self, issue: Issue) -> None:
        if len(self.book.warnings) < MAX_ISSUES:
            self.book.warnings.append(issue)
        else:
            self.book.warnings_more += 1

    def _inside(self, spec: Sheet, raw: _Record) -> int:
        """How many records a skipped one has inside: they are not loaded either."""
        count = 0
        for key in SECTIONS.get(spec.key, ()):
            records = raw.get(key)
            for record in records if isinstance(records, list) else ():
                self.counter.add()
                count += 1
                if isinstance(record, _Record):
                    count += self._inside(BY_KEY[key], record)
        return count

    def _fields(self, spec: Sheet, raw: _Record, row: Row) -> None:
        for column in spec.fields:
            name = column.name
            if name in raw:
                self.headers[spec.key][column.key] = name
            if name not in raw.repeated and _empty(raw.get(name)):
                if column.required:
                    raise _Skipped("required", name)
                if name in raw:
                    row.blank.add(column.key)
                continue
            try:
                if name in raw.repeated:
                    raise CellError("repeated_field")
                row.values[column.key] = _value(column, raw[name])
            except CellError as error:
                if column.required or column.strict:
                    raise _Skipped(error.reason, name) from error
                self._warn(Issue(error.reason, spec.key, row.number, name, row.place))
                row.invalid.add(column.key)

    def _code(self, spec: Sheet, raw: _Record, row: Row) -> str | None:
        """The code of the record's row: the CRM's own id, which an export writes, else one
        made here, which is never an id of the CRM."""
        # A consultation's «code» is the file's, for its cases to name it by.
        named = row.values.pop("code", None)
        if named is not None and named in self.consultations:
            raise _Skipped("duplicate_code", "code")
        code = _crm_id(raw.get("id"))
        if "id" in raw.repeated:
            # Which of them it is, the file does not say: the record is found by its content.
            self._warn(Issue("repeated_field", spec.key, row.number, "id", row.place))
            code = None
        if code is not None:
            if code in self.ids[spec.key]:
                raise _Skipped("duplicate_code", "id")
            self.ids[spec.key].add(code)
        elif spec.key in _POINTED_TO:
            code = f"{spec.key} {row.number}"
        if code is not None:
            row.values["code"] = code
            if named is not None:
                self.consultations[named] = code
        return code

    def _note_unknown(self, section: str, raw: _Record, known: set[str], row: Row | None) -> None:
        number, place = (row.number, row.place or ()) if row is not None else (None, ())
        for name in raw:
            value = raw[name]
            if name in known or _empty(value):
                continue
            shown = shown_name(name)
            nameable = not _somebodys(name)
            if isinstance(value, list) and any(isinstance(item, _Record) for item in value):
                # Records under a name the format has not there («payment» for «payments») are
                # not loaded: the line says where and how many, for the name to be put right.
                found = Issue("unknown_section", section, number, None, place, len(value))
                self._warn(replace(found, column=shown) if nameable else found)
                continue
            line = (section, shown)
            if nameable and (line in self.unknown or len(self.unknown) < MAX_UNKNOWN):
                self.unknown[line] += 1
            else:
                self.unnamed += 1
            # The report names the field once; the card of the client, in every record of hers.
            if nameable and row is not None and len(self.book.card_notes) < MAX_ISSUES:
                self.book.card_notes.append(Issue("unknown_here", section, number, shown, place))

    def _unknown_lines(self) -> list[Issue]:
        lines = [
            Issue("unknown_field", section, None, name, (), records)
            for (section, name), records in self.unknown.items()
        ]
        if self.unnamed:
            lines.append(Issue("unknown_fields", "", None, None, (), self.unnamed))
        return lines


def _somebodys(name: str) -> bool:
    """The name of a field is somebody's data: looked for in the whole name, not in what the
    report keeps of it, and in wide letters as in narrow ones."""
    text = unicodedata.normalize("NFKC", name)
    return (
        "@" in text
        or sum(c.isdigit() for c in text) >= _PHONE_DIGITS
        or _DOCUMENT_NUMBER.search(text) is not None
    )


def _crm_id(raw: Any) -> str | None:
    """An id as the CRM writes it; anything else is not one."""
    return raw.lower() if isinstance(raw, str) and _ID.fullmatch(raw.lower()) else None


def _value(column: Column, raw: Any) -> Any:
    """A field's value, as a cell of its column gives; raises CellError with the reason."""
    kind = column.type
    if kind == ValueType.BOOL:
        if not isinstance(raw, bool):
            raise CellError("yes_no")
        return raw
    if kind == ValueType.DATE:
        # Only a day: a moment a script writes may be the day before in her time zone.
        if not isinstance(raw, str) or not _DATE.fullmatch(raw):
            raise CellError("date")
        return parse_date(raw)
    if kind in _NUMBERS:
        if isinstance(raw, str) and len(raw) <= MAX_NUMBER and _DECIMAL.fullmatch(raw):
            raw = Decimal(raw)
        if not isinstance(raw, Decimal):
            raise CellError(_NUMBERS[kind])
        return parse_value(column, raw)
    if kind == ValueType.CHOICE:
        if not isinstance(raw, str):
            raise CellError("choice")
        if any(raw == choice.value for choice in column.choices):
            return raw
        # A word of version 1 does, too.
        return parse_value(column, _text(raw))
    if kind == ValueType.COUNTRIES:
        if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
            raise CellError("list")
        if len(raw) > MAX_COUNTRIES or any(len(item) > LOOKUP_LENGTH for item in raw):
            raise CellError("too_long")
        return [_text(item).strip() for item in raw if item.strip()]
    return parse_value(column, _text(raw))


def _text(raw: Any) -> str:
    """A string the database takes; a whole number is one too (the number at the visa
    center), a fraction is not: «1.50» would lose its zero."""
    if isinstance(raw, Decimal) and raw.as_tuple().exponent == 0:
        return str(raw)
    if not isinstance(raw, str):
        raise CellError("value")
    if len(raw) > MAX_TEXT:
        raise CellError("too_long")
    if UNSTORABLE.search(raw):
        raise CellError("characters")
    return raw
