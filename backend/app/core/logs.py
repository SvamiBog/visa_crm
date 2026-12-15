"""The app's own lines in the server's log (backlog 4.1.2). uvicorn sets up only its own
loggers, so the web service dropped the app's INFO lines: whether the passport data is
removed, how many clients it was removed for, which docs/operations.md tells to look for.
The web service (`create_app`) and the worker service (`app.worker`) both call `show`.
"""

import logging

FORMAT = "%(levelname)s %(name)s: %(message)s"


def show() -> None:
    """INFO and above from the app's loggers, WARNING and above from the libraries, a line
    each on stderr, which Railway keeps. A process whose root logger already has a handler
    keeps its own setup."""
    if logging.getLogger().handlers:
        return
    logging.basicConfig(level=logging.WARNING, format=FORMAT)
    logging.getLogger("app").setLevel(logging.INFO)
