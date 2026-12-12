"""The subscription money on the admin's overview (backlog 3.9.3): EUR at the cross rate of
the payment's day (or the nearest earlier, then later), one rounding per payment, months
owed, and who is waited for."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.core.platform_money import (
    TRIAL_ENDING_DAYS,
    due_kind,
    in_eur,
    last_months,
    months_owed,
    rate_on,
)
from app.core.subscription import Status, summarize

D = Decimal
RATES = {
    # BYN for one unit, on the days the site has.
    "EUR": [(date(2026, 11, 2), D("3.400000")), (date(2026, 11, 10), D("3.500000"))],
    "PLN": [(date(2026, 11, 2), D("0.800000")), (date(2026, 11, 10), D("0.820000"))],
    "USD": [(date(2026, 11, 10), D("3.100000"))],
}


# --- The rate of a day ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("day", "rate"),
    [
        (date(2026, 11, 2), D("3.400000")),  # its own day
        (date(2026, 11, 9), D("3.400000")),  # no rate that day: the earlier one
        (date(2026, 11, 10), D("3.500000")),
        (date(2026, 12, 31), D("3.500000")),  # after the last: the last
        (date(2026, 10, 1), D("3.400000")),  # before the first: the nearest later
    ],
)
def test_the_rate_of_a_day_is_its_own_or_the_nearest_earlier_then_later(day: date, rate: Decimal):
    assert rate_on(day, RATES["EUR"]) == rate


def test_a_currency_with_no_rate_has_none():
    assert rate_on(date(2026, 11, 2), []) is None


# --- In EUR -----------------------------------------------------------------------------


def test_euro_stays_as_it_is_without_any_rate():
    assert in_eur(D("25"), "EUR", date(2026, 11, 5), {}) == D("25.00")


def test_belarusian_roubles_go_through_the_euro_rate_of_the_day():
    # 100 BYN / 3.40 = 29.411… on the 5th, the 2nd's rate; / 3.50 = 28.571… on the 10th.
    assert in_eur(D("100"), "BYN", date(2026, 11, 5), RATES) == D("29.41")
    assert in_eur(D("100"), "BYN", date(2026, 11, 10), RATES) == D("28.57")


def test_zloty_and_dollars_go_through_roubles_and_round_once():
    # 100 PLN × 0.80 / 3.40 = 23.529… — not 0.80 / 3.40 rounded to 0.24 first.
    assert in_eur(D("100"), "PLN", date(2026, 11, 3), RATES) == D("23.53")
    # USD has only the 10th's rate, so the 3rd takes it, with the euro of the 2nd:
    # 30 × 3.10 / 3.40 = 27.352…
    assert in_eur(D("30"), "USD", date(2026, 11, 3), RATES) == D("27.35")


def test_half_a_cent_rounds_up():
    rates = {"EUR": [(date(2026, 11, 1), D("4.000000"))]}
    assert in_eur(D("0.10"), "BYN", date(2026, 11, 1), rates) == D("0.03")  # 0.025


def test_without_a_day_the_latest_rates_count():
    assert in_eur(D("100"), "BYN", None, RATES) == D("28.57")


def test_a_currency_without_any_rate_cannot_be_counted():
    assert in_eur(D("100"), "GBP", date(2026, 11, 3), RATES) is None
    assert in_eur(D("100"), "BYN", date(2026, 11, 3), {"PLN": RATES["PLN"]}) is None


# --- Months owed ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("today", "owed"),
    [
        (date(2026, 11, 28), 0),  # its day: not overdue yet
        (date(2026, 11, 29), 1),
        (date(2026, 12, 28), 1),  # the next one is due today
        (date(2026, 12, 29), 2),
        (date(2027, 2, 1), 3),
    ],
)
def test_the_months_owed_are_the_payment_days_passed(today: date, owed: int):
    assert months_owed(date(2026, 11, 28), 0, today) == owed


def test_the_months_owed_keep_the_end_of_the_month():
    """Paid one month from 31 Jan: due 28 Feb, then 31 Mar, not 28 Mar."""
    assert months_owed(date(2027, 1, 31), 1, date(2027, 3, 30)) == 1
    assert months_owed(date(2027, 1, 31), 1, date(2027, 4, 1)) == 2


# --- Who is waited for ------------------------------------------------------------------


def state(today: date, *, starts_on: date, trial_until: date | None = None, months: int = 0):
    summary = summarize(
        starts_on=starts_on, trial_until=trial_until, months_paid=months, today=today
    )
    return due_kind(summary, trial_until, today)


TODAY = date(2026, 12, 10)


@pytest.mark.parametrize(
    ("days", "kind"),
    [(TRIAL_ENDING_DAYS, "trial_ending"), (TRIAL_ENDING_DAYS + 1, None), (0, "trial_ending")],
)
def test_a_trial_ending_within_fourteen_days_is_waited_for(days: int, kind: str | None):
    trial = TODAY + timedelta(days=days)
    assert state(TODAY, starts_on=date(2026, 11, 1), trial_until=trial) == kind


def test_an_overdue_payment_is_waited_for_also_after_a_trial():
    assert state(TODAY, starts_on=date(2026, 10, 1), trial_until=date(2026, 11, 1)) == "overdue"


def test_a_payment_within_seven_days_is_waited_for_and_one_later_is_not():
    assert state(TODAY, starts_on=date(2026, 11, 17), months=1) == "due_soon"  # 17 Dec
    assert state(TODAY, starts_on=date(2026, 11, 18), months=1) is None  # 18 Dec
    assert state(TODAY, starts_on=date(2026, 12, 1), months=1) is None  # paid to 1 Jan


def test_no_tariff_is_not_waited_for():
    summary = summarize(starts_on=None, trial_until=None, months_paid=0, today=TODAY)
    assert summary.status is Status.NONE
    assert due_kind(summary, None, TODAY) is None


# --- The months -------------------------------------------------------------------------


def test_the_last_twelve_months_end_with_this_one():
    months = last_months(date(2026, 12, 10))
    assert (len(months), months[0], months[-1]) == (12, date(2026, 1, 1), date(2026, 12, 1))
    assert last_months(date(2027, 1, 31), 3) == [
        date(2026, 11, 1),
        date(2026, 12, 1),
        date(2027, 1, 1),
    ]
