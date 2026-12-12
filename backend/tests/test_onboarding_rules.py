"""The path of a new specialist (backlog 3.9.2): which step she is on, since when she waits,
when she is stuck, her second week and how long a workspace stays new."""

from datetime import date, timedelta

import pytest

from app.core.onboarding import (
    NEW_DAYS,
    STEPS,
    Step,
    follow,
    is_new,
    second_week,
)

CREATED = date(2026, 12, 1)


def day(n: int) -> date:
    """The n-th day of the workspace, the day it was created being the 1st."""
    return CREATED + timedelta(days=n - 1)


def steps(**done: date | bool) -> list[Step]:
    """Every step not done but the ones given: a day, or True for done with no day."""
    out = [Step("created", True, CREATED)]
    for key in STEPS[1:]:
        value = done.get(key, False)
        if value is True:
            out.append(Step(key, True, None))
        elif value:
            out.append(Step(key, True, value))
        else:
            out.append(Step(key, False, None))
    return out


# --- The second week --------------------------------------------------------------------


def test_two_work_days_in_the_second_week_pass_it_on_the_second():
    assert second_week(CREATED, [day(8), day(14)]) == day(14)
    assert second_week(CREATED, [day(9), day(10), day(12)]) == day(10)


def test_one_work_day_in_the_second_week_is_not_enough():
    assert second_week(CREATED, [day(11)]) is None
    assert second_week(CREATED, [day(11), day(11)]) is None


@pytest.mark.parametrize("outside", [day(1), day(7), day(15), day(30)])
def test_a_work_day_outside_the_second_week_does_not_count(outside: date):
    assert second_week(CREATED, [day(10), outside]) is None


def test_the_order_of_the_days_does_not_matter():
    assert second_week(CREATED, [day(13), day(30), day(9), day(2)]) == day(13)


# --- Where she stands -------------------------------------------------------------------


def test_the_first_step_not_done_is_the_current_one():
    path = follow(steps(password=day(1), settings=day(3)), today=day(4))
    assert path.current == 4  # «Направления»
    assert path.finished_on is None


def test_a_later_step_done_does_not_move_the_current_one():
    """She may pass her second week before her first payment."""
    path = follow(
        steps(
            password=day(1),
            settings=day(2),
            directions=day(2),
            clients=day(3),
            first_case=day(9),
            second_week=day(10),
        ),
        today=day(12),
    )
    assert path.current == 7  # «Первый платёж клиента»
    assert path.waiting_days == 2  # from the 10th day, the last day a step was done


@pytest.mark.parametrize(("waiting", "stuck"), [(3, False), (4, True)])
def test_she_is_stuck_after_more_than_three_days(waiting: int, stuck: bool):
    path = follow(steps(password=day(2)), today=day(2 + waiting))
    assert (path.current, path.waiting_days, path.stuck) == (3, waiting, stuck)


def test_waiting_counts_from_the_creation_when_nothing_else_is_done():
    path = follow(steps(), today=day(6))
    assert (path.current, path.waiting_days, path.stuck) == (2, 5, True)


def test_a_step_done_with_no_day_counts_as_done_and_waiting_counts_from_known_days():
    path = follow(steps(password=True, settings=day(3)), today=day(5))
    assert path.steps[1] == Step("password", True, None)
    assert (path.current, path.waiting_days) == (4, 2)


def test_every_step_done_ends_the_path_on_its_last_day():
    path = follow(
        steps(
            password=day(1),
            settings=day(1),
            directions=day(2),
            clients=day(3),
            first_case=day(4),
            first_payment=day(20),
            second_week=day(9),
        ),
        today=day(40),
    )
    assert (path.current, path.waiting_days, path.stuck) == (None, None, False)
    assert path.finished_on == day(20)


def test_the_steps_come_back_in_their_order():
    path = follow(steps(), today=day(1))
    assert [s.key for s in path.steps] == list(STEPS)


# --- How long a workspace is new --------------------------------------------------------


@pytest.mark.parametrize(("age", "new"), [(0, True), (NEW_DAYS - 1, True), (NEW_DAYS, False)])
def test_a_workspace_is_new_for_sixty_days(age: int, new: bool):
    assert is_new(CREATED, CREATED + timedelta(days=age)) is new
