"""The one-line installer, the updater and the README name the same repository, and no other."""

import re
from pathlib import Path

from plasma_assist import update
from plasma_assist.core.versions import REPOSITORY

ROOT = Path(__file__).parents[2]
OWNERS = re.compile(
    r"(?:github\.com|githubusercontent\.com)/([^/\s]+)/plasma-assist\b|repo=([^/\s]+)/plasma-assist\b"
)


def test_names_agree():
    assert REPOSITORY == "Plasma-Bigscreen-Suite/plasma-assist"
    assert f"https://github.com/{REPOSITORY}/releases/latest" == update.LATEST
    assert f"repo={REPOSITORY}\n" in (ROOT / "get.sh").read_text()
    one_line = f"curl -fsSL https://github.com/{REPOSITORY}/releases/latest/download/get.sh | sh"
    assert one_line in (ROOT / "README.md").read_text()
    assert one_line in (ROOT / "get.sh").read_text()
    for path in ("get.sh", "README.md", "src/plasma_assist/update.py", "src/plasma_assist/core/versions.py"):
        owners = {"".join(match) for match in OWNERS.findall((ROOT / path).read_text())}
        assert owners <= {"Plasma-Bigscreen-Suite"}, path
