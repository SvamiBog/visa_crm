"""What the tests share besides the fixtures of tests/conftest.py: the test clocks,
signing in with the second factor, giving cases to an employee, the fake Telegram and
waiting for an import to finish."""

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pyotp
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import worker
from app.core.clock import DEFAULT_TIMEZONE
from app.core.import_jobs import JOB_KIND

PASSWORD = "correct-horse-battery"
NEW_PASSWORD = "staple-and-a-pony-42"
# Test-only TOTP secret of users created by the make_user fixture.
TOTP_SECRET = "JBSWY3DPEHPK3PXP"

MakeUser = Callable[..., Awaitable[uuid.UUID | None]]


class StoppedClock:
    """The app's wall clock in tests (patched into app.core.clock): conftest stops it at the
    start of each test, so the test and the app count from the same «today» even when the
    run crosses midnight in Minsk (21:00 UTC). Outside a test it does not tell the time."""

    def __init__(self) -> None:
        self.at: datetime | None = None

    def now(self) -> datetime:
        if self.at is None:
            raise RuntimeError("the clock is stopped only inside a test: no «today» at import")
        return self.at


WALL_CLOCK = StoppedClock()


def workspace_today() -> date:
    """Today as the app counts it: in the specialist's time zone (Europe/Minsk by default),
    not in UTC — the two differ for three hours every night. Only inside a test."""
    return WALL_CLOCK.now().astimezone(ZoneInfo(DEFAULT_TIMEZONE)).date()


class FakeClock:
    """Time for TOTP checks in tests (patched into app.core.two_factor)."""

    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def time(self) -> float:
        return self.now

    def next_code(self, secret: str = TOTP_SECRET) -> str:
        """Move to the next 30-second step and return its code: never a replayed code."""
        self.now += 30
        return pyotp.TOTP(secret).at(self.now)


CLOCK = FakeClock()

# Test-only keys of the client bot, in the shape Telegram gives them; no such bot exists.
BOT_TOKEN = "123456789:TEST-not-a-real-bot-token-0123456789"
WEBHOOK_SECRET = "test-only-webhook-secret-0123456789-abcdef"
# The person who writes to the bot in tests: none of this may reach a log.
TELEGRAM_CHAT = 5550001234
TELEGRAM_PERSON = {"first_name": "Марина", "last_name": "Ковальчук", "username": "marina_kov"}


class FakeTelegram:
    """Telegram's Bot API in tests (patched into app.core.telegram by conftest): keeps what
    the site asked for and answers as the test says."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        self.calls: list[tuple[str, dict]] = []
        # Telegram's error code and description for every call, e.g. (403, "Forbidden: …").
        self.refusal: tuple[int, str] | None = None
        self.unreachable = False

    def post(self, url: str, body: bytes) -> tuple[int, bytes]:
        self.urls.append(url)
        method = url.rsplit("/", 1)[-1]
        self.calls.append((method, json.loads(body)))
        if self.unreachable:
            # A real failure may quote the address, which carries the bot's token.
            raise OSError(f"no route to {url}")
        if self.refusal is not None:
            code, description = self.refusal
            answer = {"ok": False, "error_code": code, "description": description}
            return code, json.dumps(answer).encode()
        result = {"message_id": len(self.calls)} if method == "sendMessage" else True
        return 200, json.dumps({"ok": True, "result": result}).encode()


def telegram_message(
    text: str = "/start", *, chat: str = "private", language: str | None = "ru"
) -> dict:
    """An update as Telegram sends it when somebody writes to the bot."""
    sender = {"id": TELEGRAM_CHAT, "is_bot": False, **TELEGRAM_PERSON}
    if language is not None:
        sender["language_code"] = language
    return {
        "update_id": 900001,
        "message": {
            "message_id": 17,
            "date": 1795000000,
            "chat": {"id": TELEGRAM_CHAT, "type": chat, **TELEGRAM_PERSON},
            "from": sender,
            "text": text,
        },
    }


async def login(
    client: AsyncClient, email: str, password: str = PASSWORD, *, secret: str = TOTP_SECRET
) -> Response:
    """Log in; for users with two-factor login, also passes the second step."""
    response = await client.post("/api/auth/login", json={"email": email, "password": password})
    if response.status_code == 200 and response.json().get("mfa_required"):
        code = CLOCK.next_code(secret)
        response = await client.post("/api/auth/login/verify", json={"code": code})
    return response


async def lock_waiters(owner_engine: AsyncEngine, count: int, *, seconds: float = 5) -> bool:
    """Whether `count` requests of this test's database came to wait for a row lock: a
    race test lines its requests up this way instead of sleeping."""
    for _ in range(int(seconds / 0.05)):
        async with owner_engine.connect() as conn:
            waiting = await conn.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE wait_event_type = 'Lock' AND datname = current_database()"
                )
            )
        if waiting >= count:
            return True
        await asyncio.sleep(0.05)
    return False


def copy_of_browser(client: AsyncClient) -> AsyncClient:
    """Another client holding a copy of the client's cookies, as a thief who took them from
    the browser would."""
    copy = AsyncClient(transport=client._transport, base_url=client.base_url)
    for cookie in client.cookies.jar:
        copy.cookies.set(cookie.name, cookie.value)
    return copy


async def login_first_step(client: AsyncClient, email: str, password: str = PASSWORD) -> Response:
    return await client.post("/api/auth/login", json={"email": email, "password": password})


async def enable_two_factor(client: AsyncClient, password: str = PASSWORD) -> tuple[str, list[str]]:
    """Set up two-factor login for the logged-in user; returns (secret, recovery codes)."""
    setup = await client.post("/api/auth/two-factor/setup", json={"password": password})
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    enabled = await client.post(
        "/api/auth/two-factor/enable", json={"code": CLOCK.next_code(secret)}
    )
    assert enabled.status_code == 200, enabled.text
    return secret, enabled.json()["recovery_codes"]


async def give_cases(owner_engine: AsyncEngine, email: str, *case_ids: str) -> None:
    """Give an employee cases straight in the database, or every case of their workspace
    when none is named: an employee sees only the cases given to them
    (app/api/case_access.py)."""
    which = "c.id = ANY(CAST(:ids AS uuid[]))" if case_ids else "c.tenant_id = u.tenant_id"
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO employee_cases (user_id, case_id, tenant_id) "
                "SELECT u.id, c.id, c.tenant_id FROM users u JOIN visa_cases c "
                f"ON c.tenant_id = u.tenant_id WHERE u.email = :email AND {which}"
            ),
            {"email": email, "ids": list(case_ids)},
        )


# An import runs in the background (app/core/import_jobs.py): the test waits for it.
IMPORT_WAIT = 60  # seconds


async def run_imports() -> bool:
    """Run one due run of an import, as the worker would (the tests' app has no worker
    inside, app/worker.py); False when none was due."""
    return await worker.run_one({JOB_KIND: worker.KINDS[JOB_KIND]})


async def a_running_import(owner_engine: AsyncEngine, tenant_id: uuid.UUID) -> uuid.UUID:
    """A run of an import of the workspace, waiting for the worker or writing cards now."""
    run_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO import_jobs (id, tenant_id, kind, status, file_name) "
                "VALUES (:id, :tenant, 'import', 'running', 'clients.xlsx')"
            ),
            {"id": run_id, "tenant": tenant_id},
        )
    return run_id


async def finished_import(client: AsyncClient, started: Response) -> dict:
    """The job an import request started (202), once it is no longer running: the worker's
    runs of imports are run meanwhile."""
    assert started.status_code == 202, started.text
    deadline = time.monotonic() + IMPORT_WAIT
    while True:
        # Asked first: the run may have ended since it started.
        polled = await client.get(f"/api/imports/jobs/{started.json()['id']}")
        assert polled.status_code == 200, polled.text
        job = polled.json()
        if job["status"] != "running":
            return job
        assert time.monotonic() < deadline, "the import job did not finish"
        if not await run_imports():
            await asyncio.sleep(0.02)


async def uploaded(client: AsyncClient, body: dict) -> dict:
    """A workbook sent to wait on the server for its check and import (/api/imports/uploads)."""
    file = {"file_name": body["file_name"], "content": body["content"]}
    response = await client.post("/api/imports/uploads", json=file)
    assert response.status_code == 201, response.text
    return response.json()


async def import_report(client: AsyncClient, body: dict, *, save: bool = True) -> dict:
    """The report of the check of a file or, after the check, of its import, run to the end.
    The body is the file and the choices for its unknown values."""
    path = f"/api/imports/uploads/{(await uploaded(client, body))['id']}"
    choices = {"choices": body.get("choices", {})}
    job = await finished_import(client, await client.post(f"{path}/check", json=choices))
    assert job["status"] == "done", job
    if not save:
        return job["report"]
    job = await finished_import(client, await client.post(f"{path}/import", json=choices))
    assert job["status"] == "done", job
    return job["report"]
