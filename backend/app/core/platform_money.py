"""The subscription money on the admin's overview (backlog 3.9.3, EP-24a;
docs/decisions/platform-analytics-and-admin.md): what came in, what is expected and what is
overdue, all in EUR (owner's answer to П10).

A payment in another currency is counted in EUR at the National Bank of Belarus cross rate
(through BYN) of the day it was paid; with no rate on that day, the nearest earlier one, and
with none earlier, the nearest later one. Sums still to come or overdue are counted at the
site's latest rate. Each payment is rounded once (`finance.converted`), then summed.
"""

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Literal

from app.core.consultation_checks import add_months
from app.core.finance import converted
from app.core.subscription import Status, Summary

EUR = "EUR"
# «Поступления по месяцам»: this month and the eleven before it.
MONTHS = 12
# A trial ending this many days ahead or sooner is in «Ждём оплату».
TRIAL_ENDING_DAYS = 14

# A currency's rates: (day, BYN for one unit), the earliest day first.
History = Sequence[tuple[date, Decimal]]
DueKind = Literal["overdue", "due_soon", "trial_ending"]


def rate_on(day: date, history: History) -> Decimal | None:
    """The rate of the day; without one, the nearest earlier, then the nearest later."""
    if not history:
        return None
    earlier = [rate for on, rate in history if on <= day]
    return earlier[-1] if earlier else history[0][1]


def in_eur(
    amount: Decimal, currency: str, day: date | None, rates: Mapping[str, History]
) -> Decimal | None:
    """The amount in EUR at the rates of `day`, or at the latest rates when `day` is None;
    None when a currency it needs has no rate at all."""
    byn: dict[str, Decimal] = {}
    for needed in {currency, EUR} - {"BYN"} if currency != EUR else ():
        history = rates.get(needed, ())
        rate = rate_on(day, history) if day is not None else (history[-1][1] if history else None)
        if rate is None:
            return None
        byn[needed] = rate
    return converted(amount, currency, EUR, byn)


def months_owed(first_due_on: date, months_paid: int, today: date) -> int:
    """How many monthly payments are past their day: counted from the first payment's day,
    as `subscription.summarize` counts them, so the 31st stays the month's last day."""
    owed = 0
    while add_months(first_due_on, months_paid + owed) < today:
        owed += 1
    return owed


def due_kind(summary: Summary, trial_until: date | None, today: date) -> DueKind | None:
    """Why the workspace is in «Ждём оплату», or None: an overdue payment, a payment in
    the next `subscription.DUE_SOON_DAYS` days, or a trial that ends in the next
    TRIAL_ENDING_DAYS."""
    if summary.status is Status.OVERDUE:
        return "overdue"
    if summary.next_due_on is None:
        return None
    if summary.next_due_on == trial_until:
        # The first payment, the day the trial ends.
        return "trial_ending" if (trial_until - today).days <= TRIAL_ENDING_DAYS else None
    return "due_soon" if summary.status is Status.DUE_SOON else None


def last_months(today: date, count: int = MONTHS) -> list[date]:
    """The first days of this month and the `count - 1` before it, the earliest first."""
    first = today.replace(day=1)
    return [add_months(first, -back) for back in range(count - 1, -1, -1)]
