"""The import is a package split by its sheets (backlog 3.13.1): other modules take the same
names from it as from the one file it was, and no method of WorkbookImport is defined in two
of its parts, where one would silently hide the other."""

import app.core.data_import as data_import
from app.core.data_import import WorkbookImport

# What the API, the import's jobs and cards, the data records and the tests take from it.
PUBLIC = {
    "ADDRESS",
    "CARD_LIMIT",
    "MAX_CHOICES",
    "NEW",
    "PASSPORT",
    "SKIP",
    "ImportStopped",
    "Progress",
    "Report",
    "WORK",
    "WorkbookImport",
}


def _own_methods(part: type) -> set[str]:
    return {
        name
        for name in vars(part)
        if name == "__init__" or not (name.startswith("__") and name.endswith("__"))
    }


def test_the_package_gives_the_names_the_one_file_gave() -> None:
    assert set(data_import.__all__) == PUBLIC
    assert all(hasattr(data_import, name) for name in PUBLIC)


def test_no_method_of_the_import_is_defined_in_two_parts() -> None:
    parts = WorkbookImport.__mro__[1:-1]
    assert len(parts) > 1
    where: dict[str, list[str]] = {}
    for part in parts:
        for name in _own_methods(part):
            where.setdefault(name, []).append(part.__name__)
    assert {name: found for name, found in where.items() if len(found) > 1} == {}
    # The class itself only puts the parts together.
    assert _own_methods(WorkbookImport) == set()
