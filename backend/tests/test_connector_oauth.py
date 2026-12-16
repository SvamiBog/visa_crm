"""Claude connects to a workspace (backlog 3.20.2, EP-49a): the metadata, /oauth/authorize,
the consent screen's API, the token and revoke endpoints and the door of /mcp, the whole
way in-process and without the network (docs/decisions/claude-connector.md).

Claude is played by the test: it asks with its client id and callback, the specialist signs
in and allows on the consent screen, and the code is swapped for tokens."""

import asyncio
import base64
import hashlib
import hmac
import json
from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.connector_consent import grant_letter
from app.core import connector, connector_consent, connector_oauth, mail
from app.core.config import InvalidSettings, get_settings
from app.core.connector import SCOPES
from tests.support.helpers import (
    CLOCK,
    NEW_PASSWORD,
    PASSWORD,
    MakeUser,
    lock_waiters,
    login,
)

CLIENT = "https://claude.ai/oauth/mcp-client-metadata"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
SITE = "http://testserver"
RESOURCE = f"{SITE}/mcp"
VERIFIER = "v" * 43 + "-verifier"
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
)
STATE = "claude-state-0123456789"
READ, READ_WRITE = SCOPES
LEGACY_HEADERS = {"Accept": "application/json, text/event-stream"}


async def with_connector(
    make_user: MakeUser, owner_engine: AsyncEngine, email: str = "anna@example.com", **kw
):
    """A workspace that has the connector module, its owner with two-factor login."""
    tenant_id = await make_user(email, **kw)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE tenants SET modules = array_append(modules, 'ai_connector') WHERE id = :t"
            ),
            {"t": tenant_id},
        )
    return tenant_id


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def query(location: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}


async def authorize(client: AsyncClient, **changes: str | None) -> Response:
    params = {
        "response_type": "code",
        "client_id": CLIENT,
        "redirect_uri": CALLBACK,
        "state": STATE,
        "code_challenge": CHALLENGE,
        "code_challenge_method": "S256",
        "scope": READ_WRITE,
        "resource": RESOURCE,
    }
    for name, value in changes.items():
        if value is None:
            params.pop(name, None)
        else:
            params[name] = value
    return await client.get("/oauth/authorize", params=params)


async def signed_request(client: AsyncClient, **changes: str | None) -> str:
    asked = await authorize(client, **changes)
    assert asked.status_code == 302, asked.text
    location = asked.headers["location"]
    assert location.startswith("/connect?request="), location
    return query(location)["request"]


async def allow(
    client: AsyncClient,
    request: str,
    *,
    scope: str = READ,
    language: str = "ru",
    code: str | None = None,
    **changes,
) -> Response:
    notice = connector_consent.notice(language)
    body = {
        "request": request,
        "language": language,
        "version": notice.version,
        "hash": notice.hash,
        "scope": scope,
        "code": code or CLOCK.next_code(),
        **changes,
    }
    return await client.post("/api/connector/consent/allow", json=body)


async def swap(client: AsyncClient, code: str, /, **changes: str) -> Response:
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": CALLBACK,
        "client_id": CLIENT,
        "code_verifier": VERIFIER,
        "resource": RESOURCE,
        **changes,
    }
    return await client.post("/oauth/token", data=form)


async def connected(client: AsyncClient, scope: str = READ) -> dict:
    """Signed in already: the consent and the first pair of tokens."""
    request = await signed_request(client)
    allowed = await allow(client, request, scope=scope)
    assert allowed.status_code == 200, allowed.text
    code = query(allowed.json()["redirect"])["code"]
    swapped = await swap(client, code)
    assert swapped.status_code == 200, swapped.text
    return swapped.json()


async def call_mcp(client: AsyncClient, token: str | None, body: dict, **headers: str) -> Response:
    sent = {**LEGACY_HEADERS, **headers}
    if token is not None:
        sent["Authorization"] = f"Bearer {token}"
    return await client.post("/mcp", content=json.dumps(body), headers=sent)


def initialize(version: str = "2025-06-18") -> dict:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "t"}},
    }


# --- How Claude finds the way in ---------------------------------------------------------


async def test_the_metadata_points_claude_to_the_sign_in_and_takes_a_client_document(
    client: AsyncClient,
):
    for path in (
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
    ):
        resource = (await client.get(path)).json()
        assert resource["resource"] == RESOURCE
        assert resource["authorization_servers"] == [SITE]
        assert resource["scopes_supported"] == ["crm.read", "crm.write"]
    server = (await client.get("/.well-known/oauth-authorization-server")).json()
    assert server["issuer"] == SITE
    assert server["authorization_endpoint"] == f"{SITE}/oauth/authorize"
    assert server["token_endpoint"] == f"{SITE}/oauth/token"
    assert server["revocation_endpoint"] == f"{SITE}/oauth/revoke"
    assert server["client_id_metadata_document_supported"] is True
    assert server["token_endpoint_auth_methods_supported"] == ["none"]
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["authorization_response_iss_parameter_supported"] is True
    assert "registration_endpoint" not in server  # no RFC 7591 registration


async def test_mcp_without_a_token_starts_the_sign_in(client: AsyncClient):
    refused = await call_mcp(client, None, initialize())
    assert refused.status_code == 401
    assert refused.headers["www-authenticate"] == (
        f'Bearer resource_metadata="{SITE}/.well-known/oauth-protected-resource/mcp", '
        'scope="crm.read crm.write"'
    )
    wrong = await call_mcp(client, "not-a-token", initialize())
    assert wrong.status_code == 401
    assert wrong.headers["www-authenticate"].endswith('error="invalid_token"')
    # Another scheme is no try at a Bearer token (RFC 6750 §3.1): no error named.
    basic = await call_mcp(client, None, initialize(), Authorization="Basic YW5uYTpwdw==")
    assert basic.status_code == 401
    assert basic.headers["www-authenticate"] == refused.headers["www-authenticate"]


async def test_with_the_flag_off_every_address_of_the_connector_is_not_found(
    client: AsyncClient, environment: Callable[..., None], make_user: MakeUser, owner_engine
):
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    request = await signed_request(client)
    environment(MCP_SERVER="false")
    for method, path in (
        ("GET", "/.well-known/oauth-protected-resource/mcp"),
        ("GET", "/.well-known/oauth-authorization-server"),
        ("GET", "/oauth/authorize"),
        ("POST", "/oauth/token"),
        ("POST", "/oauth/revoke"),
        ("POST", "/mcp"),
        ("GET", "/mcp"),
    ):
        assert (await client.request(method, path)).status_code == 404, path
    for path in ("", "/allow", "/deny"):
        answer = await client.post(f"/api/connector/consent{path}", json={"request": request})
        assert answer.status_code == 404, path


async def test_production_without_a_public_address_answers_nothing(
    client: AsyncClient, environment: Callable[..., None]
):
    """The issuer is never taken from the request's Host outside a developer's machine."""
    environment(
        ENV="staging",
        SECRET_KEY="x" * 40,
        PUBLIC_URL=None,
        RAILWAY_PUBLIC_DOMAIN=None,
        MCP_SERVER="true",
    )
    assert (await client.get("/.well-known/oauth-authorization-server")).status_code == 404
    environment(RAILWAY_PUBLIC_DOMAIN="visacrm-pr-1.up.railway.app")
    server = (await client.get("/.well-known/oauth-authorization-server")).json()
    assert server["issuer"] == "https://visacrm-pr-1.up.railway.app"


@pytest.mark.parametrize(
    ("env", "public_url", "starts"),
    [
        ("production", "http://visacrm.example", False),
        ("production", "HTTP://visacrm.example", False),
        ("production", "https://visacrm.example", True),
        ("staging", "http://localhost:8000", True),
    ],
)
def test_production_names_itself_only_over_https(
    environment: Callable[..., None], env: str, public_url: str, starts: bool
):
    """Claude would send its token to whatever the issuer says: in production only https."""
    environment(ENV=env, SECRET_KEY="x" * 40, PUBLIC_URL=public_url)
    if starts:
        assert get_settings().public_url == public_url
    else:
        with pytest.raises(InvalidSettings, match="PUBLIC_URL"):
            get_settings()


def test_the_access_log_keeps_no_query_of_the_connector_addresses():
    """A client that puts a code or a token in the address must not leave it in the logs."""
    import logging

    from app.main import create_app

    create_app()
    access = logging.getLogger("uvicorn.access")

    def logged(path: str) -> str:
        record = access.makeRecord(
            "uvicorn.access",
            logging.INFO,
            __file__,
            1,
            '%s - "%s %s HTTP/%s" %d',
            ("10.0.0.1:5000", "POST", path, "1.1", 200),
            None,
        )
        access.filter(record)
        return record.getMessage()

    assert "secret" not in logged("/oauth/token?code=secret&code_verifier=secret")
    assert "secret" not in logged("/mcp?access_token=secret")
    assert "secret" not in logged("/connect?request=secret")
    assert '"POST /oauth/token HTTP/1.1"' in logged("/oauth/token?code=secret")
    assert "page=2" in logged("/api/contacts?page=2")


@pytest.mark.parametrize(
    ("message", "rest"),
    [
        ('%s - "WebSocket %s" [accepted]', ()),
        ('%s - "WebSocket %s" 403', ()),
        ('%s - "WebSocket %s" %d', (404,)),
    ],
)
def test_a_websocket_knock_leaves_no_query_of_the_connector_addresses_either(
    message: str, rest: tuple
):
    """uvicorn logs a WebSocket upgrade on its own logger, not the access one: a token put
    in that address stays out of the logs too, and other addresses keep theirs."""
    import logging

    from app.main import create_app

    create_app()
    server = logging.getLogger("uvicorn.error")

    def logged(path: str) -> str:
        record = server.makeRecord(
            "uvicorn.error",
            logging.INFO,
            __file__,
            1,
            message,
            ("10.0.0.1:5000", path, *rest),
            None,
        )
        server.filter(record)
        return record.getMessage()

    assert "secret" not in logged("/mcp?access_token=secret")
    assert "secret" not in logged("/oauth/token?code=secret")
    assert '"WebSocket /mcp"' in logged("/mcp?access_token=secret")
    assert "page=2" in logged("/api/contacts?page=2")


# --- The whole way ----------------------------------------------------------------------


async def test_claude_connects_reads_refreshes_and_is_let_go(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await with_connector(make_user, owner_engine)
    request = await signed_request(client)

    # Not signed in yet: the page sends her to the login and comes back.
    assert (
        await client.post("/api/connector/consent", json={"request": request})
    ).status_code == 401
    await login(client, "anna@example.com")
    shown = await client.post("/api/connector/consent", json={"request": request, "language": "ru"})
    assert shown.status_code == 200, shown.text
    screen = shown.json()
    assert screen["app"] == "Claude"
    assert screen["host"] == "claude.ai"
    assert screen["email"] == "anna@example.com"
    assert screen["scopes"] == [READ, READ_WRITE]
    notice = connector_consent.notice("ru")
    assert screen["notice"]["version"] == connector.CONSENT_VERSION
    assert screen["notice"]["hash"] == notice.hash
    title = screen["notice"]["text"]["title"]
    assert "Claude (claude.ai)" in title and screen["workspace"] in title
    assert "anna@example.com" in screen["notice"]["text"]["lead"]
    shown_text = json.dumps(screen["notice"]["text"], ensure_ascii=False)
    assert not any("{" + name + "}" in shown_text for name in connector_consent.PLACEHOLDERS)
    english = await client.post(
        "/api/connector/consent", json={"request": request, "language": "en"}
    )
    assert english.json()["notice"]["text"]["scope"] == "What to allow"

    mail.OUTBOX.clear()
    allowed = await allow(client, request, scope=READ_WRITE)
    assert allowed.status_code == 200, allowed.text
    back = allowed.json()["redirect"]
    assert back.startswith(CALLBACK + "?")
    answer = query(back)
    assert answer["state"] == STATE
    assert answer["iss"] == SITE
    # She is told in a letter, in case it was not her.
    assert [m.to for m in mail.OUTBOX] == ["anna@example.com"]
    assert "Claude" in mail.OUTBOX[0].subject
    # What the short screen no longer says: where the list of data is, and the advice on
    # edits, memory and chats (decisions → «Короткий экран подключения»).
    letter = mail.OUTBOX[0].text
    for words in (
        "«Подключённые приложения»",
        "“Connected apps”",
        f"перечень данных версии {connector.DATASET_VERSION}",
        "Always allow",
        "памят",
        "Заметки уходят в Claude как написаны",
        "Notes go to Claude as written",
    ):
        assert words in letter, words

    async with owner_engine.connect() as conn:
        event = (
            await conn.execute(
                text(
                    "SELECT tenant_id, target_id, details FROM audit_events "
                    "WHERE action = 'auth.connector_granted'"
                )
            )
        ).one()
    assert event.tenant_id == tenant_id
    assert event.details == {
        "scope": READ_WRITE,
        "consent_version": notice.version,
        "consent_language": "ru",
        "consent_hash": notice.hash,
        # The grant row goes at a revoke: the log keeps which data set it was given for.
        "dataset_version": connector.DATASET_VERSION,
        "client_host": "claude.ai",
        "redirect_host": "claude.ai",
    }

    swapped = await swap(client, answer["code"])
    assert swapped.status_code == 200, swapped.text
    assert swapped.headers["cache-control"] == "no-store"
    tokens = swapped.json()
    assert tokens["token_type"] == "Bearer"
    assert tokens["scope"] == READ_WRITE
    assert 3500 <= tokens["expires_in"] <= 3600

    # The cookie is not what lets Claude in: only the token.
    client.cookies.clear()
    started = await call_mcp(client, tokens["access_token"], initialize("2025-06-18"))
    assert started.status_code == 200, started.text
    assert started.json()["result"]["protocolVersion"] == "2025-06-18"
    listed = await call_mcp(
        client, tokens["access_token"], {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
    )
    assert listed.json()["result"] == {"tools": []}

    refreshed = await client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": CLIENT,
            "resource": RESOURCE,
        },
    )
    assert refreshed.status_code == 200, refreshed.text
    new = refreshed.json()
    assert new["refresh_token"] != tokens["refresh_token"]

    revoked = await client.post(
        "/oauth/revoke", data={"token": new["refresh_token"], "client_id": CLIENT}
    )
    assert revoked.status_code == 200
    assert (await call_mcp(client, new["access_token"], initialize())).status_code == 401


async def test_the_rights_she_chose_are_the_rights_the_token_carries(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    assert (await connected(client, scope=READ))["scope"] == READ

    # Claude asked for reading only: «Чтение и правки» is not hers to give.
    request = await signed_request(client, scope="crm.read")
    screen = await client.post("/api/connector/consent", json={"request": request})
    assert screen.json()["scopes"] == [READ]
    refused = await allow(client, request, scope=READ_WRITE)
    assert refused.status_code == 400
    assert refused.json() == {"detail": "connector_request_invalid"}


async def test_deny_sends_claude_access_denied(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    request = await signed_request(client)
    denied = await client.post("/api/connector/consent/deny", json={"request": request})
    assert denied.status_code == 200
    answer = query(denied.json()["redirect"])
    assert answer == {"error": "access_denied", "state": STATE, "iss": SITE}
    async with owner_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM connector_grants")) == 0


# --- /oauth/authorize ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"client_id": "https://evil.example/oauth/mcp-client-metadata"},
        {"client_id": "http://claude.ai/oauth/mcp-client-metadata"},
        {"client_id": "https://claude.ai:8443/oauth/mcp-client-metadata"},
        {"client_id": "https://user@claude.ai/oauth/mcp-client-metadata"},
        {"client_id": "https://claude.ai/"},
        {"client_id": "https://claude.ai/oauth/x?y=1"},
        {"client_id": "https://claude.ai.evil.example/oauth/x"},
        {"client_id": "https://claude.a\ti/oauth/x"},
        {"client_id": "https://claude.ai/oauth/x\n"},
        {"client_id": "https://claude.ai/oauth/ x y"},
        {"client_id": "https://claude.ai/oauth/x?"},
        {"client_id": "https://claude.ai/oauth/x#"},
        {"client_id": "https://claude.ai/oauth/../x"},
        {"client_id": "https://CLAUDE.AI/oauth/x"},
        {"client_id": "https://claude.ai/oauth/кириллица"},
        {"client_id": None},
        {"redirect_uri": "https://evil.example/callback"},
        {"redirect_uri": "https://claude.ai/api/mcp/auth_callback/../../evil"},
        {"redirect_uri": "http://localhost:33418/callback"},
        {"redirect_uri": None},
    ],
)
async def test_an_unknown_app_or_callback_is_never_sent_anything(
    client: AsyncClient, changes: dict[str, str | None]
):
    asked = await authorize(client, **changes)
    assert asked.status_code == 302
    assert asked.headers["location"] == "/connect?error=invalid_request"


async def test_a_repeated_parameter_is_refused_on_the_site(client: AsyncClient):
    asked = await client.get(
        "/oauth/authorize",
        params=[("client_id", CLIENT), ("redirect_uri", CALLBACK), ("redirect_uri", CALLBACK)],
    )
    assert asked.headers["location"] == "/connect?error=invalid_request"


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"response_type": "token"}, "unsupported_response_type"),
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"code_challenge_method": None}, "invalid_request"),
        ({"code_challenge": None}, "invalid_request"),
        ({"code_challenge": "short"}, "invalid_request"),
        ({"state": None}, "invalid_request"),
        ({"resource": "https://other.example/mcp"}, "invalid_target"),
        ({"scope": "crm.read admin"}, "invalid_scope"),
    ],
)
async def test_other_errors_go_back_to_claude_with_its_state_and_our_issuer(
    client: AsyncClient, changes: dict[str, str | None], error: str
):
    asked = await authorize(client, **changes)
    assert asked.status_code == 302
    location = asked.headers["location"]
    assert location.startswith(CALLBACK + "?")
    answer = query(location)
    assert answer["error"] == error
    assert answer["iss"] == SITE
    assert answer.get("state") == (None if "state" in changes else STATE)


async def test_without_a_scope_or_resource_claude_gets_the_defaults(client: AsyncClient):
    asked = await authorize(client, scope=None, resource=None)
    assert asked.headers["location"].startswith("/connect?request=")


# --- Who may connect ----------------------------------------------------------------------


async def test_a_forged_or_stale_request_is_refused(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, monkeypatch
):
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    request = await signed_request(client)
    body, signature = request.split(".")
    data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    data["r"] = "https://evil.example/callback"
    forged = base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    for bad in (f"{forged}.{signature}", request[:-2] + "AA", "nonsense"):
        answer = await client.post("/api/connector/consent", json={"request": bad})
        assert answer.status_code == 400
        assert answer.json() == {"detail": "connector_request_invalid"}
        assert (await allow(client, bad)).status_code == 400
        assert (
            await client.post("/api/connector/consent/deny", json={"request": bad})
        ).status_code == 400

    # Signed with the site's own key yet not a request: refused, not a server error.
    for payload in (b"[]", b"{}", b'{"c": 1}', b"not json", b'{"exp": "soon"}'):
        signature = hmac.new(connector_oauth._key(get_settings()), payload, "sha256").digest()
        signed = f"{b64(payload)}.{b64(signature)}"
        answer = await client.post("/api/connector/consent", json={"request": signed})
        assert answer.json() == {"detail": "connector_request_invalid"}, payload

    import time

    later = time.time() + 601
    monkeypatch.setattr(time, "time", lambda: later)
    stale = await client.post("/api/connector/consent", json={"request": request})
    assert stale.json() == {"detail": "connector_request_invalid"}


@pytest.mark.parametrize(
    ("who", "refusal"),
    [
        ("admin", "connector_admin"),
        ("employee", "connector_employee"),
        ("no_module", "connector_module_disabled"),
        ("no_two_factor", "connector_two_factor_required"),
    ],
)
async def test_only_the_owner_with_two_factor_login_and_the_module_connects(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, who: str, refusal: str
):
    if who == "admin":
        await make_user("root@example.com", role="admin")
        email = "root@example.com"
    elif who == "employee":
        tenant = await with_connector(make_user, owner_engine)
        await make_user("olga@example.com", role="employee", tenant_id=tenant)
        email = "olga@example.com"
    elif who == "no_module":
        await make_user("anna@example.com")
        email = "anna@example.com"
    else:
        await with_connector(make_user, owner_engine, two_factor=False)
        email = "anna@example.com"
    await login(client, email)
    request = await signed_request(client)
    shown = await client.post("/api/connector/consent", json={"request": request})
    assert shown.status_code == 403
    assert shown.json() == {"detail": refusal}
    assert (await allow(client, request)).json() == {"detail": refusal}
    # «Вернуться в Claude» still tells Claude to stop waiting.
    denied = await client.post("/api/connector/consent/deny", json={"request": request})
    assert query(denied.json()["redirect"])["error"] == "access_denied"
    async with owner_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM connector_grants")) == 0


async def test_a_temporary_password_is_changed_before_the_consent(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_connector(make_user, owner_engine, must_change_password=True)
    await login(client, "anna@example.com")
    request = await signed_request(client)
    shown = await client.post("/api/connector/consent", json={"request": request})
    assert shown.status_code == 403
    assert shown.json() == {"detail": "password_change_required"}


async def test_no_grant_without_the_current_text_or_the_code(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    request = await signed_request(client)
    changed = await allow(client, request, hash="0" * 64)
    assert changed.status_code == 409
    assert changed.json() == {"detail": "connector_consent_changed"}
    for code in ("000000", "abcd-efgh-1234"):  # a wrong code, a recovery code
        wrong = await allow(client, request, code=code)
        assert wrong.status_code == 400
        assert wrong.json() == {"detail": "invalid_code"}
    async with owner_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM connector_grants")) == 0
        misses = await conn.scalar(
            text("SELECT failed_login_count FROM users WHERE email = 'anna@example.com'")
        )
    assert misses == 2  # counted with wrong logins: a stolen session cannot guess on


def test_the_letter_after_a_read_only_connection_says_nothing_of_edits():
    letter = grant_letter("anna@example.com", READ).text
    assert "только чтение" in letter and "read only" in letter
    assert "Always allow" not in letter
    assert (
        "Заметки уходят в Claude как написаны" in letter and "«Подключённые приложения»" in letter
    )


async def test_the_rights_and_the_code_are_all_she_gives_on_the_screen(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """The owner's choice of 15.12.2026 (decisions → «Короткий экран подключения»): no
    boxes to tick. The plan, the country and the clients' notice are terms of her agreement
    with VisaCRM, checked by the admin before the module is turned on; «Разрешить» with her
    code is the instruction, recorded with the text's version and hash."""
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    allowed = await allow(client, await signed_request(client))
    assert allowed.status_code == 200, allowed.text
    async with owner_engine.connect() as conn:
        columns = set(
            await conn.scalars(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'connector_grants'"
                )
            )
        )
    assert not columns & {"team_plan_confirmed", "country_confirmed", "clients_informed"}


async def test_a_code_from_the_app_is_good_for_one_consent(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    code = CLOCK.next_code()
    assert (await allow(client, await signed_request(client), code=code)).status_code == 200
    again = await allow(client, await signed_request(client), code=code)
    assert again.json() == {"detail": "invalid_code"}


async def test_dozens_of_connections_in_an_hour_are_refused(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    async with owner_engine.begin() as conn:
        user = await conn.scalar(text("SELECT id FROM users WHERE email = 'anna@example.com'"))
        for _ in range(10):
            await conn.execute(
                text(
                    "INSERT INTO audit_events (tenant_id, actor_id, action, details) "
                    "VALUES (:t, :u, 'auth.connector_granted', '{}')"
                ),
                {"t": tenant_id, "u": user},
            )
    refused = await allow(client, await signed_request(client))
    assert refused.status_code == 429
    assert refused.json() == {"detail": "connector_too_many"}


# --- /oauth/token -------------------------------------------------------------------------


async def test_the_token_endpoint_refuses_what_does_not_match_the_code(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    allowed = await allow(client, await signed_request(client))
    code = query(allowed.json()["redirect"])["code"]
    for changes in (
        {"code_verifier": "w" * 43},
        {"client_id": "https://claude.ai/oauth/other"},
        {"redirect_uri": "https://claude.com/api/mcp/auth_callback"},
        {"resource": "https://other.example/mcp"},
        {"code": "x" * 43},
    ):
        refused = await swap(client, code, **changes)
        assert refused.status_code == 400, changes
        assert refused.json() == {"error": "invalid_grant"}
        assert refused.headers["cache-control"] == "no-store"
    assert (await swap(client, code)).status_code == 200


async def test_a_code_shown_twice_ends_the_grant_for_good(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """The revoke on the way to the error is committed: the grant does not survive."""
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    allowed = await allow(client, await signed_request(client))
    code = query(allowed.json()["redirect"])["code"]
    first = (await swap(client, code)).json()
    again = await swap(client, code)
    assert again.json() == {"error": "invalid_grant"}
    async with owner_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM connector_grants")) == 0
    assert (await call_mcp(client, first["access_token"], initialize())).status_code == 401


async def test_a_code_is_good_for_sixty_seconds(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    allowed = await allow(client, await signed_request(client))
    code = query(allowed.json()["redirect"])["code"]
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE connector_tokens SET expires_at = now() - interval '1 second'")
        )
    assert (await swap(client, code)).json() == {"error": "invalid_grant"}


async def test_the_token_endpoint_takes_a_form_and_nothing_else(client: AsyncClient):
    as_json = await client.post("/oauth/token", json={"grant_type": "authorization_code"})
    assert as_json.json() == {"error": "invalid_request"}
    repeated = await client.post(
        "/oauth/token",
        content="grant_type=refresh_token&grant_type=authorization_code",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert repeated.json() == {"error": "invalid_request"}
    unknown = await client.post("/oauth/token", data={"grant_type": "password"})
    assert unknown.json() == {"error": "unsupported_grant_type"}
    missing = await client.post("/oauth/token", data={"grant_type": "authorization_code"})
    assert missing.json() == {"error": "invalid_request"}


async def test_a_refresh_is_no_wider_than_the_grant_and_not_too_often(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    tokens = await connected(client, scope=READ)

    def refresh(token: str, **changes: str) -> dict:
        return {
            "grant_type": "refresh_token",
            "refresh_token": token,
            "client_id": CLIENT,
            **changes,
        }

    wider = await client.post(
        "/oauth/token", data=refresh(tokens["refresh_token"], scope=READ_WRITE)
    )
    assert wider.json() == {"error": "invalid_scope"}

    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO connector_tokens (id, tenant_id, grant_id, kind, token_hash, "
                "expires_at, created_at) SELECT gen_random_uuid(), tenant_id, id, 'refresh', "
                "md5(random()::text) || g, now() + interval '1 day', now() "
                "FROM connector_grants, generate_series(1, :n) AS g"
            ),
            {"n": connector.REFRESHES_PER_WINDOW},
        )
    slowed = await client.post("/oauth/token", data=refresh(tokens["refresh_token"]))
    assert slowed.status_code == 429
    assert slowed.json() == {"error": "temporarily_unavailable"}
    # Not spent: it works again once the hour is over.
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE connector_tokens SET created_at = now() - interval '2 hours' "
                "WHERE kind = 'refresh'"
            )
        )
    assert (
        await client.post("/oauth/token", data=refresh(tokens["refresh_token"]))
    ).status_code == 200


async def test_revoking_an_unknown_token_or_one_of_another_app_says_nothing(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    tokens = await connected(client)
    unknown = await client.post("/oauth/revoke", data={"token": "x" * 43, "client_id": CLIENT})
    assert unknown.status_code == 200
    other = await client.post(
        "/oauth/revoke",
        data={"token": tokens["refresh_token"], "client_id": "https://claude.ai/oauth/other"},
    )
    assert other.status_code == 200
    assert (await call_mcp(client, tokens["access_token"], initialize())).status_code == 200


# --- /mcp -----------------------------------------------------------------------------------


async def test_mcp_speaks_both_eras_of_the_protocol(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    token = (await connected(client))["access_token"]
    client.cookies.clear()

    # Earlier versions: initialize, a notification, ping.
    unknown = await call_mcp(client, token, initialize("2024-01-01"))
    assert unknown.json()["result"]["protocolVersion"] == "2025-11-25"
    note = await call_mcp(client, token, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert note.status_code == 202
    assert (await call_mcp(client, token, {"jsonrpc": "2.0", "id": 3, "method": "ping"})).json()[
        "result"
    ] == {}
    missing = await call_mcp(client, token, {"jsonrpc": "2.0", "id": 4, "method": "nothing"})
    assert missing.json()["error"]["code"] == -32601

    # 2026-07-28: no handshake, the version in _meta and in the headers.
    def modern(method: str, version: str = "2026-07-28") -> dict:
        meta = {"io.modelcontextprotocol/protocolVersion": version}
        return {"jsonrpc": "2.0", "id": 5, "method": method, "params": {"_meta": meta}}

    headers = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "server/discover"}
    found = await call_mcp(client, token, modern("server/discover"), **headers)
    assert found.status_code == 200, found.text
    result = found.json()["result"]
    assert result["resultType"] == "complete"
    assert "2026-07-28" in result["supportedVersions"]
    assert result["capabilities"] == {"tools": {}}
    tools = await call_mcp(
        client, token, modern("tools/list"), **{**headers, "Mcp-Method": "tools/list"}
    )
    assert tools.json()["result"]["tools"] == []

    mismatch = await call_mcp(client, token, modern("tools/list"), **headers)
    assert mismatch.status_code == 400
    assert mismatch.json()["error"]["code"] == -32020
    old = await call_mcp(client, token, modern("server/discover", "1900-01-01"), **headers)
    assert old.status_code == 400
    assert old.json()["error"]["code"] == -32022
    assert old.json()["error"]["data"]["requested"] == "1900-01-01"
    nowhere = await call_mcp(
        client, token, modern("nothing"), **{**headers, "Mcp-Method": "nothing"}
    )
    assert nowhere.status_code == 404
    assert nowhere.json()["error"]["code"] == -32601

    broken = await client.post(
        "/mcp", content="{", headers={"Authorization": f"Bearer {token}", **LEGACY_HEADERS}
    )
    assert broken.status_code == 400
    assert broken.json()["error"]["code"] == -32700
    assert (
        await client.get("/mcp", headers={"Authorization": f"Bearer {token}"})
    ).status_code == 405


async def test_a_body_nested_too_deep_is_a_parse_error(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    token = (await connected(client))["access_token"]
    deep = (
        b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":'
        + b"[" * 120_000
        + b"]" * 120_000
        + b"}}"
    )
    answer = await client.post(
        "/mcp",
        content=deep,
        headers={**LEGACY_HEADERS, "Authorization": f"Bearer {token}"},
    )
    assert answer.status_code == 400
    assert answer.json()["error"]["code"] == -32700


async def test_a_token_for_another_workspace_or_a_blocked_one_lets_nobody_in(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant_id = await with_connector(make_user, owner_engine)
    await login(client, "anna@example.com")
    token = (await connected(client))["access_token"]
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE tenants SET is_active = false WHERE id = :t"), {"t": tenant_id}
        )
    assert (await call_mcp(client, token, initialize())).status_code == 401


# --- «Разрешить» while the way in ends -------------------------------------------------------


async def grants_made(owner_engine: AsyncEngine) -> int:
    async with owner_engine.connect() as conn:
        return await conn.scalar(text("SELECT count(*) FROM connector_grants"))


@pytest.mark.parametrize("first", ["new password", "allow"])
async def test_a_password_changed_while_a_stolen_session_allows_leaves_no_grant(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, first: str
):
    """A thief with her session and one code from her app presses «Разрешить» while she
    changes the password on her own device. Whichever takes the account's row first, no
    grant outlives the change: «Разрешить» behind the change finds its session gone, and
    the change behind «Разрешить» ends the grant it made."""
    await with_connector(make_user, owner_engine)
    thief = client
    assert (await login(thief, "anna@example.com")).status_code == 200
    request = await signed_request(thief)
    owner = AsyncClient(transport=client._transport, base_url=client.base_url)
    assert (await login(owner, "anna@example.com")).status_code == 200

    def change():
        return owner.post(
            "/api/auth/change-password",
            json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        )

    async with owner_engine.connect() as holder:
        await holder.execute(text("BEGIN"))
        await holder.execute(
            text("SELECT 1 FROM users WHERE email = 'anna@example.com' FOR UPDATE")
        )
        one = asyncio.create_task(change() if first == "new password" else allow(thief, request))
        assert await lock_waiters(owner_engine, 1)
        two = asyncio.create_task(allow(thief, request) if first == "new password" else change())
        assert await lock_waiters(owner_engine, 2)
        await holder.execute(text("ROLLBACK"))
    changed, allowed = (await one, await two) if first == "new password" else (await two, await one)

    assert changed.status_code == 200, changed.text
    if first == "new password":
        assert allowed.status_code == 401 and allowed.json()["detail"] == "not_authenticated"
    else:
        assert allowed.status_code == 200, allowed.text
        swapped = await swap(thief, query(allowed.json()["redirect"])["code"])
        assert swapped.status_code == 400 and swapped.json()["error"] == "invalid_grant"
    assert await grants_made(owner_engine) == 0
    await owner.aclose()


@pytest.mark.parametrize("first", ["admin", "allow"])
@pytest.mark.parametrize("action", ["block", "module off"])
async def test_a_block_or_the_module_off_while_she_allows_leaves_no_grant(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    first: str,
):
    """The admin blocks the workspace or turns the connector off while «Разрешить» is on
    its way. A grant made after the admin's revoke would sleep through the block and wake
    at the unblock (or when the module is back), so the two must take turns: «Разрешить»
    behind the admin is refused, and the admin behind «Разрешить» ends what it made."""
    tenant_id = await with_connector(make_user, owner_engine)
    await make_user("root@example.com", role="admin", two_factor=False)
    assert (await login(client, "anna@example.com")).status_code == 200
    request = await signed_request(client)
    admin = AsyncClient(transport=client._transport, base_url=client.base_url)
    assert (await login(admin, "root@example.com")).status_code == 200

    def act():
        if action == "block":
            return admin.post(f"/api/admin/specialists/{tenant_id}/block")
        return admin.patch(f"/api/admin/specialists/{tenant_id}", json={"modules": []})

    if first == "admin":
        # Both wait for the workspace row, the admin first in line.
        async with owner_engine.connect() as holder:
            await holder.execute(text("BEGIN"))
            await holder.execute(
                text("SELECT 1 FROM tenants WHERE id = :t FOR NO KEY UPDATE"), {"t": tenant_id}
            )
            acting = asyncio.create_task(act())
            assert await lock_waiters(owner_engine, 1)
            allowing = asyncio.create_task(allow(client, request))
            assert await lock_waiters(owner_engine, 2)
            await holder.execute(text("ROLLBACK"))
        acted, allowed = await acting, await allowing
        refused = (
            ("not_authenticated", 401) if action == "block" else ("connector_module_disabled", 403)
        )
        assert (allowed.json()["detail"], allowed.status_code) == refused
    else:
        original = connector.start_grant
        acting: list[asyncio.Task] = []

        async def meanwhile(session, **kwargs):
            acting.append(asyncio.create_task(act()))
            # The admin's change of the workspace row waits for this «Разрешить» to end;
            # without that wait it is done before the grant exists.
            await lock_waiters(owner_engine, 1, seconds=2)
            return await original(session, **kwargs)

        monkeypatch.setattr(connector, "start_grant", meanwhile)
        allowed = await allow(client, request)
        [acted] = await asyncio.gather(*acting)
        assert allowed.status_code == 200, allowed.text
    assert acted.status_code == 200, acted.text
    assert await grants_made(owner_engine) == 0
    await admin.aclose()


async def test_a_block_halfway_while_she_allows_does_not_deadlock(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
):
    """The admin's block changes the workspace row, then ends its sessions. «Разрешить»
    coming in between must wait at the workspace, not hold its session first: the block
    would wait for the session and «Разрешить» for the workspace (40P01)."""
    from app.api import admin as admin_api

    tenant_id = await with_connector(make_user, owner_engine)
    await make_user("root@example.com", role="admin", two_factor=False)
    assert (await login(client, "anna@example.com")).status_code == 200
    request = await signed_request(client)
    admin = AsyncClient(transport=client._transport, base_url=client.base_url)
    assert (await login(admin, "root@example.com")).status_code == 200
    original = admin_api.end_sign_ins
    allowing: list[asyncio.Task] = []

    async def halfway(session, **kwargs):
        await session.flush()  # the workspace row is changed and held
        allowing.append(asyncio.create_task(allow(client, request)))
        assert await lock_waiters(owner_engine, 1)
        await asyncio.sleep(0.2)  # «Разрешить» goes as far as it can
        return await original(session, **kwargs)

    monkeypatch.setattr(admin_api, "end_sign_ins", halfway)
    blocked = await admin.post(f"/api/admin/specialists/{tenant_id}/block")
    [allowed] = await asyncio.gather(*allowing)
    assert blocked.status_code == 200, blocked.text
    assert allowed.status_code == 401, allowed.text
    assert await grants_made(owner_engine) == 0
    await admin.aclose()


async def test_erasing_the_workspace_and_allowing_take_turns(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
):
    """Erasing ends her grants, then deletes the data, then resets the workspace row.
    «Разрешить» waits for the whole of it: a grant made in between would outlive the
    erasure, and one that held the workspace row would wait for erase while erase waited
    for it."""
    await with_connector(make_user, owner_engine)
    assert (await login(client, "anna@example.com")).status_code == 200
    request = await signed_request(client)
    original = connector.revoke_grants
    allowing: list[asyncio.Task] = []
    waited: list[bool] = []

    async def meanwhile(session, **kwargs):
        if kwargs.get("reason") == "workspace_erased":
            allowing.append(asyncio.create_task(allow(client, request)))
            waited.append(await lock_waiters(owner_engine, 1, seconds=2))
        return await original(session, **kwargs)

    monkeypatch.setattr(connector, "revoke_grants", meanwhile)
    erased = await client.post(
        "/api/workspace/erase", json={"password": PASSWORD, "code": CLOCK.next_code()}
    )
    [allowed] = await asyncio.gather(*allowing)
    assert erased.status_code == 204, erased.text
    assert waited == [True]
    # Connected after the erasure: that grant is hers to keep.
    assert allowed.status_code == 200, allowed.text
    assert await grants_made(owner_engine) == 1


async def test_a_new_password_just_ahead_of_a_block_brings_nobody_back_at_the_unblock(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """The new password ends her sessions and gives her browser a new one; the admin's
    block, a moment behind, waits on the ended rows and never sees the new one. It is
    useless while the workspace is blocked, and the unblock ends it, so the browser
    signs in again like everyone else."""
    tenant_id = await with_connector(make_user, owner_engine)
    await make_user("root@example.com", role="admin", two_factor=False)
    assert (await login(client, "anna@example.com")).status_code == 200
    await connected(client)
    admin = AsyncClient(transport=client._transport, base_url=client.base_url)
    assert (await login(admin, "root@example.com")).status_code == 200

    async with owner_engine.connect() as holder:
        # Her grant row, held: the change stops after ending the sessions.
        await holder.execute(text("BEGIN"))
        await holder.execute(text("SELECT 1 FROM connector_grants FOR UPDATE"))
        changing = asyncio.create_task(
            client.post(
                "/api/auth/change-password",
                json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
            )
        )
        assert await lock_waiters(owner_engine, 1)
        blocking = asyncio.create_task(admin.post(f"/api/admin/specialists/{tenant_id}/block"))
        assert await lock_waiters(owner_engine, 2)
        await holder.execute(text("ROLLBACK"))
    changed, blocked = await changing, await blocking
    assert changed.status_code == 200, changed.text
    assert blocked.status_code == 200, blocked.text
    assert (await client.get("/api/auth/me")).status_code == 401

    assert (await admin.post(f"/api/admin/specialists/{tenant_id}/unblock")).status_code == 200
    await admin.aclose()
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await login(client, "anna@example.com", NEW_PASSWORD)).status_code == 200


# --- The consent text ---------------------------------------------------------------------


# The texts given in production, by version and language. What she agreed to is found by
# its hash in the log: a text once given never changes, a new one is a new version and a
# new pair of files, and the files of past versions stay (decisions → «Текст согласия —
# файлы с версией, а не локали»).
GIVEN_TEXTS = {
    (1, "ru"): "331fe2114dd2ccc6b431e69024c74a2a0a8a95cbf6f0ae0480b3aabffecf7746",
    (1, "en"): "b627f9c6c974fc7dc8c2b6eeb8e194806824db0ebe00912a3430bbcb790daacc",
    (2, "ru"): "3bc0916d9638b33be7cf4c95fdcdc3b6525d82435ecff23563dc5a72cc6559b6",
    (2, "en"): "e7cacfd822e5a1fc45526c25345bfa13e84bc057efb4f5dfb1e48423147686c6",
}


def test_a_consent_text_once_given_never_changes():
    for (version, language), digest in GIVEN_TEXTS.items():
        assert connector_consent.notice(language, version).hash == digest, (version, language)
    assert max(version for version, _ in GIVEN_TEXTS) == connector.CONSENT_VERSION


def test_the_consent_text_is_the_same_in_both_languages_and_of_the_current_version():
    """What she agreed to is recorded by version, language and hash: both files must say
    the same things in the same places."""
    ru, en = (connector_consent.notice(language) for language in connector_consent.LANGUAGES)
    assert ru.version == en.version == connector.CONSENT_VERSION
    assert ru.text.keys() == en.text.keys()
    for key, value in ru.text.items():
        other = en.text[key]
        if isinstance(value, list):
            assert len(value) == len(other), key
            continue
        for name in connector_consent.PLACEHOLDERS:
            assert value.count("{" + name + "}") == other.count("{" + name + "}"), key
    # Who asks and for what, on the screen she allows it on.
    assert "{app}" in ru.text["title"] and "{host}" in ru.text["title"]
    assert "{workspace}" in ru.text["title"] and "{email}" in ru.text["lead"]
    assert ru.hash != en.hash and len(ru.hash) == 64
