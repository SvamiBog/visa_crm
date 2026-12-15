"""The access a specialist gives her own Claude to her workspace (backlog 3.20.1, EP-49a;
docs/decisions/claude-connector.md → «Токен только на `/mcp`»).

A grant (app/models/connector.py) is made when she allows it on the consent screen; its
one-time code becomes an hour's access token and a refresh token, and each refresh gives a
new pair and spends the old refresh token. Every token is random and opaque, given out once
and kept only as its SHA-256; no JWT. A grant lives 90 days from the connection however
often it is refreshed, and dies at once:

- wherever her login sessions die (app/core/sign_ins.py → end_sign_ins): a new password,
  e-mail or two-factor login, a lockout, the admin's block or temporary password, the
  command-line resets;
- when the admin turns the `ai_connector` module off;
- when a spent code or refresh token is shown again: someone else may hold a copy.

A grant is also no longer honoured once the text she agreed to (CONSENT_VERSION) or the
data the tools give out (DATASET_VERSION) has a new version, the account must change its
password, loses its two-factor login or its role, or the workspace is blocked: every
token is checked against all of it on every use (`_usable`).

All of it runs in the system scope: Claude's calls come with a token and no session. A
ConnectorError may follow a revoke made on the way (a spent token shown again): the caller
commits before it answers with the error, or the revoke is lost.
"""

import base64
import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import Select, any_, delete, func, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record
from app.models import (
    AuditAction,
    ConnectorGrant,
    ConnectorToken,
    Tenant,
    TokenKind,
    User,
    UserRole,
)

if TYPE_CHECKING:
    from app.api.deps import CurrentUser

MODULE = "ai_connector"
READ_SCOPE = "crm.read"
WRITE_SCOPE = "crm.write"
# What a grant may hold: reading, or reading and the routine edits (backlog 3.20.7).
SCOPES = (READ_SCOPE, f"{READ_SCOPE} {WRITE_SCOPE}")
# The version of the consent screen's text (app/core/notices/): a new one ends every grant
# made under the old, and she connects again (decisions → «Токен только на `/mcp`»).
CONSENT_VERSION = 1
# The version of the list of fields the tools give out (decisions → «Набор данных первого
# выпуска»): a wider list is a new version, and the old grants stop.
DATASET_VERSION = 1

CODE_TTL = timedelta(seconds=60)
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=30)
GRANT_TTL = timedelta(days=90)
# At most this many refreshes of one grant in the window (decisions → «Токен только на
# `/mcp`»: limits are counted in the database, not by address).
REFRESHES_PER_WINDOW = 30
REFRESH_WINDOW = timedelta(hours=1)
# last_used_at is written at most this often: not one UPDATE per call.
LAST_USED_STEP = timedelta(minutes=1)
# RFC 7636: the code verifier is 43–128 of these.
CODE_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")


class ConnectorError(Exception):
    """An OAuth error the token endpoint answers with (RFC 6749 §5.2): the code only."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Consent:
    """What she agreed to on the consent screen: the text and her three confirmations."""

    version: int
    language: str
    text_hash: str
    team_plan: bool
    country: bool
    clients_informed: bool


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int  # seconds the access token lives
    scope: str


@dataclass(frozen=True)
class Principal:
    """Who calls /mcp: the specialist, through the grant her Claude holds."""

    grant_id: uuid.UUID
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    email: str
    scope: str
    client_id: str

    @property
    def can_write(self) -> bool:
        return WRITE_SCOPE in self.scope.split()


def _new_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def pkce_matches(verifier: str, challenge: str) -> bool:
    """RFC 7636 S256: the challenge is base64url(SHA-256(verifier)) without padding."""
    if not CODE_VERIFIER.fullmatch(verifier):
        return False
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return secrets.compare_digest(expected, challenge)


def _usable(now: datetime) -> list:
    """The conditions under which a grant's token is honoured, for a query that joins the
    grant, its account and the workspace."""
    return [
        ConnectorGrant.expires_at > now,
        ConnectorGrant.consent_version == CONSENT_VERSION,
        ConnectorGrant.dataset_version == DATASET_VERSION,
        User.is_active,
        User.must_change_password.is_(False),
        User.role == UserRole.SPECIALIST,
        User.totp_enabled_at.is_not(None),
        Tenant.is_active,
        literal(MODULE) == any_(Tenant.modules),
    ]


def _token_query(kind: TokenKind, token: str) -> Select:
    return (
        select(ConnectorToken, ConnectorGrant, User)
        .join(
            ConnectorGrant,
            (ConnectorGrant.id == ConnectorToken.grant_id)
            & (ConnectorGrant.tenant_id == ConnectorToken.tenant_id),
        )
        .join(User, User.id == ConnectorGrant.user_id)
        .join(Tenant, Tenant.id == ConnectorGrant.tenant_id)
        .where(ConnectorToken.kind == kind, ConnectorToken.token_hash == token_hash(token))
    )


async def start_grant(
    session: AsyncSession,
    *,
    user: User,
    client_id: str,
    redirect_uri: str,
    resource: str,
    scope: str,
    consent: Consent,
    code_challenge: str,
    now: datetime,
) -> tuple[ConnectorGrant, str]:
    """The grant she allowed and its one-time code for Claude. The caller has checked the
    account, the app, the PKCE challenge and the three confirmations."""
    if scope not in SCOPES:
        raise ValueError("unknown scope")
    if not (consent.team_plan and consent.country and consent.clients_informed):
        raise ValueError("all three confirmations are required")
    assert user.tenant_id is not None
    await drop_dead_grants(session, user_id=user.id, now=now)
    grant = ConnectorGrant(
        id=uuid.uuid4(),
        tenant_id=user.tenant_id,
        user_id=user.id,
        client_id=client_id,
        redirect_uri=redirect_uri,
        resource=resource,
        scope=scope,
        consent_version=consent.version,
        consent_language=consent.language,
        consent_hash=consent.text_hash,
        dataset_version=DATASET_VERSION,
        team_plan_confirmed=consent.team_plan,
        country_confirmed=consent.country,
        clients_informed=consent.clients_informed,
        created_at=now,
        expires_at=now + GRANT_TTL,
    )
    code, code_hash = _new_token()
    session.add(grant)
    await session.flush()
    session.add(
        ConnectorToken(
            tenant_id=grant.tenant_id,
            grant_id=grant.id,
            kind=TokenKind.CODE,
            token_hash=code_hash,
            code_challenge=code_challenge,
            expires_at=now + CODE_TTL,
            created_at=now,
        )
    )
    return grant, code


async def drop_dead_grants(session: AsyncSession, *, user_id: uuid.UUID, now: datetime) -> None:
    """Take away an account's grants that can never be honoured again, each in the log
    with why: a code Claude never came for, the 90 days over, or an old text or data set.
    Runs at her login and when she connects again, as expired login sessions go."""
    never_used = ConnectorGrant.activated_at.is_(None) & (
        ConnectorGrant.created_at < now - CODE_TTL
    )
    rows = await session.execute(
        select(
            ConnectorGrant.id,
            ConnectorGrant.expires_at,
            ConnectorGrant.consent_version,
            ConnectorGrant.dataset_version,
        ).where(
            ConnectorGrant.user_id == user_id,
            or_(
                never_used,
                ConnectorGrant.expires_at <= now,
                ConnectorGrant.consent_version != CONSENT_VERSION,
                ConnectorGrant.dataset_version != DATASET_VERSION,
            ),
        )
    )
    dead: dict[str, list[uuid.UUID]] = {}
    for grant_id, expires_at, consent_version, dataset_version in rows:
        if expires_at <= now:
            reason = "expired"
        elif consent_version != CONSENT_VERSION or dataset_version != DATASET_VERSION:
            reason = "outdated"
        else:
            reason = "code_not_used"
        dead.setdefault(reason, []).append(grant_id)
    for reason, grant_ids in dead.items():
        await revoke_grants(session, reason=reason, actor=None, grant_ids=grant_ids)


def _issue(session: AsyncSession, grant: ConnectorGrant, now: datetime) -> TokenPair:
    access, access_hash = _new_token()
    refresh, refresh_hash = _new_token()
    access_until = min(now + ACCESS_TTL, grant.expires_at)
    for kind, digest, until in (
        (TokenKind.ACCESS, access_hash, access_until),
        (TokenKind.REFRESH, refresh_hash, min(now + REFRESH_TTL, grant.expires_at)),
    ):
        session.add(
            ConnectorToken(
                tenant_id=grant.tenant_id,
                grant_id=grant.id,
                kind=kind,
                token_hash=digest,
                expires_at=until,
                created_at=now,
            )
        )
    return TokenPair(
        access_token=access,
        refresh_token=refresh,
        expires_in=max(int((access_until - now).total_seconds()), 0),
        scope=grant.scope,
    )


async def _spend(
    session: AsyncSession, kind: TokenKind, token: str
) -> tuple[ConnectorToken, ConnectorGrant] | None:
    """A code or refresh token with its grant, both locked, the grant first. A revoke
    deletes the grant and then, by the cascade, its tokens: taking the token first would
    let the two wait for each other (40P01). The token is read again after the grant's
    lock, so a second use of it that waited behind the first sees it spent."""
    digest = token_hash(token)
    grant_id = await session.scalar(
        select(ConnectorToken.grant_id).where(
            ConnectorToken.kind == kind, ConnectorToken.token_hash == digest
        )
    )
    if grant_id is None:
        return None
    # FOR NO KEY UPDATE: a revoke's DELETE and another spend wait, the new tokens'
    # foreign-key checks (FOR KEY SHARE) do not.
    grant = await session.scalar(
        select(ConnectorGrant)
        .where(ConnectorGrant.id == grant_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if grant is None:
        return None
    found = await session.scalar(
        select(ConnectorToken)
        .where(ConnectorToken.kind == kind, ConnectorToken.token_hash == digest)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if found is None:
        return None
    return found, grant


async def _still_usable(session: AsyncSession, grant: ConnectorGrant, now: datetime) -> bool:
    found = await session.scalar(
        select(ConnectorGrant.id)
        .join(User, User.id == ConnectorGrant.user_id)
        .join(Tenant, Tenant.id == ConnectorGrant.tenant_id)
        .where(ConnectorGrant.id == grant.id, *_usable(now))
    )
    return found is not None


async def exchange_code(
    session: AsyncSession,
    *,
    code: str,
    client_id: str,
    redirect_uri: str,
    code_verifier: str,
    resource: str | None,
    now: datetime,
) -> TokenPair:
    """The code for the first pair of tokens (RFC 6749 §4.1.3, RFC 7636 §4.6). A code
    shown a second time ends its grant (OAuth 2.1 §4.1.2): commit after the error too."""
    spent = await _spend(session, TokenKind.CODE, code)
    if spent is None:
        raise ConnectorError("invalid_grant")
    token, grant = spent
    if token.used_at is not None:
        await revoke_grants(session, reason="code_reused", actor=None, grant_ids=[grant.id])
        raise ConnectorError("invalid_grant")
    if (
        token.expires_at <= now
        or grant.client_id != client_id
        or grant.redirect_uri != redirect_uri
        or (resource is not None and resource != grant.resource)
        or token.code_challenge is None
        or not pkce_matches(code_verifier, token.code_challenge)
        or not await _still_usable(session, grant, now)
    ):
        raise ConnectorError("invalid_grant")
    token.used_at = now
    grant.activated_at = now
    return _issue(session, grant, now)


async def refresh_tokens(
    session: AsyncSession,
    *,
    refresh_token: str,
    client_id: str,
    resource: str | None,
    now: datetime,
    scope: str | None = None,
) -> TokenPair:
    """A new pair for a refresh token, which is spent (RFC 6749 §6, OAuth 2.1 §4.3.1).
    A spent one shown again ends the grant: either Claude or someone with a copy used it.
    Commit after that error too, or the grant survives."""
    spent = await _spend(session, TokenKind.REFRESH, refresh_token)
    if spent is None:
        raise ConnectorError("invalid_grant")
    token, grant = spent
    if token.used_at is not None:
        await revoke_grants(session, reason="refresh_reused", actor=None, grant_ids=[grant.id])
        raise ConnectorError("invalid_grant")
    if (
        token.expires_at <= now
        or grant.client_id != client_id
        or (resource is not None and resource != grant.resource)
        or not await _still_usable(session, grant, now)
    ):
        raise ConnectorError("invalid_grant")
    if scope is not None and not set(scope.split()) <= set(grant.scope.split()):
        raise ConnectorError("invalid_scope")  # RFC 6749 §6: no wider than granted
    # Claude refreshes about once an hour; many more is someone else with the token, or a
    # loop. The token stays unspent: the next try after the hour goes through.
    recent = await session.scalar(
        select(func.count())
        .select_from(ConnectorToken)
        .where(
            ConnectorToken.grant_id == grant.id,
            ConnectorToken.kind == TokenKind.REFRESH,
            ConnectorToken.created_at > now - REFRESH_WINDOW,
        )
    )
    if (recent or 0) >= REFRESHES_PER_WINDOW:
        raise ConnectorError("slow_down")
    token.used_at = now
    # Spent and expired tokens of the grant are no longer needed, except the spent refresh
    # tokens still in date: they are how a stolen copy is noticed.
    await session.execute(
        delete(ConnectorToken).where(
            ConnectorToken.grant_id == grant.id, ConnectorToken.expires_at <= now
        )
    )
    return _issue(session, grant, now)


async def authenticate(
    session: AsyncSession, access_token: str, *, resource: str, now: datetime
) -> Principal | None:
    """The specialist an access token stands for, or None: unknown, expired, for another
    resource, or its grant no longer honoured (`_usable`)."""
    row = (
        await session.execute(
            _token_query(TokenKind.ACCESS, access_token).where(
                ConnectorToken.expires_at > now,
                ConnectorGrant.resource == resource,
                *_usable(now),
            )
        )
    ).first()
    if row is None:
        return None
    _, grant, user = row
    if grant.last_used_at is None or grant.last_used_at <= now - LAST_USED_STEP:
        await session.execute(
            update(ConnectorGrant).where(ConnectorGrant.id == grant.id).values(last_used_at=now)
        )
    assert grant.tenant_id is not None
    return Principal(
        grant_id=grant.id,
        user_id=user.id,
        tenant_id=grant.tenant_id,
        email=user.email,
        scope=grant.scope,
        client_id=grant.client_id,
    )


async def revoke_token(session: AsyncSession, token: str, *, client_id: str) -> None:
    """RFC 7009: the app gives up its access or refresh token, and with it the grant. An
    unknown token, or one of another app, changes nothing and is not told apart."""
    for kind in (TokenKind.REFRESH, TokenKind.ACCESS):
        row = (await session.execute(_token_query(kind, token))).first()
        if row is not None:
            _, grant, _ = row
            if grant.client_id == client_id:
                await revoke_grants(session, reason="by_app", actor=None, grant_ids=[grant.id])
            return


async def revoke_grants(
    session: AsyncSession,
    *,
    reason: str,
    actor: "User | CurrentUser | None",
    grant_ids: list[uuid.UUID] | None = None,
    user_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
    everyone: bool = False,
) -> int:
    """End grants with their tokens, each in the workspace's audit log with the reason.
    Exactly one of grant_ids, user_id, tenant_id or everyone names which."""
    named = [grant_ids is not None, user_id is not None, tenant_id is not None, everyone]
    if sum(named) != 1:
        raise ValueError("name the grants one way")
    statement = delete(ConnectorGrant)
    if grant_ids is not None:
        statement = statement.where(ConnectorGrant.id.in_(grant_ids))
    elif user_id is not None:
        statement = statement.where(ConnectorGrant.user_id == user_id)
    elif tenant_id is not None:
        statement = statement.where(ConnectorGrant.tenant_id == tenant_id)
    ended = (
        await session.execute(statement.returning(ConnectorGrant.id, ConnectorGrant.tenant_id))
    ).all()
    for grant_id, grant_tenant in ended:
        record(
            session,
            AuditAction.CONNECTOR_REVOKED,
            actor=actor,
            tenant_id=grant_tenant,
            target_type="connector_grant",
            target_id=grant_id,
            details={"reason": reason},
        )
    return len(ended)
