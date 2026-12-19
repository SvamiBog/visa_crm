"""The retention register (backlog 3.16.1, EN-07): one list of every term, held against the
worker's jobs both ways and against docs/operations.md, a snapshot of the clients' data
rules, and one scheduled round that runs the rules of the workspaces' data workspace by
workspace."""

import dataclasses
import json
import logging
import re
import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app import worker
from app.core import import_jobs, passport_purge, retention
from app.core.retention import Runs, Whose
from app.core.retention_log import Tally
from tests.support.helpers import MakeUser, login
from tests.test_passport_purge import decided_client, entered_days_ago, questionnaire

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = Path(__file__).parent / "support" / "retention_rules.json"

# The worker's jobs that delete nothing: the bank's rates are kept for good (every payment
# of any date needs its rate), and an import writes the specialist's own data.
NOT_DELETING = {"rates.refresh", import_jobs.JOB_KIND}


def test_every_cleanup_of_the_worker_is_in_the_register_and_back():
    by_code = {rule.kind for rule in retention.RULES if rule.runs == Runs.CODE}
    assert by_code == set(worker.KINDS) - NOT_DELETING
    for rule in retention.RULES:
        # Only a rule the code carries out names a job, and that job is scheduled.
        assert (rule.kind is not None) == (rule.runs == Runs.CODE), rule.key
        if rule.kind is not None:
            assert worker.KINDS[rule.kind].every is not None, rule.key
            assert worker.KINDS[rule.kind].platform, rule.key


def test_the_rules_of_the_workspaces_data_are_the_ones_the_round_runs():
    runs_in_round = {r.key for r in retention.RULES if r.kind == retention.RUN_KIND}
    assert runs_in_round == set(retention.WORKSPACE_RULES)
    for key in runs_in_round:
        assert retention.BY_KEY[key].whose == Whose.WORKSPACE


def test_keys_are_unique_and_plain():
    keys = [rule.key for rule in retention.RULES]
    assert len(keys) == len(set(keys))
    assert all(re.fullmatch(r"[a-z][a-z_]*", key) for key in keys)


def _operations_table() -> dict[str, tuple[int, str]]:
    """The register's table of docs/operations.md: key → (version, who carries it out)."""
    text = (ROOT / "docs" / "operations.md").read_text(encoding="utf-8")
    section = text.split("## Сроки хранения", 1)[1].split("\n## ", 1)[0]
    rows = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        found = re.fullmatch(r"`([a-z_]+)`", cells[0]) if len(cells) > 2 else None
        if found:
            rows[found.group(1)] = (int(cells[1]), cells[-1])
    return rows


def test_docs_operations_list_every_rule_with_its_version_and_job():
    def runs(rule: retention.Rule) -> str:
        if rule.runs == Runs.CODE:
            return f"`{rule.kind}`"
        return "сайт сам не удаляет" if rule.runs == Runs.MANUAL else "срок не решён"

    assert _operations_table() == {rule.key: (rule.version, runs(rule)) for rule in retention.RULES}


def _plain(value: object) -> object:
    return value.isoformat() if hasattr(value, "isoformat") else value


def test_the_clients_data_rules_change_only_on_purpose():
    # A term of the clients' data is the specialist's decision, written in the annex to the
    # processing agreement: any change to one of these rules is a change of that annex.
    # Change the snapshot only with the decision, and raise the rule's version with it.
    current = {
        rule.key: {k: _plain(v) for k, v in dataclasses.asdict(rule).items() if k != "key"}
        for rule in retention.RULES
        if rule.whose == Whose.WORKSPACE
    }
    kept = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert current == kept, json.dumps(current, ensure_ascii=False, indent=2)


# --- The scheduled round ---------------------------------------------------------------


async def test_the_round_removes_what_is_due_in_every_workspace(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    people = []
    for email, name in (("anna@example.com", "Анна"), ("boris@example.com", "Борис")):
        await make_user(email)
        client.cookies.clear()
        await login(client, email)
        person = await decided_client(client, 7, name)
        await entered_days_ago(owner_engine, person["case_id"], 7)
        people.append((email, person))

    await retention.run_on_schedule()

    for email, person in people:
        client.cookies.clear()
        await login(client, email)
        assert (await questionnaire(client, person))["passport_number"] is None
    # Nothing more is due.
    assert await retention.run_on_schedule() == 0


async def test_a_workspace_that_fails_holds_neither_the_others_nor_the_round(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    broken = await make_user("anna@example.com")
    await login(client, "anna@example.com")
    kept = await decided_client(client, 7, "Анна")
    await entered_days_ago(owner_engine, kept["case_id"], 7)
    await make_user("boris@example.com")
    client.cookies.clear()
    await login(client, "boris@example.com")
    gone = await decided_client(client, 7, "Борис")
    await entered_days_ago(owner_engine, gone["case_id"], 7)

    async def passport(tenant_id: uuid.UUID, timezone: str, tally: Tally) -> int | None:
        if tenant_id == broken:
            raise RuntimeError("Анна KOVALEVA MP1234567")  # a message may quote a client
        return await passport_purge.purge_workspace(tenant_id, timezone, tally)

    monkeypatch.setitem(retention.WORKSPACE_RULES, "passport", passport)
    monkeypatch.setattr(logging.getLogger("app.core.retention"), "disabled", False)
    caplog.set_level(logging.INFO, logger="app.core.retention")

    await retention.run_on_schedule()

    assert (await questionnaire(client, gone))["passport_number"] is None
    client.cookies.clear()
    await login(client, "anna@example.com")
    assert (await questionnaire(client, kept))["passport_number"] == "MP1234567"
    assert f"Retention rule passport in workspace {broken} failed: RuntimeError" in caplog.text
    assert "KOVALEVA" not in caplog.text and "MP1234567" not in caplog.text
