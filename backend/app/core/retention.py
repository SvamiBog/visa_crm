"""The retention register (backlog 3.16.1, EN-07; docs/decisions/client-data-and-gdpr.md →
«Реестр сроков хранения и журнал удалений»; docs/operations.md → «Сроки хранения»).

Every kind of data the site keeps about clients, specialists and their work has a rule
here: what goes, whose it is, who decided the term, the event the term counts from, the
term, the notice and the postponement, what remains and how long the backups keep it, and
who carries it out. The terms of the clients' data are the specialist's, as their
controller: the site's terms are a standard she accepts with the annex «Сроки хранения» to
the processing agreement (EP-23a), and «Отложить» and «Удалить сейчас» are how she departs
from it for one client. The terms of the platform's own data are the platform's.

A rule the code carries out names the worker's job that does it. The rules of the
workspaces' data run in one job, `retention.run` (RUN_KIND): it goes through those rules
workspace by workspace, each in the workspace's own session, and a failure in one workspace
or rule does not hold the others. The platform's cleanups keep their own jobs (app/worker.py)
with their own pace. A rule the site does not carry out says so: «сайт сам не удаляет» (the
specialist deletes) or «срок не решён» (a debt of the register).

The rules are data, not code paths: the tests hold them against the worker's jobs both ways
and against the table of docs/operations.md, and a snapshot of the clients' data rules fails
on any change to them, so a change to a term is a decision, not a side effect.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from sqlalchemy import select

from app.core import passport_purge, retention_log
from app.core.config import get_settings
from app.core.db import get_sessionmaker, scope_to_system
from app.core.retention_log import Cleanup, Tally
from app.models import Tenant

logger = logging.getLogger(__name__)

# The worker's job that runs the rules of the workspaces' data (app/worker.py).
RUN_KIND = "retention.run"
# The worker's daily job of the platform's own cleanups that have no job of their own.
CLEAN_KIND = "retention.clean"
# Seconds between its rounds: a few a day, so a failed round delays a removal by hours.
RUN_EVERY = passport_purge.RUN_EVERY
# Scheduled jobs no worker runs any more: their waiting rows leave the queue (app/worker.py
# → schedule). `passport.purge` was the passport's own job before this register (4.1.2).
RETIRED_KINDS = frozenset({"passport.purge"})


class Whose(StrEnum):
    # The specialist's: her clients' data or her workspace's own.
    WORKSPACE = "workspace"
    # The platform's own: logins, sessions, its queue and its log.
    PLATFORM = "platform"


class Decided(StrEnum):
    # The specialist, the controller of her clients' data: the site's standard, accepted
    # with the annex «Сроки хранения» to the processing agreement (EP-23a).
    SPECIALIST = "specialist"
    # The platform, for its own data.
    PLATFORM = "platform"


class Runs(StrEnum):
    # A job of the worker deletes it (`Rule.kind`).
    CODE = "code"
    # The site does not delete it by itself: the specialist does, or «delete all data».
    MANUAL = "manual"
    # Its term is not decided yet: a debt of the register (docs/plan/architecture-plan.md).
    UNDECIDED = "undecided"


@dataclass(frozen=True)
class Rule:
    """One line of the register. The texts are for the reader of the code and the docs;
    the screens take theirs from the locales (`retention.rule.<key>.*`)."""

    key: str
    # Goes up with every change to what, when or how; the deletion log names it.
    version: int
    # What goes: the category of data and its fields or rows.
    data: str
    whose: Whose
    decided: Decided
    # The event the term counts from.
    counts_from: str
    term: str
    # When the specialist sees it coming, and how she can put it off ("" — no).
    notice: str
    postpone: str
    # What the run does, and what stays after it.
    action: str
    remains: str
    # How long the backups keep what was deleted (docs/backup.md).
    backups: str
    runs: Runs
    # The worker's job that carries it out (Runs.CODE only).
    kind: str | None = None
    # The day it started working on the platform; in production a rule may wait for its
    # own switch on top (the passport: PASSPORT_PURGE_FROM).
    since: date | None = None
    # Shown to the specialist in «Настройки» → «Сроки хранения» (backlog 3.16.2).
    for_specialist: bool = False


BACKUPS = (
    "Railway snapshots up to 3 months, point-in-time recovery about 4 weeks, the external "
    "backup in B2 up to 12 months (monthly copies), all encrypted"
)
NOT_IN_EXTERNAL_BACKUP = (
    "Railway snapshots up to 3 months and point-in-time recovery about 4 weeks; "
    "not in the external backup"
)

RULES: tuple[Rule, ...] = (
    Rule(
        key="passport",
        version=1,
        data=(
            "the client's passport: number, personal number, dates of issue and expiry, "
            "issuing authority, place of birth (passport_purge.PURGED_FIELDS)"
        ),
        whose=Whose.WORKSPACE,
        decided=Decided.SPECIALIST,
        counts_from="the client's latest visa decision, once no case of theirs is in work",
        term=(
            f"{passport_purge.AFTER_DECISION_DAYS} days, and not sooner than "
            f"{passport_purge.AFTER_ENTRY_DAYS} days after the result was entered"
        ),
        notice=f"«Требует внимания» {passport_purge.NOTICE_DAYS} days before",
        postpone=f"«Отложить» by {passport_purge.POSTPONE_DAYS} days, any number of times",
        action="clear the fields in the client's card",
        remains=(
            "the rest of the card: name, date of birth, nationality, sex, contacts, cases, "
            "visas, trips, payments, vault, consent and contract, notes"
        ),
        backups=BACKUPS,
        runs=Runs.CODE,
        kind=RUN_KIND,
        since=date(2026, 11, 24),
        for_specialist=True,
    ),
    Rule(
        key="import_upload",
        version=2,
        data=(
            "the workbook waiting for import with its sample, cards, check report and "
            "choices, sealed with the workspace's key (import_uploads)"
        ),
        whose=Whose.WORKSPACE,
        decided=Decided.SPECIALIST,
        counts_from="its last use; its upload",
        term="1 day after its last use, at most 7 days after its upload",
        notice="",
        postpone="",
        action="delete the row; «Отменить», the import and a new file delete it at once",
        remains="the import's history: file name, sheets, counts",
        backups=NOT_IN_EXTERNAL_BACKUP,
        runs=Runs.CODE,
        kind="imports.clean",
        # Version 2, with its 7 days after the upload; version 1 (a day after the last use)
        # has worked since 05.11.2026.
        since=date(2026, 12, 19),
        for_specialist=True,
    ),
    Rule(
        key="import_job",
        version=1,
        data="an import's run: kind, state, progress, error code, sealed report (import_jobs)",
        whose=Whose.WORKSPACE,
        decided=Decided.SPECIALIST,
        counts_from="the end of the run",
        term="1 hour",
        notice="",
        postpone="",
        action="delete the row; a run left running with no job to end it is ended first",
        remains="the import's history (import_runs)",
        backups=NOT_IN_EXTERNAL_BACKUP,
        runs=Runs.CODE,
        kind="imports.clean",
        since=date(2026, 12, 17),
    ),
    Rule(
        key="login_attempt",
        version=1,
        data="a failed login: the address's keyed hash and the time (login_client_tries)",
        whose=Whose.PLATFORM,
        decided=Decided.PLATFORM,
        counts_from="the attempt",
        term="1 hour (the hourly cleanup: at most 2 hours)",
        notice="",
        postpone="",
        action="delete the row; a right password deletes its address's row at once",
        remains="nothing",
        backups=NOT_IN_EXTERNAL_BACKUP,
        runs=Runs.CODE,
        kind="logins.clean",
        since=date(2026, 12, 17),
    ),
    Rule(
        key="job",
        version=1,
        data="a background job: kind, ids, attempts, error type (background_jobs)",
        whose=Whose.PLATFORM,
        decided=Decided.PLATFORM,
        counts_from="its end",
        term="7 days when done, 30 days when failed",
        notice="",
        postpone="",
        action="delete the row",
        remains="nothing",
        backups=BACKUPS,
        runs=Runs.CODE,
        kind="jobs.clean",
        since=date(2026, 12, 16),
    ),
    Rule(
        key="session",
        version=1,
        data=(
            "a sign-in session or an unfinished two-factor sign-in: the token's hash, the "
            "user, times (user_sessions)"
        ),
        whose=Whose.PLATFORM,
        decided=Decided.PLATFORM,
        counts_from="its expiry",
        term="the day of its expiry (the daily cleanup; a sign-in removes its user's at once)",
        notice="",
        postpone="",
        action="delete the row",
        remains="the sign-in in the audit log",
        backups=BACKUPS,
        runs=Runs.CODE,
        kind=CLEAN_KIND,
        since=date(2026, 12, 19),
    ),
    Rule(
        key="email_code",
        version=1,
        data="an email change waiting for its code: the new email, the code's hash (email_changes)",
        whose=Whose.PLATFORM,
        decided=Decided.PLATFORM,
        counts_from="the code's expiry or cancelling",
        term="1 day",
        notice="",
        postpone="",
        action="delete the row; a confirmed change deletes it at once",
        remains="the request and the change in the audit log",
        backups=BACKUPS,
        runs=Runs.CODE,
        kind=CLEAN_KIND,
        since=date(2026, 12, 19),
    ),
    Rule(
        key="activity_counter",
        version=1,
        data=(
            "a workspace's daily counter of the work: day, action, kind of record, role, "
            "count (workspace_activity_days)"
        ),
        whose=Whose.PLATFORM,
        decided=Decided.PLATFORM,
        counts_from="its day",
        term="13 months (a counter of exactly 13 months ago stays)",
        notice="",
        postpone="",
        action="delete the row; the workspace's deletion removes all of its counters",
        remains="nothing",
        backups=BACKUPS,
        runs=Runs.CODE,
        kind=CLEAN_KIND,
        since=date(2026, 12, 19),
    ),
    Rule(
        key="retention_run",
        version=1,
        data=(
            "the deletion log: rule, version, workspace, times, outcome, error type, counts "
            "(retention_runs)"
        ),
        whose=Whose.PLATFORM,
        decided=Decided.PLATFORM,
        counts_from="the end of the UTC year of the run",
        term="5 years (to the end of the fifth year after the year of the run)",
        notice="",
        postpone="",
        action="delete the row; nothing can delete it sooner (the table's trigger)",
        remains="nothing",
        backups=BACKUPS,
        runs=Runs.CODE,
        kind=CLEAN_KIND,
        since=date(2026, 12, 19),
    ),
    # The site does not delete these by itself: the specialist does, or «delete all data».
    Rule(
        key="card",
        version=1,
        data=(
            "the client's card with everything else in it: consultations, cases, visas, "
            "trips, bookings, queues, the package"
        ),
        whose=Whose.WORKSPACE,
        decided=Decided.SPECIALIST,
        counts_from="the last contact with the client",
        term="decided by the specialist (the notice to clients says 10 years, open: Ю7)",
        notice="",
        postpone="",
        action="the specialist deletes the card",
        remains="nothing of the client; the audit log keeps ids",
        backups=BACKUPS,
        runs=Runs.MANUAL,
    ),
    Rule(
        key="payment",
        version=1,
        data="the case's payments, prepayments, registrars' fees, partners' shares",
        whose=Whose.WORKSPACE,
        decided=Decided.SPECIALIST,
        counts_from="the end of the year of the payment",
        term="decided by the specialist (the notice to clients says 5 years, open: Ю7)",
        notice="",
        postpone="",
        action="the specialist deletes the payment or the card",
        remains="nothing",
        backups=BACKUPS,
        runs=Runs.MANUAL,
    ),
    Rule(
        key="contract_consent",
        version=1,
        data="the contract and the consent: dates and the files in the storage, encrypted",
        whose=Whose.WORKSPACE,
        decided=Decided.SPECIALIST,
        counts_from="the end of the contract",
        term="decided by the specialist (open: Ю7)",
        notice="",
        postpone="",
        action="the specialist deletes the file or the card",
        remains="nothing",
        backups=BACKUPS,
        runs=Runs.MANUAL,
    ),
    Rule(
        key="vault",
        version=1,
        data="the client's logins and passwords in the vault, encrypted",
        whose=Whose.WORKSPACE,
        decided=Decided.SPECIALIST,
        counts_from="the end of the work for the client",
        term="decided by the specialist",
        notice="",
        postpone="",
        action="the specialist deletes the entry or the card",
        remains="the audit log of reveals (ids only)",
        backups=BACKUPS,
        runs=Runs.MANUAL,
    ),
    Rule(
        key="note",
        version=1,
        data="the notes on the client's card",
        whose=Whose.WORKSPACE,
        decided=Decided.SPECIALIST,
        counts_from="the note",
        term="decided by the specialist",
        notice="",
        postpone="",
        action="the specialist deletes the note or the card",
        remains="nothing",
        backups=BACKUPS,
        runs=Runs.MANUAL,
    ),
    Rule(
        key="audit",
        version=1,
        data="the audit log: who did what and when, with the request's address (audit_events)",
        whose=Whose.PLATFORM,
        decided=Decided.PLATFORM,
        counts_from="the event",
        term="not decided (debt Д-78); the log cannot be changed",
        notice="",
        postpone="",
        action="none yet",
        remains="everything",
        backups=BACKUPS,
        runs=Runs.UNDECIDED,
    ),
)

BY_KEY: dict[str, Rule] = {rule.key: rule for rule in RULES}

# What a rule of the workspaces' data does in one workspace: how many it removed, or None
# when the rule does not work there today (the passport in production before its switch);
# the tally gets its numbers for the deletion log as it goes.
Execute = Callable[[uuid.UUID, str, Tally], Awaitable[int | None]]

# The rules `retention.run` carries out, in order.
WORKSPACE_RULES: dict[str, Execute] = {
    "passport": passport_purge.purge_workspace,
}


async def run_on_schedule() -> int:
    """One round of `retention.run`: each rule in each workspace, and a row of the deletion
    log for each that works there today; returns how many clients' data it removed. A
    failure of the whole round goes to the queue, which tries again within minutes. The
    manual run, `python -m app.cli purge-passports`, is this round too."""
    async with get_sessionmaker()() as session:
        scope_to_system(session)
        workspaces = (await session.execute(select(Tenant.id, Tenant.timezone))).all()
    total = 0
    for key, execute in WORKSPACE_RULES.items():
        rule = BY_KEY[key]
        removed = 0
        for tenant_id, timezone in workspaces:
            started_at = retention_log.now()
            tally = Tally()
            error = None
            try:
                done = await execute(tenant_id, timezone, tally)
            except Exception as failure:  # the next round tries this workspace again
                logger.warning(
                    "Retention rule %s in workspace %s failed: %s",
                    key,
                    tenant_id,
                    type(failure).__name__,
                )
                # The workspace's transaction rolled back: nothing of it was removed.
                tally.removed, tally.remaining, error = 0, tally.due, failure
                done = 0
            if done is None:
                continue  # the rule does not work here today: nothing to log
            removed += done
            await retention_log.write(key, rule.version, tenant_id, started_at, tally, error)
        if removed:
            logger.info("Retention rule %s removed data of %d clients", key, removed)
        total += removed
    return total


async def run_cleanups(*cleanups: tuple[str, Cleanup]) -> None:
    """Run platform's cleanups one after another, each in its own transaction with its rows
    of the deletion log; one that fails holds not the next, and the first failure goes on to
    the queue, which tries the job again."""
    failed: Exception | None = None
    for key, clean in cleanups:
        try:
            await retention_log.cleaned(key, BY_KEY[key].version, clean)
        except Exception as error:
            logger.warning("Retention cleanup %s failed: %s", key, type(error).__name__)
            failed = failed or error
    if failed is not None:
        raise failed


def works_from(rule: Rule) -> date | None:
    """The first day the rule works on this site; None while it is switched off. The
    passport's removal waits for PASSPORT_PURGE_FROM in production (backlog 2.8)."""
    if held_by_switch(rule):
        return get_settings().passport_purge_from
    return rule.since


def held_by_switch(rule: Rule) -> bool:
    """Whether an owner's switch decides the rule's first day on this site, so it may wait
    for a day to come. A rule's own `since` is its release: the code runs it from then, and
    on a stand whose clock stands earlier (STAND_TODAY) as well."""
    return rule.key == "passport" and get_settings().env == "production"
