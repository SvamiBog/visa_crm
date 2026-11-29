"""Which items of a document checklist a case gets (backlog 2.2; the package check of a
case, 2.3, goes by the same rule), and how a specialist fills her own list fast (2.18).

An item is for any submission country unless it names one, and for any purpose unless
it lists purpose kinds: then only for a case whose visa purpose is of one of those kinds.
A purpose the specialist has not given a kind gets only the items for any purpose.

Filling (2.18): a pasted list or another country's own items are added at once. A name
already in the country's own list (case aside, switched-off items too) adds no item, and
a list holds at most MAX_ITEMS items: what does not fit is refused as a whole.
"""

import re
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

from app.models import PurposeKind

_ORDER = {kind: i for i, kind in enumerate(PurposeKind)}

# Per country and list: a consulate's list is a page or two.
MAX_ITEMS = 200
# An item's name, as the column holds it.
MAX_NAME = 200

# A bullet or a number in front of a pasted line: «-», «•», «1.», «1)», «1.2.».
# A number with no dot or bracket after it is part of the name («2 фото»), and so is
# one with a digit right after the dot («3.5×4.5»).
_MARKER = re.compile(r"^(?:(?:[-‐–—•·∙*▪◦●○■□‣⁃]+|\d{1,3}\)|(?:\d{1,3}\.)+(?!\d))\s*)+")
# Invisible characters Word and notes apps leave in copied text.
_INVISIBLE = dict.fromkeys(map(ord, "﻿​‌‍⁠"))


class Scoped(Protocol):
    @property
    def submission_id(self) -> uuid.UUID | None: ...

    @property
    def purposes(self) -> Sequence[PurposeKind]: ...


def for_submission(item: Scoped, submission_id: uuid.UUID) -> bool:
    return item.submission_id is None or item.submission_id == submission_id


def for_purpose(item: Scoped, purpose: PurposeKind | None) -> bool:
    return not item.purposes or purpose in item.purposes


def applies(item: Scoped, submission_id: uuid.UUID, purpose: PurposeKind | None) -> bool:
    """The item is in the checklist of a case submitted there for a purpose of this kind."""
    return for_submission(item, submission_id) and for_purpose(item, purpose)


def normalize_purposes(kinds: Iterable[PurposeKind | str]) -> list[PurposeKind]:
    """Each kind once, in the order of PurposeKind."""
    return sorted({PurposeKind(k) for k in kinds}, key=_ORDER.__getitem__)


# --- Filling the own list (2.18) ------------------------------------------------------


class Named(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def purposes(self) -> Sequence[PurposeKind]: ...


class LinesTooLong(ValueError):
    """Lines of a pasted list (numbered from 1, blank ones counted) longer than an item's
    name may be."""

    def __init__(self, lines: list[int]) -> None:
        super().__init__(lines)
        self.lines = lines


class NoRoom(ValueError):
    """The items to add do not fit in the list: only `room` more do."""

    def __init__(self, room: int) -> None:
        super().__init__(room)
        self.room = room


@dataclass(frozen=True)
class Widen[I]:
    """An existing item that gets more purposes: `purposes` is its new list."""

    item: I
    purposes: list[PurposeKind]


@dataclass(frozen=True)
class Fill[T, I]:
    """What adding these candidates to a list does."""

    # The candidates to add, each name once, in their order.
    new: list[T]
    # The list's items the candidates already have, each once, in the candidates' order.
    existing: list[I]
    # Existing items whose purposes grow (a paste with purposes ticked).
    widen: list[Widen[I]]
    # Candidates that repeat an earlier one.
    repeated: int


def name_key(name: str) -> str:
    """Two names are one item when they differ only in case and spaces."""
    return " ".join(name.split()).casefold()


def clean_line(line: str) -> str:
    """A pasted line as an item's name: without the bullet or number in front and the
    spaces around, inner runs of spaces as one."""
    text = " ".join(line.translate(_INVISIBLE).split())
    return _MARKER.sub("", text).strip()


def parse_list(text: str) -> list[str]:
    """The names of a pasted list: each non-blank line, in order (repeats kept: the plan
    drops them). Raises LinesTooLong when a line is longer than an item's name may be."""
    names: list[str] = []
    too_long: list[int] = []
    for number, line in enumerate(text.splitlines(), start=1):
        name = clean_line(line)
        if len(name) > MAX_NAME:
            too_long.append(number)
        elif name:
            names.append(name)
    if too_long:
        raise LinesTooLong(too_long)
    return names


def plan_fill[T, I: Named](
    candidates: Sequence[T],
    name: Callable[[T], str],
    existing: Sequence[I],
    purposes: Sequence[PurposeKind] = (),
) -> Fill[T, I]:
    """What to add to a list that has `existing` items. A candidate whose name the list
    already has, or that repeats an earlier candidate, adds nothing. With `purposes`, an
    existing item it matches gets those it lacks, unless it is for any purpose already."""
    listed: dict[str, list[I]] = {}
    for item in existing:
        listed.setdefault(name_key(item.name), []).append(item)
    seen: set[str] = set()
    new: list[T] = []
    matched: list[str] = []
    repeated = 0
    for candidate in candidates:
        key = name_key(name(candidate))
        if key in seen:
            repeated += 1
            continue
        seen.add(key)
        if key in listed:
            matched.append(key)
        else:
            new.append(candidate)
    widen: list[Widen[I]] = []
    if purposes:
        for key in matched:
            # An item for any purpose already covers the ticked ones.
            for item in (i for i in listed[key] if i.purposes):
                wider = normalize_purposes([*item.purposes, *purposes])
                if len(wider) > len(set(item.purposes)):
                    widen.append(Widen(item, wider))
    return Fill(new=new, existing=[listed[k][0] for k in matched], widen=widen, repeated=repeated)


def room_left(have: int) -> int:
    """How many more items a list of `have` items takes."""
    return max(MAX_ITEMS - have, 0)


def ensure_room(adding: int, have: int) -> None:
    """Raises NoRoom when `adding` items do not fit in a list of `have`."""
    room = room_left(have)
    if adding > room:
        raise NoRoom(room)
