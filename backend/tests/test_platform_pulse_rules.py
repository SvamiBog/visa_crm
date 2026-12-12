"""The rules of the workspaces' pulse on the admin's overview (backlog 3.9.1, EP-24a): what
counts as work, how many work days a workspace had, when it «works», and how a small count
of clients or cases is shown (docs/decisions/platform-analytics-and-admin.md)."""

from datetime import date, timedelta

import pytest

from app.core.platform_pulse import FEWER, is_work, is_working, masked, work_days
from app.models import AuditAction

TODAY = date(2026, 12, 11)


@pytest.mark.parametrize(("count", "shown"), [(0, 0), (1, FEWER), (4, FEWER), (5, 5), (214, 214)])
def test_one_to_four_is_shown_as_fewer_than_five_and_zero_as_zero(count: int, shown):
    assert masked(count) == shown


@pytest.mark.parametrize(
    "action",
    [
        AuditAction.CONTACT_CREATED,
        AuditAction.CONTACT_UPDATED,
        AuditAction.CASE_CREATED,
        AuditAction.PAYMENT_ADDED,
        AuditAction.REFERENCE_CREATED,
        AuditAction.VAULT_ENTRY_CREATED,
        AuditAction.IMPORT_COMPLETED,
        AuditAction.EMPLOYEE_CREATED,
        AuditAction.BOOKING_ADDED,
    ],
)
def test_creating_or_changing_something_is_work(action: AuditAction):
    assert is_work(action)


@pytest.mark.parametrize(
    "action",
    [
        AuditAction.LOGIN,
        AuditAction.LOGOUT,
        AuditAction.PASSWORD_CHANGED,
        AuditAction.TWO_FACTOR_ENABLED,
        AuditAction.CONTACT_VIEWED,
        AuditAction.CASE_VIEWED,
        AuditAction.CONTACT_DOCUMENT_OPENED,
        AuditAction.CONTACT_TEMPLATE_OPENED,
        AuditAction.VAULT_PASSWORD_REVEALED,
        AuditAction.VAULT_PASSWORDS_EXPORTED,
        AuditAction.DATA_EXPORTED,
        AuditAction.EMPLOYEE_LIMIT_REACHED,
    ],
)
def test_signing_in_looking_opening_and_exporting_are_not_work(action: AuditAction):
    assert not is_work(action)


def test_every_view_and_open_of_the_log_is_not_work():
    """A new «viewed» or «opened» event must not make a work day by itself."""
    for action in AuditAction:
        if action.value.endswith(("viewed", "opened", "revealed", "exported")):
            assert not is_work(action), action


def test_work_days_count_distinct_days_of_the_last_span_today_included():
    days = [TODAY, TODAY, TODAY - timedelta(days=6), TODAY - timedelta(days=7)]
    assert work_days(days, TODAY, 7) == 2
    assert work_days(days, TODAY, 28) == 3
    # A day after today (a counter of another time zone) is not in the span.
    assert work_days([TODAY + timedelta(days=1)], TODAY, 7) == 0


@pytest.mark.parametrize(("days", "working"), [(0, False), (1, False), (2, True), (7, True)])
def test_a_workspace_works_with_two_work_days_of_the_last_seven(days: int, working: bool):
    assert is_working(days) is working
