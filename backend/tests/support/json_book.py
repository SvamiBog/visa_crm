"""The same book as a JSON file of the format, version 2 (backlog 1.27): the sheets a test gives
are read as an XLSX file is, and their rows put inside their client and case by the codes."""

import base64
import json
from datetime import date
from decimal import Decimal
from typing import Any

from app.core.data_format import BY_KEY
from app.core.workbook import Row, read_workbook


def _record(section: str, row: Row) -> dict[str, Any]:
    record = {}
    for column in BY_KEY[section].fields:
        value = row.values.get(column.key)
        if value is not None:
            record[column.name] = (
                value.isoformat()
                if isinstance(value, date)
                else str(value)
                if isinstance(value, Decimal)
                else value
            )
    return record


def nested(xlsx: bytes) -> dict[str, Any]:
    """The file's records as version 2 has them; every row of the file must be in order."""
    book = read_workbook(xlsx)
    assert (book.skipped, book.warnings) == ([], [])
    top: dict[str, Any] = {"format": "visacrm", "version": 2}
    homes: dict[tuple[str, str], dict[str, Any]] = {}
    for section in BY_KEY:  # clients and cases come before what lies in them
        for row in book.sheets[section].rows if section in book.sheets else ():
            record = _record(section, row)
            if section in ("clients", "cases"):
                homes[(section, row.values["code"])] = record
            if (case := row.values.get("case")) is not None:
                home = homes[("cases", case)]
            elif (client := row.values.get("client")) is not None:
                home = homes[("clients", client)]
            else:
                home = top
            home.setdefault(section, []).append(record)
    return top


def json_body(top: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """The upload of a JSON file, as the page sends it."""
    content = base64.b64encode(json.dumps(top, ensure_ascii=False).encode()).decode()
    return {"file_name": "VisaCRM.json", "content": content} | extra
