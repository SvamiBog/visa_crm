"""The client's address and work for the Schengen form (backlog 2.4.2,
app/core/applicant_data.py): the whole address and what the audit log names."""

from app.core.applicant_data import (
    ADDRESS_FIELDS,
    Address,
    ApplicantData,
    Work,
    changed_fields,
    whole_address,
)

HOME = Address(
    country="BY", city="Minsk", postcode="220000", street="Prykladnaya str.", house="7", flat="21"
)


def test_the_whole_address_reads_street_house_flat_postcode_city_country():
    assert whole_address(HOME, "Belarus") == "Prykladnaya str. 7-21, 220000 Minsk, Belarus"


def test_a_missing_part_of_the_address_is_left_out_with_its_separator():
    assert whole_address(HOME.model_copy(update={"flat": None}), "Belarus") == (
        "Prykladnaya str. 7, 220000 Minsk, Belarus"
    )
    assert whole_address(Address(country="BY", city="Minsk"), "Belarus") == "Minsk, Belarus"
    assert whole_address(
        Address(country="PL", city="Warszawa", street="Prosta", flat="4"), "Poland"
    ) == ("Prosta 4, Warszawa, Poland")


def test_without_an_english_name_the_country_code_stands_in():
    assert whole_address(Address(country="BY", city="Minsk"), None) == "Minsk, BY"


def test_the_stored_object_leaves_out_what_is_not_there():
    data = ApplicantData(address=Address(country="BY", city="Minsk"))

    assert data.stored() == {"address": {"country": "BY", "city": "Minsk"}}
    assert ApplicantData.of(data.stored()) == data
    assert ApplicantData.of({}).empty
    assert ApplicantData.of(None).empty
    assert not ApplicantData(work=Work(occupation="Engineer")).empty


def test_the_log_names_the_changed_parts_never_their_values():
    moved = HOME.model_copy(update={"street": "Novaya str.", "flat": None})

    assert changed_fields(HOME, moved, ADDRESS_FIELDS) == ["street", "flat"]
    assert changed_fields(None, HOME, ADDRESS_FIELDS) == list(ADDRESS_FIELDS)
    assert changed_fields(HOME, HOME, ADDRESS_FIELDS) == []
