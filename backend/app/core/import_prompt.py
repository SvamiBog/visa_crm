"""The universal prompt (backlog 1.21, 1.28; docs/import-prompt.md): what the specialist gives an
AI together with her spreadsheets, so that it makes a file in the VisaCRM data format.

Two prompts live here until the XLSX import goes (backlog 1.30). The XLSX one (version 1) lists
the sheets and columns of app/core/data_format.py and comes with the template. The JSON one
(version 2) has the rules of reading spreadsheets; the description of the file and the
workspace's own lists are added to it from app/core/format_guide.py, for «только основное» or
«всё». Lines between «[основное]» and «[/основное]» («[main]» in English) stay only for the
main volume, those between «[всё]» and «[/всё]» («[all]») only for everything. The Russian
texts are the blocks of docs/import-prompt.md, the English ones their translations; tests keep
them in step.
"""

import re
from pathlib import Path

from app.core.format_guide import GuideLists, Volume, render

LANGUAGES = ("ru", "en")
_PROMPTS = Path(__file__).with_name("prompts")
# The marks of a volume's own lines, by language.
_MARKS = {"ru": {"main": "основное", "all": "всё"}, "en": {"main": "main", "all": "all"}}


def import_prompt(language: str) -> str:
    """The prompt for an XLSX file, version 1."""
    return (_PROMPTS / f"import_{language}.txt").read_text(encoding="utf-8")


def json_prompt_text(language: str) -> str:
    """The rules of the JSON prompt as they are written, with the marks of both volumes."""
    return (_PROMPTS / f"import_json_{language}.txt").read_text(encoding="utf-8")


def _for(text: str, volume: Volume, language: str) -> str:
    marks = _MARKS[language]
    for name, mark in marks.items():
        block = re.compile(rf"^\[{mark}\]\n(.*?)^\[/{mark}\]\n", re.M | re.S)
        text = block.sub(r"\1" if name == volume else "", text)
    return text


def json_prompt(language: str, volume: Volume, lists: GuideLists | None) -> str:
    """The prompt for a JSON file, version 2: its rules for the volume, the description of the
    file and, given them, the workspace's lists."""
    return (
        _for(json_prompt_text(language), volume, language) + render(volume, language, lists) + "\n"
    )
