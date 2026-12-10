"""Links between the project's documents (backlog 3.12.3): references of the form
«decisions.md → «Раздел»» in documents and code comments, and relative Markdown links with
their anchors.

A reference is found when the file exists and a line of it starts with the section (for the
backlog, a line of the backlog or of its archive): a
heading (with or without its number, «5. Ход пилота»), the bold title of an item, a list line
(a decision, a line of the decisions' table of contents), a table cell or a paragraph.
Backticks do not count. Placeholders that only show the form of a reference («Раздел», «…»,
«<название>») are skipped.
"""

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DOCS = REPO / "docs"

# Where references are looked for. Documents are read whole; code only matters for its
# comments, but a reference in a string is checked the same way.
DOCUMENT_GLOBS = ("docs/**/*.md", "*.md", ".claude/**/*.md")
CODE_GLOBS = (
    "backend/app/**/*.py",
    "backend/tests/**/*.py",
    "backend/migrations/**/*.py",
    "frontend/src/**/*.ts",
    "frontend/src/**/*.tsx",
    "frontend/e2e/**/*.ts",
    "ops/**/*.sh",
    ".github/workflows/*.yml",
    ".claude/hooks/*.cjs",
)
# The graphify skill documents the tool itself, not VisaCRM (.graphifyignore); the checker and
# its tests hold made-up references on purpose.
SKIPPED_DIRS = (
    ".claude/skills/graphify/",
    ".claude/session-data/",  # personal session notes, not in git
    "backend/tests/support/doc_links.py",
    "backend/tests/test_doc_links.py",
)

# Words that show the form of a reference instead of naming a section.
PLACEHOLDERS = frozenset({"Раздел", "Название решения", "Y", "…", "...", "X.Y"})

_ARROW = re.compile(
    r"(?:\[[^\]\n]*\]\((?P<link>[A-Za-z0-9_./-]+\.md)\)|(?P<path>[A-Za-z0-9_./-]+\.md))"
    r"\)?\s*→\s*«"
)
_MD_LINK = re.compile(r"\]\((?P<target>[^)\s]+)\)")
_HEADING = re.compile(r"^#{1,6}\s+(?P<text>.+?)\s*#*\s*$")
_BOLD = re.compile(r"\*\*(?P<text>[^*]+?)\*\*")
_LIST_LINE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(?:\[[ xX]\]\s+)?(?P<text>.+)$")
_ITEM_NUMBER = re.compile(r"^(?:[A-ZА-ЯЁ]{1,3}[.-]?\d+(?:\.\d+)*|\d+(?:\.\d+)*)[.:]?\s+")
_FENCE = re.compile(r"^\s*(```|~~~)")
# A line break inside a comment: the next line's comment mark and indentation go too.
_CODE_BREAK = re.compile(r"[ \t]*\r?\n[ \t]*(?:#|//+|\*(?!/)|/\*\*?)?[ \t]*")
_MD_BREAK = re.compile(r"[ \t]*\r?\n[ \t]*")


@dataclass(frozen=True)
class Reference:
    source: str  # repository path of the file that holds the reference
    target: str  # the file as written
    section: str


def squash(text: str) -> str:
    """One space for any run of whitespace, no backticks and no bold marks, so wrapped lines,
    «`pg_dump`» against «pg_dump» and «**0.1 Каркас.** Структура» compare equal."""
    return " ".join(text.replace("`", "").replace("**", "").split())


def _closing(text: str, start: int) -> int:
    """The index of the «»» that closes the «« opened just before `start`; nested quotes
    («Пилот: отметки «не требуется» у договора») count. -1 when it never closes."""
    depth = 1
    for index in range(start, len(text)):
        if text[index] == "«":
            depth += 1
        elif text[index] == "»":
            depth -= 1
            if depth == 0:
                return index
    return -1


def joined(text: str, *, code: bool) -> str:
    """The text with its lines joined, so that a reference wrapped onto the next line of a
    comment («→ «Импорт» / «# в фоне»») reads as one."""
    return (_CODE_BREAK if code else _MD_BREAK).sub(" ", text)


def find_references(text: str, source: str, *, code: bool = False) -> list[Reference]:
    """The references of one file («decisions.md → «Раздел»» and the like), placeholders
    left out."""
    flat = joined(text, code=code)
    found = []
    for match in _ARROW.finditer(flat):
        end = _closing(flat, match.end())
        if end == -1:
            # A quote that never closes is a broken reference, not one to skip.
            found.append(Reference(source, match.group("link") or match.group("path"), ""))
            continue
        section = squash(flat[match.end() : end])
        if section in PLACEHOLDERS or section.startswith("<"):
            continue
        found.append(Reference(source, match.group("link") or match.group("path"), section))
    return found


def _strip_code_fences(text: str) -> str:
    lines, inside = [], False
    for line in text.splitlines():
        if _FENCE.match(line):
            inside = not inside
            continue
        if not inside:
            lines.append(line)
    return "\n".join(lines)


def anchors_of(text: str) -> list[str]:
    """Candidate places a reference can point to: headings, bold titles, the starts of list
    lines, of table cells and of paragraphs; each also without a leading number («2.28 …»)."""
    places = []
    for line in _strip_code_fences(text).splitlines():
        places.append(line.strip())
        heading = _HEADING.match(line)
        if heading:
            places.append(heading.group("text"))
        places.extend(bold.group("text") for bold in _BOLD.finditer(line))
        item = _LIST_LINE.match(line)
        if item:
            places.append(item.group("text").removeprefix("**"))
        if line.lstrip().startswith("|"):
            places.extend(cell.strip().strip("*`") for cell in line.strip().strip("|").split("|"))
    names = [squash(place) for place in places if place.strip()]
    return names + [_ITEM_NUMBER.sub("", name) for name in names if _ITEM_NUMBER.match(name)]


def section_in(section: str, places: list[str]) -> bool:
    """A place starts with the section and the section ends on a word boundary there, so
    «Вход» does not pass on «Входящие»."""
    section = squash(section)
    return any(
        place.startswith(section)
        and (len(place) == len(section) or not place[len(section)].isalnum())
        for place in places
    )


def github_slug(heading: str) -> str:
    """The anchor GitHub gives a heading: lower case, punctuation dropped, spaces to dashes."""
    text = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return text.replace(" ", "-")


def slugs_of(text: str) -> set[str]:
    seen: dict[str, int] = {}
    slugs = set()
    for line in _strip_code_fences(text).splitlines():
        heading = _HEADING.match(line)
        if not heading:
            continue
        plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading.group("text")).replace("`", "")
        slug = github_slug(plain)
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        slugs.add(slug if count == 0 else f"{slug}-{count}")
    return slugs


@cache
def _slugs_in(path: Path) -> set[str]:
    return slugs_of(path.read_text(encoding="utf-8"))


def _skipped(path: Path) -> bool:
    relative = path.relative_to(REPO).as_posix()
    return any(relative.startswith(prefix) for prefix in SKIPPED_DIRS) or "node_modules" in relative


def files(globs: tuple[str, ...]) -> list[Path]:
    found = {path for pattern in globs for path in REPO.glob(pattern) if path.is_file()}
    return sorted(path for path in found if not _skipped(path))


@cache
def _markdown_by_name() -> dict[str, list[Path]]:
    names: dict[str, list[Path]] = {}
    for path in files(DOCUMENT_GLOBS):
        names.setdefault(path.name, []).append(path)
    return names


def resolve(target: str, source: Path) -> Path | None:
    """The document a reference names: next to the source, from the repository root, in
    docs/, or else the only document of that name."""
    for base in (source.parent, REPO, DOCS):
        candidate = (base / target).resolve()
        if candidate.is_file():
            return candidate
    same_name = _markdown_by_name().get(Path(target).name, [])
    return same_name[0] if len(same_name) == 1 else None


# Documents whose text partly lives in other files: a done item of the backlog moves to the
# archive and leaves a one-line stub (backlog 3.12.1); the decisions are in topic files and
# decisions.md is their table of contents (backlog 3.12.2).
COMPANIONS = {
    DOCS / "backlog.md": (DOCS / "archive" / "backlog-done.md",),
    DOCS / "decisions.md": tuple(sorted((DOCS / "decisions").glob("*.md"))),
}


@cache
def places_in(path: Path) -> list[str]:
    places = anchors_of(path.read_text(encoding="utf-8"))
    for companion in COMPANIONS.get(path, ()):
        places += anchors_of(companion.read_text(encoding="utf-8"))
    return places


def broken_references() -> list[str]:
    problems = []
    for path, code in [(p, False) for p in files(DOCUMENT_GLOBS)] + [
        (p, True) for p in files(CODE_GLOBS)
    ]:
        source = path.relative_to(REPO).as_posix()
        for ref in find_references(path.read_text(encoding="utf-8"), source, code=code):
            document = resolve(ref.target, path)
            if not ref.section:
                problems.append(f"{source}: {ref.target} → «: the quote never closes")
            elif document is None:
                problems.append(f"{source}: {ref.target} → «{ref.section}»: no such document")
            elif not section_in(ref.section, places_in(document)):
                problems.append(f"{source}: {ref.target} → «{ref.section}»: no such section")
    return problems


def broken_links() -> list[str]:
    """Relative Markdown links whose file, or whose anchor in a Markdown file, is missing."""
    problems = []
    for path in files(DOCUMENT_GLOBS):
        source = path.relative_to(REPO).as_posix()
        text = _strip_code_fences(path.read_text(encoding="utf-8"))
        text = re.sub(r"`[^`\n]*`", "", text)
        for match in _MD_LINK.finditer(text):
            target = match.group("target")
            if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("/"):
                continue
            file_part, _, anchor = target.partition("#")
            linked = (path.parent / file_part).resolve() if file_part else path
            if not linked.exists():
                problems.append(f"{source}: ({target}): no such file")
            elif anchor and linked.suffix == ".md" and anchor not in _slugs_in(linked):
                problems.append(f"{source}: ({target}): no such heading")
    return problems


_TOC_FILE = re.compile(r"\]\((?P<file>decisions/[A-Za-z0-9_-]+\.md)\)")
_TOC_DATE = re.compile(r" · [0-9.-]+$")


def _decisions(text: str) -> list[str]:
    """The decisions of a topic file: its top-level list lines."""
    return [squash(line[2:]) for line in text.splitlines() if line.startswith("- ")]


def toc_mismatches(toc: str, topics: dict[str, str]) -> list[str]:
    """Where the table of contents (decisions.md) and the topic files disagree. Each section of
    the contents links one topic file; a line «- <название> · <дата>» names a decision of that
    file by the start of its text («…» marks a cut); every decision has such a line."""
    problems, linked = [], set()
    for chunk in re.split(r"^## ", toc, flags=re.MULTILINE)[1:]:
        heading, _, body = chunk.partition("\n")
        files_here = {match.group("file") for match in _TOC_FILE.finditer(body)}
        if len(files_here) != 1:
            problems.append(f"«{heading}»: links {len(files_here)} topic files, not one")
            continue
        (name,) = files_here
        linked.add(name)
        if name not in topics:
            problems.append(f"«{heading}»: {name} does not exist")
            continue
        decisions = _decisions(topics[name])
        titles = [
            squash(_TOC_DATE.sub("", line[2:])).removesuffix("…")
            for line in body.splitlines()
            if line.startswith("- ")
        ]
        for title in titles:
            if not any(decision.startswith(title) for decision in decisions):
                problems.append(f"«{heading}»: «{title}» is not the start of a decision in {name}")
        for decision in decisions:
            if not any(decision.startswith(title) for title in titles):
                problems.append(f"{name}: «{decision[:80]}» has no line in decisions.md")
    problems += [f"{name}: no section of decisions.md links it" for name in topics.keys() - linked]
    return problems


def decisions_mismatches() -> list[str]:
    topics = {
        f"decisions/{path.name}": path.read_text(encoding="utf-8")
        for path in sorted((DOCS / "decisions").glob("*.md"))
    }
    return toc_mismatches((DOCS / "decisions.md").read_text(encoding="utf-8"), topics)
