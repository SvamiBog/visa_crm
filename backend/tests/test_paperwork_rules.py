"""The consent marked not required and a medical case (backlog 1.15.20, app/core/paperwork.py)."""

import pytest

from app.core.paperwork import health_consent_needed


def test_a_medical_case_in_work_asks_for_consent_the_mark_waived():
    assert health_consent_needed(
        consent_not_required=True, consent_signed=False, medical_case_in_work=True
    )


@pytest.mark.parametrize(
    ("not_required", "signed", "medical"),
    [
        # Not marked: the card shows the usual «не подписано», nothing more to ask.
        (False, False, True),
        # A date or a file of the consent: it is signed.
        (True, True, True),
        # No medical case in work: the mark stands.
        (True, False, False),
        (False, False, False),
        (False, True, False),
    ],
)
def test_no_health_consent_is_asked_otherwise(not_required: bool, signed: bool, medical: bool):
    assert not health_consent_needed(
        consent_not_required=not_required, consent_signed=signed, medical_case_in_work=medical
    )
