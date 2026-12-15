"""OAuth for the specialist's own Claude (backlog 3.20.2, EP-49a; docs/decisions/
claude-connector.md → «Токен только на `/mcp`»).

Outside /api, where Claude looks for them:

- /.well-known/oauth-protected-resource[/mcp] — the resource's metadata (RFC 9728): /mcp
  and the authorization server that guards it;
- /.well-known/oauth-authorization-server — the server's metadata (RFC 8414). It says
  that a client id may be a metadata document (CIMD) and that the client has no secret,
  which is how Claude knows not to register (RFC 7591 is not served);
- /oauth/authorize — checks Claude's request and sends the browser to the consent screen
  /connect with the request signed (app/core/connector_oauth.py); errors go back to Claude
  only when its app and callback are on the lists, otherwise to the consent screen;
- /oauth/token — a code or a refresh token for a new pair (RFC 6749 §4.1.3, §6), a form
  body and nothing else, errors as RFC 6749 §5.2;
- /oauth/revoke — the app gives up a token and with it the grant (RFC 7009).

All of it answers 404 unless MCP_SERVER is on (app/core/config.py), checked on every request
so the switch needs no restart of the routes.
"""

import logging
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.api.deps import SystemSession
from app.core import connector, connector_oauth
from app.core.config import Settings, get_settings
from app.core.connector import READ_SCOPE, WRITE_SCOPE, ConnectorError

logger = logging.getLogger(__name__)

router = APIRouter(include_in_schema=False)

# The form fields a token or revoke request may carry: a request with any other field
# repeated, or with too many, is refused (RFC 6749 §3.2: parameters must not repeat).
MAX_FORM_FIELDS = 12
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def enabled() -> Settings:
    settings = get_settings()
    if not settings.mcp_server_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return settings


Enabled = Annotated[Settings, Depends(enabled)]


def site(settings: Settings, request: Request) -> str:
    try:
        return connector_oauth.site_url(settings, str(request.base_url))
    except LookupError as error:
        # The issuer must be one exact address; without it nothing here can answer.
        logger.warning("The Claude connector is on but PUBLIC_URL is not set")
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error


def mcp_url(settings: Settings, request: Request) -> str:
    return site(settings, request) + "/mcp"


def resource_metadata(settings: Settings, request: Request) -> dict:
    base = site(settings, request)
    return {
        "resource": base + "/mcp",
        "authorization_servers": [base],
        "scopes_supported": [READ_SCOPE, WRITE_SCOPE],
        "bearer_methods_supported": ["header"],
        "resource_name": "VisaCRM",
    }


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
async def protected_resource(settings: Enabled, request: Request) -> JSONResponse:
    return JSONResponse(resource_metadata(settings, request))


@router.get("/.well-known/oauth-authorization-server")
async def authorization_server(settings: Enabled, request: Request) -> JSONResponse:
    base = site(settings, request)
    return JSONResponse(
        {
            "issuer": base,
            "authorization_endpoint": base + "/oauth/authorize",
            "token_endpoint": base + "/oauth/token",
            "revocation_endpoint": base + "/oauth/revoke",
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "revocation_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": [READ_SCOPE, WRITE_SCOPE],
            "client_id_metadata_document_supported": True,
            "authorization_response_iss_parameter_supported": True,
        }
    )


def _to_consent(error: str | None = None, request: str | None = None) -> RedirectResponse:
    target = f"/connect?request={request}" if request else f"/connect?error={error}"
    return RedirectResponse(target, status_code=status.HTTP_302_FOUND, headers=NO_STORE)


@router.get("/oauth/authorize")
async def authorize(settings: Enabled, request: Request) -> RedirectResponse:
    """Claude's request (RFC 6749 §4.1.1 with PKCE, RFC 7636, and the resource, RFC 8707).
    An unknown app or callback is never sent anything: the browser stays on the site."""
    pairs = request.query_params.multi_items()
    names = [name for name, _ in pairs]
    params = dict(pairs)
    client_id = params.get("client_id", "")
    redirect_uri = params.get("redirect_uri", "")
    if (
        len(names) != len(set(names))
        or not connector_oauth.client_allowed(settings, client_id)
        or not connector_oauth.redirect_allowed(settings, redirect_uri)
    ):
        return _to_consent(error="invalid_request")

    issuer = site(settings, request)
    state = params.get("state")
    if state is not None and (
        len(state) > connector_oauth.STATE_LENGTH or not connector_oauth.STATE.fullmatch(state)
    ):
        state = None

    def refuse(error: str) -> RedirectResponse:
        target = connector_oauth.back_to_client(redirect_uri, issuer, error=error, state=state)
        return RedirectResponse(target, status_code=status.HTTP_302_FOUND, headers=NO_STORE)

    if params.get("response_type") != "code":
        return refuse("unsupported_response_type")
    challenge = params.get("code_challenge", "")
    if (
        state is None
        or params.get("code_challenge_method") != "S256"
        or not connector_oauth.CODE_CHALLENGE.fullmatch(challenge)
    ):
        return refuse("invalid_request")
    resource = mcp_url(settings, request)
    if params.get("resource", resource) != resource:
        return refuse("invalid_target")
    scope = connector_oauth.offered_scope(params.get("scope"))
    if scope is None:
        return refuse("invalid_scope")
    signed = connector_oauth.new_request(
        settings,
        client_id=client_id,
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=challenge,
        scope=scope,
        resource=resource,
    )
    return _to_consent(request=signed)


def _oauth_error(code: str, http_status: int = status.HTTP_400_BAD_REQUEST) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=http_status, headers=NO_STORE)


async def _form(request: Request) -> dict[str, str] | None:
    """The body as an x-www-form-urlencoded form, or None: another type, a repeated or an
    empty-named field, or too many."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != (
        "application/x-www-form-urlencoded"
    ):
        return None
    try:
        text = (await request.body()).decode("utf-8")
        pairs = parse_qsl(
            text, keep_blank_values=True, strict_parsing=bool(text), max_num_fields=MAX_FORM_FIELDS
        )
    except (UnicodeDecodeError, ValueError):
        return None
    names = [name for name, _ in pairs]
    if len(names) != len(set(names)):
        return None
    return dict(pairs)


@router.post("/oauth/token")
async def token(settings: Enabled, request: Request, session: SystemSession) -> JSONResponse:
    form = await _form(request)
    if form is None:
        return _oauth_error("invalid_request")
    grant_type = form.get("grant_type")
    client_id = form.get("client_id", "")
    resource = form.get("resource")
    now = datetime.now(UTC)
    try:
        if grant_type == "authorization_code":
            needed = ("code", "redirect_uri", "code_verifier", "client_id")
            if not all(form.get(name) for name in needed):
                return _oauth_error("invalid_request")
            pair = await connector.exchange_code(
                session,
                code=form["code"],
                client_id=client_id,
                redirect_uri=form["redirect_uri"],
                code_verifier=form["code_verifier"],
                resource=resource,
                now=now,
            )
        elif grant_type == "refresh_token":
            if not (form.get("refresh_token") and client_id):
                return _oauth_error("invalid_request")
            pair = await connector.refresh_tokens(
                session,
                refresh_token=form["refresh_token"],
                client_id=client_id,
                resource=resource,
                scope=form.get("scope"),
                now=now,
            )
        else:
            return _oauth_error("unsupported_grant_type")
    except ConnectorError as error:
        # A spent code or refresh token shown again has just ended its grant: that
        # must stay, so the session is committed before the error is answered.
        await session.commit()
        if error.code == "slow_down":
            return _oauth_error("temporarily_unavailable", status.HTTP_429_TOO_MANY_REQUESTS)
        return _oauth_error(error.code)
    await session.commit()
    return JSONResponse(
        {
            "access_token": pair.access_token,
            "token_type": "Bearer",
            "expires_in": pair.expires_in,
            "refresh_token": pair.refresh_token,
            "scope": pair.scope,
        },
        headers=NO_STORE,
    )


@router.post("/oauth/revoke")
async def revoke(settings: Enabled, request: Request, session: SystemSession) -> Response:
    """RFC 7009 §2.2: 200 whether the token was known or not."""
    form = await _form(request)
    if form is None or not form.get("token"):
        return _oauth_error("invalid_request")
    await connector.revoke_token(session, form["token"], client_id=form.get("client_id", ""))
    await session.commit()
    return Response(status_code=status.HTTP_200_OK, headers=NO_STORE)
