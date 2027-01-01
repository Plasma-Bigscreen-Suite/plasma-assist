"""What a television installs (src/plasma_assist/requirements/*.txt) is what pyproject.toml asks for,
pinned with hashes. packaging/ci/locks.py makes the locks, and CI's `lint` has it compare them with
their .in files, which needs the network. Here: pyproject.toml and the locks agree, in ranges, so an
update of either one passes by itself."""

import importlib.util
import re
import shutil
import tomllib
from importlib.metadata import version
from pathlib import Path

import pytest
from packaging.requirements import Requirement

ROOT = Path(__file__).parents[2]
LOCKS = ROOT / "src" / "plasma_assist" / "requirements"
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())
EXTRAS = PROJECT["project"]["optional-dependencies"]
WANTED = {
    "tv": PROJECT["project"]["dependencies"],
    "build": PROJECT["build-system"]["requires"],
    "wakeword": EXTRAS["wakeword"],
    "partials": EXTRAS["partials"],
}
spec = importlib.util.spec_from_file_location("locks", ROOT / "packaging" / "ci" / "locks.py")
locks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(locks)


def asked(name: str) -> list[Requirement]:
    lines = (LOCKS / f"{name}.in").read_text().splitlines()
    return [Requirement(line) for line in lines if line and not line.startswith("#")]


def pinned(name: str) -> dict[str, str]:
    return dict(pin.split("==") for pin in locks.pins((LOCKS / f"{name}.txt").read_text()))


def test_every_lock_is_known():
    assert {path.stem for path in LOCKS.iterdir()} == set(WANTED)


@pytest.mark.parametrize("name", WANTED)
def test_the_lock_is_what_the_project_asks_for(name):
    lock = pinned(name)
    wanted = [Requirement(line) for line in WANTED[name]]
    assert {requirement.name for requirement in asked(name)} == {requirement.name for requirement in wanted}
    for requirement in [*wanted, *asked(name)]:
        assert requirement.specifier.contains(lock[requirement.name]), requirement
    for pin, hashes in locks.pins((LOCKS / f"{name}.txt").read_text()).items():
        assert hashes, pin


def test_an_update_of_pyproject_alone_passes():
    """One exact version there would wait for the lock, and the lock for it."""
    for lines in WANTED.values():
        for line in lines:
            assert "==" not in line, line


def test_a_lock_that_is_not_what_its_source_asks_for_is_found(tmp_path, monkeypatch, capsys):
    shutil.copytree(LOCKS, tmp_path / locks.FOLDER)
    monkeypatch.setattr(locks, "compile_lock", lambda root, name: None)  # it finds nothing to change
    assert locks.main(["--check"], tmp_path) == 0

    def drops_a_hash(root, name):
        lock = root / locks.FOLDER / f"{name}.txt"
        if name == "partials":
            lock.write_text(re.sub(r" \\\n    --hash=sha256:[0-9a-f]{64}", "", lock.read_text(), count=1))

    monkeypatch.setattr(locks, "compile_lock", drops_a_hash)
    assert locks.main(["--check"], tmp_path) == 1
    assert "partials.txt is not what its .in file asks for" in capsys.readouterr().out
    # Comments do not count: Dependabot names the .in file another way.
    lock = tmp_path / locks.FOLDER / "tv.txt"
    lock.write_text(lock.read_text().replace("-r src/plasma_assist/requirements/", "-r "))
    monkeypatch.setattr(locks, "compile_lock", lambda root, name: None)
    assert locks.main(["--check"], tmp_path) == 0


def test_the_tests_run_on_what_a_television_gets():
    for package, number in {**pinned("tv"), **pinned("wakeword")}.items():
        assert version(package) == number, package
