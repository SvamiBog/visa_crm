"""The server's access log without the query of the connector's addresses (backlog 3.20.2).

uvicorn logs each request with its path and query. Claude sends codes and tokens only in a
form body or a header, but a client that puts one in the address (`/oauth/token?code=…`,
`/mcp?access_token=…`) or a leaked `/connect?request=…` must not leave it in the logs, which
Railway keeps outside the EU (docs/decisions/claude-connector.md). A WebSocket upgrade is
logged on uvicorn's own logger, not the access one, so the filter sits on both.
"""

import logging

LOGGERS = ("uvicorn.access", "uvicorn.error")
WITHOUT_QUERY = ("/oauth/", "/.well-known/", "/mcp", "/connect")
# Where uvicorn puts the path with its query in the arguments of a record: a request on the
# access logger is (client, method, path, HTTP version, status); a WebSocket upgrade on the
# error logger is (client, path) or (client, path, status), its message says "WebSocket".
_REQUEST_PATH = 2
_WEBSOCKET_PATH = 1


def _without_query(path: str) -> str | None:
    bare, mark, _ = path.partition("?")
    return bare if mark and bare.startswith(WITHOUT_QUERY) else None


class _ConnectorQueryDropped(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not isinstance(args, tuple):
            return True
        if len(args) == 5:
            at = _REQUEST_PATH
        elif len(args) in (2, 3) and '"WebSocket %s"' in str(record.msg):
            at = _WEBSOCKET_PATH
        else:
            return True
        if isinstance(args[at], str) and (bare := _without_query(args[at])) is not None:
            record.args = (*args[:at], bare, *args[at + 1 :])
        return True


_FILTER = _ConnectorQueryDropped()


def drop_connector_queries() -> None:
    """Install the filter once, whatever number of apps the process builds."""
    for name in LOGGERS:
        logger = logging.getLogger(name)
        if _FILTER not in logger.filters:
            logger.addFilter(_FILTER)
