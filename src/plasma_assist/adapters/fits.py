"""Whether a compiled program may be started here, read from its file (packaging/fits.awk, which the
installer asks too). The installer looked before it installed the program, but the system may have
changed since: another computer with this home, another Qt, or an emulator that has gone."""

import asyncio
import contextlib
import os
import shutil
import sys
from pathlib import Path

TIMEOUT = 30.0
# The answers that say nothing about the program: asking again may tell.
SLOW = "checking it took too long"
SILENT = "it cannot be checked"
UNKNOWN = (SLOW, SILENT)
# Programs of this system: the first compiled one stands for its processor, C library and loader.
OWN = ("sh", "awk", "od", "tar")


def rules() -> Path:
    """Beside this release's environment, where the installer puts it."""
    return Path(sys.prefix).parent / "share" / "plasma-assist" / "packaging" / "fits.awk"


def compiled(path: str) -> bool:
    with contextlib.suppress(OSError), open(path, "rb") as file:
        return file.read(4) == b"\x7fELF"
    return False


async def problem(program: str) -> str | None:
    """Why `program` must not be started here; None when nothing speaks against it. Without the rules
    (a checkout) nothing is compared: what runs there was built there."""
    path = shutil.which(program)
    if path is None or not compiled(path) or not rules().is_file():
        return None
    own = [found for found in map(shutil.which, OWN) if found]
    if not shutil.which("awk") or not shutil.which("od"):
        return "it cannot be checked without awk and od"
    process = await asyncio.create_subprocess_exec(
        "awk", "-f", str(rules()), *own, "--", path,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env={**os.environ, "LC_ALL": "C"},
    )  # fmt: skip
    try:
        said, _ = await asyncio.wait_for(process.communicate(), TIMEOUT)
    except TimeoutError:
        process.kill()
        await process.wait()
        return SLOW
    if process.returncode == 0:
        return None
    lines = said.decode(errors="replace").splitlines()
    return "; ".join(line.partition("\t")[2] or line for line in lines) or SILENT
