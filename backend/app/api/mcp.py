"""/mcp: the MCP server the specialist's Claude talks to (backlog 3.20.2 lays the door,
3.20.3 brings the tools; docs/decisions/claude-connector.md → «Токен только на `/mcp`»).

Streamable HTTP, JSON answers only, no session and no stream. It speaks both eras of the
protocol (modelcontextprotocol.io, versioning): the stateless 2026-07-28, where every
request names its version in `_meta` and the headers MCP-Protocol-Version and Mcp-Method,
with `server/discover`; and the earlier versions that start with `initialize`. Without
a valid access token (app/core/connector.py → authenticate) the answer is 401 with the
address of the resource's metadata, which is how Claude starts the sign-in.

The bearer token is the only way in here, and /mcp is the only place it is taken: the rest
of the site knows nothing but its cookie session. Neither the request nor the answer goes
to the logs.
"""

import json
import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse, Response

from app.api.deps import SystemSession
from app.api.oauth import enabled, mcp_url, site
from app.core import connector
from app.core.config import Settings
from app.core.connector import READ_SCOPE, WRITE_SCOPE, Principal

logger = logging.getLogger(__name__)

router = APIRouter(include_in_schema=False)

MODERN_VERSIONS = ("2026-07-28",)
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
SUPPORTED = (*MODERN_VERSIONS, *LEGACY_VERSIONS)
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
SERVER_INFO = {"name": "VisaCRM", "version": "1"}
# How long Claude may keep a list or the discovery answer: the tools change with a deploy.
CACHE_TTL_MS = 3_600_000
INSTRUCTIONS = (
    "VisaCRM is the specialist's CRM for visa clients. Use its tools to find clients and "
    "answer about their cases. Data is personal: quote only what the question needs."
)

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
HEADER_MISMATCH = -32020
UNSUPPORTED_VERSION = -32022


def _rpc_error(
    id_: Any, code: int, message: str, http_status: int = 200, data: Any = None
) -> JSONResponse:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return JSONResponse(
        {"jsonrpc": "2.0", "id": id_, "error": error},
        status_code=http_status,
        headers={"Cache-Control": "no-store"},
    )


def _rpc_result(id_: Any, result: dict[str, Any]) -> JSONResponse:
    return JSONResponse(
        {"jsonrpc": "2.0", "id": id_, "result": result}, headers={"Cache-Control": "no-store"}
    )


def _unauthorized(settings: Settings, request: Request, token_sent: bool) -> Response:
    """RFC 9728 §5.1: where the metadata is and what to ask for (RFC 6750 §3)."""
    metadata = site(settings, request) + "/.well-known/oauth-protected-resource/mcp"
    challenge = f'Bearer resource_metadata="{metadata}", scope="{READ_SCOPE} {WRITE_SCOPE}"'
    if token_sent:
        challenge += ', error="invalid_token"'
    return JSONResponse(
        {"error": "invalid_token" if token_sent else "unauthorized"},
        status_code=status.HTTP_401_UNAUTHORIZED,
        headers={"WWW-Authenticate": challenge, "Cache-Control": "no-store"},
    )


def _bearer_token(request: Request) -> str | None:
    """The token of the Bearer header; None when there is no Bearer header at all (RFC 6750
    §3.1: then the challenge names no error)."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else None


async def _principal(
    session: SystemSession, settings: Settings, request: Request, token: str
) -> Principal | None:
    """The specialist behind the token, or None."""
    if not token:
        return None
    found = await connector.authenticate(
        session, token, resource=mcp_url(settings, request), now=datetime.now(UTC)
    )
    # Its own short transaction: last_used_at is written, and no lock on the grant is
    # held while a tool works (a revoke must not wait for it).
    await session.commit()
    return found


@router.get("/mcp")
@router.delete("/mcp")
async def no_stream(settings: Annotated[Settings, Depends(enabled)]) -> Response:
    """No standalone stream and no session to end (2026-07-28: 405 for both)."""
    return Response(status_code=status.HTTP_405_METHOD_NOT_ALLOWED, headers={"Allow": "POST"})


@router.post("/mcp")
async def mcp(
    request: Request,
    settings: Annotated[Settings, Depends(enabled)],
    session: SystemSession,
) -> Response:
    token = _bearer_token(request)
    if token is None:
        return _unauthorized(settings, request, token_sent=False)
    principal = await _principal(session, settings, request, token)
    if principal is None:
        return _unauthorized(settings, request, token_sent=True)

    try:
        message = json.loads(await request.body())
    except (UnicodeDecodeError, ValueError, RecursionError):
        # RecursionError: arrays nested a hundred thousand deep fit in the body limit.
        return _rpc_error(None, PARSE_ERROR, "Parse error", status.HTTP_400_BAD_REQUEST)
    # A batch (a list) was allowed only by 2025-03-26 and Claude sends none: refused.
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _rpc_error(None, INVALID_REQUEST, "Invalid request", status.HTTP_400_BAD_REQUEST)
    method = message.get("method")
    if not isinstance(method, str):
        return _rpc_error(None, INVALID_REQUEST, "Invalid request", status.HTTP_400_BAD_REQUEST)
    if "id" not in message:
        # A notification (notifications/initialized, cancelled): nothing to answer.
        return Response(status_code=status.HTTP_202_ACCEPTED)
    id_ = message["id"]
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _rpc_error(id_, INVALID_REQUEST, "Invalid request", status.HTTP_400_BAD_REQUEST)

    meta = params.get("_meta") or {}
    version = meta.get(VERSION_KEY) if isinstance(meta, dict) else None
    if version is not None:
        return _modern(request, id_, method, params, version)
    return _legacy(request, id_, method, params)


def _tools() -> list[dict[str, Any]]:
    """The tools come with 3.20.3; the door is open without them."""
    return []


def _modern(
    request: Request, id_: Any, method: str, params: dict[str, Any], version: Any
) -> Response:
    if version not in MODERN_VERSIONS:
        return _rpc_error(
            id_,
            UNSUPPORTED_VERSION,
            "Unsupported protocol version",
            status.HTTP_400_BAD_REQUEST,
            {"supported": list(SUPPORTED), "requested": version},
        )
    if (
        request.headers.get("mcp-protocol-version") != version
        or request.headers.get("mcp-method") != method
    ):
        return _rpc_error(id_, HEADER_MISMATCH, "Header mismatch", status.HTTP_400_BAD_REQUEST)
    meta = {"io.modelcontextprotocol/serverInfo": SERVER_INFO}
    if method == "server/discover":
        return _rpc_result(
            id_,
            {
                "resultType": "complete",
                "supportedVersions": list(SUPPORTED),
                "capabilities": {"tools": {}},
                "instructions": INSTRUCTIONS,
                "ttlMs": CACHE_TTL_MS,
                "cacheScope": "private",
                "_meta": meta,
            },
        )
    if method == "tools/list":
        return _rpc_result(
            id_,
            {
                "resultType": "complete",
                "tools": _tools(),
                "ttlMs": CACHE_TTL_MS,
                "cacheScope": "private",
                "_meta": meta,
            },
        )
    return _rpc_error(id_, METHOD_NOT_FOUND, "Method not found", status.HTTP_404_NOT_FOUND)


def _legacy(request: Request, id_: Any, method: str, params: dict[str, Any]) -> Response:
    header = request.headers.get("mcp-protocol-version")
    if header is not None and header not in LEGACY_VERSIONS:
        return _rpc_error(
            id_,
            INVALID_REQUEST,
            f"Unsupported protocol version (supported: {', '.join(SUPPORTED)})",
            status.HTTP_400_BAD_REQUEST,
        )
    if method == "initialize":
        asked = params.get("protocolVersion")
        return _rpc_result(
            id_,
            {
                "protocolVersion": asked if asked in LEGACY_VERSIONS else LEGACY_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS,
            },
        )
    if method == "ping":
        return _rpc_result(id_, {})
    if method == "tools/list":
        return _rpc_result(id_, {"tools": _tools()})
    return _rpc_error(id_, METHOD_NOT_FOUND, "Method not found")
