"""The server's access log without the query of the connector's addresses (backlog 3.20.2).

uvicorn logs each request with its path and query. Claude sends codes and tokens only in a
form body or a header, but a client that puts one in the address (`/oauth/token?code=…`,
`/mcp?access_token=…`) or a leaked `/connect?request=…` must not leave it in the logs, which
Railway keeps outside the EU (docs/decisions/claude-connector.md).
"""

import logging

ACCESS_LOGGER = "uvicorn.access"
WITHOUT_QUERY = ("/oauth/", "/.well-known/", "/mcp", "/connect")


class _ConnectorQueryDropped(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn's record: (client, method, path with query, HTTP version, status).
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            path, mark, _ = args[2].partition("?")
            if mark and path.startswith(WITHOUT_QUERY):
                record.args = (args[0], args[1], path, args[3], args[4])
        return True


_FILTER = _ConnectorQueryDropped()


def drop_connector_queries() -> None:
    """Install the filter once, whatever number of apps the process builds."""
    logger = logging.getLogger(ACCESS_LOGGER)
    if _FILTER not in logger.filters:
        logger.addFilter(_FILTER)
