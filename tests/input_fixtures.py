"""The shared examples of the input from Couchloom Cast (tests/fixtures/input): requests, replies,
flows and frames. Couchloom Cast's tests hold an identical copy."""

import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent / "fixtures" / "input"
FLOWS = sorted(path.stem for path in (FIXTURES / "flows").glob("*.json"))
INVALID = sorted(path.stem for path in (FIXTURES / "invalid").glob("*.json"))


def load(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text())["value"]
