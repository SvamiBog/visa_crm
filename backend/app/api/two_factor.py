"""Two-factor login in «Настройки» (backlog 0.5): setting up an authenticator app, turning
it on with a code — which gives the recovery codes — and turning it off.

Optional for every role (decision of 2026-10-17). Setting it up and turning it off ask
for the current password; turning it on or off signs out the other devices (backlog S9)
and is in the audit log. The codes themselves are app/core/two_factor.py; the code at
login is app/api/auth.py.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete

from app.api.auth import (
    CodeIn,
    _check_second_factor,
    check_current_password,
    refuse_if_locked,
    reject_wrong_secret,
    sign_out_other_devices,
)
from app.api.deps import CurrentUser, SystemSession, current_user_password_set
from app.core.audit import record
from app.core.security import MAX_PASSWORD_LENGTH
from app.core.two_factor import (
    generate_recovery_codes,
    hash_recovery_code,
    new_secret,
    provisioning_uri,
    qr_code_data_uri,
    reset_two_factor,
    seal_secret,
    unseal_secret,
    verify_totp,
)
from app.models import AuditAction, RecoveryCode, User

router = APIRouter(prefix="/auth/two-factor", tags=["auth"])

CurrentUserPasswordSet = Annotated[CurrentUser, Depends(current_user_password_set)]


class SetupOut(BaseModel):
    secret: str
    otpauth_uri: str
    qr_code: str  # data: URI with an SVG image


class RecoveryCodesOut(BaseModel):
    recovery_codes: list[str]


class PasswordIn(BaseModel):
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class DisableIn(PasswordIn):
    # The authenticator code or a recovery code.
    code: str = Field(min_length=6, max_length=32)


@router.post("/setup")
async def start_setup(
    body: PasswordIn, current: CurrentUserPasswordSet, session: SystemSession
) -> SetupOut:
    """New TOTP secret for the authenticator app; active only after /enable. Asks for the
    password, so a stolen session alone cannot put the thief's own app on the account."""
    user = await session.get_one(User, current.id, with_for_update=True)
    if user.totp_enabled_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "two_factor_already_enabled")
    await check_current_password(session, user, body.password, "two_factor_setup_password")
    secret = new_secret()
    user.totp_secret_encrypted = seal_secret(user.id, secret)
    user.totp_last_step = None
    await session.commit()
    uri = provisioning_uri(secret, user.email)
    return SetupOut(secret=secret, otpauth_uri=uri, qr_code=qr_code_data_uri(uri))


@router.post("/enable")
async def enable(
    body: CodeIn, response: Response, current: CurrentUserPasswordSet, session: SystemSession
) -> RecoveryCodesOut:
    """Confirm the app works with one code; returns recovery codes, shown only once.

    The row stays locked to the end, as at the login (audit h02.1): wrong codes count with
    wrong logins, so a stolen session cannot guess the code of a setup the owner began and
    left, and two confirmations at once do not both pass. Other devices are signed out: a
    session stolen before 2FA was on must not outlive it (h01.2)."""
    user = await session.get_one(User, current.id, with_for_update=True)
    if user.totp_enabled_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "two_factor_already_enabled")
    if user.totp_secret_encrypted is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "two_factor_setup_not_started")
    await refuse_if_locked(session, user)
    step = verify_totp(unseal_secret(user.id, user.totp_secret_encrypted), body.code, None)
    if step is None:
        await reject_wrong_secret(session, user, "code", "invalid_code")

    user.totp_enabled_at = datetime.now(UTC)
    user.totp_last_step = step
    codes = generate_recovery_codes()
    await session.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    session.add_all(RecoveryCode(user_id=user.id, code_hash=hash_recovery_code(c)) for c in codes)
    await sign_out_other_devices(session, current, "two_factor_enabled", response)
    record(session, AuditAction.TWO_FACTOR_ENABLED, actor=user)
    await session.commit()
    return RecoveryCodesOut(recovery_codes=codes)


@router.post("/disable", status_code=status.HTTP_204_NO_CONTENT)
async def disable(
    body: DisableIn, response: Response, current: CurrentUserPasswordSet, session: SystemSession
) -> None:
    """Turn two-factor login off (it is optional): the password and a current code, so a
    stolen session alone cannot do it. Wrong ones count towards the login lockout. Other
    devices are signed out, logins waiting for their code too (h01.2)."""
    user = await session.get_one(User, current.id, with_for_update=True)
    if user.totp_enabled_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "two_factor_not_enabled")
    await check_current_password(session, user, body.password, "two_factor_disable_password")
    if await _check_second_factor(session, user, body.code) is None:
        await reject_wrong_secret(session, user, "two_factor_disable_code", "invalid_code")
    reset_two_factor(user)
    await session.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    await sign_out_other_devices(session, current, "two_factor_disabled", response)
    record(session, AuditAction.TWO_FACTOR_DISABLED, actor=user)
    await session.commit()
