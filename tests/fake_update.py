"""One run of the real updater on a data folder, as a program: `python -m tests.fake_update <folder>
refused|updated`. The release page, the downloads, the installer and the service are the made-up world of
tests/component/test_update.py; what the run leaves in <folder>/state is real. Refused: the installer
ends as it does when the release's programs cannot be had here and working ones would be lost."""

import sys
import tempfile
from pathlib import Path
from subprocess import CompletedProcess

from plasma_assist import __version__, update
from tests.component.test_update import World

VERSION = "99.0.0"
REASON = (
    "the release's programs cannot be used: plasma-assist-overlay: it is for x86_64 and this system runs "
    "aarch64, and cmake and a C++ compiler are needed to build them here. To build them here, install the "
    "tools once: as root: dnf install cmake gcc-c++ make"
)


class Refusing(World):
    def runner(self, argv: list[str], **options) -> CompletedProcess:
        if argv[1].endswith("install.sh"):
            Path(options["env"]["PLASMA_ASSIST_REPORT"]).write_text(REASON + "\n")
        return super().runner(argv, **options)


def main(data: Path, outcome: str) -> None:
    with tempfile.TemporaryDirectory() as made_up:
        world = Refusing(Path(made_up), installed=__version__, latest=f"v{VERSION}")
        # It works on its own releases and the folder's record.
        (data / "state").mkdir(parents=True, exist_ok=True)
        (world.data / "state").symlink_to(data / "state")
        if outcome == "refused":
            world.stage_fails = update.NO_PROGRAMS
        else:  # what it lacked was installed
            (data / update.MISSING_TOOLS).unlink(missing_ok=True)
        print(world.run(nightly=True))


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
