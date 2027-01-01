"""What this release tells the suite it needs (packaging/requirements.json; the suite's contracts.md,
section 16): complete, since the suite judges an installed release by this file alone."""

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[2]
NEEDS = json.loads((ROOT / "packaging" / "requirements.json").read_text())


def test_it_is_complete_and_about_this_release():
    assert (NEEDS["schema"], NEEDS["component"]) == (1, "plasma-assist")
    requires = {item["id"]: item for item in NEEDS["requires"]}
    assert set(requires) == {"python", "libraries", "venv", "pipewire-tools", "session-bus", "service"}
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["requires-python"] == f">={requires['python']['min']}"
    assert [feature["id"] for feature in NEEDS["features"]] == ["wake-word", "captions", "visuals"]


def test_no_python_is_refused_for_being_new():
    """dbus-next needed a part of Python that 3.15 no longer has; whether the libraries load is found
    out by the installer."""
    text = json.dumps(NEEDS)
    assert "dbus-next" not in text and "no_type_check" not in text and "max_exclusive" not in text
