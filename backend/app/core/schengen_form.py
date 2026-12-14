"""The case's page «Для анкеты» (backlog 2.4.1, decisions.md → «Страница «Для анкеты» по
макету»): the 32 fields of the Schengen visa application form (Annex I to the Visa Code,
2020 form) in their order, each with what the CRM already keeps for it.

A row is one of three kinds. A kept row is counted in «Заполнено N из M»: it is filled
when every part of it is, and an empty part can be entered in the CRM («Заполнить»). A name
or the place of birth not in Latin letters is not filled either: it waits to be fixed
(«Исправить», debt Д-45). The fields 28 (earlier Schengen visas) and 30 (hotels) are
lists: «no visas» and «no hotels» are answers too, so they are never empty and not
counted. The rest the CRM does not keep. With the APPLICANT_DATA flag (backlog 2.4.2) it
keeps the home address in field 19 and fields 21, 22 and 27 too: the client's occupation
and employer or school, the case's trip dates (app/core/applicant_data.py).

Pure: the API passes in the client's card, the case, the visa history and the hotels.
Nothing is copied to or logged by the server; the values go only to the page."""

import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

from app.core.applicant_data import ADDRESS_FIELDS, Address, Work, whole_address
from app.core.questionnaire import Passport
from app.core.visa_history import HistoryVisa
from app.models import BookingKind, BookingStatus, PurposeKind

FIELDS = 32
# The fields the CRM keeps and counts, and the two lists (28, 30) it shows but does not.
KEPT = (1, 3, 4, 5, 7, 8, 11, 13, 14, 15, 16, 19, 23, 25)
LISTS = (28, 30)
# Kept too with the APPLICANT_DATA flag (backlog 2.4.2): the occupation, the employer and the
# trip's dates; field 19 gets the home address beside the email and the phone.
APPLICANT_KEPT = (21, 22, 27)
# The address's parts typed as text, after its country (field 19).
ADDRESS_TEXTS = ADDRESS_FIELDS[1:]
FORM_SEXES = ("F", "M")
"""Field 8 of the form: female or male; the card's «не указан» (X) is not one."""

RowKind = Literal["kept", "list", "not_kept"]
ValueKind = Literal["text", "date", "country", "sex", "purpose", "visa", "hotel"]
# Where an empty value is entered: a field of the client's form, or the case.
Fill = Literal[
    "address",
    "work",
    "trip",
    "last_name_latin",
    "first_name_latin",
    "birth_date",
    "birth_place",
    "nationality",
    "sex",
    "personal_number",
    "passport_number",
    "passport_issued_on",
    "passport_expires_on",
    "email",
    "phone",
    "case",
]
Part = Literal[
    "email",
    "phone",
    # The home address (19): whole, then by parts; "address" alone while it is empty.
    "address",
    "wholeAddress",
    "country",
    "city",
    "postcode",
    "street",
    "house",
    "flat",
    # The employer or school (22), its address and phone ("address", "phone").
    "employer",
    # The trip's dates (27).
    "arrival",
    "departure",
]
# What part of a kept field the CRM does not keep, said under its value.
Note = Literal["nationality", "address", "otherDestinations", "visaNumber", "inviting", "entries"]


@dataclass(frozen=True)
class Applicant:
    """The client's card: the Latin name, the date of birth, the contacts, the passport."""

    last_name_latin: str | None
    first_name_latin: str | None
    birth_date: date | None
    email: str | None
    phone: str | None
    passport: Passport


@dataclass(frozen=True)
class FormCase:
    """The case: its country (ISO code) and the specialist's purpose with its kind."""

    destination: str
    purpose_name: str | None
    purpose_kind: PurposeKind | None
    # The visa this case got is not an earlier one (field 28).
    case_id: uuid.UUID | None


@dataclass(frozen=True)
class FormBooking:
    """A booking of the case, or of another case of its group with that case's number and
    applicant."""

    kind: BookingKind
    status: BookingStatus
    place: str
    starts_on: date | None
    ends_on: date | None
    case_id: uuid.UUID | None = None
    case_number: int | None = None
    full_name: str | None = None


@dataclass(frozen=True)
class FormApplicantData:
    """What the APPLICANT_DATA flag adds (backlog 2.4.2): the client's home address and work,
    and the case's trip dates. Given, fields 21, 22 and 27 are kept and counted too."""

    address: Address | None
    # The address's country in English, for the whole address.
    country_en: str | None
    work: Work | None
    arrival_on: date | None
    departure_on: date | None


@dataclass(frozen=True)
class FormValue:
    """One value of a row, as shown and copied. `value` is None when it is empty: then
    `fill` says where to enter it, as it does for a value `not_latin`. `detail` is shown
    grey and never copied: the passport's authority under field 16, the purpose's kind
    beside field 23."""

    kind: ValueKind
    value: str | date | None
    fill: Fill | None = None
    # A value of a field the form asks in Latin letters that has other letters in it (a
    # name typed in the other layout): shown, but not copied and not filled.
    not_latin: bool = False
    part: Part | None = None
    detail: str | None = None
    # A visa's term (28) or a hotel's dates (30): shown, not copied.
    starts_on: date | None = None
    ends_on: date | None = None
    # A hotel of another case of the group (30).
    case_id: uuid.UUID | None = None
    case_number: int | None = None
    full_name: str | None = None


@dataclass(frozen=True)
class FormRow:
    num: int
    kind: RowKind
    values: tuple[FormValue, ...] = ()
    notes: tuple[Note, ...] = ()

    @property
    def filled(self) -> bool:
        """A kept row with every part filled, and in Latin letters where the form asks."""
        return self.kind == "kept" and all(
            v.value is not None and not v.not_latin for v in self.values
        )


@dataclass(frozen=True)
class SchengenForm:
    rows: tuple[FormRow, ...]

    @property
    def filled(self) -> int:
        """«Заполнено N из M»: N."""
        return sum(row.filled for row in self.rows)

    @property
    def kept(self) -> int:
        """«Заполнено N из M»: M, the fields the CRM keeps."""
        return sum(row.kind == "kept" for row in self.rows)


def schengen_form(
    applicant: Applicant,
    case: FormCase,
    *,
    visas: Sequence[HistoryVisa],
    bookings: Sequence[FormBooking],
    group_bookings: Sequence[FormBooking] = (),
    applicant_data: FormApplicantData | None = None,
) -> SchengenForm:
    """The 32 rows of the form for this applicant and case; with `applicant_data` (the
    APPLICANT_DATA flag on), the address, the work and the trip's dates too."""
    p = applicant.passport
    kept: dict[int, FormRow] = {
        # The form takes the names and the place of birth in Latin letters only.
        1: _kept(1, _value("text", applicant.last_name_latin, "last_name_latin", latin=True)),
        3: _kept(3, _value("text", applicant.first_name_latin, "first_name_latin", latin=True)),
        4: _kept(4, _value("date", applicant.birth_date, "birth_date")),
        5: _kept(5, _value("text", p.birth_place, "birth_place", latin=True)),
        7: _kept(7, _value("country", p.nationality, "nationality"), notes=("nationality",)),
        # The form knows only male and female: «не указан» (X) is a row to fill.
        8: _kept(8, _value("sex", p.sex if p.sex in FORM_SEXES else None, "sex")),
        11: _kept(11, _value("text", p.personal_number, "personal_number")),
        13: _kept(13, _value("text", p.passport_number, "passport_number")),
        14: _kept(14, _value("date", p.passport_issued_on, "passport_issued_on")),
        15: _kept(15, _value("date", p.passport_expires_on, "passport_expires_on")),
        # The country that issued the passport: a passport is issued by the country of the
        # citizenship. The authority written in it is shown under it, not copied.
        16: _kept(
            16,
            _value("country", p.nationality, "nationality", detail=p.passport_issued_by),
        ),
        19: _kept(
            19,
            _value("text", applicant.email, "email", part="email"),
            _value("text", applicant.phone, "phone", part="phone"),
            notes=("address",),
        ),
        23: _kept(
            23,
            _value(
                "purpose",
                case.purpose_name,
                "case",
                detail=case.purpose_kind.value if case.purpose_kind else None,
            ),
        ),
        25: _kept(25, _value("country", case.destination, "case"), notes=("otherDestinations",)),
        28: FormRow(28, "list", _schengen_visas(visas, case.case_id), notes=("visaNumber",)),
        30: FormRow(30, "list", _hotels(bookings) or _hotels(group_bookings), notes=("inviting",)),
    }
    if applicant_data is not None:
        contacts = kept[19].values
        kept |= {
            19: _kept(19, *_address(applicant_data), *contacts),
            21: _kept(21, *_occupation(applicant_data.work)),
            22: _kept(22, *_employer(applicant_data.work)),
            27: _kept(27, *_trip(applicant_data), notes=("entries",)),
        }
    return SchengenForm(
        tuple(kept.get(num) or FormRow(num, "not_kept") for num in range(1, FIELDS + 1))
    )


def _address(data: FormApplicantData) -> tuple[FormValue, ...]:
    """Field 19's home address: one empty value to fill, or the whole line and then each part
    the address has, all in Latin letters as the form asks. The whole line waits to be
    fixed with any of its parts."""
    address = data.address
    if address is None:
        return (_value("text", None, "address", part="address"),)
    whole = _value("text", whole_address(address, data.country_en), "address", part="wholeAddress")
    if any(not is_latin(text) for text in _texts(address, ADDRESS_TEXTS)):
        whole = replace(whole, not_latin=True, fill="address")
    return (
        whole,
        _value("country", address.country, "address", part="country"),
        *(
            _value("text", getattr(address, part), "address", part=part, latin=True)
            for part in ADDRESS_TEXTS
            if getattr(address, part)
        ),
    )


def _occupation(work: Work | None) -> tuple[FormValue, ...]:
    return (_value("text", work.occupation if work else None, "work", latin=True),)


def _employer(work: Work | None) -> tuple[FormValue, ...]:
    """Field 22: the employer or school with its address and phone, the ones given; the
    phone is not words and is not checked for Latin letters. Without an employer, one
    empty value to fill."""
    if work is None or not work.employer:
        return (_value("text", None, "work"),)
    return tuple(
        _value("text", value, "work", part=part, latin=latin)
        for value, part, latin in (
            (work.employer, "employer", True),
            (work.employer_address, "address", True),
            (work.employer_phone, "phone", False),
        )
        if value
    )


def _trip(data: FormApplicantData) -> tuple[FormValue, ...]:
    """Field 27's arrival and departure; with neither, one empty value to fill."""
    if data.arrival_on is None and data.departure_on is None:
        return (_value("date", None, "trip"),)
    return (
        _value("date", data.arrival_on, "trip", part="arrival"),
        _value("date", data.departure_on, "trip", part="departure"),
    )


def _texts(model: object, fields: tuple[str, ...]) -> list[str]:
    return [value for field in fields if isinstance(value := getattr(model, field), str)]


def _kept(num: int, *values: FormValue, notes: tuple[Note, ...] = ()) -> FormRow:
    return FormRow(num, "kept", values, notes)


def _value(
    kind: ValueKind,
    value: str | date | None,
    fill: Fill,
    *,
    part: Part | None = None,
    detail: str | None = None,
    latin: bool = False,
) -> FormValue:
    """A value, with where to enter it while it is empty or, in a field the form asks in
    Latin letters, has other letters."""
    not_latin = latin and isinstance(value, str) and not is_latin(value)
    return FormValue(
        kind=kind,
        value=value,
        fill=fill if value is None or not_latin else None,
        not_latin=not_latin,
        part=part,
        detail=detail,
    )


def is_latin(text: str) -> bool:
    """Every letter is a Latin one, with or without its marks («Ł», «Ü»); digits, spaces
    and signs are not letters. A Cyrillic «А» or «Р» looks the same but is not."""
    return all(unicodedata.name(ch, "").startswith("LATIN") for ch in text if ch.isalpha())


def _schengen_visas(
    visas: Sequence[HistoryVisa], case_id: uuid.UUID | None
) -> tuple[FormValue, ...]:
    """The Schengen visas of the history, the latest first; one with no term last. The visa
    this very case got is not an earlier one."""
    schengen = [
        v for v in visas if v.kind == "schengen" and (case_id is None or v.case_id != case_id)
    ]
    schengen.sort(key=lambda v: v.valid_from or v.valid_to or date.min, reverse=True)
    return tuple(
        FormValue(kind="visa", value=v.country, starts_on=v.valid_from, ends_on=v.valid_to)
        for v in schengen
    )


def is_listed_hotel(kind: BookingKind, status: BookingStatus) -> bool:
    """A booking field 30 lists: a hotel that is not cancelled."""
    return kind == BookingKind.HOTEL and status != BookingStatus.CANCELLED


def _hotels(bookings: Sequence[FormBooking]) -> tuple[FormValue, ...]:
    """The hotels that are not cancelled, by their first night; one with no dates last."""
    hotels = [b for b in bookings if is_listed_hotel(b.kind, b.status)]
    hotels.sort(key=lambda b: (b.starts_on is None, b.starts_on or date.min, b.case_number or 0))
    return tuple(
        FormValue(
            kind="hotel",
            value=b.place,
            starts_on=b.starts_on,
            ends_on=b.ends_on,
            case_id=b.case_id,
            case_number=b.case_number,
            full_name=b.full_name,
        )
        for b in hotels
    )
