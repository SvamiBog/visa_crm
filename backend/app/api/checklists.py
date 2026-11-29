"""Document checklists (backlog 2.2): what to collect for a visa to a country.

The shared items are kept by the admin, like the rest of the reference; a specialist adds
her own on top. Closed by the «package_check» module: a case's documents will be checked
against these lists (backlog 2.3). Everyone with the module reads them, only the
specialist changes her own items. Items are switched off, never deleted.

A specialist fills her own list of a country fast (2.18): from a pasted list, or with her
own items of another country. Both first answer with a preview and save nothing; saved,
the items are added in one transaction, or none of them.
"""

import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    CurrentUser,
    SystemSession,
    TenantSession,
    require_admin,
    require_module,
    require_specialist,
)
from app.core.audit import record
from app.core.checklists import (
    MAX_ITEMS,
    Fill,
    LinesTooLong,
    NoRoom,
    ensure_room,
    for_purpose,
    for_submission,
    normalize_purposes,
    parse_list,
    plan_fill,
    room_left,
)
from app.models import (
    AuditAction,
    ChecklistItem,
    Country,
    OwnChecklistItem,
    PurposeKind,
    VisaPurpose,
)

router = APIRouter(
    prefix="/checklists",
    tags=["checklists"],
    dependencies=[Depends(require_module("package_check"))],
)
admin_router = APIRouter(
    prefix="/admin/checklists", tags=["admin"], dependencies=[Depends(require_admin)]
)

Admin = Annotated[CurrentUser, Depends(require_admin)]
Specialist = Annotated[CurrentUser, Depends(require_specialist)]

# A pasted list: a full list of names with their bullets, and blank lines between.
MAX_PASTE = 50_000
# What a copy takes of each item; the copy is switched on and goes to the end of the list.
COPIED = ("name", "required", "max_age_days", "purposes", "submission_id", "note")

Item = ChecklistItem | OwnChecklistItem
ItemModel = type[ChecklistItem] | type[OwnChecklistItem]


# --- Schemas -------------------------------------------------------------------------


def _strip(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def _blank_is_none(value: object) -> object:
    return (value.strip() or None) if isinstance(value, str) else value


Name = Annotated[str, Field(min_length=1, max_length=200)]
Note = Annotated[str, Field(max_length=1000)]
MaxAge = Annotated[int, Field(ge=1, le=365)]
Purposes = Annotated[list[PurposeKind], Field(max_length=20), AfterValidator(normalize_purposes)]


class ItemIn(BaseModel):
    name: Name
    submission_id: uuid.UUID | None = None
    purposes: Purposes = []
    required: bool = True
    max_age_days: MaxAge | None = None
    note: Note | None = None
    is_active: bool = True

    _name = field_validator("name", mode="before")(_strip)
    _note = field_validator("note", mode="before")(_blank_is_none)


class ItemUpdate(BaseModel):
    """Only the fields sent are changed."""

    name: Name | None = None
    submission_id: uuid.UUID | None = None
    purposes: Purposes | None = None
    required: bool | None = None
    max_age_days: MaxAge | None = None
    note: Note | None = None
    is_active: bool | None = None

    _name = field_validator("name", mode="before")(_strip)
    _note = field_validator("note", mode="before")(_blank_is_none)


NULLABLE = frozenset({"submission_id", "max_age_days", "note"})


class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    country_id: uuid.UUID
    submission_id: uuid.UUID | None
    purposes: list[PurposeKind]
    name: str
    note: str | None
    required: bool
    max_age_days: int | None
    sort_order: int
    is_active: bool


class Checklist(BaseModel):
    shared: list[ItemOut]
    own: list[ItemOut]


class ItemCount(BaseModel):
    country_id: uuid.UUID
    count: int


class WorkspaceCount(ItemCount):
    # Her own items in use among them: the countries she can copy from.
    own: int


class ItemOrder(BaseModel):
    ids: Annotated[list[uuid.UUID], Field(max_length=MAX_ITEMS)]


class PasteIn(BaseModel):
    text: Annotated[str, Field(max_length=MAX_PASTE)]
    # For the whole list; empty: for any purpose.
    purposes: Purposes = []
    # Only say what saving would do.
    preview: bool = False


class CopyIn(BaseModel):
    # The country whose own items in use are copied.
    source_id: uuid.UUID
    preview: bool = False


class FillOut(BaseModel):
    """What a paste or a copy adds (a preview) or has added."""

    # The names of the items to add, in their order.
    new: list[str]
    # The names the list already has, so they add nothing.
    existing: list[str]
    # Items of the list that get more purposes (a paste with purposes ticked).
    widened: list[str]
    # Lines of a paste (or items of a copy) that repeat an earlier one.
    repeated: int
    # How many more items the list takes.
    room: int
    # The items added; none in a preview.
    added: list[ItemOut]


# --- Helpers -------------------------------------------------------------------------


def _audit(
    session: AsyncSession,
    action: AuditAction,
    user: CurrentUser,
    target_type: str,
    target_id: uuid.UUID,
    name: str,
    via: str | None = None,
) -> None:
    """The admin's items go to the platform log, a specialist's to her workspace's. `via`:
    the item came with a paste or a copy (2.18), not by itself."""
    record(
        session,
        action,
        actor=user,
        target_type=target_type,
        target_id=target_id,
        details={"name": name} if via is None else {"name": name, "via": via},
    )


async def _country(session: AsyncSession, country_id: uuid.UUID) -> Country:
    country = await session.get(Country, country_id)
    if country is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    return country


async def _check_submission(session: AsyncSession, submission_id: uuid.UUID | None) -> None:
    if submission_id is not None:
        await _country(session, submission_id)


async def _items(
    session: AsyncSession, model: ItemModel, country_id: uuid.UUID, *, active_only: bool = False
) -> list[Item]:
    query = select(model).where(model.country_id == country_id)
    if active_only:
        query = query.where(model.is_active)
    return list(await session.scalars(query.order_by(model.sort_order, model.created_at)))


async def _counts(session: AsyncSession, model: ItemModel) -> dict[uuid.UUID, int]:
    """The items in use of each country's list."""
    rows = await session.execute(
        select(model.country_id, func.count()).where(model.is_active).group_by(model.country_id)
    )
    return {country_id: count for country_id, count in rows}


async def _lock_list(
    session: AsyncSession, model: ItemModel, country_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> None:
    """A list grows one writer at a time, until the transaction ends: two writes at the
    same moment would take the same places at its end, and a list pasted twice at once
    would add its items twice."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"{model.__tablename__}:{tenant_id}:{country_id}"},
    )


async def _create(
    session: AsyncSession,
    user: CurrentUser,
    model: ItemModel,
    country_id: uuid.UUID,
    body: ItemIn,
    **scope: Any,
) -> ItemOut:
    await _country(session, country_id)
    await _check_submission(session, body.submission_id)
    await _lock_list(session, model, country_id, scope.get("tenant_id"))
    items = await _items(session, model, country_id)
    if len(items) >= MAX_ITEMS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "too_many_items")
    # A new item goes to the end of the list.
    last = max((i.sort_order for i in items), default=-1)
    item = model(country_id=country_id, sort_order=last + 1, **scope, **body.model_dump())
    session.add(item)
    await session.flush()
    _audit(session, AuditAction.REFERENCE_CREATED, user, "checklist_item", item.id, item.name)
    await session.commit()
    return ItemOut.model_validate(item)


async def _update(
    session: AsyncSession, user: CurrentUser, model: ItemModel, item_id: uuid.UUID, body: ItemUpdate
) -> ItemOut:
    # RLS hides other workspaces' items, so someone else's id is simply not found.
    item = await session.get(model, item_id)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    changes = body.model_dump(exclude_unset=True)
    await _check_submission(session, changes.get("submission_id"))
    for field, value in changes.items():
        if value is not None or field in NULLABLE:
            setattr(item, field, value)
    _audit(session, AuditAction.REFERENCE_UPDATED, user, "checklist_item", item.id, item.name)
    await session.commit()
    return ItemOut.model_validate(item)


async def _reorder(
    session: AsyncSession,
    user: CurrentUser,
    model: ItemModel,
    country_id: uuid.UUID,
    body: ItemOrder,
) -> list[ItemOut]:
    """The list in the order given: every item of the country's list, each once."""
    country = await _country(session, country_id)
    items = {i.id: i for i in await _items(session, model, country_id)}
    if len(body.ids) != len(items) or set(body.ids) != set(items):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "order_mismatch")
    for order, item_id in enumerate(body.ids):
        items[item_id].sort_order = order
    _audit(session, AuditAction.REFERENCE_UPDATED, user, "checklist", country.id, country.code)
    await session.commit()
    return [ItemOut.model_validate(items[i]) for i in body.ids]


async def _fill[T](
    session: AsyncSession,
    user: CurrentUser,
    country_id: uuid.UUID,
    items: list[Item],
    fill: Fill[T, Item],
    *,
    name: Callable[[T], str],
    fields: Callable[[T], dict[str, Any]],
    via: str,
    preview: bool,
) -> Any:
    """Says what the fill does; unless it is a preview, does it in one transaction: the
    new items at the end of the list, the widened ones with their purposes."""
    room = room_left(len(items))
    summary = {
        "new": [name(c) for c in fill.new],
        "existing": [i.name for i in fill.existing],
        "widened": [w.item.name for w in fill.widen],
        "repeated": fill.repeated,
        "room": room,
    }
    if preview:
        return FillOut(**summary, added=[])
    try:
        ensure_room(len(fill.new), len(items))
    except NoRoom as error:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": "too_many_to_add", "room": error.room},
        )
    last = max((i.sort_order for i in items), default=-1)
    added = [
        OwnChecklistItem(
            tenant_id=user.tenant_id, country_id=country_id, sort_order=last + 1 + n, **fields(c)
        )
        for n, c in enumerate(fill.new)
    ]
    session.add_all(added)
    for widen in fill.widen:
        widen.item.purposes = widen.purposes
    await session.flush()
    for item in added:
        _audit(
            session, AuditAction.REFERENCE_CREATED, user, "checklist_item", item.id, item.name, via
        )
    for widen in fill.widen:
        item = widen.item
        _audit(
            session, AuditAction.REFERENCE_UPDATED, user, "checklist_item", item.id, item.name, via
        )
    await session.commit()
    return FillOut(**summary, added=[ItemOut.model_validate(i) for i in added])


# --- Workspace -----------------------------------------------------------------------


@router.get("")
async def list_countries(session: TenantSession) -> list[WorkspaceCount]:
    """Countries with a checklist, by the number of items in use, her own among them."""
    shared = await _counts(session, ChecklistItem)
    own = await _counts(session, OwnChecklistItem)
    return [
        WorkspaceCount(country_id=c, count=shared.get(c, 0) + own.get(c, 0), own=own.get(c, 0))
        for c in shared | own
    ]


@router.get("/{country_id}")
async def get_checklist(
    country_id: uuid.UUID,
    session: TenantSession,
    submission: Annotated[uuid.UUID | None, Query()] = None,
    purpose: Annotated[uuid.UUID | None, Query()] = None,
) -> Checklist:
    """The shared items in use and all the specialist's own. With a submission country
    or one of the specialist's purposes, only the items a case like that gets."""
    await _country(session, country_id)
    kind: PurposeKind | None = None
    if purpose is not None:
        visa_purpose = await session.get(VisaPurpose, purpose)
        if visa_purpose is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
        kind = visa_purpose.kind

    def kept(item: Item) -> bool:
        return (submission is None or for_submission(item, submission)) and (
            purpose is None or for_purpose(item, kind)
        )

    def out(items: list[Item]) -> list[ItemOut]:
        return [ItemOut.model_validate(i) for i in items if kept(i)]

    return Checklist(
        shared=out(await _items(session, ChecklistItem, country_id, active_only=True)),
        own=out(await _items(session, OwnChecklistItem, country_id)),
    )


@router.post("/{country_id}/items", status_code=status.HTTP_201_CREATED)
async def create_own_item(
    country_id: uuid.UUID, body: ItemIn, user: Specialist, session: TenantSession
) -> ItemOut:
    return await _create(
        session, user, OwnChecklistItem, country_id, body, tenant_id=user.tenant_id
    )


@router.post("/{country_id}/paste", response_model=FillOut)
async def paste_own_items(
    country_id: uuid.UUID, body: PasteIn, user: Specialist, session: TenantSession
) -> Any:
    """Each line of a pasted list is an item: required, for any submission country, for
    the purposes ticked. A line the list has adds no item but may widen its purposes."""
    await _country(session, country_id)
    try:
        names = parse_list(body.text)
    except LinesTooLong as error:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": "line_too_long", "lines": error.lines},
        )
    if not names:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "list_empty")
    if not body.preview:
        await _lock_list(session, OwnChecklistItem, country_id, user.tenant_id)
    items = await _items(session, OwnChecklistItem, country_id)
    return await _fill(
        session,
        user,
        country_id,
        items,
        plan_fill(names, str, items, body.purposes),
        name=str,
        fields=lambda name: {"name": name, "purposes": list(body.purposes)},
        via="paste",
        preview=body.preview,
    )


@router.post("/{country_id}/copy", response_model=FillOut)
async def copy_own_items(
    country_id: uuid.UUID, body: CopyIn, user: Specialist, session: TenantSession
) -> Any:
    """Her own items in use of another country, with all their fields and in their order.
    Another workspace's items are not seen (RLS), so its country has nothing to copy."""
    await _country(session, country_id)
    if body.source_id == country_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "copy_into_itself")
    await _country(session, body.source_id)
    source = await _items(session, OwnChecklistItem, body.source_id, active_only=True)
    if not source:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "nothing_to_copy")
    if not body.preview:
        await _lock_list(session, OwnChecklistItem, country_id, user.tenant_id)
    items = await _items(session, OwnChecklistItem, country_id)

    def item_name(item: Item) -> str:
        return item.name

    def fields(item: Item) -> dict[str, Any]:
        copied = {field: getattr(item, field) for field in COPIED}
        return {**copied, "purposes": list(item.purposes)}

    return await _fill(
        session,
        user,
        country_id,
        items,
        plan_fill(source, item_name, items),
        name=item_name,
        fields=fields,
        via="copy",
        preview=body.preview,
    )


@router.patch("/items/{item_id}")
async def update_own_item(
    item_id: uuid.UUID, body: ItemUpdate, user: Specialist, session: TenantSession
) -> ItemOut:
    return await _update(session, user, OwnChecklistItem, item_id, body)


@router.put("/{country_id}/order")
async def order_own_items(
    country_id: uuid.UUID, body: ItemOrder, user: Specialist, session: TenantSession
) -> list[ItemOut]:
    return await _reorder(session, user, OwnChecklistItem, country_id, body)


# --- Admin ---------------------------------------------------------------------------


@admin_router.get("")
async def admin_list_countries(session: SystemSession) -> list[ItemCount]:
    counts = await _counts(session, ChecklistItem)
    return [ItemCount(country_id=c, count=n) for c, n in counts.items()]


@admin_router.get("/{country_id}")
async def admin_get_checklist(country_id: uuid.UUID, session: SystemSession) -> list[ItemOut]:
    """Every shared item of the country, switched-off ones included."""
    await _country(session, country_id)
    return [ItemOut.model_validate(i) for i in await _items(session, ChecklistItem, country_id)]


@admin_router.post("/{country_id}/items", status_code=status.HTTP_201_CREATED)
async def create_shared_item(
    country_id: uuid.UUID, body: ItemIn, admin: Admin, session: SystemSession
) -> ItemOut:
    return await _create(session, admin, ChecklistItem, country_id, body)


@admin_router.patch("/items/{item_id}")
async def update_shared_item(
    item_id: uuid.UUID, body: ItemUpdate, admin: Admin, session: SystemSession
) -> ItemOut:
    return await _update(session, admin, ChecklistItem, item_id, body)


@admin_router.put("/{country_id}/order")
async def order_shared_items(
    country_id: uuid.UUID, body: ItemOrder, admin: Admin, session: SystemSession
) -> list[ItemOut]:
    return await _reorder(session, admin, ChecklistItem, country_id, body)
