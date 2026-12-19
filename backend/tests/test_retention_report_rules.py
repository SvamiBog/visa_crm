"""What one row of the admin's «Сроки хранения» table says about a rule's runs, and whether a
rule works (backlog 3.16.2; app/core/retention_report.py). Pure functions, no database."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from app.core import retention
from app.core.config import get_settings
from app.core.retention_report import Run, State, summarize, switch

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
SIX_HOURS = 6 * 3600


def _run(hours_ago: float, outcome: str = "done", removed: int = 0, remaining: int = 0) -> Run:
    return Run(NOW - timedelta(hours=hours_ago), outcome, removed, remaining)


def test_a_rule_that_never_ran_shows_no_run_and_is_not_late_soon_after_its_start():
    summary = summarize([], NOW, SIX_HOURS, since=NOW - timedelta(hours=12))

    assert (summary.last_run, summary.outcome, summary.removed, summary.overdue) == (
        None,
        None,
        0,
        0,
    )
    assert not summary.stale


def test_a_rule_that_never_ran_two_intervals_after_its_start_is_late():
    """A rule that works but has never run is the worst kind of late (the lawyer's review of
    the branch, 19.12.2026): it counts from when it should have started running."""
    summary = summarize([], NOW, SIX_HOURS, since=NOW - timedelta(hours=12, minutes=1))

    assert summary.last_run is None
    assert summary.stale


def test_the_removed_add_up_over_the_period_and_overdue_is_what_the_latest_run_left():
    runs = [_run(1, "partial", removed=2, remaining=3), _run(7, removed=4), _run(13, removed=1)]

    summary = summarize(runs, NOW, SIX_HOURS)

    assert (summary.removed, summary.overdue, summary.outcome) == (7, 3, "partial")
    assert summary.last_run == runs[0].started_at


def test_failures_in_a_row_count_back_to_the_last_good_run():
    runs = [_run(1, "failed"), _run(7, "failed"), _run(13), _run(19, "failed")]

    summary = summarize(runs, NOW, SIX_HOURS)

    assert summary.failed_in_row == 2
    assert summary.last_good == runs[2].started_at
    # The failure is still going on: it is not «an error that passed».
    assert summary.had_error_on is None


def test_failures_through_the_whole_period_have_no_last_good_run():
    summary = summarize([_run(1, "failed"), _run(7, "failed")], NOW, SIX_HOURS)

    assert (summary.failed_in_row, summary.last_good) == (2, None)


def test_an_error_that_passed_is_shown_with_its_day():
    runs = [_run(1), _run(7, "failed"), _run(13, "failed")]

    summary = summarize(runs, NOW, SIX_HOURS)

    assert summary.failed_in_row == 0
    assert summary.had_error_on == runs[1].started_at


def test_a_partial_run_is_not_a_failure_in_a_row():
    summary = summarize([_run(1, "partial", remaining=1), _run(7, "failed")], NOW, SIX_HOURS)

    assert summary.failed_in_row == 0
    assert summary.had_error_on == NOW - timedelta(hours=7)


@pytest.mark.parametrize(("hours_ago", "stale"), [(11.9, False), (12, False), (12.1, True)])
def test_a_last_run_older_than_two_intervals_is_late(hours_ago, stale):
    assert summarize([_run(hours_ago)], NOW, SIX_HOURS).stale is stale


def test_a_run_before_the_period_still_counts_as_the_last_one():
    older = NOW - timedelta(days=40)

    summary = summarize([], NOW, SIX_HOURS, older)

    assert (summary.last_run, summary.outcome, summary.removed) == (older, None, 0)
    assert summary.stale


def _rule(since: date | None) -> retention.Rule:
    return replace(retention.BY_KEY["job"], since=since)


def test_a_rule_with_no_start_day_is_off():
    assert switch(_rule(None), date(2026, 12, 19)).state == State.OFF


def test_a_rule_released_after_a_stands_fixed_day_works_from_that_day():
    # A stand's clock stands before the rule's release (STAND_TODAY): the code runs the rule
    # there anyway, nothing but the production switch waits for a day.
    found = switch(_rule(date(2027, 1, 10)), date(2026, 12, 19), date(2026, 6, 1))

    assert (found.state, found.since) == (State.ON, date(2026, 12, 19))


def test_only_the_switch_in_production_makes_a_rule_wait_for_its_day(monkeypatch):
    later = date(2027, 1, 5)
    settings = get_settings().model_copy(update={"env": "production", "passport_purge_from": later})
    monkeypatch.setattr(retention, "get_settings", lambda: settings)

    found = switch(retention.BY_KEY["passport"], date(2026, 12, 19), date(2026, 6, 1))

    assert (found.state, found.since) == (State.FROM, later)


def test_a_rule_that_works_counts_from_the_later_of_its_start_and_the_workspace():
    today = date(2026, 12, 19)
    rule = _rule(date(2026, 12, 1))

    assert switch(rule, today, date(2026, 6, 1)).since == date(2026, 12, 1)
    assert switch(rule, today, date(2026, 12, 10)).since == date(2026, 12, 10)
    assert switch(rule, today).since == date(2026, 12, 1)
    assert switch(rule, today).state == State.ON


LOCALES = Path(__file__).resolve().parents[2] / "frontend" / "src" / "locales"
PLURALS = {"ru": ("one", "few", "many", "other"), "en": ("one", "other")}


@pytest.mark.parametrize("language", ["ru", "en"])
def test_every_rule_a_block_shows_has_its_texts(language):
    keys = json.loads((LOCALES / f"{language}.json").read_text("utf-8"))
    wanted = []
    for rule in retention.RULES:
        name = f"retention.rule.{rule.key}"
        if rule.kind is not None:  # a row of the admin's table
            wanted += [name, f"retention.term.{rule.key}"]
        if rule.for_specialist:  # a rule of the specialist's block
            wanted += [name] + [f"{name}.{part}" for part in ("fields", "when", "offHint")]
            wanted += [f"{name}.fromHint"]
            wanted += [f"{name}.removed_{form}" for form in PLURALS[language]]
    missing = [key for key in wanted if not keys.get(key, "").strip()]
    assert not missing


def test_a_rules_note_is_in_both_languages_and_the_passport_says_what_it_leaves():
    """`.note`, where a rule has one, says what the rule does not delete: the passport of a
    client with no visa decision (the lawyer's review of the branch, 19.12.2026)."""
    notes = {
        language: {
            key
            for key in json.loads((LOCALES / f"{language}.json").read_text("utf-8"))
            if key.startswith("retention.rule.") and key.endswith(".note")
        }
        for language in ("ru", "en")
    }
    assert notes["ru"] == notes["en"]
    assert "retention.rule.passport.note" in notes["ru"]
