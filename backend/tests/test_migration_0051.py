"""Migration 0051 removes the stored files of the client's upload page before it drops their
table (backlog 2.16): a stand's storage keeps no client documents after the deploy."""

import importlib.util
import logging
import uuid
from pathlib import Path

import pytest

from app.core import storage
from app.core.config import get_settings

MIGRATION = Path(__file__).parents[1] / "migrations" / "versions" / "0051_drop_client_portal.py"
TENANT = uuid.UUID(int=0xA)
FILES = [uuid.UUID(int=1), uuid.UUID(int=2), uuid.UUID(int=3)]


def _migration():
    spec = importlib.util.spec_from_file_location("revision_0051", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeBind:
    """What the migration asks the database: the rows of package_files."""

    def __init__(self, rows: list[tuple[uuid.UUID, uuid.UUID]]) -> None:
        self.rows = rows

    def execute(self, statement):
        assert "FROM package_files" in str(statement)
        rows = self.rows

        class Result:
            def all(self):
                return rows

        return Result()


def keys() -> list[str]:
    return [f"documents/{TENANT}/{file_id}" for file_id in FILES]


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch):
    """A bucket set, and the calls the storage would send to it."""
    monkeypatch.setenv("S3_BUCKET", "files")
    get_settings.cache_clear()
    deleted: list[str] = []

    def delete(settings, key: str) -> None:
        if key.endswith(str(FILES[1])):
            raise storage.StorageFailed("ConnectTimeout")
        deleted.append(key)

    monkeypatch.setattr(storage, "_delete", delete)
    yield deleted
    get_settings.cache_clear()


def test_every_stored_file_is_removed_and_a_failure_does_not_stop_the_rest(
    s3: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        _migration()._remove_stored_files(FakeBind([(TENANT, f) for f in FILES]))
    assert s3 == [keys()[0], keys()[2]]
    # The key that stayed is logged: ids only.
    assert [r.getMessage() for r in caplog.records] == [
        f"Object {keys()[1]} of the client page was not removed"
    ]


def test_the_in_memory_store_of_the_tests_is_emptied_too() -> None:
    for key in keys():
        storage.MEMORY[key] = b"ciphertext"
    _migration()._remove_stored_files(FakeBind([(TENANT, f) for f in FILES]))
    assert not set(keys()) & set(storage.MEMORY)


def test_without_files_the_storage_is_not_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_):
        raise AssertionError("asked the storage")

    monkeypatch.setattr(storage, "_s3_settings", refuse)
    _migration()._remove_stored_files(FakeBind([]))
