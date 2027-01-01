"""What a television installs (src/plasma_assist/requirements/*.txt) is what pyproject.toml asks for,
pinned with hashes. Regenerate a lock with the command in its second line."""

import re
import tomllib
from importlib.metadata import version
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
LOCKS = ROOT / "src" / "plasma_assist" / "requirements"
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())
EXTRAS = PROJECT["project"]["optional-dependencies"]
WANTED = {
    "tv": [*PROJECT["project"]["dependencies"], *PROJECT["build-system"]["requires"]],
    "wakeword": EXTRAS["wakeword"],
    "partials": EXTRAS["partials"],
}


def asked(name: str) -> list[str]:
    lines = (LOCKS / f"{name}.in").read_text().splitlines()
    return [line for line in lines if line and not line.startswith("#")]


def pinned(name: str) -> dict[str, tuple[str, str]]:
    """{package: (version, the rest of its entry)}"""
    entries = re.split(r"(?m)^(?=[a-z])", (LOCKS / f"{name}.txt").read_text())[1:]
    found = [re.match(r"([a-z0-9-]+)==(\S+) \\\n(.*)", entry, re.DOTALL).groups() for entry in entries]
    return {package: (number, rest) for package, number, rest in found}


@pytest.mark.parametrize("name", WANTED)
def test_the_lock_is_what_the_project_asks_for(name):
    assert sorted(asked(name)) == sorted(WANTED[name])
    header = (LOCKS / f"{name}.txt").read_text().splitlines()[1]
    folder = LOCKS.relative_to(ROOT)
    assert header == (
        "#    uv pip compile --python-version 3.12 --python-platform x86_64-manylinux_2_28 "
        f"--generate-hashes --strip-extras -o {folder}/{name}.txt {folder}/{name}.in"
    )
    lock = pinned(name)
    asked_for = {re.match(r"[a-z-]+", line)[0] for line in asked(name)}
    for package, (_, rest) in lock.items():
        assert re.search(r"--hash=sha256:[0-9a-f]{64}", rest), package
        assert ("requirements/" in rest) == (package in asked_for), package
    assert asked_for <= set(lock)


def test_the_tests_run_on_what_a_television_gets():
    for package, (number, _) in {**pinned("tv"), **pinned("wakeword")}.items():
        if package != "setuptools":
            assert version(package) == number, package
