"""Whether this Python can run this release. The installer asks before it switches to it:

    python -I -m plasma_assist.loads [wakeword] [partials]

Every module of the program must load, else the exit status is 1. An optional part that is asked for
and does not load is no error: what does not work, and why, is printed."""

import importlib
import pkgutil
import sys

import plasma_assist

from .adapters import recognisers

PARTS = {"wakeword": "The local wake word is", "partials": "Live captions are"}


def main(parts: list[str]) -> int:
    for module in pkgutil.walk_packages(plasma_assist.__path__, "plasma_assist."):
        try:
            importlib.import_module(module.name)
        except Exception as error:
            print(f"{module.name}: {type(error).__name__}: {error}", file=sys.stderr)
            return 1
    for part in parts:
        reason = recognisers.missing(part)
        if reason is not None:
            print(f"{PARTS[part]} not available here ({reason}). Everything else works.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
