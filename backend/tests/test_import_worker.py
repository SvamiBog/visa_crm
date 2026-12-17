"""The import runs in the worker (backlog 4.1.3, EN-05b): the file waiting for import and
its runs are rows of the database, sealed with the workspace's key, so a restart or a deploy
loses nothing, another copy of the web service answers the page, and an import broken off
is loaded again whole by the next worker."""

import asyncio
import os
import subprocess
import sys
import uuid
import zlib
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import worker
from app.core import import_jobs, import_runner, import_uploads, jobs
from app.core.data_import import WorkbookImport
from app.core.db import get_sessionmaker, scope_to_system, scope_to_tenant
from app.core.erase import erase_workspace
from app.core.vault import get_tenant_key, rekey_workspace
from tests.support.helpers import (
    CLOCK,
    PASSWORD,
    MakeUser,
    a_running_import,
    finished_import,
    login,
    run_imports,
    uploaded,
)
from tests.test_data_import import body

API = "/api/imports"
CLIENTS = [
    ["Код клиента", "Фамилия", "Имя", "Телефон"],
    ["K-1", "Петрова", "Анна", "+375291112233"],
    ["K-2", "Петров", "Игорь", "+375297778899"],
]
BLOBS = {
    "import_uploads": ("content", "sample", "cards", "report", "choices"),
    "import_jobs": ("result", "run_choices"),
}


async def count(engine: AsyncEngine, table: str, tenant_id: uuid.UUID) -> int:
    async with engine.connect() as conn:
        return await conn.scalar(
            text(f"SELECT count(*) FROM {table} WHERE tenant_id = :t"), {"t": tenant_id}
        )


async def checked(client: AsyncClient) -> str:
    """The path of a file waiting for import, checked: ready to be loaded."""
    path = f"{API}/uploads/{(await uploaded(client, body({'Клиенты': CLIENTS})))['id']}"
    job = await finished_import(client, await client.post(f"{path}/check", json={}))
    assert job["status"] == "done", job
    return path


async def runs(engine: AsyncEngine) -> list[dict]:
    async with engine.connect() as conn:
        result = await conn.execute(
            text("SELECT kind, status, error FROM import_jobs ORDER BY created_at")
        )
        return [dict(row._mapping) for row in result]


async def broken_off(engine: AsyncEngine, times: int) -> None:
    """The import's job was taken `times` times by workers that vanished: its lease ran out."""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE background_jobs SET state = 'running', attempts = :n, "
                "lease_id = gen_random_uuid(), locked_until = now() - interval '1 second' "
                "WHERE kind = 'import.run' AND state = 'queued'"
            ),
            {"n": times},
        )


async def test_a_file_uploaded_through_the_web_is_checked_and_loaded_by_another_process(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """The web keeps nothing in its memory: a worker in a process of its own reads the file,
    makes the cards and loads them; the web answers from the database."""
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    path = f"{API}/uploads/{(await uploaded(client, body({'Клиенты': CLIENTS})))['id']}"

    def worker_process() -> str:
        code = (
            "import asyncio\n"
            "from app import worker\n"
            "from app.core.import_jobs import JOB_KIND\n"
            "print(asyncio.run(worker.run_one({JOB_KIND: worker.KINDS[JOB_KIND]})))\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", code],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "WORKER_IN_WEB": "false"},
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
        return done.stdout.strip()

    started = await client.post(f"{path}/check", json={})
    assert await asyncio.to_thread(worker_process) == "True"
    job = (await client.get(f"{API}/jobs/{started.json()['id']}")).json()
    assert (job["status"], job["report"]["imported"]) == ("done", 2)
    assert (await client.get(f"{path}/cards")).json()[0]["name"] == "Петрова Анна"

    loading = await client.post(f"{path}/import", json={})
    assert await asyncio.to_thread(worker_process) == "True"
    job = (await client.get(f"{API}/jobs/{loading.json()['id']}")).json()
    assert job["status"] == "done" and job["report"]["id"] is not None
    assert await count(owner_engine, "contacts", tenant) == 2
    assert (await client.get(f"{API}/uploads/current")).json() is None


async def test_an_import_broken_off_leaves_nothing_and_the_next_worker_loads_it_whole(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
):
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    path = await checked(client)
    written, go = asyncio.Event(), asyncio.Event()
    run = WorkbookImport.run

    async def held(self, book):
        report = await run(self, book)
        written.set()
        await go.wait()
        return report

    monkeypatch.setattr(WorkbookImport, "run", held)
    started = await client.post(f"{API}/uploads/{path.rsplit('/', 1)[1]}/import", json={})

    # A deploy stops the worker when every row is written but not yet committed.
    working = asyncio.create_task(run_imports())
    await asyncio.wait_for(written.wait(), 30)
    working.cancel()
    with pytest.raises(asyncio.CancelledError):
        await working
    assert await count(owner_engine, "contacts", tenant) == 0
    assert (await client.get(f"{API}/jobs/{started.json()['id']}")).json()["status"] == "running"

    # The worker after it was killed (out of memory): its lease runs out, the next one takes it.
    go.set()
    await broken_off(owner_engine, 1)
    job = await finished_import(client, started)
    assert job["status"] == "done"
    assert await count(owner_engine, "contacts", tenant) == 2
    assert await count(owner_engine, "import_runs", tenant) == 1


async def test_an_import_broken_off_four_times_in_a_row_has_failed(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    path = await checked(client)
    started = await client.post(f"{path}/import", json={})

    # The first try and three starts again ended with their workers gone.
    await broken_off(owner_engine, 1 + import_runner.RESTARTS)
    job = await finished_import(client, started)

    assert (job["status"], job["error"]) == ("failed", "import_failed")
    assert await count(owner_engine, "contacts", tenant) == 0
    # The file stays: she may try again.
    assert (await client.get(f"{API}/uploads/current")).json()["checked"] is True


async def test_an_import_broken_off_three_times_is_still_started_again(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    # The first try and two starts again were lost; the third start again loads it.
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    path = await checked(client)
    started = await client.post(f"{path}/import", json={})
    await broken_off(owner_engine, import_runner.RESTARTS)
    job = await finished_import(client, started)
    assert job["status"] == "done"
    assert await count(owner_engine, "contacts", tenant) == 2


async def test_an_import_past_its_hour_fails_whole_and_is_not_tried_again(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
):
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    path = await checked(client)
    run = WorkbookImport.run

    async def slow(self, book):
        report = await run(self, book)
        await asyncio.sleep(5)  # every row written, the hour is over before the end
        return report

    monkeypatch.setattr(WorkbookImport, "run", slow)
    monkeypatch.setattr(import_runner, "TIMEOUT", 0.5)
    job = await finished_import(client, await client.post(f"{path}/import", json={}))

    assert (job["status"], job["error"]) == ("failed", "import_failed")
    assert await count(owner_engine, "contacts", tenant) == 0
    async with owner_engine.connect() as conn:
        queued = await conn.scalar(
            text("SELECT state FROM background_jobs WHERE kind = 'import.run'")
        )
    assert queued == "done"


async def test_a_run_whose_job_was_given_up_is_ended_by_the_cleanup(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    # Its job gave up without a word from the run (the worker died on its last attempt):
    # the run said «running» for good, and deletions waited for it.
    await make_user("spec@example.com")
    await login(client, "spec@example.com")
    path = await checked(client)
    other = await make_user("other@example.com")
    left = await a_running_import(owner_engine, other)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO background_jobs (id, tenant_id, kind, state, payload, attempts, "
                "error, finished_at) VALUES (gen_random_uuid(), :tenant, 'import.run', "
                "'failed', jsonb_build_object('run', CAST(:run AS text)), 6, "
                "'lease_expired', now())"
            ),
            {"tenant": other, "run": str(left)},
        )
    # A run still in the queue is left alone.
    waiting = (await client.post(f"{path}/import", json={})).json()["id"]

    cleanup = {"imports.clean": worker.KINDS["imports.clean"]}
    await worker.schedule(cleanup)
    assert await worker.run_one(cleanup)

    async with owner_engine.connect() as conn:
        rows = await conn.execute(text("SELECT id, status, error FROM import_jobs"))
        status = {row.id: (row.status, row.error) for row in rows}
    assert status[left] == ("failed", "import_failed")
    assert status[uuid.UUID(waiting)] == ("running", None)


async def test_the_database_holds_nothing_of_the_file_in_plain_text(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await make_user("spec@example.com")
    other = await make_user("other@example.com")
    await login(client, "spec@example.com")
    upload = await uploaded(client, body({"Клиенты": CLIENTS}, file_name="clients.xlsx"))
    path = f"{API}/uploads/{upload['id']}"
    await finished_import(client, await client.post(f"{path}/sample"))
    await finished_import(
        client, await client.post(f"{path}/check", json={"choices": {"purpose": {"x": "skip"}}})
    )

    async with get_sessionmaker()() as session:
        scope_to_system(session)
        key = await get_tenant_key(session, tenant)
    sealed = 0
    async with owner_engine.connect() as conn:
        for table, fields in BLOBS.items():
            found = await conn.execute(
                text(f"SELECT * FROM {table} WHERE tenant_id = :t"), {"t": tenant}
            )
            for row in found.mappings():
                plain = " ".join(str(v) for k, v in row.items() if k not in fields)
                assert "Петров" not in plain and "+375" not in plain
                for field in fields:
                    blob = row[field]
                    if blob is None:
                        continue
                    assert b"\xd0\x9f\xd0\xb5\xd1\x82" not in blob  # «Пет» in UTF-8
                    with pytest.raises(zlib.error):
                        zlib.decompress(blob)
                    # Sealed with the workspace's key, bound to the workspace and the row.
                    import_uploads.unseal(key, tenant, row["id"], field, blob)
                    with pytest.raises(InvalidTag):
                        import_uploads.unseal(key, other, row["id"], field, blob)
                    sealed += 1
    # The file, the sample, the cards, the report and the choices; the check's report and
    # choices of its run.
    assert sealed == 7


async def test_another_workspace_and_an_employee_see_no_file_and_no_run(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await make_user("spec@example.com")
    other = await make_user("other@example.com")
    await make_user("olga@example.com", "employee", tenant_id=tenant)
    await login(client, "spec@example.com")
    await checked(client)
    async with owner_engine.connect() as conn:
        employee = await conn.scalar(text("SELECT id FROM users WHERE email = 'olga@example.com'"))

    sessions = get_sessionmaker()
    for scope, employee_id in ((other, None), (tenant, employee)):
        async with sessions() as session:
            scope_to_tenant(session, scope, employee_id)
            for table in BLOBS:
                assert await session.scalar(text(f"SELECT count(*) FROM {table}")) == 0
    async with sessions() as session:
        scope_to_tenant(session, tenant)
        assert await session.scalar(text("SELECT count(*) FROM import_uploads")) == 1


async def test_the_file_goes_once_loaded_and_with_the_workspaces_data_or_key(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    sessions = get_sessionmaker()

    path = await checked(client)
    await finished_import(client, await client.post(f"{path}/import", json={}))
    assert await count(owner_engine, "import_uploads", tenant) == 0

    await checked(client)
    async with sessions() as session:
        scope_to_tenant(session, tenant)
        await erase_workspace(session, tenant)
        await session.commit()
    assert await count(owner_engine, "import_uploads", tenant) == 0
    assert await count(owner_engine, "import_jobs", tenant) == 0

    # A new key after a leak (rekey-after-leak): what was sealed with the old one goes.
    await checked(client)
    async with sessions() as session:
        scope_to_system(session)
        await rekey_workspace(session, tenant)
        await session.commit()
    assert await count(owner_engine, "import_uploads", tenant) == 0
    assert await count(owner_engine, "import_jobs", tenant) == 0


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE tenants SET is_active = false WHERE id = :t",
        "UPDATE tenants SET modules = array_remove(modules, 'clients') WHERE id = :t",
        "UPDATE users SET is_active = false WHERE tenant_id = :t",
    ],
    ids=["blocked", "module_taken_away", "owner_deactivated"],
)
async def test_an_import_of_a_workspace_that_may_no_longer_import_does_not_start(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine, change: str
):
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    path = await checked(client)
    await client.post(f"{path}/import", json={})

    # The admin acts while the import waits in the queue.
    async with owner_engine.begin() as conn:
        await conn.execute(text(change), {"t": tenant})
    assert await run_imports()

    assert (await runs(owner_engine))[-1] == {
        "kind": "import",
        "status": "failed",
        "error": "import_failed",
    }
    assert await count(owner_engine, "contacts", tenant) == 0


async def test_the_page_sees_how_far_a_run_is_while_it_runs(
    client: AsyncClient, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
):
    """Any copy of the web answers: the worker writes the progress into the run's row."""
    await make_user("spec@example.com")
    await login(client, "spec@example.com")
    monkeypatch.setattr(import_runner, "SYNC_EVERY", 0.05)
    counted, go = asyncio.Event(), asyncio.Event()
    row = WorkbookImport._row

    async def held(self, *args) -> None:
        # At its first row the run has counted the file's rows.
        counted.set()
        await go.wait()
        await row(self, *args)

    monkeypatch.setattr(WorkbookImport, "_row", held)
    path = f"{API}/uploads/{(await uploaded(client, body({'Клиенты': CLIENTS})))['id']}"
    started = await client.post(f"{path}/check", json={})
    working = asyncio.create_task(run_imports())
    await asyncio.wait_for(counted.wait(), 30)

    url = f"{API}/jobs/{started.json()['id']}"
    for _ in range(200):
        job = (await client.get(url)).json()
        if job["rows_total"]:
            break
        await asyncio.sleep(0.05)
    assert (job["status"], job["rows_total"]) == ("running", 2)

    go.set()
    assert await working
    assert (await client.get(url)).json()["status"] == "done"


async def test_a_stop_for_a_change_is_seen_by_the_run_before_the_change_ends(
    client: AsyncClient, make_user: MakeUser, owner_engine: AsyncEngine
):
    """The base currency and «delete all data» wait for the rows a check holds: the mark
    that stops it is committed at once, not with the change (stop_now)."""
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    path = f"{API}/uploads/{(await uploaded(client, body({'Клиенты': CLIENTS})))['id']}"
    await client.post(f"{path}/check", json={})

    async with get_sessionmaker()() as change:
        scope_to_tenant(change, tenant)
        await change.execute(text("SELECT 1"))  # the change's transaction is open
        await import_jobs.stop_now(tenant)
        async with owner_engine.connect() as conn:
            marked = await conn.scalar(text("SELECT bool_and(stop_requested) FROM import_jobs"))
        await change.rollback()
    assert marked is True


async def test_all_data_is_deleted_while_a_check_runs_and_the_check_stops(
    client: AsyncClient,
    make_user: MakeUser,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
):
    """«Удалить все данные» does not wait for a check: the check's rows refer to the owner's
    account, and the erasure no longer waits on them (it failed after 10 s before)."""
    tenant = await make_user("spec@example.com")
    await login(client, "spec@example.com")
    await client.post("/api/contacts", json={"last_name": "Ковалёва", "first_name": "Анна"})
    monkeypatch.setattr(import_runner, "SYNC_EVERY", 0.05)
    reading, go = asyncio.Event(), asyncio.Event()
    row = WorkbookImport._row

    async def held(self, *args) -> None:
        reading.set()
        await go.wait()
        await row(self, *args)

    monkeypatch.setattr(WorkbookImport, "_row", held)
    path = f"{API}/uploads/{(await uploaded(client, body({'Клиенты': CLIENTS})))['id']}"
    await client.post(f"{path}/check", json={})
    working = asyncio.create_task(run_imports())
    await asyncio.wait_for(reading.wait(), 30)

    erased = await asyncio.wait_for(
        client.post("/api/workspace/erase", json={"password": PASSWORD, "code": CLOCK.next_code()}),
        8,
    )
    assert erased.status_code == 204, erased.text
    go.set()
    assert await working
    assert await count(owner_engine, "contacts", tenant) == 0
    assert await count(owner_engine, "import_jobs", tenant) == 0
    assert await count(owner_engine, "import_uploads", tenant) == 0


async def test_a_workspace_session_adds_only_its_own_workspaces_jobs(
    make_user: MakeUser, client: AsyncClient
):
    tenant = await make_user("spec@example.com")
    other = await make_user("other@example.com")
    async with get_sessionmaker()() as session:
        scope_to_tenant(session, tenant)
        with pytest.raises(ValueError):
            await jobs.enqueue(session, "import.run", tenant_id=other, payload={})
        with pytest.raises(ValueError):
            await jobs.enqueue(session, "import.run", payload={})
        assert await jobs.enqueue(session, "import.run", tenant_id=tenant, payload={})
        await session.rollback()
