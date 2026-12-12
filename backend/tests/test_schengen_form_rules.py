"""The rows of the page «Для анкеты» (backlog 2.4.1, app/core/schengen_form.py)."""

import uuid
from dataclasses import replace
from datetime import date

from app.core.passport_purge import PURGED_FIELDS
from app.core.questionnaire import Passport
from app.core.schengen_form import (
    KEPT,
    LISTS,
    Applicant,
    FormBooking,
    FormCase,
    FormValue,
    SchengenForm,
    schengen_form,
)
from app.core.visa_history import HistoryVisa
from app.models import BookingKind, BookingStatus, PurposeKind

PASSPORT = Passport(
    passport_number="MP0000014",
    passport_issued_on=date(2021, 6, 5),
    passport_expires_on=date(2031, 6, 5),
    passport_issued_by="Ministry of Internal Affairs",
    nationality="BY",
    sex="F",
    personal_number="4140389A001PB0",
    birth_place="Minsk",
)
ALINA = Applicant(
    last_name_latin="DZEMIDOVICH",
    first_name_latin="ALINA",
    birth_date=date(1989, 3, 14),
    email="alina.demo@example.com",
    phone="+375290001414",
    passport=PASSPORT,
)
NOBODY = Applicant(
    last_name_latin=None,
    first_name_latin=None,
    birth_date=None,
    email=None,
    phone=None,
    passport=Passport(),
)
SPAIN = FormCase(
    destination="ES", purpose_name="Туризм", purpose_kind=PurposeKind.TOURISM, case_id=None
)


def form(
    applicant: Applicant = ALINA,
    case: FormCase = SPAIN,
    visas: list[HistoryVisa] | None = None,
    bookings: list[FormBooking] | None = None,
    group_bookings: list[FormBooking] | None = None,
) -> SchengenForm:
    return schengen_form(
        applicant,
        case,
        visas=visas or [],
        bookings=bookings or [],
        group_bookings=group_bookings or [],
    )


def row(built: SchengenForm, num: int):
    [found] = [r for r in built.rows if r.num == num]
    return found


def visa(kind, country, valid_from, valid_to) -> HistoryVisa:
    return HistoryVisa(
        kind=kind,
        country=country,
        purpose=None,
        valid_from=valid_from,
        valid_to=valid_to,
        note=None,
        status=None,
    )


def hotel(place, starts_on, ends_on, status=BookingStatus.ACTIVE, **other) -> FormBooking:
    return FormBooking(
        kind=BookingKind.HOTEL,
        status=status,
        place=place,
        starts_on=starts_on,
        ends_on=ends_on,
        **other,
    )


def test_the_form_has_its_32_fields_in_order_each_of_one_of_three_kinds():
    built = form()

    assert [r.num for r in built.rows] == list(range(1, 33))
    kept = [r.num for r in built.rows if r.kind == "kept"]
    lists = [r.num for r in built.rows if r.kind == "list"]
    off = [r.num for r in built.rows if r.kind == "not_kept"]
    assert kept == [1, 3, 4, 5, 7, 8, 11, 13, 14, 15, 16, 19, 23, 25] == list(KEPT)
    assert lists == [28, 30] == list(LISTS)
    assert off == [2, 6, 9, 10, 12, 17, 18, 20, 21, 22, 24, 26, 27, 29, 31, 32]


def test_each_kept_field_takes_its_value_from_the_card_the_passport_or_the_case():
    built = form()

    def values(num):
        return [(v.kind, v.value, v.part) for v in row(built, num).values]

    assert values(1) == [("text", "DZEMIDOVICH", None)]
    assert values(3) == [("text", "ALINA", None)]
    assert values(4) == [("date", date(1989, 3, 14), None)]
    assert values(5) == [("text", "Minsk", None)]
    assert values(7) == [("country", "BY", None)]
    assert values(8) == [("sex", "F", None)]
    assert values(11) == [("text", "4140389A001PB0", None)]
    assert values(13) == [("text", "MP0000014", None)]
    assert values(14) == [("date", date(2021, 6, 5), None)]
    assert values(15) == [("date", date(2031, 6, 5), None)]
    # The country that issued the passport is the client's; the authority is shown under it.
    assert values(16) == [("country", "BY", None)]
    assert row(built, 16).values[0].detail == "Ministry of Internal Affairs"
    assert values(19) == [
        ("text", "alina.demo@example.com", "email"),
        ("text", "+375290001414", "phone"),
    ]
    assert values(23) == [("purpose", "Туризм", None)]
    assert row(built, 23).values[0].detail == "tourism"
    assert values(25) == [("country", "ES", None)]


def test_a_full_card_fills_every_kept_field():
    built = form()

    assert all(row(built, num).filled for num in KEPT)
    assert (built.filled, built.kept) == (14, 14)


def test_an_empty_value_says_where_to_enter_it_and_the_field_is_not_filled():
    built = form(
        NOBODY, FormCase(destination="ES", purpose_name=None, purpose_kind=None, case_id=None)
    )

    fills = {
        num: [(v.value, v.fill) for v in row(built, num).values]
        for num in KEPT
        if not row(built, num).filled
    }
    assert fills == {
        1: [(None, "last_name_latin")],
        3: [(None, "first_name_latin")],
        4: [(None, "birth_date")],
        5: [(None, "birth_place")],
        7: [(None, "nationality")],
        8: [(None, "sex")],
        11: [(None, "personal_number")],
        13: [(None, "passport_number")],
        14: [(None, "passport_issued_on")],
        15: [(None, "passport_expires_on")],
        16: [(None, "nationality")],
        19: [(None, "email"), (None, "phone")],
        # The purpose is the case's: «Заполнить» leads to the case.
        23: [(None, "case")],
    }
    assert row(built, 23).values[0].detail is None
    # The case always has its country.
    assert row(built, 25).filled
    assert (built.filled, built.kept) == (1, 14)


def test_sex_not_stated_is_an_empty_row_to_fill():
    # The form knows only male and female: «не указан» (X, the MRZ's «<») is not a value
    # to copy, the row waits for «Заполнить» (decision «Страница «Для анкеты» по макету»).
    unstated = replace(ALINA, passport=PASSPORT.model_copy(update={"sex": "X"}))
    built = form(unstated)

    assert [(v.value, v.fill) for v in row(built, 8).values] == [(None, "sex")]
    assert not row(built, 8).filled
    assert (built.filled, built.kept) == (13, 14)


def test_a_filled_value_has_nowhere_to_be_entered():
    built = form()

    assert all(v.fill is None for r in built.rows for v in r.values)


def test_a_value_not_in_latin_letters_waits_to_be_fixed_and_the_field_is_not_filled():
    # The form takes Latin letters only; a name typed in the other layout would show up
    # only on the consulate's site. The passport's numbers are letters and digits of the
    # machine-readable zone already when the card is saved (questionnaire.DocumentNumber).
    typed = Applicant(
        **{
            **ALINA.__dict__,
            "last_name_latin": "ДЕМИДОВИЧ",
            # One Cyrillic «И» among Latin letters looks the same.
            "first_name_latin": "ALИNA",
            "passport": PASSPORT.model_copy(update={"birth_place": "Минск"}),
        }
    )
    built = form(typed)

    flagged = {
        num: [(v.value, v.not_latin, v.fill) for v in row(built, num).values]
        for num in KEPT
        if not row(built, num).filled
    }
    assert flagged == {
        1: [("ДЕМИДОВИЧ", True, "last_name_latin")],
        3: [("ALИNA", True, "first_name_latin")],
        5: [("Минск", True, "birth_place")],
    }
    assert (built.filled, built.kept) == (11, 14)


def test_latin_letters_with_marks_digits_spaces_and_signs_are_latin():
    latin = Applicant(
        **{
            **ALINA.__dict__,
            "last_name_latin": "ŁUKASZEWICZ-MÜLLER",
            "first_name_latin": "D'ARCY ANNE",
            "passport": PASSPORT.model_copy(update={"birth_place": "St. Petersburg, 2"}),
        }
    )
    built = form(latin)

    assert not any(v.not_latin for r in built.rows for v in r.values)
    assert (built.filled, built.kept) == (14, 14)


def test_only_the_fields_the_form_asks_in_latin_are_checked():
    # The purpose is the specialist's own name for it, in her language; the email and the
    # phone are not names.
    built = form()

    assert row(built, 23).values[0].value == "Туризм"
    assert not row(built, 23).values[0].not_latin
    assert row(built, 23).filled


def test_field_19_is_filled_only_with_both_the_email_and_the_phone():
    no_phone = form(Applicant(**{**ALINA.__dict__, "phone": None}))

    assert not row(no_phone, 19).filled
    assert [(v.part, v.value is None) for v in row(no_phone, 19).values] == [
        ("email", False),
        ("phone", True),
    ]
    assert no_phone.filled == 13


def test_after_the_passport_is_removed_its_fields_are_ordinary_empty_fields():
    removed = Passport(**{**PASSPORT.model_dump(), **dict.fromkeys(PURGED_FIELDS)})
    built = form(Applicant(**{**ALINA.__dict__, "passport": removed}))

    empty = [num for num in KEPT if not row(built, num).filled]
    assert empty == [5, 11, 13, 14, 15]
    assert all(row(built, num).values[0].fill is not None for num in empty)
    # The country of the passport is the citizenship, which stays; the authority went.
    assert row(built, 16).values[0] == FormValue(kind="country", value="BY", detail=None)


def test_a_field_the_crm_does_not_keep_has_no_value_and_parts_it_does_not_keep_are_said():
    built = form()

    assert all(r.values == () and r.notes == () for r in built.rows if r.kind == "not_kept")
    notes = {r.num: r.notes for r in built.rows if r.notes}
    assert notes == {
        7: ("nationality",),
        19: ("address",),
        25: ("otherDestinations",),
        28: ("visaNumber",),
        30: ("inviting",),
    }


def test_field_28_lists_only_the_schengen_visas_latest_first():
    built = form(
        visas=[
            visa("schengen", "PL", date(2023, 5, 1), date(2024, 4, 30)),
            visa("national", "PL", date(2024, 9, 1), date(2025, 8, 31)),
            visa("uk", "GB", date(2025, 1, 10), date(2025, 7, 9)),
            visa(None, "IT", date(2025, 3, 1), date(2025, 3, 30)),
            visa("schengen", "FR", date(2025, 8, 20), date(2027, 8, 19)),
            visa("schengen", "DE", None, None),
        ]
    )

    assert [(v.kind, v.value, v.starts_on, v.ends_on) for v in row(built, 28).values] == [
        ("visa", "FR", date(2025, 8, 20), date(2027, 8, 19)),
        ("visa", "PL", date(2023, 5, 1), date(2024, 4, 30)),
        ("visa", "DE", None, None),
    ]
    # No «Копировать»: the consulate asks yes or no and the day the fingerprints were taken.
    assert all(v.fill is None for v in row(built, 28).values)


def test_field_28_leaves_out_the_visa_this_very_case_got():
    this_case, earlier_case = uuid.uuid4(), uuid.uuid4()
    granted = replace(
        visa("schengen", "ES", date(2027, 1, 10), date(2028, 1, 9)), case_id=this_case
    )
    earlier = replace(
        visa("schengen", "FR", date(2025, 8, 20), date(2027, 8, 19)), case_id=earlier_case
    )

    built = form(case=replace(SPAIN, case_id=this_case), visas=[granted, earlier])

    # The form asks about visas before this one: the case's own result is not one of them.
    assert [v.value for v in row(built, 28).values] == ["FR"]


def test_the_lists_are_answers_even_when_empty_and_are_not_counted():
    empty = form()
    full = form(
        visas=[visa("schengen", "FR", date(2025, 8, 20), date(2027, 8, 19))],
        bookings=[hotel("Hotel Demo Mar, Barcelona", date(2027, 1, 15), date(2027, 1, 22))],
    )

    for built in (empty, full):
        assert [row(built, num).kind for num in LISTS] == ["list", "list"]
        assert not any(row(built, num).filled for num in LISTS)
        assert (built.filled, built.kept) == (14, 14)
    assert row(empty, 28).values == () and row(empty, 30).values == ()


def test_field_30_lists_the_hotels_of_the_case_but_not_a_cancelled_one_or_a_flight():
    built = form(
        bookings=[
            hotel("Apartamentos Ejemplo, Girona", date(2027, 1, 22), date(2027, 1, 24)),
            hotel(
                "Old Hotel, Madrid", date(2027, 1, 10), date(2027, 1, 15), BookingStatus.CANCELLED
            ),
            FormBooking(
                kind=BookingKind.FLIGHT,
                status=BookingStatus.ACTIVE,
                place="MSQ-BCN",
                starts_on=date(2027, 1, 15),
                ends_on=None,
            ),
            hotel(
                "Hotel Demo Mar, Barcelona",
                date(2027, 1, 15),
                date(2027, 1, 22),
                BookingStatus.RESCHEDULED,
            ),
        ]
    )

    assert [(v.kind, v.value, v.starts_on, v.ends_on) for v in row(built, 30).values] == [
        ("hotel", "Hotel Demo Mar, Barcelona", date(2027, 1, 15), date(2027, 1, 22)),
        ("hotel", "Apartamentos Ejemplo, Girona", date(2027, 1, 22), date(2027, 1, 24)),
    ]
    assert all(v.case_number is None for v in row(built, 30).values)


def test_field_30_shows_the_hotels_of_the_group_when_the_case_has_none():
    pavel = uuid.uuid4()
    of_group = [
        hotel(
            "Hotel Demo Mar, Barcelona",
            date(2027, 1, 15),
            date(2027, 1, 22),
            case_id=pavel,
            case_number=15,
            full_name="Демидович Павел",
        ),
        hotel(
            "Gone Hotel",
            date(2027, 1, 15),
            date(2027, 1, 22),
            BookingStatus.CANCELLED,
            case_id=pavel,
            case_number=15,
            full_name="Демидович Павел",
        ),
    ]
    borrowed = form(group_bookings=of_group)
    only_cancelled = form(
        bookings=[hotel("Old Hotel", date(2027, 1, 1), date(2027, 1, 5), BookingStatus.CANCELLED)],
        group_bookings=of_group,
    )
    own = form(
        bookings=[hotel("Own Hotel, Girona", date(2027, 1, 15), date(2027, 1, 22))],
        group_bookings=of_group,
    )

    assert [(v.value, v.case_id, v.case_number, v.full_name) for v in row(borrowed, 30).values] == [
        ("Hotel Demo Mar, Barcelona", pavel, 15, "Демидович Павел")
    ]
    assert [v.value for v in row(own, 30).values] == ["Own Hotel, Girona"]
    # A cancelled hotel is no hotel: the group's is shown.
    assert row(only_cancelled, 30).values == row(borrowed, 30).values
