"""The client's consent and contract when the specialist marked them not required
(backlog 1.15.20, docs/decisions.md → «Пилот: отметки «не требуется» у договора и
согласия (2026-12-10)»).

The mark hides the orange «не подписано» of the consent, except where the law asks for
consent itself: a case in work whose purpose is medical treatment carries health data,
which needs the client's explicit consent (GDPR art. 9(2)(a), the advice of
`legal-advisor` 2026-12-10).
"""


def health_consent_needed(
    *, consent_not_required: bool, consent_signed: bool, medical_case_in_work: bool
) -> bool:
    """The card asks for consent to health data in place of «не требуется»: the consent is
    marked not required, none is signed (no date, no file), and the client has a case of
    their own in work for treatment."""
    return consent_not_required and not consent_signed and medical_case_in_work
