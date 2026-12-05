"""docs/settings.md lists every setting with the default and the allowed values of the code."""

import json
from pathlib import Path

from plasma_assist.core.settings import RULES, Settings

DOC = Path(__file__).parents[2] / "docs" / "settings.md"


def rows() -> list[list[str]]:
    text = DOC.read_text()
    table = text.split("<!-- settings table -->\n", 1)[1].split("<!-- end of settings table -->", 1)[0]
    lines = table.strip().splitlines()[2:]
    return [[cell.strip() for cell in line.strip("|").split(" | ")] for line in lines]


def test_the_table_matches_the_code():
    defaults = Settings().to_mapping()
    expected = [[f"`{name}`", f"`{json.dumps(defaults[name])}`", RULES[name][1]] for name in RULES]
    assert [row[:3] for row in rows()] == expected


def test_every_setting_says_what_it_does():
    assert all(len(row) == 4 and row[3].endswith(".") for row in rows())
