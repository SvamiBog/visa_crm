"""Ending an account's ways in at once: its login sessions and the access its Claude holds
(backlog 3.20.1). Every place that signs someone out calls this one function, so a grant
dies wherever a session dies: a new password, e-mail or two-factor login, a lockout, the
admin's block or temporary password, a blocked employee, the command-line resets.
"""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.connector import revoke_grants
from app.models import User, UserSession

if TYPE_CHECKING:
    from app.api.deps import CurrentUser


async def end_sign_ins(
    session: AsyncSession,
    *,
    reason: str,
    actor: "User | CurrentUser | None",
    user_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
    everyone: bool = False,
) -> set[uuid.UUID]:
    """End the sessions and the Claude grants of one account, of every account of one
    workspace, or of everyone; returns the sessions it ended. A change in the settings
    gives the asking browser a new session afterwards (app/api/auth.py,
    sign_out_other_devices)."""
    if sum([user_id is not None, tenant_id is not None, everyone]) != 1:
        raise ValueError("name the accounts one way")
    sessions = delete(UserSession)
    if user_id is not None:
        sessions = sessions.where(UserSession.user_id == user_id)
    elif tenant_id is not None:
        sessions = sessions.where(
            UserSession.user_id.in_(select(User.id).where(User.tenant_id == tenant_id))
        )
    ended = set(await session.scalars(sessions.returning(UserSession.id)))
    await revoke_grants(
        session, reason=reason, actor=actor, user_id=user_id, tenant_id=tenant_id, everyone=everyone
    )
    return ended
