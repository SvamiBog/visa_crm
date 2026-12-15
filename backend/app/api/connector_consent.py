"""The consent screen /connect of the Claude connector (backlog 3.20.2, EP-49a;
docs/decisions/claude-connector.md → «Подключает только владелец кабинета»).

The browser comes here from /oauth/authorize (app/api/oauth.py) with the request signed,
through the usual login if needed. The page asks:

- `POST /api/connector/consent` — may this account connect Claude, and the consent text in
  her language with the app, the workspace and the account filled in;
- `POST /api/connector/consent/allow` — her choice of rights, the text's version and hash
  as she saw them, and a code from her authenticator app: the grant is made, written in the
  log, she gets a letter, and the page sends the browser back to Claude with the code;
- `POST /api/connector/consent/deny` — back to Claude with access_denied.

Only the workspace owner with two-factor login connects, and only while the workspace has
the `ai_connector` module. The code from the app is asked on «Разрешить» as for erasing
the workspace: a stolen session alone must not open the clients' data to someone else's
Claude for 90 days. Recovery codes are not taken.

The screen is short (decisions → «Короткий экран подключения», 15.12.2026): who asks, the
rights, the code and two lines — «Разрешить» is her instruction under the «Подключённые
приложения» section of her agreement with VisaCRM, and she allows it only if she started
the connection herself from her Claude organization on Team or Enterprise. What the tools
give out, the plan, the country and the clients' notice are in that agreement, not on the
screen; the letter after the connection reminds her of the rest.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.auth import refuse_if_locked, reject_wrong_secret
from app.api.deps import CurrentUser, SystemSession, current_user
from app.api.oauth import enabled, mcp_url, site
from app.core import connector, connector_consent, connector_oauth
from app.core.audit import record
from app.core.config import Settings
from app.core.connector import Consent
from app.core.mail import Mail, MailFailed, MailNotConfigured, send_mail
from app.core.two_factor import looks_like_recovery_code, unseal_secret, verify_totp
from app.models import AuditAction, AuditEvent, Tenant, User, UserRole, UserSession

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/connector/consent", tags=["connector"])

# Grants one account may give in an hour, counted in the log (decisions → «Токен только
# на `/mcp`»): reconnecting a few times is normal, dozens is not.
GRANTS_PER_HOUR = 10
Language = Literal["ru", "en"]


class RequestIn(BaseModel):
    request: str = Field(min_length=1, max_length=4 * connector_oauth.URL_LENGTH)


class ConsentIn(RequestIn):
    language: Language = "ru"


class AllowIn(ConsentIn):
    version: int
    hash: str = Field(min_length=64, max_length=64)
    scope: str = Field(max_length=32)
    code: str = Field(min_length=6, max_length=32)


class NoticeOut(BaseModel):
    version: int
    language: Language
    hash: str
    text: dict


class ConsentOut(BaseModel):
    app: str
    host: str
    workspace: str
    email: str
    scopes: list[str]
    notice: NoticeOut


class RedirectOut(BaseModel):
    redirect: str


def _verified(settings: Settings, request: Request, signed: str) -> connector_oauth.ConnectRequest:
    try:
        return connector_oauth.verify(settings, signed, resource=mcp_url(settings, request))
    except connector_oauth.RequestInvalid as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "connector_request_invalid") from error


async def _workspace(session: SystemSession, user: CurrentUser) -> Tenant:
    """The workspace of an account that may connect Claude, or the refusal the page shows."""
    if user.role == UserRole.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "connector_admin")
    if user.role != UserRole.SPECIALIST or user.tenant_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "connector_employee")
    tenant = await session.get_one(Tenant, user.tenant_id)
    if connector.MODULE not in tenant.modules:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "connector_module_disabled")
    if not user.two_factor_enabled:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "connector_two_factor_required")
    return tenant


async def _workspace_still_open(session: SystemSession, user: CurrentUser) -> None:
    """current_user and _workspace looked before «Разрешить» waited for any lock. Whatever
    ends the way in meanwhile (a new password, e-mail or two-factor login, a lockout, the
    admin's block or the module turned off, erasing the workspace) commits its revoke
    first, so the workspace and then the session are read again, and held, before a grant
    is made: a grant made after the revoke would outlive it, and one made while they are
    held is seen by the revoke that waits for them (READ COMMITTED reads again at each
    statement).

    The order is the one of the code that changes them: the workspace row before the
    account's (the admin's block, the vault key, erasing), the account's before its
    sessions (every change in the settings). Another order would wait for each other."""
    tenant = await session.get_one(
        Tenant, user.tenant_id, with_for_update={"read": True}, populate_existing=True
    )
    if not tenant.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not_authenticated")
    if connector.MODULE not in tenant.modules:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "connector_module_disabled")


async def _session_still_open(session: SystemSession, user: CurrentUser) -> None:
    """See _workspace_still_open; taken after the account's row."""
    alive = await session.scalar(
        select(UserSession.id)
        .where(UserSession.id == user.session_id, UserSession.expires_at > func.now())
        .with_for_update(read=True)
    )
    if alive is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not_authenticated")


def _notice(language: str, connect: connector_oauth.ConnectRequest, tenant: Tenant, email: str):
    notice = connector_consent.notice(language)
    values = {
        "app": connector_oauth.APP_NAME,
        "host": connect.host,
        "workspace": tenant.name,
        "email": email,
    }
    return notice, connector_consent.filled(notice.text, values)


@router.post("")
async def consent(
    body: ConsentIn,
    request: Request,
    settings: Annotated[Settings, Depends(enabled)],
    user: Annotated[CurrentUser, Depends(current_user)],
    session: SystemSession,
) -> ConsentOut:
    connect = _verified(settings, request, body.request)
    tenant = await _workspace(session, user)
    notice, text = _notice(body.language, connect, tenant, user.email)
    return ConsentOut(
        app=connector_oauth.APP_NAME,
        host=connect.host,
        workspace=tenant.name,
        email=user.email,
        scopes=connect.scopes,
        notice=NoticeOut(
            version=notice.version, language=body.language, hash=notice.hash, text=text
        ),
    )


def grant_letter(to: str, scope: str) -> Mail:
    """The letter after a connection: a warning in case it was not her, and what the short
    screen no longer says (decisions → «Короткий экран подключения»)."""
    edits = connector.WRITE_SCOPE in scope.split()
    rights_ru = "чтение и правки" if edits else "только чтение"
    rights_en = "read and edit" if edits else "read only"
    edits_ru = (
        "Не выбирайте в Claude «Always allow» («Разрешать всегда») для правок: "
        "он может ошибиться клиентом или датой.\n"
        if edits
        else ""
    )
    edits_en = (
        "Don't choose “Always allow” for edits in Claude: it may pick the wrong client or date.\n"
        if edits
        else ""
    )
    return Mail(
        to=to,
        subject="VisaCRM: Claude подключён к вашему кабинету",
        text=(
            f"К вашему кабинету VisaCRM подключён Claude ({rights_ru}).\n"
            "Если это сделали не вы, сразу смените пароль в «Настройках» VisaCRM. "
            "Тогда доступ Claude закроется вместе с другими входами в аккаунт.\n\n"
            "Доступ действует не дольше 90 дней. Что Claude получает из кабинета, а что нет, "
            "написано в разделе «Подключённые приложения» договора с VisaCRM "
            f"(перечень данных версии {connector.DATASET_VERSION}).\n"
            "Заметки уходят в Claude как написаны. Скрывается только то, что похоже на номер "
            "документа, телефон или почту. Не держите в заметках сведения о здоровье, "
            "судимости, национальности, религии, политических взглядах, интимной жизни и "
            "ориентации клиента.\n"
            f"{edits_ru}"
            "Для работы с клиентами выключите в Claude память. То, что Claude уже получил, "
            "остаётся в ваших чатах, и удалить это можно только в самом Claude.\n\n"
            f"Claude was connected to your VisaCRM workspace ({rights_en}).\n"
            "If it wasn't you, change your password in VisaCRM Settings right away. "
            "That ends Claude's access along with your other sign-ins.\n\n"
            "The access lasts 90 days at most. What Claude gets from the workspace and what "
            "it doesn't is in the “Connected apps” section of your agreement with VisaCRM "
            f"(data list version {connector.DATASET_VERSION}).\n"
            "Notes go to Claude as written. Only what looks like a document number, a phone or "
            "an email is hidden. Do not keep a client's health, criminal record, ethnicity, "
            "religion, political views, sex life or orientation in notes.\n"
            f"{edits_en}"
            "Turn Claude's memory off for client work. What Claude has already received stays "
            "in your chats, and it can only be deleted in Claude itself.\n"
        ),
    )


@router.post("/allow")
async def allow(
    body: AllowIn,
    request: Request,
    settings: Annotated[Settings, Depends(enabled)],
    user: Annotated[CurrentUser, Depends(current_user)],
    session: SystemSession,
) -> RedirectOut:
    connect = _verified(settings, request, body.request)
    tenant = await _workspace(session, user)
    notice = connector_consent.notice(body.language)
    if body.version != notice.version or body.hash != notice.hash:
        raise HTTPException(status.HTTP_409_CONFLICT, "connector_consent_changed")
    if body.scope not in connect.scopes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "connector_request_invalid")

    await _workspace_still_open(session, user)
    owner = await session.get_one(User, user.id, with_for_update=True, populate_existing=True)
    await _session_still_open(session, user)
    now = datetime.now(UTC)
    given = await session.scalar(
        select(func.count())
        .select_from(AuditEvent)
        .where(
            AuditEvent.actor_id == user.id,
            AuditEvent.action == AuditAction.CONNECTOR_GRANTED.value,
            AuditEvent.occurred_at > now - timedelta(hours=1),
        )
    )
    if (given or 0) >= GRANTS_PER_HOUR:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "connector_too_many")
    await refuse_if_locked(session, owner)
    if owner.totp_secret_encrypted is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "connector_two_factor_required")
    step = (
        None
        if looks_like_recovery_code(body.code)
        else verify_totp(
            unseal_secret(owner.id, owner.totp_secret_encrypted), body.code, owner.totp_last_step
        )
    )
    if step is None:
        await reject_wrong_secret(session, owner, "connector_code", "invalid_code")
    owner.totp_last_step = step

    grant, code = await connector.start_grant(
        session,
        user=owner,
        client_id=connect.client_id,
        redirect_uri=connect.redirect_uri,
        resource=connect.resource,
        scope=body.scope,
        consent=Consent(version=notice.version, language=body.language, text_hash=notice.hash),
        code_challenge=connect.code_challenge,
        now=now,
    )
    record(
        session,
        AuditAction.CONNECTOR_GRANTED,
        actor=user,
        tenant_id=tenant.id,
        target_type="connector_grant",
        target_id=grant.id,
        details={
            "scope": body.scope,
            "consent_version": notice.version,
            "consent_language": body.language,
            "consent_hash": notice.hash,
            "dataset_version": connector.DATASET_VERSION,
            "client_host": urlsplit(connect.client_id).hostname,
            "redirect_host": connect.host,
        },
    )
    await session.commit()
    try:
        await send_mail(grant_letter(user.email, body.scope))
    except (MailNotConfigured, MailFailed) as error:
        # The grant stands; the letter is a second warning, not the consent.
        logger.warning("Claude connection notice not sent: %s", type(error).__name__)
    return RedirectOut(
        redirect=connector_oauth.back_to_client(
            connect.redirect_uri, site(settings, request), code=code, state=connect.state
        )
    )


@router.post("/deny")
async def deny(
    body: RequestIn,
    request: Request,
    settings: Annotated[Settings, Depends(enabled)],
    user: Annotated[CurrentUser, Depends(current_user)],
) -> RedirectOut:
    """Back to Claude without access, from «Отказать» and from every refusal screen, so
    Claude stops waiting."""
    connect = _verified(settings, request, body.request)
    return RedirectOut(
        redirect=connector_oauth.back_to_client(
            connect.redirect_uri,
            site(settings, request),
            error="access_denied",
            state=connect.state,
        )
    )
