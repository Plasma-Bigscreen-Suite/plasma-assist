"""The locks a television's libraries are installed from: src/plasma_assist/requirements/*.txt, each made
from the .in file beside it with uv (pyproject.toml's extra `locks`).

    python packaging/ci/locks.py            make them again after a change to a .in file; what fits is kept
    python packaging/ci/locks.py --upgrade  take the newest versions that have been out for a week
    python packaging/ci/locks.py --check    fail when a lock is not what its .in file asks for (CI)

The check compares the packages, versions and hashes, not the comments, which Dependabot writes its
own way."""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDER = Path("src/plasma_assist/requirements")
# As .github/dependabot.yml: a release is a week old before a television gets it.
COOLDOWN = "7 days"


def pins(text: str) -> dict[str, frozenset[str]]:
    """{"package==version": its hashes}"""
    entries = re.split(r"(?m)^(?=[A-Za-z0-9])", text)
    return {entry.split()[0]: frozenset(re.findall(r"sha256:[0-9a-f]{64}", entry)) for entry in entries[1:]}


def compile_lock(root: Path, name: str, *, upgrade: bool = False) -> None:
    """Write root/FOLDER/name.txt from name.in; without `upgrade` the versions already in it stay."""
    command = [
        "uv", "pip", "compile", "--quiet", "--python-version", "3.12",
        "--python-platform", "x86_64-manylinux_2_28", "--generate-hashes", "--strip-extras",
        "-o", str(FOLDER / f"{name}.txt"), str(FOLDER / f"{name}.in"),
    ]  # fmt: skip
    environment = os.environ | ({"UV_EXCLUDE_NEWER": COOLDOWN} if upgrade else {})
    if upgrade:
        (root / FOLDER / f"{name}.txt").unlink(missing_ok=True)
    subprocess.run(command, cwd=root, env=environment, stdout=subprocess.DEVNULL, check=True)


def stale(root: Path) -> list[str]:
    """The locks that are not what their .in files ask for."""
    found = []
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder)
        shutil.copytree(root / FOLDER, copy / FOLDER)
        for source in sorted((root / FOLDER).glob("*.in")):
            lock = source.with_suffix(".txt")
            compile_lock(copy, source.stem)
            if not lock.is_file() or pins(lock.read_text()) != pins((copy / FOLDER / lock.name).read_text()):
                found.append(lock.name)
    return found


def main(argv: list[str], root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser()
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--check", action="store_true")
    how.add_argument("--upgrade", action="store_true")
    options = parser.parse_args(argv)
    if options.check:
        names = stale(root)
        for name in names:
            print(f"{FOLDER / name} is not what its .in file asks for: python packaging/ci/locks.py")
        return 1 if names else 0
    for source in sorted((root / FOLDER).glob("*.in")):
        compile_lock(root, source.stem, upgrade=options.upgrade)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
