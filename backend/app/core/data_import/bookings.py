"""The bookings sheet of the import.

One part of the import (backlog 3.13.1): its rules are in app/core/data_import/__init__.py.
"""

import uuid
from typing import Any

from app.core.data_import.report import SkipRow
from app.core.data_import.rows import _Row
from app.core.data_values import normalize
from app.models import (
    Booking,
    BookingKind,
)
from app.models.booking import BookingStatus


class BookingSheets:
    """The bookings sheet."""

    async def _bookings(self, r: _Row) -> None:
        v = r.values
        case = self._case_of(r)
        booking: Booking | None = self._own(r, self.bookings)
        if booking is not None and booking.case_id != case.id:
            raise SkipRow("code_mismatch", "case")
        mine = self.bookings_of[case.id]
        place: str = v["place"]
        if booking is None and (reference := v.get("reference")):
            booking = next((b for b in mine if b.reference == reference), None)
        if booking is None:
            booking = next(
                (
                    b
                    for b in mine
                    if normalize(b.place) == normalize(place) and b.starts_on == v.get("starts_on")
                ),
                None,
            )
        kind = BookingKind(v["kind"]) if "kind" in v else (booking.kind if booking else None)
        kind = kind or BookingKind.HOTEL
        dates: dict[str, tuple[str, Any]] = {
            k: (k, v.get(k)) for k in ("starts_on", "ends_on", "free_cancel_until", "valid_until")
        }
        start = dates["starts_on"][1] or (booking.starts_on if booking else None)
        end = dates["ends_on"][1] or (booking.ends_on if booking else None)
        if start and end and end < start:
            r.warn("ends_on", "date_order")
            dates["ends_on"] = ("ends_on", None)
        for key, allowed in (
            ("free_cancel_until", BookingKind.HOTEL),
            ("valid_until", BookingKind.FLIGHT),
        ):
            if dates[key][1] is not None and kind != allowed:
                r.warn(key, "booking_kind")
                dates[key] = (key, None)
        account = None
        if (login := v.get("account")) is not None:
            account = self._account(r, case, booking, login)
        made = booking is None
        if booking is None:
            booking = Booking(
                id=uuid.uuid4(),
                tenant_id=self.tenant_id,
                case_id=case.id,
                kind=kind,
                status=BookingStatus.ACTIVE,
                place=place,
                created_by=self.user_id,
            )
            self._write(r, booking, "bookings")
            self.bookings[booking.id] = booking
            mine.append(booking)
        r.wrote = True
        status = BookingStatus(v["status"]) if "status" in v else None
        changed = self._assign(
            r,
            booking,
            {
                "kind": ("kind", kind),
                "status": ("status", status),
                "place": ("place", place),
                **dates,
                "reference": ("reference", v.get("reference")),
                "vault_entry_id": ("account", account),
                "note": ("note", v.get("note")),
            },
        )
        # A link an earlier upload made to another client's account goes (backlog A5): a
        # booking opens the password of its own client's account or of the specialist's.
        linked = self.vault.get(booking.vault_entry_id) if booking.vault_entry_id else None
        if linked is not None and linked.contact_id not in (case.contact_id, None):
            booking.vault_entry_id = None
            changed = True
        if kind != BookingKind.HOTEL and booking.free_cancel_until is not None:
            booking.free_cancel_until = None
        if kind != BookingKind.FLIGHT and booking.valid_until is not None:
            booking.valid_until = None
        if not made:
            self._changed(r, booking, "bookings", changed)
        self._made_id = booking.id
