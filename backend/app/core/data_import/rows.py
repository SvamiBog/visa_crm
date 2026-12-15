"""A row in progress and the small helpers of the import.

One part of the import (backlog 3.13.1): its rules are in app/core/data_import/__init__.py.
"""

import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any, NamedTuple

from app.core.data_format import ValueType
from app.core.data_import.report import ADDRESS, WORK
from app.core.data_values import normalize
from app.core.finance import to_base
from app.core.workbook import Issue, Place, Row, SheetData
from app.models import (
    CaseFinance,
)


@dataclass
class _Row:
    """One row in progress: the sheet, its values, what it changed."""

    sheet: SheetData
    row: Row
    snapshot: bool = False
    warnings: list[Issue] = field(default_factory=list)
    created: Counter[str] = field(default_factory=Counter)
    updated: Counter[str] = field(default_factory=Counter)
    # List entries the row adds: indexed only once the row is imported.
    new_entries: list[tuple[ValueType, str, Any]] = field(default_factory=list)
    # Something was written: a failure after it is undone in the memory.
    wrote: bool = False
    # The records the row made, and the payments and expenses it became.
    made: list[Any] = field(default_factory=list)
    took: list[uuid.UUID] = field(default_factory=list)
    # Whose card the row is about (app/core/import_cards.py): a client, or the
    # specialist's own accounts.
    client: uuid.UUID | None = None
    own: bool = False

    @property
    def values(self) -> dict[str, Any]:
        return self.row.values

    def header(self, key: str) -> str | None:
        return self.sheet.headers.get(key)

    def warn(self, key: str | None, reason: str) -> None:
        self.warnings.append(self.issue(reason, key))

    def issue(self, reason: str, key: str | None = None) -> Issue:
        return self.sheet.issue(reason, self.row, self.header(key) if key else None)

    def warn_missing(self, key: str, reason: str) -> None:
        """A warning about a column the file may not have at all: named in the file's words
        all the same, so the report says what is missing."""
        column = self.sheet.spec.column(key)
        if (name := self.header(key)) is None:
            spec = self.sheet.spec
            if self.sheet.json:
                name = column.name
            else:
                name = column.ru if self.sheet.title == spec.ru else column.en
        self.warnings.append(self.sheet.issue(reason, self.row, name))

    def blank(self, key: str) -> bool:
        """The cell is in the file and empty: a snapshot row clears its field."""
        return self.snapshot and key in self.row.blank


def applicant_column(r: _Row) -> str | None:
    """The first of the visa form's address and work columns the row has: where the report
    puts a line about them (backlog 2.4.4)."""
    return next((key for key in (*ADDRESS, *WORK) if key in r.values), None)


def name_key(value: str) -> str:
    """A person's name for matching: «Иванова Анна» and «анна иванова» are one."""
    return " ".join(sorted(normalize(value).split()))


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, UTC)


def _around(row: Row) -> list[Place]:
    """The places of the records a JSON file's record lies in: its case, its client."""
    place = row.place or ()
    return [place[:end] for end in range(1, len(place))]


def _by_case(records: Any) -> defaultdict[uuid.UUID, list[Any]]:
    of: defaultdict[uuid.UUID, list[Any]] = defaultdict(list)
    for record in records:
        of[record.case_id].append(record)
    return of


def _uuid(code: str | None) -> uuid.UUID | None:
    if code is None:
        return None
    try:
        return uuid.UUID(code)
    except ValueError:
        return None


@dataclass
class _PricedIn:
    """The price of a case as it was before it was put in the base currency."""

    finance: CaseFinance
    values: tuple[Any, ...] | None

    def restore(self) -> None:
        if self.values is not None:
            (
                self.finance.currency,
                self.finance.rate,
                self.finance.price,
                self.finance.prepayment,
                self.finance.consultation_credit,
            ) = self.values


def _price_in_base(finance: CaseFinance, base: str) -> _PricedIn:
    """Puts the price of a case priced in another currency in the base one, at its rate."""
    if finance.currency == base:
        return _PricedIn(finance, None)
    kept = _PricedIn(
        finance,
        (
            finance.currency,
            finance.rate,
            finance.price,
            finance.prepayment,
            finance.consultation_credit,
        ),
    )
    for attr in ("price", "prepayment", "consultation_credit"):
        value = getattr(finance, attr)
        if value is not None:
            setattr(finance, attr, to_base(value, finance.rate))
    finance.currency, finance.rate = base, Decimal(1)
    return kept


class _Counted(NamedTuple):
    """A sum as a record of the CRM holds it: with its rate and in the base currency."""

    amount: Decimal | None
    currency: str | None
    rate: Decimal | None
    base: Decimal | None
