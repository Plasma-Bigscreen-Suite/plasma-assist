"""Write VERSION into the [project] table of a pyproject.toml (the release build's copy only; the
version is never committed). Only the static `version = "..."` line of that table is rewritten.

    python3 stamp_version.py PYPROJECT VERSION
"""

import re
import sys
import tomllib


def stamp(text: str, version: str) -> str:
    project = tomllib.loads(text).get("project", {})
    table = re.search(r"(?ms)^\[project\][ \t]*(?:#[^\r\n]*)?\r?$(.*?)(?=^\[|\Z)", text)
    line = re.compile(r'(?m)^version[ \t]*=[ \t]*"[^"\r\n]*"')
    if "version" not in project or table is None or not line.search(table[1]):
        raise SystemExit('pyproject.toml needs a static version = "..." line under [project]')
    body = line.sub(lambda match: f'version = "{version}"', table[1], count=1)
    text = text[: table.start(1)] + body + text[table.end(1) :]
    if tomllib.loads(text).get("project", {}).get("version") != version:
        raise SystemExit(f"pyproject.toml's [project] version is not {version} after stamping")
    return text


if __name__ == "__main__":
    path, version = sys.argv[1], sys.argv[2]
    with open(path, encoding="utf-8", newline="") as handle:
        original = handle.read()
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(stamp(original, version))
