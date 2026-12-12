"""The pulse of the workspaces on the admin's overview (backlog 3.9.1, EP-24a): which
workspaces work and how much they hold, without a client's data
(docs/decisions/platform-analytics-and-admin.md).

Pure rules: what counts as work, how many work days a workspace had, when it «works», and
how a small count is shown. The API (app/api/overview.py) reads the daily counters
(app/models/activity.py) and the live counts and passes them in.
"""

from collections.abc import Iterable
from datetime import date, timedelta
from typing import Literal

from app.models.audit import AuditAction

# Counts of clients and cases from 1 to 4 are shown as «<5» (legal-advisor, 10.12.2026):
# a tiny number tells too much about a workspace's clients. Zero stays 0.
FEW = 5
FEWER: Literal["<5"] = "<5"
# «Работает»: this many work days or more out of the last week (owner's answer П11).
WORKING_DAYS = 2
WEEK = 7
MONTH = 28
# «Новых за 30 дней».
NEW_DAYS = 30

# Not work: signing in and the account's security, looking, opening a file, revealing or
# exporting passwords, exporting the data, and the signal of an employee's limit. Every
# other action creates or changes something in the workspace.
_NOT_WORK = frozenset(
    {
        AuditAction.CONTACT_VIEWED,
        AuditAction.CASE_VIEWED,
        AuditAction.CONTACT_DOCUMENT_OPENED,
        AuditAction.CONTACT_TEMPLATE_OPENED,
        AuditAction.VAULT_PASSWORD_REVEALED,
        AuditAction.VAULT_PASSWORDS_EXPORTED,
        AuditAction.DATA_EXPORTED,
        AuditAction.EMPLOYEE_LIMIT_REACHED,
    }
)

Counted = int | Literal["<5"]


def is_work(action: str) -> bool:
    """Whether an action of the audit log makes its day a work day."""
    return not action.startswith("auth.") and action not in _NOT_WORK


def masked(count: int) -> Counted:
    """A count of clients or cases as the admin sees it: 1–4 is «<5»."""
    return FEWER if 0 < count < FEW else count


def work_days(days: Iterable[date], today: date, span: int) -> int:
    """How many of the last `span` days, today included, are among `days`."""
    first = today - timedelta(days=span - 1)
    return len({day for day in days if first <= day <= today})


def is_working(days_in_week: int) -> bool:
    return days_in_week >= WORKING_DAYS
