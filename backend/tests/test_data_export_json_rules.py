"""The export as a JSON file of the format, version 2 (backlog 1.29, docs/data-format.md →
«Выгрузка»): each client with their records inside, each case with its own, the specialist's
accounts at the top; every record with the CRM's id; the moment of the export with its
offset; values as the format writes them. The reader takes the file back as it is: every id
a record's code, the moment the import compares records with, nothing to report."""

import json
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.core.data_export import json_file, json_value, sheets_of
from app.core.data_format import BY_KEY, SECTIONS, ColumnKind, ValueType
from app.core.data_json import read_json
from app.core.data_records import Localized, Record
from app.core.modules import MODULES
from app.core.workbook import MAX_BYTES, MAX_ROWS

CASES = BY_KEY["cases"]
CLIENTS = BY_KEY["clients"]
MINSK = timezone(timedelta(hours=3))
AT = datetime(2026, 12, 7, 21, 15, 0, 123000, tzinfo=MINSK)
EVERY_MODULE = {m.key for m in MODULES}


def ids(n: int) -> list[str]:
    return [str(uuid.uuid4()) for _ in range(n)]


def record(sheet: str, code: str, values: dict[str, Any], *children: Record, **links: Any):
    return Record(sheet, None, values, tuple(children), {"code": code, **links})


def exported(
    clients: list[tuple[Record, ...]],
    own: list[Record] = (),  # type: ignore[assignment]
    *,
    modules: set[str] = EVERY_MODULE,
    passwords: dict[str, str] | None = None,
    language: str = "ru",
) -> bytes:
    return json_file(
        clients,
        own,
        sheets=sheets_of(modules),
        exported_at=AT,
        workspace="Кабинет",
        base_currency="BYN",
        passwords=passwords,
        language=language,
    )


def anna() -> tuple[tuple[Record, ...], dict[str, str]]:
    """A client with a note, a consultation, a case of a family with a payment and an
    account, and the ids of each."""
    client, note, talk, case, payment, account, group = ids(7)
    poland = Localized("Польша", "Poland")
    records = (
        record("clients", client, {"last_name": "Образцова", "first_name": "Анна"}),
        record(
            "notes",
            note,
            {"written_on": date(2026, 1, 15), "body": "Писать после 18:00"},
            client=client,
            client_name="Образцова Анна",
        ),
        record(
            "consultations",
            talk,
            {"held_on": date(2026, 1, 15), "destinations": [poland], "decision": "yes"},
            client=client,
        ),
        record(
            "cases",
            case,
            {
                "number": 1,
                # The card's family is the others' names; the file's is the group's code.
                "family": "Образцов Иван",
                "destination": poland,
                "outcome": "visa",
                "after_appeal": True,
                "price": Decimal("400.00"),
                "paid": Decimal("150.00"),
                "balance": Decimal("250.00"),
                "vac_number": None,
            },
            record(
                "payments",
                payment,
                {"paid_on": date(2026, 1, 20), "amount": Decimal("150.00"), "currency": "BYN"},
                case=case,
                client_name="Образцова Анна",
                country=poland,
            ),
            record(
                "accounts",
                account,
                {"system": "VFS Global", "login": "anna@example.com", "password": None},
                case=case,
            ),
            client=client,
            consultation=talk,
            family=group,
        ),
    )
    named = dict(client=client, note=note, talk=talk, case=case, payment=payment, account=account)
    return records, named | {"group": group}


def test_a_value_is_written_as_the_format_reads_it():
    outcome = CASES.column("outcome")
    assert json_value(outcome, "visa", "ru") == "visa"
    appeal = CASES.column("after_appeal")
    assert json_value(appeal, True, "ru") is True
    assert json_value(appeal, False, "ru") is False
    poland = Localized("Польша", "Poland")
    assert json_value(CASES.column("destination"), poland, "en") == "Poland"
    destinations = BY_KEY["consultations"].column("destinations")
    assert json_value(destinations, [poland], "ru") == ["Польша"]
    # A sum stays exact: text with a dot, never a float.
    assert json_value(CASES.column("price"), Decimal("800.50"), "ru") == "800.50"
    assert json_value(BY_KEY["payments"].column("rate"), Decimal("3.4512"), "ru") == "3.4512"
    assert json_value(CASES.column("submission_on"), date(2026, 3, 10), "ru") == "2026-03-10"
    # The passport's dates are kept as ISO text on the card's questionnaire.
    assert json_value(CLIENTS.column("passport_issued_on"), "2020-02-29", "ru") == "2020-02-29"
    assert json_value(CASES.column("stay_days"), 90, "ru") == 90
    for empty in (None, [], ""):
        assert json_value(CASES.column("vac_number"), empty, "ru") is None
    # Control characters pasted from Word: the card keeps them, the import refuses them.
    notes = BY_KEY["notes"].column("body")
    assert json_value(notes, "Справка\x0bиз банка\x0c", "ru") == "Справкаиз банка"
    assert json_value(notes, "строка\nвторая\tтаб", "ru") == "строка\nвторая\tтаб"


def test_records_lie_inside_their_client_and_case_with_the_crm_ids():
    records, named = anna()
    own = record("accounts", ids(1)[0], {"system": "Gmail", "login": "me@example.com"})

    data = json.loads(exported([records], [own]))

    assert list(data)[:6] == [
        "format",
        "version",
        "exported_at",
        "workspace",
        "base_currency",
        "with_passwords",
    ]
    assert (data["format"], data["version"]) == ("visacrm", 2)
    # The moment with its offset, to the millisecond: a change of the time zone moves nothing.
    assert data["exported_at"] == "2026-12-07T21:15:00.123+03:00"
    assert (data["workspace"], data["base_currency"], data["with_passwords"]) == (
        "Кабинет",
        "BYN",
        False,
    )
    [client] = data["clients"]
    assert client["id"] == named["client"]
    assert client["notes"] == [
        {"id": named["note"], "date": "2026-01-15", "text": "Писать после 18:00"}
    ]
    [talk] = client["consultations"]
    # The consultation's id is all a case needs to name it.
    assert talk == {
        "id": named["talk"],
        "date": "2026-01-15",
        "destinations": ["Польша"],
        "decision": "yes",
    }
    [case] = client["cases"]
    assert case["id"] == named["case"]
    assert (case["family"], case["consultation"]) == (named["group"], named["talk"])
    assert (case["destination"], case["outcome"], case["after_appeal"]) == ("Польша", "visa", True)
    assert (case["number"], case["paid"], case["balance"]) == (1, "150.00", "250.00")
    # An empty field is left out: it changes nothing when the file comes back.
    assert "vac_number" not in case
    assert case["payments"] == [
        {"id": named["payment"], "date": "2026-01-20", "amount": "150.00", "currency": "BYN"}
    ]
    [account] = case["accounts"]
    assert account == {"id": named["account"], "system": "VFS Global", "login": "anna@example.com"}
    assert data["accounts"] == [
        {"id": own.links["code"], "system": "Gmail", "login": "me@example.com"}
    ]
    # No link of the XLSX file, no client's name or country beside it.
    text = json.dumps(data, ensure_ascii=False)
    for name in ('"client"', '"case"', '"client_name"', '"country"', '"code"'):
        assert name not in text


def test_with_passwords_the_accounts_have_theirs():
    records, named = anna()

    data = json.loads(exported([records], passwords={named["account"]: "Pa55word"}))

    assert data["with_passwords"] is True
    [account] = data["clients"][0]["cases"][0]["accounts"]
    assert account["password"] == "Pa55word"


def test_the_fields_and_sections_of_a_module_the_workspace_has_not_are_left_out():
    records, _ = anna()

    data = json.loads(exported([records], modules=EVERY_MODULE - {"finances", "vault"}))

    [case] = data["clients"][0]["cases"]
    for name in ("price", "paid", "balance", "payments", "accounts"):
        assert name not in case
    assert case["destination"] == "Польша"


def test_an_export_reads_back_as_its_records_with_nothing_to_report():
    records, named = anna()

    book = read_json(exported([records], passwords={named["account"]: "Pa55word"}))

    assert (book.skipped, book.warnings) == ([], [])
    assert book.exported_at == AT
    rows = {key: sheet.rows for key, sheet in book.sheets.items()}
    assert rows["clients"][0].values["code"] == named["client"]
    [case] = rows["cases"]
    assert case.values["code"] == named["case"]
    assert (case.values["client"], case.values["consultation"]) == (named["client"], named["talk"])
    assert case.values["family"] == named["group"]
    # The case's number, «paid» and «balance» are for reading: never loaded.
    assert not {"number", "paid", "balance"} & set(case.values)
    assert rows["payments"][0].values["case"] == named["case"]
    assert rows["accounts"][0].values["password"] == "Pa55word"


# A note of a few sentences: 300 letters.
NOTE = ("Клиентка просит писать после 18:00, документы пришлёт в пятницу. " * 5)[:300]


def _filled(sheet_key: str, n: int) -> dict[str, Any]:
    """Every field of a record filled the way a busy workspace fills it: names and short
    texts, a note of a few sentences."""
    values: dict[str, Any] = {}
    for column in BY_KEY[sheet_key].columns:
        if column.kind == ColumnKind.KEY or column.links_sheets:
            continue
        kind = column.type
        if kind == ValueType.BOOL:
            values[column.key] = True
        elif kind == ValueType.DATE:
            values[column.key] = date(2026, 3, 10)
        elif kind == ValueType.INT:
            values[column.key] = n % 100
        elif kind in (ValueType.MONEY, ValueType.RATE):
            values[column.key] = Decimal("1234.56")
        elif kind == ValueType.PERCENT:
            values[column.key] = Decimal("12.50")
        elif kind == ValueType.TELEGRAM:
            values[column.key] = f"@client_{n}"
        elif kind == ValueType.EMAIL:
            values[column.key] = f"client.{n}@example.com"
        elif kind == ValueType.DOCUMENT_NUMBER:
            values[column.key] = f"MP{n:07d}"
        elif kind == ValueType.CURRENCY:
            values[column.key] = "EUR"
        elif kind == ValueType.CHOICE:
            values[column.key] = column.choices[0].value
        elif kind in (ValueType.COUNTRY, ValueType.CITY):
            values[column.key] = Localized("Нидерланды", "Netherlands")
        elif kind == ValueType.COUNTRIES:
            values[column.key] = [Localized("Польша", "Poland"), Localized("Латвия", "Latvia")]
        elif kind == ValueType.PHONE:
            values[column.key] = "+375291234567"
        elif column.max_length and column.max_length > 500:
            values[column.key] = NOTE
        else:
            values[column.key] = f"Значение поля {n}"[: column.max_length or 100]
    return values


def test_an_export_of_twenty_thousand_records_fits_what_the_import_takes():
    """The limit of an uploaded file (docs/data-format.md → «Пределы»): an export of a
    workspace at the import's limit of records loads back. Each client here has a note, a
    consultation and two cases, each case three payments, an expense, a queue entry, an
    application, a booking and an account: 21 records, every field filled."""
    per_client = 21
    clients = []
    for n in range(MAX_ROWS // per_client):
        client = ids(1)[0]
        cases = []
        for _ in range(2):
            case = ids(1)[0]
            children = [
                record(key, ids(1)[0], _filled(key, n), case=case)
                for key in ("payments", "payments", "payments", *SECTIONS["cases"][1:])
            ]
            cases.append(record("cases", case, _filled("cases", n), *children, client=client))
        clients.append(
            (
                record("clients", client, _filled("clients", n)),
                record("notes", ids(1)[0], _filled("notes", n), client=client),
                record("consultations", ids(1)[0], _filled("consultations", n), client=client),
                *cases,
            )
        )
    assert MAX_ROWS - per_client < len(clients) * per_client <= MAX_ROWS

    content = exported(clients, passwords={})

    assert len(content) <= MAX_BYTES, f"{len(content) / 2**20:.1f} MB"
    book = read_json(content)
    assert (book.skipped, book.warnings) == ([], [])
    assert sum(len(sheet.rows) for sheet in book.sheets.values()) == len(clients) * per_client
