"""The path of a new specialist on the admin's overview (backlog 3.9.2, EP-24a;
docs/decisions/platform-analytics-and-admin.md): eight steps from the new workspace to its
second week of work, each done or not, with the day it was done. The admin sees where a new
specialist stands and where she is stuck; no other figure of her work is shown.

The days come from what the workspace already has (when it was created, its directions,
clients, first case and payment) and from the daily counters of 3.9.1 (the password, the
tax, the second week). A step done before the counters began may have no day (`on` is None).
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

# In the order the admin reads them.
STEPS = (
    "created",
    "password",
    "settings",
    "directions",
    "clients",
    "first_case",
    "first_payment",
    "second_week",
)
# A workspace is new for this many days from the day it was created.
NEW_DAYS = 60
# Waiting on a step longer than this many days, she is stuck.
STUCK_AFTER = 3
# «Импорт или 10 клиентов».
CLIENTS = 10
# The second week: from the 8th to the 14th day, the day the workspace was created being the
# 1st, so this many days after that day.
SECOND_WEEK = (7, 13)
# Work days in the second week that pass it.
SECOND_WEEK_DAYS = 2


@dataclass(frozen=True)
class Step:
    key: str
    done: bool
    # The day it was done, in the workspace's time zone; None when not known.
    on: date | None = None


@dataclass(frozen=True)
class Path:
    steps: tuple[Step, ...]
    # The number of the first step not done (1–8); None when every step is done.
    current: int | None
    # Days from the last day a step was done, while a step is left.
    waiting_days: int | None
    stuck: bool
    # The last day a step was done, once every step is.
    finished_on: date | None


def second_week(created_on: date, work_days: Iterable[date]) -> date | None:
    """The day of the second work day in the second week, or None while there is none."""
    first, last = (created_on + timedelta(days=n) for n in SECOND_WEEK)
    days = sorted({d for d in work_days if first <= d <= last})
    return days[SECOND_WEEK_DAYS - 1] if len(days) >= SECOND_WEEK_DAYS else None


def follow(steps: Sequence[Step], today: date) -> Path:
    """Where the workspace stands on its path today. The first step, its creation, is
    always done and has its day."""
    left = [number for number, step in enumerate(steps, start=1) if not step.done]
    # A step done before the counters began has no day: the known days tell.
    last = max(step.on for step in steps if step.done and step.on is not None)
    if not left:
        return Path(tuple(steps), None, None, False, last)
    waiting = (today - last).days
    return Path(tuple(steps), left[0], waiting, waiting > STUCK_AFTER, None)


def is_new(created_on: date, today: date) -> bool:
    """A workspace created less than NEW_DAYS days ago."""
    return (today - created_on).days < NEW_DAYS
