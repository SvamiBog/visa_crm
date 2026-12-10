"""Each process of a parallel run tests against a database of its own, a copy of a template
migrated once per run (backlog 3.11.1)."""

import os

import asyncpg
import pytest
from sqlalchemy import make_url

from tests.support.databases import TEST_DATABASE_URL, prepare, template_name, worker_database

BASE = "postgresql+asyncpg://visacrm:secret@db.example:5433/visacrm_test"


def test_a_worker_of_a_parallel_run_gets_a_database_of_its_own():
    url = make_url(worker_database(BASE, "gw3"))
    assert url.database == "visacrm_test_gw3"
    assert (url.username, url.password, url.host, url.port) == (
        "visacrm",
        "secret",
        "db.example",
        5433,
    )


def test_a_run_in_one_process_keeps_the_database_it_was_given():
    assert worker_database(BASE, None) == BASE


def test_the_template_is_named_after_the_given_database():
    assert template_name(BASE) == "visacrm_test_template"


async def test_this_process_tests_against_its_own_copy_of_the_template(migrated_database: str):
    expected = worker_database(TEST_DATABASE_URL, os.environ.get("PYTEST_XDIST_WORKER"))
    assert migrated_database == expected
    server = make_url(migrated_database).set(drivername="postgresql")
    conn = await asyncpg.connect(server.render_as_string(hide_password=False))
    try:
        assert await conn.fetchval("SELECT current_database()") == make_url(expected).database
        # The copy brings the template's snapshot of the shared reference tables.
        assert await conn.fetchval("SELECT to_regclass('test_snapshot.countries') IS NOT NULL")
        assert await conn.fetchval("SELECT count(*) FROM countries") > 0
    finally:
        await conn.close()


@pytest.mark.parametrize(
    "database",
    [
        "visacrm",  # the developer's own stand
        "visacrm_stand2",
        "visacrm_latest",  # «test» only as a word of the name
        'visacrm_test"; DROP DATABASE visacrm; --',
        "visacrm_test_" + "x" * 50,  # Postgres would cut «…_template» to 63 bytes
    ],
)
def test_only_a_test_database_with_a_plain_short_name_is_dropped_and_made_again(database: str):
    # Every run drops the database it is given, its template and the workers' copies.
    url = make_url(BASE).set(database=database).render_as_string(hide_password=False)
    built: list[str] = []
    with pytest.raises(ValueError, match="TEST_DATABASE_URL"):
        prepare(url, "gw0", built.append)
    assert built == []
