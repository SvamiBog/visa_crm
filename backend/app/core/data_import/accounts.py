"""The accounts sheet of the import.

One part of the import (backlog 3.13.1): its rules are in app/core/data_import/__init__.py.
"""

import uuid
from datetime import UTC, datetime

from app.core.data_format import ValueType
from app.core.data_import.report import SkipRow
from app.core.data_import.rows import _Row, _uuid
from app.core.data_values import normalize
from app.core.vault import decrypt_for_tenant, encrypt_for_tenant, get_tenant_key
from app.models import (
    Booking,
    EmailOwner,
    VaultEntry,
    VisaCase,
)
from app.models.vault import VaultSystemKind


class AccountSheets:
    """The vault's accounts sheet and its passwords."""

    # --- Accounts and bookings ----------------------------------------------------------

    async def _accounts(self, r: _Row) -> None:
        v = r.values
        system = self._find(ValueType.SYSTEM, v["system"])
        # A system switched off since the export: its row keeps the account in it.
        kept = self.vault.get(_uuid(v.get("code")))  # type: ignore[arg-type]
        if (
            system is None
            and kept is not None
            and self.system_names.get(kept.system_id) == normalize(v["system"])
        ):
            system = kept.system_id
        if system is None:
            self.report.seen_unknown(ValueType.SYSTEM, normalize(v["system"]), v["system"])
            raise SkipRow("unknown_system", "system")
        contact = self._client_of(r, required=False)
        case = self._case_of(r) if "case" in v else None
        if case is not None:
            if contact is None:
                contact = self.contacts[case.contact_id]
            elif case.contact_id != contact.id:
                raise SkipRow("code_mismatch", "case")
        r.own = contact is None
        entry: VaultEntry | None = self._own(r, self.vault)
        contact_id = contact.id if contact else None
        if entry is not None and entry.contact_id != contact_id:
            raise SkipRow("code_mismatch", "client")
        login: str = v["login"]
        if entry is None:
            found = self.accounts.get((contact_id, system, login.casefold()))
            entry = self.vault.get(found) if found else None  # type: ignore[arg-type]
        made = entry is None
        if entry is None:
            entry = VaultEntry(
                id=uuid.uuid4(),
                tenant_id=self.tenant_id,
                system_id=system,
                contact_id=contact_id,
                case_id=case.id if case else None,
                login=login,
                created_by=self.user_id,
            )
            self._write(r, entry, "vault_entries")
        r.wrote = True
        owner = EmailOwner(v["email_owner"]) if "email_owner" in v else None
        changed = self._assign(
            r,
            entry,
            {
                "login": ("login", login),
                "system_id": ("system", system),
                "case_id": ("case", case.id if case else None),
                "email_owner": ("email_owner", owner),
                "extra_id": ("extra_id", v.get("extra_id")),
                "note": ("note", v.get("note")),
            },
        )
        manual = v.get("created_manually")
        if manual is None and r.blank("created_manually"):
            manual = False
        if manual is not None and entry.created_manually != manual:
            entry.created_manually = manual
            changed = True
        await self.session.flush()
        if (password := v.get("password")) and await self._set_password(entry, password):
            r.created["passwords"] += 1
            changed = True
        self._index_account(entry)
        if not made:
            self._changed(r, entry, "vault_entries", changed)
        self._made_id = entry.id

    async def _set_password(self, entry: VaultEntry, password: str) -> bool:
        """Encrypt under the workspace key, bound to the entry (app/core/vault.py)."""
        if self.vault_key is None:
            self.vault_key = await get_tenant_key(self.session, self.tenant_id)
        if entry.password_encrypted is not None:
            current = decrypt_for_tenant(
                self.vault_key, self.tenant_id, entry.id, entry.password_encrypted
            )
            if current == password:
                return False
        entry.password_encrypted = encrypt_for_tenant(
            self.vault_key, self.tenant_id, entry.id, password
        )
        entry.password_updated_at = datetime.now(UTC)
        return True

    def _account(
        self, r: _Row, case: VisaCase, booking: Booking | None, login: str
    ) -> uuid.UUID | None:
        """The account «Аккаунт» names (backlog A5): the booking's own while it has this login;
        else one of the case's client — of this case or of none — or, when the client has
        none, one of the specialist's own. Of several, the case's own, then one with no case,
        then one of a booking site. Several left, or none — no account, and a warning."""
        login = login.casefold()
        entries = [
            e
            for i in self.logins.get(login, [])
            if (e := self.vault[i]).contact_id in (case.contact_id, None)
        ]
        if booking is not None and booking.vault_entry_id in {e.id for e in entries}:
            return booking.vault_entry_id
        found = [
            e for e in entries if e.contact_id == case.contact_id and e.case_id in (None, case.id)
        ] or [e for e in entries if e.contact_id is None]
        for keep in (
            lambda e: e.case_id == case.id,
            lambda e: e.case_id is None,
            lambda e: self.system_kinds.get(e.system_id) == VaultSystemKind.BOOKING,
        ):
            if len(found) > 1 and (narrowed := [e for e in found if keep(e)]):
                found = narrowed
        if len(found) == 1:
            return found[0].id
        r.warn("account", "account_ambiguous" if found else "unknown_value")
        return None
