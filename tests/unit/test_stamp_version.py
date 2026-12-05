"""packaging/ci/stamp_version.py, which writes the release version into the build's pyproject."""

import runpy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
stamp = runpy.run_path(str(ROOT / "packaging" / "ci" / "stamp_version.py"))["stamp"]


def test_only_the_project_version_changes():
    text = (ROOT / "pyproject.toml").read_text()
    stamped = stamp(text, "1.2.3")
    assert 'version = "1.2.3"' in stamped
    assert stamped.replace('version = "1.2.3"', 'version = "0.1.0"', 1) == text


@pytest.mark.parametrize(
    "text",
    [
        '[project]\nname = "x"\n',
        '[project]\nname = "x"\ndynamic = ["version"]\n[tool.x]\nversion = "1"\n',
        '[tool.x]\nversion = "1"\n',
    ],
)
def test_without_a_static_version_it_refuses(text):
    with pytest.raises(SystemExit, match="static version"):
        stamp(text, "1.2.3")


def test_as_a_program(tmp_path, monkeypatch):
    path = tmp_path / "pyproject.toml"
    path.write_text('[project]\nname = "x"\nversion = "0.0.0"\n')
    monkeypatch.setattr(sys, "argv", ["stamp_version.py", str(path), "2.0.0"])
    runpy.run_path(str(ROOT / "packaging" / "ci" / "stamp_version.py"), run_name="__main__")
    assert path.read_text() == '[project]\nname = "x"\nversion = "2.0.0"\n'
