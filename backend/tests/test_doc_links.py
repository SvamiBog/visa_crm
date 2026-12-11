"""Links between the project's documents (backlog 3.12.3): every «file.md → «Section»»
reference in the documents and in code comments finds its section, and every relative
Markdown link finds its file and heading. The rules of reading them are proved on examples
first, then the whole repository is checked."""

from tests.support import doc_links
from tests.support.doc_links import (
    Reference,
    anchors_of,
    find_references,
    section_in,
    toc_mismatches,
)


def test_a_reference_wrapped_in_a_code_comment_reads_as_one() -> None:
    python = "# Runs in the background (docs/decisions.md → «Импорт\n    # в фоне»).\nx = 1\n"
    typescript = "// The order of the steps (data-format.md → «Перед\n  // загрузкой»).\n"

    assert find_references(python, "a.py", code=True) == [
        Reference("a.py", "docs/decisions.md", "Импорт в фоне")
    ]
    assert find_references(typescript, "a.ts", code=True)[0].section == "Перед загрузкой"


def test_nested_quotes_stay_inside_the_section() -> None:
    text = "См. decisions.md → «Пилот: отметки «не требуется» у договора и согласия (2026-12-10)»."

    (reference,) = find_references(text, "a.md")

    assert reference.section == "Пилот: отметки «не требуется» у договора и согласия (2026-12-10)"


def test_a_markdown_link_before_the_arrow_names_the_file() -> None:
    text = "([plan/architecture-plan.md](plan/architecture-plan.md) → «EN-01. Ночной конвейер»)"

    (reference,) = find_references(text, "docs/backlog.md")

    assert reference.target == "plan/architecture-plan.md"
    assert reference.section == "EN-01. Ночной конвейер"


def test_a_quote_that_never_closes_is_kept_as_a_broken_reference() -> None:
    (reference,) = find_references("См. decisions.md → «Курс, и дальше ничего", "a.md")

    assert reference == Reference("a.md", "decisions.md", "")


def test_placeholders_only_show_the_form_of_a_reference() -> None:
    text = (
        "ссылки «decisions.md → «Раздел»» и «backlog.md → «<название>»»,"
        " «decisions.md → «…»» и «файл.md → «Раздел»»"
    )

    assert find_references(text, "a.md") == []


def test_a_section_is_found_where_a_line_of_the_file_starts_with_it() -> None:
    document = "\n".join(
        [
            "## 5. Ход пилота",
            "### EN-01. Ночной конвейер (3.11, новый пункт)",
            "- [ ] **Пароль базы в аргументах `pg_dump` (после S11, S21):** текст",
            "- [x] **2.28 Страницы при уменьшенном масштабе браузера** (эпик EP-17)",
            "- Модули в API (2026-11-28, аудит сайта): модуль закрыт и в API.",
            "| Д-19 | Описание импорта | заметки | LOW |",
            "FAQ: справка и помощник (этап 3, отложено)",
            "```",
            "## Не заголовок, а код",
            "```",
        ]
    )
    places = anchors_of(document)

    for section in (
        "Ход пилота",
        "5. Ход пилота",
        "EN-01. Ночной конвейер",
        "Пароль базы в аргументах pg_dump",
        "2.28",
        "Страницы при уменьшенном масштабе браузера",
        "Модули в API",
        "Д-19",
        "FAQ: справка и помощник",
    ):
        assert section_in(section, places), section
    assert not section_in("Не заголовок, а код", places)
    assert not section_in("Ход пил", places), "a section ends on a word boundary"
    assert not section_in("Проверка и загрузка", places)


def test_a_backlog_reference_also_finds_an_item_moved_to_the_archive() -> None:
    """The backlog keeps a stub with the title; the rest of the item is in the archive."""
    backlog = doc_links.DOCS / "backlog.md"
    archive_only = "0.1 Каркас репозитория. Структура уже создана"

    assert archive_only not in backlog.read_text(encoding="utf-8")
    assert section_in(archive_only, doc_links.places_in(backlog))
    assert section_in("0.1 Каркас репозитория", anchors_of(backlog.read_text(encoding="utf-8")))


TOPIC = """# Деньги

Раздел журнала решений.

- Курс (2026-10-28): последний курс Нацбанка на сайте.
  - вложенная строка — часть решения
- ~~Курс на дату платежа~~ (отменено 2026-10-28): …
"""


def test_the_table_of_contents_names_every_decision_by_its_start() -> None:
    toc = (
        "## Деньги\n\n[decisions/money.md](decisions/money.md)\n\n"
        "- Курс · 2026-10-28\n- ~~Курс на дату пла…\n"
    )

    assert toc_mismatches(toc, {"decisions/money.md": TOPIC}) == []


def test_a_decision_without_a_line_or_a_line_without_a_decision_is_reported() -> None:
    toc = (
        "## Деньги\n\n[decisions/money.md](decisions/money.md)\n\n"
        "- Налог · 2026-10-15\n- ~~Курс на дату платежа~~ · 2026-10-28\n"
    )

    problems = toc_mismatches(toc, {"decisions/money.md": TOPIC, "decisions/gdpr.md": TOPIC})

    assert problems == [
        "«Деньги»: «Налог» is not the start of a decision in decisions/money.md",
        "decisions/money.md: «Курс (2026-10-28): последний курс Нацбанка на сайте.» has no line"
        " in decisions.md",
        "decisions/gdpr.md: no section of decisions.md links it",
    ]


def test_headings_get_the_anchors_github_gives_them() -> None:
    document = (
        "# Журнал решений\n\n## Деньги\n\n## Деньги\n\n## 3. Решения, которые нужно принять\n"
    )

    assert doc_links.slugs_of(document) == {
        "журнал-решений",
        "деньги",
        "деньги-1",
        "3-решения-которые-нужно-принять",
    }


def test_every_reference_between_documents_finds_its_section() -> None:
    broken = doc_links.broken_references()

    assert broken == [], "\n".join(broken)


def test_the_table_of_contents_and_the_topic_files_of_the_decisions_agree() -> None:
    mismatches = doc_links.decisions_mismatches()

    assert mismatches == [], "\n".join(mismatches)


def test_every_relative_link_finds_its_file_and_heading() -> None:
    broken = doc_links.broken_links()

    assert broken == [], "\n".join(broken)
