"""Reading a JSON file of the VisaCRM data format, version 2 (backlog 1.27, docs/data-format.md →
«Версия 2»): records inside their client and case, values read strictly, what has no place in
the format, where an error is, and the files that are refused. The reader makes the same
Workbook an XLSX file does, so the import is one for both."""

import json
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.core import data_json
from app.core.data_format import BY_KEY, SECTIONS, SHEETS, TOP_SECTIONS, ColumnKind, ValueType
from app.core.data_json import MAX_UNKNOWN, read_file, read_json
from app.core.workbook import MAX_ROWS, Issue, Workbook, WorkbookError
from tests.test_workbook_rules import book as xlsx

DOC = Path(__file__).parents[2] / "docs" / "data-format.md"
HEAD = '"format": "visacrm", "version": 2'


def file(clients: Any = None, **top: Any) -> bytes:
    """A JSON file with the clients given and anything else at its top level."""
    body: dict[str, Any] = {"format": "visacrm", "version": 2, **top}
    if clients is not None:
        body["clients"] = clients
    return json.dumps(body).encode()


def client(**fields: Any) -> dict[str, Any]:
    return {"last_name": "Иванова", "first_name": "Анна", **fields}


def case(**fields: Any) -> dict[str, Any]:
    return {"destination": "Польша", **fields}


def lines(issues: list[Issue]) -> list[tuple]:
    """Where and why: «clients 1 > cases 2», the field and the reason."""
    return [
        (" > ".join(f"{s} {n}" for s, n in i.place or ()), i.column, i.reason, i.records)
        for i in issues
    ]


def only(book: Workbook, section: str) -> dict[str, Any]:
    """The values of a section's one record."""
    [row] = book.sheets[section].rows
    return row.values


# --- The shape of the file ----------------------------------------------------------------


def test_a_file_of_names_and_phones_only():
    book = read_json(
        file([{"last_name": "Иванова", "phone": "+375291234567"}, {"first_name": "П"}])
    )

    assert list(book.sheets) == ["clients"]
    first, second = book.sheets["clients"].rows
    assert (first.values["last_name"], first.values["phone"]) == ("Иванова", "+375291234567")
    assert second.values["first_name"] == "П"
    assert (first.place, second.place) == ((("clients", 1),), (("clients", 2),))
    assert (book.skipped, book.warnings, book.exported_at) == ([], [], None)


def test_records_lie_inside_their_client_and_case():
    book = read_json(
        file(
            [
                client(),
                client(
                    notes=[{"text": "Писать после 18:00", "date": "2026-01-15"}],
                    consultations=[{"date": "2026-01-16"}],
                    accounts=[{"system": "Почта", "login": "anna@mail.ru"}],
                    cases=[
                        case(),
                        case(
                            payments=[{"date": "2026-02-01", "amount": "200.00"}],
                            expenses=[
                                {"date": "2026-02-02", "amount": 30, "description": "Авиабронь"}
                            ],
                            queue=[{"queued_on": "2026-02-03"}],
                            attempts=[{"sent_on": "2026-02-04"}],
                            bookings=[{"place": "Отель"}],
                            accounts=[{"system": "VFS", "login": "id1"}],
                        ),
                    ],
                ),
            ],
            accounts=[{"system": "Почта", "login": "my@mail.ru"}],
        )
    )

    assert (book.skipped, book.warnings) == ([], [])
    assert set(book.sheets) == {sheet.key for sheet in SHEETS}
    anna = book.sheets["clients"].rows[1].values["code"]
    second = book.sheets["cases"].rows[1]
    assert second.values["client"] == anna
    assert second.place == (("clients", 2), ("cases", 2))
    for section in ("notes", "consultations"):
        assert only(book, section)["client"] == anna
    for section in ("payments", "expenses", "queue", "attempts", "bookings"):
        assert only(book, section)["case"] == second.values["code"], section
    assert book.sheets["payments"].rows[0].place == (
        ("clients", 2),
        ("cases", 2),
        ("payments", 1),
    )
    note, payment = only(book, "notes"), only(book, "payments")
    assert (note["written_on"], note["body"]) == (date(2026, 1, 15), "Писать после 18:00")
    assert (payment["paid_on"], payment["amount"]) == (date(2026, 2, 1), Decimal("200.00"))
    # Three levels of accounts: the specialist's own, the client's, the case's.
    links = {r.values["login"]: r.values for r in book.sheets["accounts"].rows}
    assert "client" not in links["my@mail.ru"] and "case" not in links["my@mail.ru"]
    assert links["anna@mail.ru"]["client"] == anna and "case" not in links["anna@mail.ru"]
    assert links["id1"]["case"] == second.values["code"]


def test_the_codes_that_link_records_are_never_an_id_of_the_crm():
    book = read_json(file([client(cases=[case()])]))
    for section in ("clients", "cases"):
        with pytest.raises(ValueError):
            uuid.UUID(only(book, section)["code"])


def test_an_id_of_the_crm_is_the_records_code_and_any_other_id_is_not_read():
    anna, trip = str(uuid.uuid4()), str(uuid.uuid4())
    payment = {"id": trip.upper(), "date": "2026-02-01", "amount": 1}
    book = read_json(
        file([client(id=anna, cases=[case(id="1", payments=[payment])]), client(id=7)])
    )

    assert book.sheets["clients"].rows[0].values["code"] == anna
    assert only(book, "cases")["client"] == anna
    assert only(book, "payments")["code"] == trip
    assert only(book, "cases")["code"] != "1"
    assert (book.skipped, book.warnings) == ([], [])


def test_an_export_says_when_it_was_made_and_of_what():
    """Backlog 1.29: an export's rows are snapshots of their records, compared with the
    moment it was made; its offset keeps that moment when the workspace's zone changes."""
    book = read_json(
        file(
            [client()],
            exported_at="2026-12-07T21:15:00.123+03:00",
            workspace="Кабинет",
            base_currency="BYN",
            with_passwords=False,
        )
    )

    assert book.exported_at == datetime(
        2026, 12, 7, 21, 15, 0, 123000, tzinfo=timezone(timedelta(hours=3))
    )
    assert (book.skipped, book.warnings) == ([], [])


def test_a_moment_without_its_offset_is_read_in_the_workspace_time_zone():
    """As «Выгружено» of an XLSX export: an export whose offset was lost keeps the guard
    against records changed in the CRM since (the import reads it in the workspace's zone)."""
    book = read_json(file([client()], exported_at="2026-12-07T21:15:00"))

    assert book.exported_at == datetime(2026, 12, 7, 21, 15)
    assert (book.skipped, book.warnings) == ([], [])


@pytest.mark.parametrize(
    "moment",
    ["07.12.2026 21:15", 5, "9999-12-31T23:59:59-23:59", "0001-01-01T00:00+23:59", "", None],
)
def test_a_moment_that_cannot_be_read_is_no_time_of_an_export(moment: Any):
    """At the edge of the calendar a moment cannot be moved to UTC: it is not read either."""
    book = read_json(file([client()], exported_at=moment))

    assert book.exported_at is None
    named = [] if moment in ("", None) else [("", "exported_at", "date", None)]
    assert lines(book.warnings) == named


def test_the_reference_fields_of_an_export_are_passed_by_without_a_word():
    cases = [case(number=3, paid="100.00", balance="300.00")]
    book = read_json(file([client(cases=cases)], exported_at="2026-12-07T21:15:00+03:00"))

    assert (book.skipped, book.warnings) == ([], [])
    assert not {"number", "paid", "balance"} & set(only(book, "cases"))


def test_reference_fields_in_a_file_that_is_no_export_are_named():
    """Money in a case's «paid» of a file from an AI is not loaded: the report says so."""
    book = read_json(file([client(cases=[case(paid="100.00")])]))

    assert [(i.sheet, i.column, i.reason, i.records) for i in book.warnings] == [
        ("cases", "paid", "unknown_field", 1)
    ]


def test_a_repeated_id_skips_the_second_record_with_everything_inside_it():
    same = str(uuid.uuid4())
    payments = [{"date": "2026-02-01", "amount": 1}] * 2
    book = read_json(file([client(id=same), client(id=same, cases=[case(payments=payments)])]))

    assert len(book.sheets["clients"].rows) == 1 and "cases" not in book.sheets
    assert lines(book.skipped) == [("clients 2", "id", "duplicate_code", 3)]


def test_a_case_names_its_consultation_by_the_code_of_any_client():
    """A family's cases come from the consultation of the one who came."""
    book = read_json(
        file(
            [
                client(cases=[case(consultation="к1"), case(consultation="нет такой")]),
                client(consultations=[{"code": "к1", "date": "2026-01-16"}]),
            ]
        )
    )

    [first, second] = [r.values["consultation"] for r in book.sheets["cases"].rows]
    assert first == only(book, "consultations")["code"]
    # Not a code of the file: the import finds nothing by it, and says so.
    assert second not in (first, None)
    with pytest.raises(ValueError):
        uuid.UUID(second)


def test_a_repeated_code_of_a_consultation_skips_it():
    consultations = [{"code": "к1", "date": f"2026-01-{day}"} for day in (16, 17)]
    book = read_json(file([client(consultations=consultations)]))
    assert only(book, "consultations")["held_on"] == date(2026, 1, 16)
    assert lines(book.skipped) == [("clients 1 > consultations 2", "code", "duplicate_code", None)]


# --- Values -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("section", "field", "raw", "value"),
    [
        ("clients", "birth_date", "1990-05-01", date(1990, 5, 1)),
        ("clients", "phone", "+375 (29) 123-45-67", "+375291234567"),
        ("clients", "telegram", "@anna_iv", "anna_iv"),
        ("clients", "sex", "F", "F"),
        ("clients", "contract_number", 17, "17"),
        ("clients", "first_name", "  Анна ", "Анна"),
        ("clients", "nationality", "BY", "BY"),
        ("cases", "price", "800.00", Decimal("800.00")),
        ("cases", "price", "800", Decimal("800.00")),
        ("cases", "price", 800, Decimal("800.00")),
        ("cases", "price", 800.1, Decimal("800.10")),
        ("cases", "price", 0.1 + 0.2, Decimal("0.30")),
        ("cases", "partner_percent", "12.5", Decimal("12.50")),
        ("cases", "registrar_fee_rate", "3.4215", Decimal("3.4215")),
        ("cases", "registrar_fee_currency", "EUR", "EUR"),
        ("cases", "outcome", "not_submitted", "not_submitted"),
        ("cases", "outcome", "не подались", "not_submitted"),
        ("cases", "outcome", "visa", "visa"),
        ("cases", "application_email_owner", "specialist_backup", "specialist_backup"),
        ("cases", "after_appeal", True, True),
        ("cases", "after_appeal", False, False),
        ("cases", "stay_days", 30, 30),
        ("consultations", "destinations", ["Польша", "LV"], ["Польша", "LV"]),
        ("accounts", "password", " 00 12 ", " 00 12 "),
    ],
)
def test_a_value_is_read(section: str, field: str, raw: Any, value: Any):
    book = read_json(with_field(section, field, raw))
    assert (book.skipped, book.warnings) == ([], [])
    found = only(book, section)[key_of(section, field)]
    assert found == value and type(found) is type(value)


REQUIRED = {
    "consultations": {"date": "2026-01-16"},
    "cases": {"destination": "Польша"},
    "payments": {"date": "2026-02-01", "amount": "1.00"},
    "accounts": {"system": "Почта", "login": "a@b.by"},
}


def with_field(section: str, field: str, raw: Any) -> bytes:
    """A file with one record of the section that has the field."""
    if section == "clients":
        return file([client(**{field: raw})])
    record = {**REQUIRED[section], field: raw}
    if section == "payments":
        return file([client(cases=[case(payments=[record])])])
    return file([client(**{section: [record]})])


def key_of(section: str, name: str) -> str:
    return next(c.key for c in BY_KEY[section].fields if c.name == name)


@pytest.mark.parametrize(
    ("section", "field", "raw", "reason"),
    [
        # A date is ГГГГ-ММ-ДД and nothing else: a moment written by a script may be the day
        # before in the specialist's time zone.
        ("clients", "birth_date", "01.05.1990", "date"),
        ("clients", "birth_date", "1990-5-1", "date"),
        ("clients", "birth_date", "1990-05-01T21:00:00.000Z", "date"),
        ("clients", "birth_date", "1990-02-30", "date"),
        ("clients", "birth_date", 19900501, "date"),
        ("clients", "birth_date", "0026-11-05", "out_of_range"),
        # A sum has a dot and no spaces: «1,200» would read as 1.20.
        ("cases", "price", "1,200", "money"),
        ("cases", "price", "1 200", "money"),
        ("cases", "price", "400 BYN", "money"),
        ("cases", "price", "-5", "money"),
        ("cases", "price", -5, "money"),
        ("cases", "price", True, "money"),
        ("cases", "price", "٤٠٠", "money"),
        ("cases", "price", "1e3", "money"),
        ("cases", "partner_percent", "120", "percent"),
        ("cases", "registrar_fee_rate", "0", "rate"),
        ("cases", "registrar_fee_currency", "RUB", "currency"),
        ("cases", "stay_days", "тридцать", "number"),
        ("cases", "stay_days", 1.5, "number"),
        ("cases", "after_appeal", "да", "yes_no"),
        ("cases", "after_appeal", 1, "yes_no"),
        ("cases", "outcome", "виза!!!выдана", "choice"),
        ("cases", "outcome", 1, "choice"),
        ("clients", "phone", "8 029 111-22-33", "phone"),
        ("clients", "phone", 375291234567, "phone"),
        ("clients", "telegram", "в вайбере", "telegram"),
        ("clients", "email", "anna", "email"),
        ("clients", "passport_number", "МР-12", "document_number"),
        ("clients", "birth_place", "x" * 201, "too_long"),
        ("clients", "birth_place", "x" * 100_000, "too_long"),
        # A fraction or a list is not a text.
        ("clients", "birth_place", 1.5, "value"),
        ("clients", "birth_place", True, "value"),
        ("clients", "birth_place", ["Минск"], "value"),
        ("clients", "birth_place", {"city": "Минск"}, "value"),
        ("accounts", "password", 1.50, "value"),
        ("consultations", "destinations", "Польша", "list"),
        ("consultations", "destinations", ["Польша", 1], "list"),
        ("consultations", "destinations", ["Польша"] * 101, "too_long"),
        # What the database would refuse, or the answer of the API could not carry.
        ("clients", "birth_place", "Мин\x00ск", "characters"),
        ("clients", "birth_place", "Мин\ud800ск", "characters"),
        ("accounts", "password", "pa\x00ss", "characters"),
        ("consultations", "destinations", ["\ud800"], "characters"),
    ],
    # A value may be too long for a test's name, and not a text at all.
    ids=lambda value: ascii(value)[:40],
)
def test_a_value_that_does_not_fit_is_left_out_and_named(
    section: str, field: str, raw: Any, reason: str
):
    book = read_json(with_field(section, field, raw))

    [row] = book.sheets[section].rows
    key = key_of(section, field)
    assert key not in row.values and key in row.invalid
    assert book.skipped == []
    place = "clients 1" if section == "clients" else f"clients 1 > {section} 1"
    assert lines(book.warnings) == [(place, field, reason, None)]


@pytest.mark.parametrize("number", ["1e999999999", "1" * 5000, "0e999999999", "1e-999999999"])
def test_a_number_no_one_writes_by_hand_is_not_counted(number: str):
    """Python would spend the server's memory and time on it."""
    for field in ("price", "stay_days", "vac_number"):
        data = (
            f'{{{HEAD}, "clients": [{{"cases": [{{"destination": "PL", "{field}": {number}}}]}}]}}'
        )
        book = read_json(data.encode())
        assert len(book.warnings) == 1 and field not in only(book, "cases"), field


def test_null_and_an_empty_string_are_an_empty_field_and_a_missing_one_is_not():
    fields = {"phone": None, "telegram": "", "birth_place": "  "}
    [row] = read_json(file([client(**fields)])).sheets["clients"].rows
    assert row.blank == {"phone", "telegram", "birth_place"}
    book = read_json(file([client(consultations=[{"date": "2026-01-16", "destinations": []}])]))
    assert book.sheets["consultations"].rows[0].blank == {"destinations"}


# --- Errors -------------------------------------------------------------------------------


def test_a_record_without_a_required_field_is_skipped_with_everything_inside_it():
    payments = [{"date": "2026-02-01", "amount": 1}, {"date": "2026-02-02", "amount": 2}]
    book = read_json(
        file(
            [
                client(
                    notes=[{"text": ""}],
                    cases=[
                        {
                            "price": 100,
                            "payments": payments,
                            "queue": [{"queued_on": "2026-01-01"}],
                        },
                        case(
                            payments=[{"amount": 5}, {"date": "15.01.2026", "amount": 6}, *payments]
                        ),
                    ],
                )
            ]
        )
    )

    assert len(book.sheets["cases"].rows) == 1 and len(book.sheets["payments"].rows) == 2
    assert "queue" not in book.sheets and "notes" not in book.sheets
    assert sorted(lines(book.skipped), key=str) == [
        ("clients 1 > cases 1", "destination", "required", 3),
        ("clients 1 > cases 2 > payments 1", "date", "required", None),
        ("clients 1 > cases 2 > payments 2", "date", "date", None),
        ("clients 1 > notes 1", "text", "required", None),
    ]


def test_a_currency_the_crm_does_not_keep_skips_the_payment():
    record = {"date": "2026-02-01", "amount": 1, "currency": "RUB"}
    book = read_json(file([client(cases=[case(payments=[record])])]))
    assert "payments" not in book.sheets
    assert lines(book.skipped) == [
        ("clients 1 > cases 1 > payments 1", "currency", "currency", None)
    ]


def test_what_is_not_a_list_of_records_is_named():
    book = read_json(file([client(cases=case(), notes="текст"), "Анна", client(cases=None)]))
    assert len(book.sheets["clients"].rows) == 2
    assert lines(book.skipped) == [
        ("clients 1", "notes", "list", None),
        ("clients 1", "cases", "list", None),
        ("clients 2", None, "record", None),
    ]


def test_a_field_written_twice_is_not_chosen_between():
    data = f"""{{{HEAD}, "clients": [
        {{"first_name": "Анна", "phone": "+375291234567", "phone": "+375297654321"}},
        {{"first_name": "Пётр", "cases": [{{"destination": "PL"}}], "cases": []}},
        {{"first_name": "Ян", "cases": [{{"destination": "PL", "destination": "LV"}}]}}
    ]}}"""
    book = read_json(data.encode())
    assert "phone" not in book.sheets["clients"].rows[0].values and "cases" not in book.sheets
    assert lines(book.warnings) == [("clients 1", "phone", "repeated_field", None)]
    assert lines(book.skipped) == [
        ("clients 2", "cases", "repeated_field", None),
        ("clients 3 > cases 1", "destination", "repeated_field", None),
    ]


def test_a_repeated_list_of_clients_is_refused_rather_than_half_loaded():
    data = f'{{{HEAD}, "clients": [{{"first_name": "А"}}], "clients": []}}'
    book = read_json(data.encode())
    assert book.sheets == {}
    assert lines(book.skipped) == [("", "clients", "repeated_field", None)]


def test_what_the_format_has_no_place_for_is_one_line_a_name():
    book = read_json(
        file(
            [
                client(дети=2, cases=[case(profit=100, paid="300.00"), case(profit=50)]),
                client(дети=1, trips=[{"to": "LV"}], payments=[{"amount": 1}]),
                # Nothing to enter by hand: an empty field is not named.
                client(дети=None, trips=[], x="", y={}),
            ],
            made_by="скрипт",
        )
    )
    assert book.skipped == []
    assert [(i.sheet, i.column, i.reason, i.records, i.place) for i in book.warnings] == [
        ("", "made_by", "unknown_field", 1, ()),
        ("clients", "дети", "unknown_field", 2, ()),
        ("cases", "profit", "unknown_field", 2, ()),
        ("cases", "paid", "unknown_field", 1, ()),
        # Records under a name the format has not there are no field to enter by hand.
        ("clients", "trips", "unknown_section", 1, (("clients", 2),)),
        ("clients", "payments", "unknown_section", 1, (("clients", 2),)),
    ]


def test_records_under_a_name_the_format_has_not_there_are_named_where_they_lie():
    """«payment» for «payments»: the payments are not loaded, and the line says how many and
    where, so the name is put right rather than the payments entered by hand."""
    payments = [{"date": "2026-01-20", "amount": 100, "currency": "BYN"}] * 2
    book = read_json(
        file(
            [
                client(cases=[case(payment=payments)]),
                client(languages=["en", "pl"], Платежи=[{"amount": 1}, 2, {}]),
            ],
            client=[client()],
        )
    )
    assert "payments" not in book.sheets
    assert lines(book.warnings) == [
        # A list of plain values is a field the format has not.
        ("", "languages", "unknown_field", 1),
        ("", "client", "unknown_section", 1),
        ("clients 1 > cases 1", "payment", "unknown_section", 2),
        ("clients 2", "Платежи", "unknown_section", 3),
    ]
    assert book.card_notes == [
        Issue("unknown_here", "clients", 2, "languages", (("clients", 2),)),
    ]


def test_a_field_the_format_has_not_is_noted_where_it_lies_for_the_card():
    """The report has one line a name; the card of the client says which of its records has
    it. A name that is somebody's phone or address is not noted anywhere."""
    book = read_json(
        file(
            [
                client(**{"любимый цвет": "синий", "муж +375291234567": 1}),
                client(cases=[case(profit=1, payments=[{"amount": 1, "способ": "карта"}])]),
            ],
            made_by="скрипт",
        )
    )
    assert lines(book.card_notes) == [
        ("clients 1", "любимый цвет", "unknown_here", None),
        ("clients 2 > cases 1", "profit", "unknown_here", None),
        ("clients 2 > cases 1 > payments 1", "способ", "unknown_here", None),
    ]
    assert {i.reason for i in book.warnings} == {"unknown_field", "unknown_fields"}


def test_the_notes_for_the_cards_are_bounded(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(data_json, "MAX_ISSUES", 3)
    book = read_json(file([client(цвет=1, рост=2)] * 3))
    assert len(book.card_notes) == 3


@pytest.mark.parametrize("spelled", [" {}", "0x{}"])
def test_only_an_id_as_the_crm_writes_it_is_one(spelled: str):
    crm = str(uuid.uuid4())
    assert only(read_json(file([client(id=crm.upper())])), "clients")["code"] == crm
    assert only(read_json(file([client(id=spelled.format(crm)[:36])])), "clients")["code"] == (
        "clients 1"
    )


def test_an_id_written_twice_is_none_and_the_report_says_so():
    ids = f'"id": "{uuid.uuid4()}", "id": "{uuid.uuid4()}"'
    book = read_json(f'{{{HEAD}, "clients": [{{{ids}, "first_name": "Анна"}}]}}'.encode())
    assert only(book, "clients")["code"] == "clients 1"
    assert lines(book.warnings) == [("clients 1", "id", "repeated_field", None)]


def test_a_phone_or_an_address_is_not_the_name_of_a_field():
    somebody = {"муж +375 (29) 123-45-67": 1, "anna@example.com": 1, "поездка 2024-2025": 1}
    book = read_json(file([client(**somebody)]))
    assert [(w.reason, w.column, w.records) for w in book.warnings] == [
        ("unknown_field", "поездка 2024-2025", 1),
        ("unknown_fields", None, 2),
    ]


@pytest.mark.parametrize(
    "name",
    [
        "375.29.1234567",
        "375/29/123/45/67",
        "+375_29_1234567",
        "+375‑29‑123‑45‑67",
        "anna＠mail.example",
        "MP1234567",  # a passport
        "3010190A001PB7",  # a personal number
        "x" * 60 + "+375291234567",  # past what the report keeps of a name
    ],
)
def test_a_phone_an_address_or_a_document_number_is_never_the_name_of_a_field(name: str):
    """Written any way: with any separators, in wide letters, cut where the report cuts."""
    book = read_json(file([client(**{name: 1}, cases=[case(**{name: [{"amount": 1}]})])]))
    assert [(w.reason, w.column, w.records) for w in book.warnings] == [
        ("unknown_fields", None, 1),
        ("unknown_section", None, 1),
    ]
    assert book.card_notes == []


def test_the_lines_of_a_file_of_mistakes_are_bounded_and_all_counted(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(data_json, "MAX_ISSUES", 3)
    notes = [{"date": "вчера"} for _ in range(5)]
    cases = [{"price": 1, "payments": [{}, {}]}]
    book = read_json(file([client(phone="нет", email=1, sex=1, notes=notes, cases=cases)] * 2))
    assert (len(book.skipped), len(book.warnings)) == (3, 3)
    # Of two clients: 5 notes and a case with 2 payments inside it; 3 fields of the client.
    assert len(book.skipped) + book.skipped_more == 2 * (5 + 3)
    assert len(book.warnings) + book.warnings_more == 2 * (3 + 5)


def test_the_names_of_unknown_fields_are_bounded():
    """They come from the file and are kept in the database."""
    book = read_json(file([client(**{f"поле {n}": 1 for n in range(MAX_UNKNOWN + 7)})]))
    assert len(book.warnings) == MAX_UNKNOWN + 1
    last = book.warnings[-1]
    assert (last.reason, last.column, last.records) == ("unknown_fields", None, 7)

    [line] = read_json(file([client(**{"а\x00\n" + "б" * 500: 1})])).warnings
    assert line.column is not None
    assert len(line.column) <= 64 and line.column.isprintable()
    data = f'{{{HEAD}, "clients": [{{"first_name": "А", "\\ud800x": 1}}]}}'
    [line] = read_json(data.encode()).warnings
    line.column.encode()


def test_the_report_has_no_value_of_the_file():
    secret = {"birth_date": "12.03", "phone": "8 029 111", "sex": "тайна", "city": ["Секрет"]}
    book = read_json(file([client(**secret, cases=[case(price="сто")])]))
    assert len(book.warnings) == 5
    for value in ("Иванова", "12.03", "029", "тайна", "Секрет", "сто"):
        assert value not in repr((book.warnings, book.skipped))


# --- The file itself ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [
        b"{",
        b"{]",
        f'{{{HEAD}, "clients": [,]}}'.encode(),
        f'{{{HEAD}, "x": NaN}}'.encode(),
        f'{{{HEAD}, "x": -Infinity}}'.encode(),
        f'{{{HEAD}, "x": {"[" * 200_000}{"]" * 200_000}}}'.encode(),
        file([client()]).decode().encode("utf-16"),
        f'{{{HEAD}, "clients": [{{"first_name": "Анна"}}]}}'.encode("cp1251"),
        file([client()]) + b"{}",
    ],
    ids=["cut", "broken", "comma", "nan", "infinity", "deep", "utf16", "cp1251", "two"],
)
def test_a_broken_file_is_not_read(data: bytes):
    with pytest.raises(WorkbookError) as refused:
        read_json(data)
    assert refused.value.code == "file_unreadable"


@pytest.mark.parametrize(
    "head",
    [
        {},
        {"format": "visacrm"},
        {"version": 2},
        {"format": "visacrm", "version": 3},
        {"format": "visacrm", "version": "2"},
        {"format": "other", "version": 2},
        {"format": ["visacrm"], "version": 2},
    ],
)
def test_a_json_file_of_something_else_is_refused_by_name(head: dict):
    with pytest.raises(WorkbookError) as refused:
        read_json(json.dumps({**head, "clients": [client()]}).encode())
    assert refused.value.code == "file_not_visacrm"


def test_a_format_written_twice_is_none():
    with pytest.raises(WorkbookError) as refused:
        read_json(f'{{"format": "other", {HEAD}, "clients": []}}'.encode())
    assert refused.value.code == "file_not_visacrm"


def test_a_byte_order_mark_is_passed_by():
    assert only(read_file(b"\xef\xbb\xbf" + file([client()])), "clients")["first_name"] == "Анна"


def test_the_file_is_bounded_by_its_size_and_its_records():
    payment = {"date": "2026-02-01", "amount": 1}
    full = [client(cases=[case(payments=[payment] * (MAX_ROWS - 2))])]
    assert len(read_json(file(full)).sheets["payments"].rows) == MAX_ROWS - 2
    for clients in (
        [*full, client()],
        # What is not loaded counts too: the file is gone through all the same.
        [client(cases=[{"payments": [payment] * MAX_ROWS}])],
        [0] * (MAX_ROWS + 1),
    ):
        with pytest.raises(WorkbookError) as refused:
            read_json(file(clients))
        assert refused.value.code == "too_many_rows"
    with pytest.raises(WorkbookError) as refused:
        read_json(b" " * (10 * 1024 * 1024 + 1))
    assert refused.value.code == "file_too_large"


def test_the_kind_of_a_file_is_told_by_its_content():
    assert only(read_file(b" \r\n" + file([client()])), "clients")["first_name"] == "Анна"
    book = read_file(xlsx({"Клиенты": [["Код клиента", "Имя"], ["К1", "Анна"]]}))
    assert only(book, "clients") == {"code": "К1", "first_name": "Анна"}
    with pytest.raises(WorkbookError):
        read_file(b"")


# --- The contract -------------------------------------------------------------------------


def described() -> str:
    """The description of version 2: what the specialist and her AI go by."""
    return DOC.read_text(encoding="utf-8").split("# Версия 1")[0]


def test_every_section_of_the_format_lies_somewhere_in_the_file():
    inside = {section for sections in SECTIONS.values() for section in sections}
    assert inside | set(TOP_SECTIONS) == set(BY_KEY)


def test_the_description_names_every_field_of_the_format_and_no_other():
    [sections] = re.findall(r"\n### Разделы\n(.*?)\n### ", described(), re.S)
    for sheet in SHEETS:
        [part] = re.findall(rf"\n### [^\n]*— `{sheet.key}`(.*?)(?=\n### |\Z)", described(), re.S)
        rows = [line.split("|") for line in part.splitlines() if line.startswith("| `")]
        names = [name for row in rows for name in re.findall(r"`(\w+)`", row[1])]
        assert sorted(names) == sorted(c.name for c in sheet.fields), sheet.key
        required = {name for row in rows for name in re.findall(r"`(\w+)`\*", row[1])}
        assert required == {
            c.name for c in sheet.fields if c.required and c.kind == ColumnKind.DATA
        }, sheet.key
        extra = {
            n for r in rows if "_дополнительно:_" in r[2] for n in re.findall(r"`(\w+)`", r[1])
        }
        assert extra == {c.name for c in sheet.fields if c.extra}, sheet.key
        [about] = [line for line in sections.splitlines() if line.startswith(f"| `{sheet.key}` |")]
        assert ("_дополнительно:_" in about) == sheet.extra, sheet.key
    for sheet in SHEETS:
        for column in sheet.fields:
            for choice in column.choices:
                assert f"`{choice.value}`" in described(), (sheet.key, column.key)


def test_the_examples_of_the_description_are_read_whole():
    examples = re.findall(r"```json\n(.*?)```", described(), re.S)
    # The shortest file, a client with a case, and an export (backlog 1.29).
    assert len(examples) == 3
    for example in examples:
        book = read_json(example.encode())
        assert (book.skipped, book.warnings) == ([], [])
        assert book.sheets["clients"].rows
    assert [read_json(e.encode()).exported_at is not None for e in examples] == [
        False,
        False,
        True,
    ]


def test_a_required_field_is_never_a_yes_or_no():
    """A missing «yes or no» means «no»: it cannot be asked for."""
    for sheet in SHEETS:
        assert not [c.key for c in sheet.fields if c.required and c.type == ValueType.BOOL]
