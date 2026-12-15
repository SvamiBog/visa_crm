"""The import of a file in the VisaCRM data format (backlog 1.21, docs/data-format.md →
«Повторная загрузка», docs/decisions.md → «Формат данных VisaCRM»).

The sheets go in the order their records depend on each other: clients, notes,
consultations, cases, payments, expenses, the queue, windowed applications, accounts,
bookings. Codes link the sheets of one file. A row finds its record by the CRM's own code
(an export), else by its content — a client by phone, Telegram nick, the card the same row
became before or a unique name, a case by the client, the country, its source and which
such row it is, a payment by its day, sum and currency and which such row it is — else the
record is made. So a file made again by the AI, with other codes, finds what the last one
made, namesakes without a phone too (backlog A5).

A file from the AI or made by hand only adds: an empty cell changes nothing, and a client's
card only gets what it does not have yet. A row of an export (its own code is the CRM's and
the file says when it was exported) is a snapshot of its record: its values replace the
record's, an empty cell clears the field, and a record changed in the CRM after the export
is left alone. A password is never cleared by an empty cell.

The workspace's records are loaded once and looked up in memory. Each row runs in its own
savepoint: a row the database refuses is skipped and reported, and what it did is taken
back from the memory too — the records it made are forgotten, the ones it changed are read
again (the rollback expired them) — without loading the workspace anew.

A new record in another currency without a rate of its own takes the site's latest
National Bank rate (app/core/rates.py): the import asks the bank nothing. A record that is
already in the CRM keeps its rate unless the file gives one or changes its sum or currency
(backlog A4). A run reports how far it is in
its Progress, which the page shows while the file loads in the background
(app/core/import_jobs.py), and stops at the next row when asked to.

The visa form's address and work (backlog 2.4.4) are kept only for a client with a case: one
in the CRM or one the file makes. After the last row the run looks again in the database, and
a client left without a case (the file's case failed, or the CRM's was deleted meanwhile)
loses what the file gave (engine.py → _forget_without_case).

A JSON file (version 2, backlog 1.27) comes as the same sheets. What differs is the report: a
record is named by its place in the file, a client or a case that cannot be loaded takes the
records inside it along as one line, and what the reader found is on the client's card too.
"""

from app.core.data_import.accounts import AccountSheets
from app.core.data_import.bookings import BookingSheets
from app.core.data_import.cases import CaseSheets
from app.core.data_import.clients import ClientSheets
from app.core.data_import.engine import Engine
from app.core.data_import.money import MoneySheets
from app.core.data_import.queue import QueueSheets
from app.core.data_import.report import (
    ADDRESS,
    CARD_LIMIT,
    MAX_CHOICES,
    NEW,
    PASSPORT,
    SKIP,
    WORK,
    ImportStopped,
    Progress,
    Report,
)
from app.core.data_import.steps import Steps

__all__ = [
    "ADDRESS",
    "CARD_LIMIT",
    "ImportStopped",
    "MAX_CHOICES",
    "NEW",
    "PASSPORT",
    "Progress",
    "Report",
    "SKIP",
    "WORK",
    "WorkbookImport",
]


class WorkbookImport(
    ClientSheets,
    CaseSheets,
    MoneySheets,
    QueueSheets,
    AccountSheets,
    BookingSheets,
    Steps,
    Engine,
):
    """One run of the import over a parsed workbook (app/core/workbook.py).

    Its methods are kept by sheet in the parts it inherits (backlog 3.13.1); no method is
    defined in two parts (tests/test_data_import_layout.py).
    """
