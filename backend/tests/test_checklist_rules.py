"""Which checklist items a case gets (backlog 2.2, app/core/checklists.py)."""

import uuid
from dataclasses import dataclass, field

import pytest

from app.core.checklists import (
    MAX_ITEMS,
    LinesTooLong,
    NoRoom,
    applies,
    clean_line,
    ensure_room,
    for_purpose,
    for_submission,
    name_key,
    normalize_purposes,
    parse_list,
    plan_fill,
    room_left,
)
from app.models import PurposeKind as K

BELARUS = uuid.uuid4()
TURKEY = uuid.uuid4()


@dataclass
class Item:
    submission_id: uuid.UUID | None = None
    purposes: list[K] = field(default_factory=list)
    name: str = ""


def test_an_item_for_anyone_applies_to_every_case():
    item = Item()
    for submission in (BELARUS, TURKEY):
        for purpose in (*K, None):
            assert applies(item, submission, purpose)


def test_an_item_for_one_submission_country_applies_only_there():
    permit = Item(submission_id=TURKEY)  # a residence permit when applying in Turkey
    assert applies(permit, TURKEY, K.TOURISM)
    assert not applies(permit, BELARUS, K.TOURISM)


def test_an_item_for_some_purposes_applies_only_to_them():
    invitation = Item(purposes=[K.VISIT, K.BUSINESS])
    assert applies(invitation, BELARUS, K.VISIT)
    assert applies(invitation, BELARUS, K.BUSINESS)
    assert not applies(invitation, BELARUS, K.TOURISM)
    # A purpose the specialist has not given a kind gets the items for any purpose only.
    assert not applies(invitation, BELARUS, None)


def test_both_conditions_must_hold():
    item = Item(submission_id=TURKEY, purposes=[K.WORK])
    assert applies(item, TURKEY, K.WORK)
    assert not applies(item, BELARUS, K.WORK)
    assert not applies(item, TURKEY, K.TOURISM)


def test_each_condition_can_be_checked_alone():
    # The checklist page narrows by a submission country or by a purpose, or by both.
    item = Item(submission_id=TURKEY, purposes=[K.WORK])
    assert for_submission(item, TURKEY) and not for_submission(item, BELARUS)
    assert for_purpose(item, K.WORK) and not for_purpose(item, K.STUDY)


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ([], []),
        ([K.WORK, K.TOURISM, K.WORK], [K.TOURISM, K.WORK]),
        (["visit", "tourism"], [K.TOURISM, K.VISIT]),
    ],
)
def test_purposes_are_kept_once_in_a_fixed_order(given, kept):
    assert normalize_purposes(given) == kept


# --- Filling the own list fast (backlog 2.18) ----------------------------------------


def own(name: str, *purposes: K) -> Item:
    return Item(name=name, purposes=list(purposes))


def plan_paste(text: str, existing: list[Item], purposes: list[K] | None = None):
    return plan_fill(parse_list(text), lambda n: n, existing, purposes or [])


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("Анкета", "Анкета"),
        ("  Анкета  ", "Анкета"),
        ("- Анкета", "Анкета"),
        ("-Анкета", "Анкета"),
        ("• Фото 3,5×4,5", "Фото 3,5×4,5"),
        ("– Паспорт", "Паспорт"),
        ("* Страховка", "Страховка"),
        ("1. Анкета", "Анкета"),
        ("12) Выписка со счёта", "Выписка со счёта"),
        ("1)Бронь", "Бронь"),
        ("1.2. Справка с работы", "Справка с работы"),
        ("\t3.\tПриглашение", "Приглашение"),
        ("\tКопии виз", "Копии виз"),  # a bullet of a list copied from Word
        ("• 1. Билеты", "Билеты"),
        ("﻿Анкета", "Анкета"),
        ("Справка   с  работы", "Справка с работы"),
        # A number that belongs to the name stays.
        ("2 фото 3,5×4,5", "2 фото 3,5×4,5"),
        ("3.5×4.5 фото", "3.5×4.5 фото"),
        ("2024. Налоговая декларация", "2024. Налоговая декларация"),
        ("Анкета - 2 экз.", "Анкета - 2 экз."),
        # Only a marker: nothing is left.
        ("-", ""),
        ("1.", ""),
        ("   ", ""),
    ],
)
def test_a_pasted_line_loses_its_bullet_or_number_and_spaces(line, name):
    assert clean_line(line) == name


def test_each_non_blank_line_is_an_item_in_order():
    text = "Анкета\r\n\r\n  - Фото\n\n\t\n2) Паспорт\n•\nСтраховка"
    assert parse_list(text) == ["Анкета", "Фото", "Паспорт", "Страховка"]
    assert parse_list("") == [] and parse_list("\n  \n- \n") == []


def test_a_line_longer_than_a_name_is_an_error_with_its_number():
    exact = "А" * 200
    assert parse_list(f"1. {exact}") == [exact]  # the number is not part of the name
    text = "\n".join(["Анкета", "", "Б" * 201, "Фото", "  " + "В" * 250])
    with pytest.raises(LinesTooLong) as error:
        parse_list(text)
    # Blank lines are counted, so the numbers are those of the field she pasted into.
    assert error.value.lines == [3, 5]


def test_names_differing_in_case_and_spaces_are_one_item():
    assert name_key("Справка  с РАБОТЫ ") == name_key("справка с работы")
    assert name_key("Ёлка") == name_key("ЁЛКА")
    assert name_key("Фото") != name_key("Фото 2")


def test_new_lines_are_added_in_their_order():
    fill = plan_paste("Анкета\nФото\nПаспорт", [])
    assert fill.new == ["Анкета", "Фото", "Паспорт"]
    assert (fill.existing, fill.widen, fill.repeated) == ([], [], 0)


def test_a_line_repeated_in_the_paste_adds_one_item():
    fill = plan_paste("Анкета\n- анкета\nФото\n1. АНКЕТА", [])
    assert fill.new == ["Анкета", "Фото"]  # the first spelling stays
    assert fill.repeated == 2


def test_a_line_the_list_has_adds_nothing_switched_off_items_too():
    form = own("Анкета")
    old = own("Старая справка")  # switched off: still in the list
    fill = plan_paste("анкета\nФото\nстарая  справка", [form, old])
    assert fill.new == ["Фото"]
    assert fill.existing == [form, old]
    assert fill.widen == [] and fill.repeated == 0


def test_an_existing_item_with_purposes_gets_the_missing_ones():
    invitation = own("Приглашение", K.VISIT)
    form = own("Анкета")  # for any purpose: stays so
    both = own("Билеты", K.TOURISM, K.BUSINESS)  # has them all already
    fill = plan_paste(
        "Приглашение\nАнкета\nБилеты\nФото", [invitation, form, both], [K.BUSINESS, K.TOURISM]
    )
    assert fill.new == ["Фото"]
    assert fill.existing == [invitation, form, both]
    assert [(w.item, w.purposes) for w in fill.widen] == [
        (invitation, [K.TOURISM, K.VISIT, K.BUSINESS])
    ]
    assert invitation.purposes == [K.VISIT]  # the plan changes nothing itself


def test_a_paste_for_any_purpose_widens_nothing():
    invitation = own("Приглашение", K.VISIT)
    fill = plan_paste("Приглашение", [invitation])
    assert fill.existing == [invitation] and fill.widen == []


def test_every_existing_item_of_a_repeated_name_is_widened():
    first, second = own("Приглашение", K.VISIT), own("приглашение", K.STUDY)
    fill = plan_paste("Приглашение", [first, second], [K.WORK])
    assert fill.existing == [first]
    assert [(w.item, w.purposes) for w in fill.widen] == [
        (first, [K.VISIT, K.WORK]),
        (second, [K.STUDY, K.WORK]),
    ]


def test_a_copy_skips_the_names_the_list_has_and_keeps_the_order():
    source = [own("Анкета"), own("Фото", K.TOURISM), own("Паспорт"), own("фото")]
    target = [own("ПАСПОРТ", K.WORK)]
    fill = plan_fill(source, lambda i: i.name, target)
    assert fill.new == source[:2]
    assert fill.existing == target and fill.repeated == 1
    assert fill.widen == []  # a copy adds items, it does not change hers


def test_a_list_takes_up_to_its_limit():
    assert MAX_ITEMS == 200
    assert room_left(0) == 200 and room_left(197) == 3 and room_left(200) == 0
    assert room_left(205) == 0  # a list made longer before the limit
    ensure_room(3, 197)
    ensure_room(0, 200)  # nothing to add always fits
    for adding, have, room in ((4, 197, 3), (1, 200, 0), (201, 0, 200)):
        with pytest.raises(NoRoom) as error:
            ensure_room(adding, have)
        assert error.value.room == room
