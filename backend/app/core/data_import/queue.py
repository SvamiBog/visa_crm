"""The queue and windowed applications sheets of the import.

One part of the import (backlog 3.13.1): its rules are in app/core/data_import/__init__.py.
"""

import uuid
from datetime import date
from typing import Any

from app.core.data_import.report import SkipRow
from app.core.data_import.rows import _Row
from app.core.queues import deadline
from app.models import (
    ApplicationAttempt,
    WaitingListEntry,
)
from app.models.queue import AttemptOutcome


class QueueSheets:
    """The waiting list and the windowed applications' attempts."""

    # --- Queue and windowed applications ------------------------------------------------

    async def _queue(self, r: _Row) -> None:
        v = r.values
        case = self._case_of(r)
        entry: WaitingListEntry | None = self._own(r, self.entries)
        if entry is not None and entry.case_id != case.id:
            raise SkipRow("code_mismatch", "case")
        queued_on: date = v["queued_on"]
        mine = self.entries_of[case.id]
        if entry is None:
            entry = next((e for e in mine if e.queued_on == queued_on), None)
        dates: dict[str, Any] = {}
        for key in ("letter_on", "removed_on"):
            day = v.get(key)
            if day is None and not r.blank(key) and entry is not None:
                day = getattr(entry, key)
            if day is not None and day < queued_on:
                r.warn(key, "date_order")
                day = None
            dates[key] = day
        reason = v.get("removed_reason")
        if reason is None and not r.blank("removed_reason") and entry is not None:
            reason = entry.removed_reason
        if reason is not None and dates["removed_on"] is None:
            r.warn("removed_reason", "needs_removal")
            reason = None
        if dates["removed_on"] is None and any(
            e.removed_on is None and e is not entry for e in mine
        ):
            raise SkipRow("open_entry_exists")
        made = entry is None
        if entry is None:
            entry = WaitingListEntry(
                id=uuid.uuid4(),
                tenant_id=self.tenant_id,
                case_id=case.id,
                queued_on=queued_on,
                created_by=self.user_id,
            )
            self._write(r, entry, "queue_entries")
            self.entries[entry.id] = entry
            mine.append(entry)
        r.wrote = True
        changed = False
        for name, value in (("queued_on", queued_on), *dates.items(), ("removed_reason", reason)):
            if getattr(entry, name) != value:
                setattr(entry, name, value)
                changed = True
        self._starts(case, queued_on)
        if not made:
            self._changed(r, entry, "queue_entries", changed)
        self._made_id = entry.id

    async def _attempts(self, r: _Row) -> None:
        v = r.values
        case = self._case_of(r)
        attempt: ApplicationAttempt | None = self._own(r, self.attempts)
        if attempt is not None and attempt.case_id != case.id:
            raise SkipRow("code_mismatch", "case")
        sent_on: date = v["sent_on"]
        mine = self.attempts_of[case.id]
        number = v.get("number")
        if attempt is None and number is not None:
            attempt = next((a for a in mine if a.number == number), None)
        if attempt is None:
            attempt = next((a for a in mine if a.sent_on == sent_on), None)
        if number is not None and any(a.number == number and a is not attempt for a in mine):
            raise SkipRow("number_taken", "number")
        due = v.get("deadline_on")
        if due is not None and due < sent_on:
            r.warn("deadline_on", "date_order")
            due = None
        if due is None and attempt is not None:
            # The window it was sent with, as when the CRM corrects a sent date
            # (decisions.md, 2026-11-04): a later change of the direction does not move it.
            due = deadline(sent_on, (attempt.deadline_on - attempt.sent_on).days)
        if due is None:
            window = self.windows.get((case.destination_id, case.submission_country_id))
            if window is None:
                raise SkipRow("no_window", "deadline_on")
            due = deadline(sent_on, window)
        outcome = AttemptOutcome(v["outcome"]) if "outcome" in v else None
        if outcome is None and not r.blank("outcome") and attempt is not None:
            outcome = attempt.outcome
        closed = v.get("closed_on")
        if closed is None and not r.blank("closed_on") and attempt is not None:
            closed = attempt.closed_on
        if closed is None and outcome is AttemptOutcome.EXPIRED:
            # On its last day, as «Отправить повторно» closes an expired attempt (backlog 1.25).
            closed = due
        if closed is not None and outcome is None:
            r.warn("closed_on", "needs_outcome")
            closed = None
        if outcome is None and any(a.outcome is None and a is not attempt for a in mine):
            raise SkipRow("open_attempt_exists")
        made = attempt is None
        if attempt is None:
            taken = [a.number for a in mine]
            attempt = ApplicationAttempt(
                id=uuid.uuid4(),
                tenant_id=self.tenant_id,
                case_id=case.id,
                number=number or max(taken, default=0) + 1,
                sent_on=sent_on,
                deadline_on=due,
                created_by=self.user_id,
            )
            self._write(r, attempt, "attempts")
            self.attempts[attempt.id] = attempt
            mine.append(attempt)
        r.wrote = True
        changed = False
        for name, value in (
            ("number", number or attempt.number),
            ("sent_on", sent_on),
            ("deadline_on", due),
            ("outcome", outcome),
            ("closed_on", closed),
        ):
            if getattr(attempt, name) != value:
                setattr(attempt, name, value)
                changed = True
        self._starts(case, sent_on)
        if not made:
            self._changed(r, attempt, "attempts", changed)
        self._made_id = attempt.id
