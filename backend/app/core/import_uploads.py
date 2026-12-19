"""Files waiting to be loaded (backlog 1.22, 4.1.3; docs/data-format.md → «Перед загрузкой»;
docs/decisions/clients-and-cases.md → «Файл импорта ждёт в базе, зашифрованный ключом
кабинета»).

The specialist uploads her workbook once. It waits on the server while she looks at a few
of its cards, has the whole file checked, looks through every card and confirms it; only
then is it loaded into the CRM.

The file is a row of `import_uploads` (migration 0059), so every copy of the web service
and the worker see it and a restart does not lose it. A workspace has one file at a time;
it is forgotten KEEP after its last use and MAX_AGE after its upload however often it is
used (backlog 3.16.3), on «Отменить», when a new one comes and once it is loaded. The file,
the cards, the check's report and the choices made for unknown values hold the clients'
data: they are sealed with the workspace's key (AES-GCM, bound to the workspace, the file
and the field), as the stored documents are, and never go to the log.
The cards are kept as the page shows them, in both languages, compressed.
"""

import json
import uuid
import zlib
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import and_, delete, func, not_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.crypto import decrypt, encrypt
from app.core.data_json import read_file
from app.core.import_cards import Card, render, summary
from app.core.vault import get_tenant_key
from app.core.workbook import Workbook, parse_upload, read_workbook
from app.models import ImportUpload

KEEP = 24 * 3600  # seconds after the last use
# However often it is opened, a file goes this long after its upload (backlog 3.16.3, Д-75):
# a file the specialist keeps coming back to without importing would otherwise never go.
MAX_AGE = 7 * 24 * 3600  # seconds after the upload
# A use this soon after the last one does not write its time again: the page asks for
# the file and its cards often, and the day counts from about the last use either way.
TOUCH_AFTER = 60  # seconds

Field = Literal["content", "sample", "cards", "report", "choices", "result", "run_choices"]


async def parse(content: bytes) -> Workbook:
    """The file as the import reads it. With the IMPORT_JSON flag off a JSON file is what it
    was before it: a file that is not a workbook."""
    json_too = get_settings().import_json_enabled
    return await parse_upload(content, read_file if json_too else read_workbook)


# --- Sealing ---------------------------------------------------------------------------


def _aad(tenant_id: uuid.UUID, row_id: uuid.UUID, field: Field) -> bytes:
    return b"import:" + tenant_id.bytes + row_id.bytes + b":" + field.encode()


def seal(key: bytes, tenant_id: uuid.UUID, row_id: uuid.UUID, field: Field, data: bytes) -> bytes:
    """Bound to the workspace, the row and the field: copied to another, it won't open."""
    return encrypt(key, data, _aad(tenant_id, row_id, field))


def unseal(key: bytes, tenant_id: uuid.UUID, row_id: uuid.UUID, field: Field, blob: bytes) -> bytes:
    """Raises InvalidTag if the blob is not this row's field or was changed."""
    return decrypt(key, blob, _aad(tenant_id, row_id, field))


def _plain(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, uuid.UUID | Decimal):
        return str(value)
    raise TypeError(f"not kept: {type(value).__name__}")


def seal_json(
    key: bytes, tenant_id: uuid.UUID, row_id: uuid.UUID, field: Field, value: Any
) -> bytes:
    data = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=_plain)
    return seal(key, tenant_id, row_id, field, zlib.compress(data.encode()))


def unseal_json(
    key: bytes, tenant_id: uuid.UUID, row_id: uuid.UUID, field: Field, blob: bytes
) -> Any:
    return json.loads(zlib.decompress(unseal(key, tenant_id, row_id, field, blob)))


def kept_card(card: Card) -> dict[str, Any]:
    """A card as it is kept: its line of the list and the card itself in both languages."""
    line = summary(card, 0)
    del line["n"]
    return {
        "number": card.number,
        "more_issues": card.more_issues,
        "line": line,
        "ru": render(card, "ru"),
        "en": render(card, "en"),
    }


# --- The file ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Opened:
    """What the page shows of the waiting file, its sealed parts opened."""

    upload: ImportUpload
    report: dict[str, Any] | None
    choices: dict[str, dict[str, str]] | None

    @property
    def sampled(self) -> bool:
        return self.upload.sample is not None

    @property
    def checked(self) -> bool:
        return self.report is not None


def _fresh():
    return and_(
        ImportUpload.used_at > func.now() - timedelta(seconds=KEEP),
        ImportUpload.created_at > func.now() - timedelta(seconds=MAX_AGE),
    )


async def put(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    file_name: str,
    content: bytes,
    sheets: list[tuple[str, int]],
    clients: int,
) -> ImportUpload:
    """Keep the workspace's new file in place of the one waiting. The caller holds the
    workspace's import lock (import_jobs.stop) and commits."""
    await session.execute(delete(ImportUpload).where(ImportUpload.tenant_id == tenant_id))
    key = await get_tenant_key(session, tenant_id)
    upload_id = uuid.uuid4()
    upload = ImportUpload(
        id=upload_id,
        tenant_id=tenant_id,
        file_name=file_name,
        size=len(content),
        sheets=[[title, rows] for title, rows in sheets],
        clients=clients,
        content=seal(key, tenant_id, upload_id, "content", content),
    )
    session.add(upload)
    await session.flush()
    return upload


async def get(
    session: AsyncSession, upload_id: uuid.UUID, tenant_id: uuid.UUID, *, touch: bool = True
) -> ImportUpload | None:
    """The workspace's file, if it is still kept; another workspace's is not found (RLS,
    and the filter for the system scope). The page's use moves its last use to now; the
    worker's does not (it takes no lock on the row there)."""
    upload = await session.scalar(
        select(ImportUpload).where(
            ImportUpload.id == upload_id, ImportUpload.tenant_id == tenant_id, _fresh()
        )
    )
    if upload is not None and touch:
        await _touch(session, upload)
    return upload


async def current(session: AsyncSession, tenant_id: uuid.UUID) -> ImportUpload | None:
    upload = await session.scalar(
        select(ImportUpload).where(ImportUpload.tenant_id == tenant_id, _fresh())
    )
    if upload is not None:
        await _touch(session, upload)
    return upload


async def _touch(session: AsyncSession, upload: ImportUpload) -> None:
    await session.execute(
        update(ImportUpload)
        .where(
            ImportUpload.id == upload.id,
            ImportUpload.used_at < func.now() - timedelta(seconds=TOUCH_AFTER),
        )
        .values(used_at=func.now())
        .execution_options(synchronize_session=False)
    )


async def opened(session: AsyncSession, upload: ImportUpload) -> Opened:
    """The file with its check's report and choices opened, for the page."""
    await session.refresh(upload, ["sample", "report", "choices"])
    if upload.report is None or upload.choices is None:
        return Opened(upload, None, None)
    key = await get_tenant_key(session, upload.tenant_id)
    return Opened(
        upload,
        unseal_json(key, upload.tenant_id, upload.id, "report", upload.report),
        unseal_json(key, upload.tenant_id, upload.id, "choices", upload.choices),
    )


async def content(session: AsyncSession, upload: ImportUpload) -> bytes:
    await session.refresh(upload, ["content"])
    key = await get_tenant_key(session, upload.tenant_id)
    return unseal(key, upload.tenant_id, upload.id, "content", upload.content)


async def kept_cards(
    session: AsyncSession, upload: ImportUpload, which: Literal["sample", "cards"]
) -> list[dict[str, Any]] | None:
    """The sample's cards or the check's, as kept_card made them; None before they are
    made."""
    await session.refresh(upload, [which])
    blob = getattr(upload, which)
    if blob is None:
        return None
    key = await get_tenant_key(session, upload.tenant_id)
    return unseal_json(key, upload.tenant_id, upload.id, which, blob)


async def forget_check(session: AsyncSession, upload_id: uuid.UUID) -> None:
    """The cards of an older check no longer hold until a new one is done."""
    await session.execute(
        update(ImportUpload)
        .where(ImportUpload.id == upload_id)
        .values(cards=None, report=None, choices=None)
        .execution_options(synchronize_session=False)
    )


async def drop(session: AsyncSession, upload_id: uuid.UUID) -> None:
    await session.execute(delete(ImportUpload).where(ImportUpload.id == upload_id))


async def drop_all(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    await session.execute(delete(ImportUpload).where(ImportUpload.tenant_id == tenant_id))


async def clean(session: AsyncSession) -> dict[uuid.UUID, int]:
    """Remove the files not used for KEEP or uploaded MAX_AGE ago (the system scope: every
    workspace's); returns how many in each workspace, for the deletion log (backlog 3.16.2)."""
    removed = await session.scalars(
        delete(ImportUpload).where(not_(_fresh())).returning(ImportUpload.tenant_id)
    )
    return dict(Counter(removed))
