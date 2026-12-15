"""Who may ask for a grant, and the request carried from Claude to the consent screen
(backlog 3.20.2; docs/decisions/claude-connector.md → «Claude представляется документом
CIMD, регистрации приложений нет (РА-10)»).

Claude names itself with a client id that is the address of its Client ID Metadata
Document. Only an https address on one of Claude's own hosts is taken, and the code goes
back only to an address on the list of Claude's callbacks (CONNECTOR_REDIRECT_URIS): those
two lists are the whole trust in the app, so the document itself is not fetched and no app
is registered. Claude Code (callbacks on localhost) is not on the list.

Between Claude's /oauth/authorize and her «Разрешить» the request travels through the
login as a signed string in the address of the consent screen: the app, the callback,
Claude's state, the PKCE challenge, the rights offered and the resource, for ten minutes.
Nothing of it is kept on the server until she allows.
"""

import base64
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

from app.core.config import Settings
from app.core.connector import READ_SCOPE, SCOPES, WRITE_SCOPE

URL_LENGTH = 2048
STATE_LENGTH = 1024
REQUEST_TTL_SECONDS = 600
# RFC 7636 §4.2: base64url of a SHA-256 is 43 characters.
CODE_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
# What a state may hold: printable ASCII (RFC 6749 appendix A.5, VSCHAR).
STATE = re.compile(r"[\x20-\x7e]+")
APP_NAME = "Claude"


class RequestInvalid(Exception):
    """A signed request that is forged, stale or names an app no longer allowed."""


@dataclass(frozen=True)
class ConnectRequest:
    client_id: str
    redirect_uri: str
    state: str
    code_challenge: str
    scope: str  # the widest rights she may give: one of connector.SCOPES
    resource: str
    expires_at: int  # unix seconds

    @property
    def scopes(self) -> list[str]:
        """The choices of the consent screen, narrowest first."""
        return list(SCOPES) if self.scope == SCOPES[1] else [SCOPES[0]]

    @property
    def host(self) -> str:
        """Where the code goes back to: shown on the screen, kept with the grant's event."""
        return urlsplit(self.redirect_uri).hostname or ""


def site_url(settings: Settings, request_base: str) -> str:
    """The site's public address: the OAuth issuer and the start of the resource. Outside a
    developer's machine only from the settings, never from the request's Host, which
    anybody can write."""
    if settings.public_url:
        return settings.public_url
    if settings.railway_public_domain:
        return f"https://{settings.railway_public_domain.strip().rstrip('/')}"
    if settings.development:
        return request_base.rstrip("/")
    raise LookupError("PUBLIC_URL is not set")


# An https address in lower case with a path of printable ASCII and nothing after it: no
# spaces or control characters (urlsplit drops TAB and new lines), no query or fragment,
# not even empty ones.
CLIENT_ID = re.compile(r"https://[a-z0-9.-]+/[!$&'()*+,\-./0-9:;=@A-Z_a-z~%]+")


def client_allowed(settings: Settings, client_id: str) -> bool:
    """An https address on one of Claude's hosts, with a path and nothing else."""
    if len(client_id) > URL_LENGTH or not CLIENT_ID.fullmatch(client_id):
        return False
    if ".." in client_id.split("/"):
        return False
    try:
        parts = urlsplit(client_id)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and (parts.hostname or "") in settings.connector_hosts
        and parts.netloc.lower() == parts.hostname
        and port is None
        and parts.path not in ("", "/")
        and not parts.query
        and not parts.fragment
        and "\\" not in client_id
    )


def redirect_allowed(settings: Settings, redirect_uri: str) -> bool:
    """Exactly one of Claude's callbacks (RFC 9700 §4.1.3: no pattern, no prefix)."""
    return redirect_uri in settings.connector_redirects


def offered_scope(requested: str | None) -> str | None:
    """The widest rights for what Claude asked: None for anything it may not ask."""
    words = set((requested or f"{READ_SCOPE} {WRITE_SCOPE}").split())
    if not words or not words <= {READ_SCOPE, WRITE_SCOPE}:
        return None
    return SCOPES[1] if WRITE_SCOPE in words else SCOPES[0]


def _key(settings: Settings) -> bytes:
    """The signing key, derived from SECRET_KEY for this one use."""
    purpose = b"visacrm connector request v1"
    return hmac.new(settings.secret_key.encode(), purpose, hashlib.sha256).digest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(settings: Settings, request: ConnectRequest) -> str:
    payload = json.dumps(
        {
            "c": request.client_id,
            "r": request.redirect_uri,
            "s": request.state,
            "p": request.code_challenge,
            "sc": request.scope,
            "res": request.resource,
            "exp": request.expires_at,
        },
        separators=(",", ":"),
    ).encode()
    signature = hmac.new(_key(settings), payload, hashlib.sha256).digest()
    return f"{_b64(payload)}.{_b64(signature)}"


def new_request(
    settings: Settings,
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    scope: str,
    resource: str,
) -> str:
    return sign(
        settings,
        ConnectRequest(
            client_id=client_id,
            redirect_uri=redirect_uri,
            state=state,
            code_challenge=code_challenge,
            scope=scope,
            resource=resource,
            expires_at=int(time.time()) + REQUEST_TTL_SECONDS,
        ),
    )


def verify(settings: Settings, signed: str, *, resource: str) -> ConnectRequest:
    """The request as Claude made it, or RequestInvalid. The app and the callback are
    checked again: the lists may have changed since."""
    if len(signed) > 4 * URL_LENGTH or signed.count(".") != 1:
        raise RequestInvalid
    body, signature = signed.split(".")
    try:
        payload = _unb64(body)
        given = _unb64(signature)
    except ValueError as error:
        raise RequestInvalid from error
    expected = hmac.new(_key(settings), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, given):
        raise RequestInvalid
    try:
        data = json.loads(payload)
    except (ValueError, RecursionError) as error:
        raise RequestInvalid from error
    # Only this site signs, so a request of another shape is a bug or a leaked key: refused
    # all the same, never a server error.
    texts = ("c", "r", "s", "p", "sc", "res")
    if (
        not isinstance(data, dict)
        or not all(isinstance(data.get(name), str) for name in texts)
        or type(data.get("exp")) is not int
    ):
        raise RequestInvalid
    request = ConnectRequest(
        client_id=data["c"],
        redirect_uri=data["r"],
        state=data["s"],
        code_challenge=data["p"],
        scope=data["sc"],
        resource=data["res"],
        expires_at=data["exp"],
    )
    if (
        request.expires_at < time.time()
        or request.resource != resource
        or request.scope not in SCOPES
        or not client_allowed(settings, request.client_id)
        or not redirect_allowed(settings, request.redirect_uri)
    ):
        raise RequestInvalid
    return request


def back_to_client(redirect_uri: str, issuer: str, **values: str | None) -> str:
    """The callback with the answer (RFC 6749 §4.1.2) and the issuer (RFC 9207)."""
    query = urlencode({**{k: v for k, v in values.items() if v is not None}, "iss": issuer})
    return f"{redirect_uri}{'&' if '?' in redirect_uri else '?'}{query}"
