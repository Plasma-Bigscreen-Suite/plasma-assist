"""What decides here whether a release's compiled programs can be had: the tools that build them, the
development files, and the libraries they run with. Told apart by names and places only, so that the
nightly update knows without a download that nothing has changed since it last failed for the want of
them (update.py). It may see a change where none matters: then one more try is made."""

import hashlib
import os
import shutil
from collections.abc import Mapping
from pathlib import Path

TOOLS = ("cmake", "c++", "g++", "make", "ninja", "qsb", "awk", "od", "qtpaths6")
# Under each prefix, where CMake, the compiler and the loader look.
FOLDERS = (
    "include", "include/qt6", "share/cmake", "lib/cmake", "lib64/cmake", "lib/*/cmake",
    "lib", "lib64", "lib/*-linux-*", "lib/qt6/bin", "lib64/qt6/bin", "lib/*/qt6/bin",
)  # fmt: skip


def fingerprint(environ: Mapping[str, str] = os.environ, usr: Path = Path("/usr")) -> str:
    path = environ.get("PATH", "")
    seen = [f"{name} {os.path.realpath(found)}" for name in TOOLS if (found := shutil.which(name, path=path))]
    seen += [f"{name} {environ.get(name, '')}" for name in ("CMAKE_GENERATOR", "CMAKE_PREFIX_PATH", "CXX")]
    # Programs of a Nix profile, or of a person's own prefix, bring their libraries beside them.
    prefixes = {usr, *(Path(entry).parent for entry in path.split(os.pathsep) if entry.startswith("/"))}
    for prefix in sorted(prefixes):
        for pattern in FOLDERS:
            for folder in sorted(prefix.glob(pattern)):
                try:
                    names = sorted(os.listdir(folder))
                except OSError:  # not a folder, or not for this user
                    continue
                seen.append(f"{os.path.realpath(folder)} {' '.join(names)}")
    return hashlib.sha256("\n".join(seen).encode(errors="surrogateescape")).hexdigest()
