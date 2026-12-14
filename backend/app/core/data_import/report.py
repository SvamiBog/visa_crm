"""Constants of the import, its report and its progress.

One part of the import (backlog 3.13.1): its rules are in app/core/data_import/__init__.py.
"""

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from app.core.applicant_data import ADDRESS_FIELDS, WORK_FIELDS
from app.core.data_format import ValueType
from app.core.workbook import Issue
from app.models import (
    CaseStage,
)

# Sheets in the order their records depend on each other.
SHEET_ORDER = (
    "clients",
    "notes",
    "consultations",
    "cases",
    "payments",
    "expenses",
    "queue",
    "attempts",
    "accounts",
    "bookings",
)
# The report keeps this many skipped rows and warnings; the counts are always whole.
REPORT_LIMIT = 1000
# Values unknown to one list the report names, each for the specialist's choice; the rest
# are counted and get what an untouched value gets (backlog S23).
MAX_CHOICES = 1000
# So does a card, of the lines about its client: the page draws them all.
CARD_LIMIT = 200
# Where the first specialist's clients apply: the default country of application.
DEFAULT_SUBMISSION = "BY"
# Applicants in one consultation (the consultations table check).
APPLICANTS = range(1, 31)
STAY_DAYS = range(1, 3661)
BIRTH_YEARS_FROM = 1910
STAGE_ORDER = list(CaseStage)
FRESH = {"populate_existing": True}
# The card's marks that a contract or a consent is not needed (backlog 1.15.20).
PAPER_MARKS = ("contract_not_required", "consent_not_required")
# The passport page on the card's questionnaire (app/core/questionnaire.py → Passport).
PASSPORT = (
    "passport_number",
    "personal_number",
    "nationality",
    "sex",
    "passport_issued_on",
    "passport_expires_on",
    "passport_issued_by",
    "birth_place",
)
# The visa form's home address and work on the card (app/core/applicant_data.py,
# backlog 2.4.4): the format's column → the part of its group it fills. The address's
# columns are its parts with «home_»; the work's are its parts.
ADDRESS = {f"home_{part}": part for part in ADDRESS_FIELDS}
WORK = {part: part for part in WORK_FIELDS}
# A choice for an unknown list value: add it, leave the cell empty, or an entry's id.
NEW, SKIP = "new", "skip"
# Sheets whose codes other sheets point to.
_CODED = {"clients", "consultations", "cases"}


class ImportStopped(Exception):
    """The run was asked to stop (a newer check replaced it); nothing it did is kept."""


@dataclass
class Progress:
    """How far a run is: the rows of the file gone through."""

    rows_done: int = 0
    rows_total: int = 0
    # Set from outside: the run stops before its next row.
    stop: bool = False
    # The row being gone through, for the log of a run that failed: the sheet's key in the
    # format and the row's number, nothing of the file's values.
    sheet: str | None = None
    row: int | None = None

    def check(self) -> None:
        if self.stop:
            raise ImportStopped


class SkipRow(Exception):
    def __init__(self, reason: str, column: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.column = column


@dataclass
class Report:
    rows: int = 0
    imported: int = 0
    skipped: list[dict[str, Any]] = field(default_factory=list)
    skipped_count: int = 0
    warnings: list[dict[str, Any]] = field(default_factory=list)
    warnings_count: int = 0
    created: Counter[str] = field(default_factory=Counter)
    updated: Counter[str] = field(default_factory=Counter)
    # Values not found in a list: type → normalized value → the value as typed, rows. The
    # first MAX_CHOICES of a list; the others only by their normalized value, to be counted.
    unknown: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    unnamed: dict[str, set[str]] = field(default_factory=dict)

    def skip(self, issue: Issue) -> None:
        self.skipped_count += 1 + (issue.records or 0)
        if len(self.skipped) < REPORT_LIMIT:
            self.skipped.append(_issue(issue))

    def warn(self, issue: Issue) -> None:
        self.warnings_count += 1
        if len(self.warnings) < REPORT_LIMIT:
            self.warnings.append(_issue(issue))

    def seen_unknown(self, t: ValueType, key: str, value: str) -> None:
        named = self.unknown.setdefault(t.value, {})
        if key in named:
            named[key]["rows"] += 1
        elif len(named) < MAX_CHOICES:
            named[key] = {"value": value, "rows": 1}
        else:
            self.unnamed.setdefault(t.value, set()).add(key)

    def as_json(self) -> dict[str, Any]:
        return {
            "rows": self.rows,
            "imported": self.imported,
            "skipped": self.skipped,
            "skipped_count": self.skipped_count,
            "warnings": self.warnings,
            "warnings_count": self.warnings_count,
            "created": dict(self.created),
            "updated": dict(self.updated),
            "unknown": {
                kind: [
                    {"key": key, "value": item["value"], "rows": item["rows"]}
                    for key, item in values.items()
                ]
                for kind, values in self.unknown.items()
            },
            "unknown_more": {kind: len(keys) for kind, keys in self.unnamed.items()},
        }


def _issue(issue: Issue) -> dict[str, Any]:
    line = {"sheet": issue.sheet, "row": issue.row, "column": issue.column, "reason": issue.reason}
    if issue.place is not None:
        line["place"] = issue.place
    if issue.records is not None:
        line["records"] = issue.records
    return line
