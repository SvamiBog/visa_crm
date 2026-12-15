"""The text of the Claude connector's consent screen (backlog 3.20.2; docs/decisions/
claude-connector.md → «Коннектор и право (разбор legal-advisor 2026-12-14)»).

The text lives in versioned files, app/core/notices/connector-consent-v<N>.<language>.json,
not in the interface's locales: what she agreed to is recorded with each grant as the
version, the language and the SHA-256 of the file's bytes, so the exact words can be shown
later. A changed text is a new file and a new CONSENT_VERSION (app/core/connector.py), which
stops the grants made under the old one. The placeholders {app}, {host}, {workspace} and
{email} are filled in when the screen is shown; the hash is of the file, not of the filled
text.
"""

import hashlib
import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from app.core.connector import CONSENT_VERSION

LANGUAGES = ("ru", "en")
NOTICES = Path(__file__).parent / "notices"
PLACEHOLDERS = ("app", "host", "workspace", "email")


@dataclass(frozen=True)
class Notice:
    version: int
    language: str
    hash: str
    text: dict[str, Any]


def _path(version: int, language: str) -> Path:
    return NOTICES / f"connector-consent-v{version}.{language}.json"


@cache
def notice(language: str, version: int = CONSENT_VERSION) -> Notice:
    """The consent text in one language, as its file has it (placeholders unfilled)."""
    if language not in LANGUAGES:
        raise ValueError("unknown language")
    raw = _path(version, language).read_bytes()
    data = json.loads(raw)
    if data["version"] != version or data["language"] != language:
        raise ValueError("the file names another version or language")
    return Notice(
        version=version, language=language, hash=hashlib.sha256(raw).hexdigest(), text=data["text"]
    )


def filled(text: dict[str, Any], values: dict[str, str]) -> dict[str, Any]:
    """The text with the placeholders filled in. A value is put in as it is: the page shows
    it as text, never as markup."""

    def fill(value: Any) -> Any:
        if isinstance(value, list):
            return [fill(item) for item in value]
        result = value
        for name in PLACEHOLDERS:
            result = result.replace("{" + name + "}", values[name])
        return result

    return {key: fill(value) for key, value in text.items()}
