import asyncio
import base64
import math
import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

# Tests run as a developer's machine (ENV=test), whatever the shell or backend/.env say,
# with a test-only server key for the tests that switch to a stand or production. Set before
# the app is imported below: app.main builds it on import, and outside development the
# settings refuse to start without a server key (app/core/config.py).
os.environ["ENV"] = "test"
os.environ["SECRET_KEY"] = "test-only-server-key-not-a-secret-0123456789"
# The tests count their own days (stopped_clock below): a stand date from the shell or
# backend/.env (backlog 3.11.2) is overridden; empty means none.
os.environ["STAND_TODAY"] = ""

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from argon2 import PasswordHasher
from httpx import ASGITransport, AsyncClient
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core import clock, db, rates, security, storage, telegram, two_factor
from app.core.config import get_settings
from app.core.demo import BELARUS_DIRECTIONS
from app.core.modules import DEFAULT_MODULES
from app.core.security import hash_password
from app.core.two_factor import seal_secret
from app.main import create_app
from tests.support import databases
from tests.support.databases import TEST_DATABASE_URL
from tests.support.helpers import (
    BOT_TOKEN,
    CLOCK,
    PASSWORD,
    TOTP_SECRET,
    WALL_CLOCK,
    WEBHOOK_SECRET,
    FakeTelegram,
    MakeUser,
)

# Tests hash and check a password thousands of times. At the production cost (64 MiB and a
# quarter of a CPU-second each, app/core/security.py) that took most of the run's processor,
# so four processes on four cores were hardly faster than one (backlog 3.11.1). The tests
# use the same argon2 at its lowest cost; the site keeps its own.
security._hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
security._DUMMY_HASH = security._hasher.hash("not anybody's password")

BACKEND_DIR = Path(__file__).resolve().parents[1]


# Test-only master key; real keys live in Railway variables and the local .env.
TEST_VAULT_MASTER_KEY = base64.b64encode(bytes(range(32))).decode()


@pytest.fixture(scope="session", autouse=True)
def vault_master_key() -> None:
    os.environ["VAULT_MASTER_KEY"] = TEST_VAULT_MASTER_KEY
    os.environ.pop("VAULT_MASTER_KEY_PREVIOUS", None)
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def fake_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """TOTP checks use the test clock: helpers.login moves it one step per login."""
    monkeypatch.setattr(two_factor, "_now", CLOCK.time)


@pytest.fixture(autouse=True)
def stopped_clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """«Today» stands still for the length of a test, the same for the app and the test
    (helpers.workspace_today): a run that crosses midnight in Minsk changes nothing."""
    WALL_CLOCK.at = clock._now()
    monkeypatch.setattr(clock, "_now", WALL_CLOCK.now)
    yield
    WALL_CLOCK.at = None


# BYN for one unit: the site's latest rates in tests, and what the fake bank answers.
# Tests never call the National Bank.
FAKE_RATES = {"EUR": "3.400000", "USD": "3.100000", "PLN": "0.800000"}
FAKE_RATES_ON = date(2026, 10, 1)


@pytest.fixture(autouse=True)
def fake_rates(monkeypatch: pytest.MonkeyPatch) -> None:
    def fetch(currency: str, day) -> Decimal:
        if currency not in FAKE_RATES:
            raise rates.RateUnavailable(currency)
        return Decimal(FAKE_RATES[currency])

    monkeypatch.setattr(rates, "_fetch", fetch)
    latest = {currency: (FAKE_RATES_ON, Decimal(rate)) for currency, rate in FAKE_RATES.items()}
    monkeypatch.setattr(rates, "_latest", latest)
    # Read from the database just now, as far as the site knows: it trusts them for the test.
    monkeypatch.setattr(rates, "_read_at", dict.fromkeys(FAKE_RATES, math.inf))


@pytest.fixture(autouse=True)
def telegram_api(monkeypatch: pytest.MonkeyPatch) -> FakeTelegram:
    """Tests never call Telegram: the one function that does (app/core/telegram.py) is
    replaced with a fake that keeps what the site asked for."""
    fake = FakeTelegram()
    monkeypatch.setattr(telegram, "_post", fake.post)
    return fake


@pytest.fixture
def environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., None]]:
    """Start the site with these environment variables for one test (None leaves one
    unset); afterwards they are as before and the settings are read again."""
    before: dict[str, str | None] = {}

    def put(values: dict[str, str | None]) -> None:
        for name, value in values.items():
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)
        get_settings.cache_clear()

    def start(**variables: str | None) -> None:
        for name in variables:
            before.setdefault(name, os.environ.get(name))
        put(variables)

    yield start
    # Put back here, not when monkeypatch itself is undone: a fixture that finishes in
    # between would read the settings with this test's variables and keep them.
    put(before)


@pytest.fixture
def bot_keys(environment: Callable[..., None]) -> None:
    """The client bot with both its keys, as on a stand that has them."""
    environment(
        CLIENT_BOT=None, TELEGRAM_BOT_TOKEN=BOT_TOKEN, TELEGRAM_WEBHOOK_SECRET=WEBHOOK_SECRET
    )


@pytest.fixture(autouse=True)
def empty_file_storage() -> None:
    """Tests keep files in memory (no S3_BUCKET): each test starts with none."""
    storage.MEMORY.clear()


@pytest.fixture
def master_key(monkeypatch: pytest.MonkeyPatch):
    """Set the master key (and optionally the previous one) for one test."""

    def set_keys(current: str, previous: str = "") -> None:
        monkeypatch.setenv("VAULT_MASTER_KEY", current)
        monkeypatch.setenv("VAULT_MASTER_KEY_PREVIOUS", previous)
        get_settings.cache_clear()

    yield set_keys
    get_settings.cache_clear()


def _use_database(url: str) -> None:
    os.environ["DATABASE_URL"] = url
    get_settings.cache_clear()
    db.get_engine.cache_clear()
    db.get_sessionmaker.cache_clear()


def _build_template(url: str) -> None:
    """Migrate an empty database up, down and up again (catches broken downgrades), check
    that models and migrations describe the same schema, keep the reference tables."""
    _use_database(url)
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    command.check(config)  # models and migrations describe the same schema
    asyncio.run(_snapshot_reference(url))


@pytest.fixture(scope="session")
def migrated_database() -> str:
    """This process's fresh test database: a copy of the run's migrated template, its own
    under pytest-xdist (tests/support/databases.py, backlog 3.11.1)."""
    url = databases.prepare(
        TEST_DATABASE_URL, os.environ.get("PYTEST_XDIST_WORKER"), _build_template
    )
    _use_database(url)
    return url


# Everything a test may write in workspaces; emptied after each test.
WORKSPACE_TABLES = (
    "retention_runs",
    "background_jobs",
    "import_jobs",
    "import_uploads",
    "workspace_activity_days",
    "audit_events",
    "subscription_payments",
    "employee_cases",
    "import_rows",
    "import_runs",
    "user_recovery_codes",
    "email_changes",
    "connector_tokens",
    "connector_grants",
    "user_sessions",
    "waiting_list_entries",
    "application_attempts",
    "vault_entries",
    "vault_systems",
    "package_items",
    "bookings",
    "reminder_dismissals",
    "visa_center_notes",
    "visa_centers",
    "country_rules",
    "registrar_payments",
    "case_payments",
    "case_expenses",
    "case_finances",
    "exchange_rates",
    "visa_cases",
    "submission_groups",
    "consultations",
    "trips",
    "own_checklist_items",
    "contact_templates",
    "document_templates",
    "contact_documents",
    "contact_notes",
    "contacts",
    "partner_terms",
    "registrar_prices",
    "prepayments",
    "partners",
    "registrars",
    "visa_purposes",
    "lead_channels",
    "users",
    "tenants",
    # Platform data the tests create (not seeded by migrations): emptied too.
    "tariffs",
    "login_client_tries",
)

# Shared reference data seeded by migrations, parents first. Tests may change it, so it is
# restored from a snapshot after each test.
REFERENCE_TABLES = (
    "countries",
    "vac_operators",
    "checklist_items",
)


async def _snapshot_reference(url: str) -> None:
    conn = await asyncpg.connect(make_url(url).set(drivername="postgresql").render_as_string(False))
    try:
        await conn.execute("CREATE SCHEMA test_snapshot")
        for table in REFERENCE_TABLES:
            await conn.execute(f"CREATE TABLE test_snapshot.{table} AS TABLE public.{table}")
    finally:
        await conn.close()


@pytest.fixture
async def owner_engine(migrated_database: str) -> AsyncIterator[AsyncEngine]:
    """Engine logged in as the database owner: test setup and cleanup, bypasses RLS."""
    engine = create_async_engine(migrated_database, poolclass=NullPool)
    yield engine
    async with engine.begin() as conn:
        # Replica mode skips the audit log's append-only trigger: cleanup between tests only.
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(text(f"TRUNCATE {', '.join(WORKSPACE_TABLES)}"))
        # CASCADE: workspace tables refer to countries; they are already empty.
        await conn.execute(text(f"TRUNCATE {', '.join(REFERENCE_TABLES)} CASCADE"))
        for table in REFERENCE_TABLES:
            await conn.execute(text(f"INSERT INTO {table} SELECT * FROM test_snapshot.{table}"))
    await engine.dispose()


@pytest.fixture
def sessionmaker(owner_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """App sessions: same connection credentials, RLS applied by the session hook."""
    return async_sessionmaker(owner_engine, expire_on_commit=False)


@pytest.fixture
async def client(owner_engine: AsyncEngine) -> AsyncIterator[AsyncClient]:
    """HTTP client for the app. The app engine is rebuilt per test: each test has its own loop."""
    db.get_sessionmaker.cache_clear()
    db.get_engine.cache_clear()
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield http
    await db.get_engine().dispose()
    db.get_sessionmaker.cache_clear()
    db.get_engine.cache_clear()


async def _add_directions(conn: AsyncConnection, tenant_id: uuid.UUID) -> None:
    for d in BELARUS_DIRECTIONS:
        await conn.execute(
            text(
                "INSERT INTO country_rules (id, tenant_id, destination_id, submission_id, "
                "booking_type, window_days, vac_operator_id, represented_by_id, "
                "identifier_type, notes) VALUES (gen_random_uuid(), :tenant, "
                "(SELECT id FROM countries WHERE code = :destination), "
                "(SELECT id FROM countries WHERE code = 'BY'), "
                "CAST(:booking AS booking_type), :window, "
                "(SELECT id FROM vac_operators WHERE code = :operator), "
                "(SELECT id FROM countries WHERE code = :represented), "
                "CAST(:identifier AS vac_identifier_type), :notes)"
            ),
            {
                "tenant": tenant_id,
                "destination": d.destination,
                "booking": d.booking_type.value,
                "window": d.window_days,
                "operator": d.operator,
                "represented": d.represented_by,
                "identifier": d.identifier_type.value if d.identifier_type else None,
                "notes": d.notes,
            },
        )


@pytest.fixture
def make_user(owner_engine: AsyncEngine) -> MakeUser:
    """Create a user (and a tenant for non-admins). Returns the tenant id.

    Workspaces get the default (core) modules, like ones the admin creates, and the
    standard directions from Belarus (a real workspace starts without them) unless
    `directions=False`.
    Admins and specialists get two-factor login on with the test secret (helpers.login
    passes the second step), unless they still have a temporary password.
    """

    async def make(
        email: str,
        role: str = "specialist",
        *,
        must_change_password: bool = False,
        tenant_id: uuid.UUID | None = None,
        two_factor: bool | None = None,
        directions: bool = True,
    ) -> uuid.UUID | None:
        if two_factor is None:
            two_factor = role != "employee" and not must_change_password
        user_id = uuid.uuid4()
        async with owner_engine.begin() as conn:
            if role != "admin" and tenant_id is None:
                tenant_id = uuid.uuid4()
                await conn.execute(
                    text("INSERT INTO tenants (id, name, modules) VALUES (:id, :name, :modules)"),
                    {"id": tenant_id, "name": f"Workspace of {email}", "modules": DEFAULT_MODULES},
                )
                if directions:
                    await _add_directions(conn, tenant_id)
            await conn.execute(
                text(
                    "INSERT INTO users (id, tenant_id, email, password_hash, role, "
                    "must_change_password, totp_secret_encrypted, totp_enabled_at) "
                    "VALUES (:id, :t, :e, :h, :r, :m, :secret, "
                    "CASE WHEN :on THEN now() END)"
                ),
                {
                    "id": user_id,
                    "secret": seal_secret(user_id, TOTP_SECRET) if two_factor else None,
                    "on": two_factor,
                    "t": tenant_id,
                    "e": email,
                    "h": hash_password(PASSWORD),
                    "r": role,
                    "m": must_change_password,
                },
            )
        return tenant_id

    return make
