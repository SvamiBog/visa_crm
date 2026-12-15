"""Exchange rates of the National Bank of the Republic of Belarus (api.nbrb.by), kept on
the site.

A rate is BYN for one unit of a currency. The site asks the bank itself, a scheduled job of
the worker every few hours (`refresh_on_schedule`, app/worker.py, backlog 4.1.2), for
today's rate of each currency the CRM keeps; every rate it gets stays in `exchange_rates`,
shared by all workspaces (the system scope writes it, any scope reads it). Requests — a
case's finances, the import of a file — never ask the bank: they take the latest rate the
site has, whatever the day of the payment (owner's decision of 2026-10-28,
docs/decisions.md). A whole history in a file needed a request to the bank per day and took
minutes. A rate is only a suggestion: payments keep their own, which the specialist may
correct.
"""

import asyncio
import json
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from app.core.clock import DEFAULT_TIMEZONE, today_in
from app.core.config import get_settings
from app.core.db import get_sessionmaker, scope_to_system
from app.core.finance import converted
from app.core.money import CURRENCIES
from app.models import ExchangeRate

logger = logging.getLogger(__name__)

NBRB_URL = "https://api.nbrb.by/exrates/rates/{code}?parammode=2&ondate={day}"
RATE_PLACES = Decimal("0.000001")
ONE = Decimal("1")
# The currencies the site keeps a rate of: all the CRM keeps accounts in but BYN.
KEPT = tuple(c for c in CURRENCIES if c != "BYN")
# The bank sets a day's rate once; asking a few times a day catches it soon after.
REFRESH_EVERY = 3 * 3600  # seconds
# A currency the bank did not give is asked for again sooner: it often answers on a retry.
RETRY_MISSING = 600  # seconds
# Seconds the process trusts its copy of a currency's latest rate before it reads the
# database again: the worker may run in another process and write the new rates there.
REREAD_AFTER = 600
# The latest rate of each currency, with its day, and when this process last read it from
# the database (time.monotonic()). `refresh` keeps both when it runs in this process.
_latest: dict[str, tuple[date, Decimal]] = {}
_read_at: dict[str, float] = {}
# The currencies a request of this process is reading from the database now: the others
# take the copy meanwhile, so the reads do not take a connection each.
_reading: set[str] = set()


class RateUnavailable(RuntimeError):
    """The site has no rate of the currency yet (the bank has not been reached since)."""


def _fetch(currency: str, day: date) -> Decimal:
    """BYN for one unit; the bank quotes some currencies per 10 or 100 units."""
    url = NBRB_URL.format(code=currency, day=day.isoformat())
    try:
        with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 — fixed host
            body = json.loads(response.read(), parse_float=Decimal)
    except (OSError, ValueError, urllib.error.URLError) as error:
        raise RateUnavailable(currency) from error
    try:
        rate = Decimal(body["Cur_OfficialRate"]) / Decimal(body["Cur_Scale"])
    except (KeyError, TypeError, ArithmeticError) as error:
        raise RateUnavailable(currency) from error
    if rate <= 0:
        raise RateUnavailable(currency)
    return rate.quantize(RATE_PLACES)


async def refresh(today: date) -> list[str]:
    """Ask the bank for today's rate of each kept currency and keep it; returns the
    currencies the bank did not give, which keep the rate the site had."""
    found: dict[str, Decimal] = {}
    for currency in KEPT:
        try:
            found[currency] = await asyncio.to_thread(_fetch, currency, today)
        except RateUnavailable:
            logger.warning("National Bank rate of %s for %s not received", currency, today)
    missing = [c for c in KEPT if c not in found]
    if not found:
        return missing
    async with get_sessionmaker()() as session:
        scope_to_system(session)
        await session.execute(
            insert(ExchangeRate)
            .values([{"currency": c, "on_date": today, "rate": r} for c, r in found.items()])
            .on_conflict_do_nothing()
        )
        await session.commit()
    for currency, rate in found.items():
        held = _latest.get(currency)
        if held is None or held[0] <= today:
            _latest[currency] = (today, rate)
            _read_at[currency] = time.monotonic()
    return missing


async def refresh_on_schedule() -> float:
    """One scheduled run of the worker: refresh today's rates; returns the seconds until the
    next run. A stand with a fixed date (STAND_TODAY) keeps the demo rates `seed-demo` gave
    it and never asks the bank: the same numbers every day, and no network needed (backlog
    3.11.2)."""
    if get_settings().stand_today is not None:
        return REFRESH_EVERY
    try:
        missing = await refresh(today_in(DEFAULT_TIMEZONE))
    except Exception as error:  # the next run tries again; requests use what is kept
        logger.warning("Refreshing the rates failed: %s", type(error).__name__)
        missing = list(KEPT)
    return RETRY_MISSING if missing else REFRESH_EVERY


async def latest(currency: str) -> tuple[date, Decimal]:
    """The site's latest rate of the currency and its day; never asks the bank. Read from
    the database again once this process's copy is older than REREAD_AFTER; while one
    request reads it, or when the database does not answer, the copy is served."""
    held = _latest.get(currency)
    if held is not None and (
        currency in _reading
        or time.monotonic() - _read_at.get(currency, -REREAD_AFTER) < REREAD_AFTER
    ):
        return held
    _reading.add(currency)
    try:
        async with get_sessionmaker()() as session:
            scope_to_system(session)
            row = (
                await session.execute(
                    select(ExchangeRate.on_date, ExchangeRate.rate)
                    .where(ExchangeRate.currency == currency)
                    .order_by(ExchangeRate.on_date.desc())
                    .limit(1)
                )
            ).first()
    except (SQLAlchemyError, OSError) as error:
        if held is None:
            raise
        # The copy is still a rate the bank gave; the next request reads again.
        logger.warning("Reading the latest rate failed: %s", type(error).__name__)
        return held
    finally:
        _reading.discard(currency)
    _read_at[currency] = time.monotonic()
    if row is not None and (held is None or row.on_date >= held[0]):
        held = _latest[currency] = (row.on_date, row.rate)
    if held is None:
        raise RateUnavailable(currency)
    return held


async def byn_rate(currency: str) -> Decimal:
    """BYN for one unit: the site's latest rate."""
    if currency == "BYN":
        return ONE
    return (await latest(currency))[1]


def cross_rate(currency: str, base: str, byn: Mapping[str, Decimal]) -> Decimal:
    """Units of the base currency for one unit of `currency`, through BYN: `byn` holds BYN
    for one unit of each currency but BYN itself. Six places, like the bank's."""
    if currency == base:
        return ONE
    rate = ONE if currency == "BYN" else byn[currency]
    if base != "BYN":
        rate = rate / byn[base]
    return rate.quantize(RATE_PLACES)


async def convert(amount: Decimal, currency: str, into: str) -> Decimal:
    """An amount in another currency at the site's latest rates (through BYN), rounded
    once (finance.converted); RateUnavailable without a rate."""
    return converted(
        amount, currency, into, {c: await byn_rate(c) for c in {currency, into} - {"BYN"}}
    )


async def rate_to_base(currency: str, base: str) -> Decimal:
    """Units of the base currency for one unit of `currency` (through BYN)."""
    if currency == base:
        return ONE
    needed = {currency, base} - {"BYN"}
    return cross_rate(currency, base, {c: await byn_rate(c) for c in needed})
