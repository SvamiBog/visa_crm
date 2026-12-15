"""The payments and expenses sheets of the import.

One part of the import (backlog 3.13.1): its rules are in app/core/data_import/__init__.py.
"""

import uuid
from decimal import Decimal

from app.core.data_import.report import SkipRow
from app.core.data_import.rows import _Counted, _Row
from app.core.data_values import normalize
from app.models import (
    CaseExpense,
    CasePayment,
)


class MoneySheets:
    """The payments and expenses sheets."""

    # --- Payments and expenses ----------------------------------------------------------

    async def _payments(self, r: _Row) -> None:
        v = r.values
        case = self._case_of(r)
        payment: CasePayment | None = self._own(r, self.payments)
        if payment is not None and payment.case_id != case.id:
            raise SkipRow("code_mismatch", "case")
        amount: Decimal = v["amount"]
        if amount <= 0:
            raise SkipRow("money", "amount")
        currency = v.get("currency") or self.base
        if payment is None:
            payment = next(
                (
                    p
                    for p in self.payments_of[case.id]
                    if p.id not in self.taken
                    and (p.paid_on, p.amount, p.currency) == (v["paid_on"], amount, currency)
                ),
                None,
            )
        made = payment is None
        was = (
            None
            if payment is None
            else _Counted(payment.amount, payment.currency, payment.rate, payment.amount_base)
        )
        rate, base = await self._in_base(r, amount, currency, v.get("rate"), was)
        if payment is None:
            payment = CasePayment(
                id=uuid.uuid4(),
                tenant_id=self.tenant_id,
                case_id=case.id,
                amount=amount,
                currency=currency,
                rate=rate,
                amount_base=base,
                paid_on=v["paid_on"],
                official=False,
                created_by=self.user_id,
            )
            self._write(r, payment, "payments")
            self.payments[payment.id] = payment
            self.payments_of[case.id].append(payment)
        r.wrote = True
        self.taken.add(payment.id)
        r.took.append(payment.id)
        changed = self._assign(
            r,
            payment,
            {
                "paid_on": ("paid_on", v["paid_on"]),
                "amount": ("amount", amount),
                "currency": ("currency", currency),
                "rate": ("rate", rate),
                "amount_base": ("amount", base),
                "note": ("note", v.get("note")),
            },
        )
        official = v.get("official")
        if official is None and r.blank("official"):
            official = False
        if official is not None and payment.official != official:
            payment.official = official
            changed = True
        # Money paid for a case dates it, as its queue does: a table of old cases often
        # keeps only the payments (check of 15.12.2026).
        self._starts(case, v["paid_on"])
        if not made:
            self._changed(r, payment, "payments", changed)
        self._made_id = payment.id

    async def _expenses(self, r: _Row) -> None:
        v = r.values
        case = self._case_of(r)
        expense: CaseExpense | None = self._own(r, self.expenses)
        if expense is not None and expense.case_id != case.id:
            raise SkipRow("code_mismatch", "case")
        amount: Decimal = v["amount"]
        if amount <= 0:
            raise SkipRow("money", "amount")
        currency = v.get("currency") or self.base
        description = v["description"]
        if expense is None:
            expense = next(
                (
                    e
                    for e in self.expenses_of[case.id]
                    if e.id not in self.taken
                    and (e.spent_on, e.amount) == (v["spent_on"], amount)
                    and normalize(e.description) == normalize(description)
                ),
                None,
            )
        made = expense is None
        was = (
            None
            if expense is None
            else _Counted(expense.amount, expense.currency, expense.rate, expense.amount_base)
        )
        rate, base = await self._in_base(r, amount, currency, v.get("rate"), was)
        if expense is None:
            expense = CaseExpense(
                id=uuid.uuid4(),
                tenant_id=self.tenant_id,
                case_id=case.id,
                amount=amount,
                currency=currency,
                rate=rate,
                amount_base=base,
                spent_on=v["spent_on"],
                description=description,
                created_by=self.user_id,
            )
            self._write(r, expense, "expenses")
            self.expenses[expense.id] = expense
            self.expenses_of[case.id].append(expense)
        r.wrote = True
        self.taken.add(expense.id)
        r.took.append(expense.id)
        changed = self._assign(
            r,
            expense,
            {
                "spent_on": ("spent_on", v["spent_on"]),
                "description": ("description", description),
                "amount": ("amount", amount),
                "currency": ("currency", currency),
                "rate": ("rate", rate),
                "amount_base": ("amount", base),
            },
        )
        self._starts(case, v["spent_on"])
        if not made:
            self._changed(r, expense, "expenses", changed)
        self._made_id = expense.id
