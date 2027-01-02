"""The television of tests/integration/test_upgrade.py with the real overlay: the release's files as they
were built, and a source that can build them."""

import os
import platform
import time
from pathlib import Path

from tests.integration.test_upgrade import ROOT, UPDATE
from tests.integration.test_upgrade import Television as Base

INPUTS = Path(os.environ.get("INPUTS", "/nonexistent"))
PREBUILT = INPUTS / "plasma-assist-0.0.0-x86_64.tar.gz"
MACHINES = {"x86_64": 62, "aarch64": 183}
NIGHTLY = "import os\nos.environ['SYSTEMD_EXEC_PID'] = str(os.getpid())\n" + UPDATE


class Television(Base):
    LEAVE_OUT = ("docs/", "tests/")

    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        self.env["PLASMA_ASSIST_OVERLAY"] = str(self.data / "current/bin/plasma-assist-overlay")
        self.path = self.env["PATH"]
        (self.home / ".config/plasma-assist/extras").unlink()
        self.config.pop(self.home / ".config/plasma-assist/extras")

    def publish(self, version: str, wheel: bytes, source: bytes) -> None:
        """With the release's real programs; earlier updaters fetch them on every processor."""
        self.overlay_archive = PREBUILT.read_bytes()
        super().publish(version, wheel, source)

    def without_cmake(self) -> None:
        """PATH with everything of this system but that."""
        farm = self.folder / "farm"
        farm.mkdir(exist_ok=True)
        for program in Path("/usr/bin").iterdir():
            if not program.name.startswith("cmake") and not (farm / program.name).is_symlink():
                (farm / program.name).symlink_to(program)
        self.env["PATH"] = self.path.replace(os.environ["PATH"], str(farm))

    def with_cmake(self) -> None:
        self.env["PATH"] = self.path

    def nightly(self, version: str) -> tuple[int, str]:
        url = f"http://127.0.0.1:{self.server.server_address[1]}"
        return self.run(str(self.data / "current/venv/bin/python"), "-c", NIGHTLY, url, version)

    def program(self, name: str = "plasma-assist-overlay") -> Path:
        return self.data / "current/bin" / name

    def shows(self) -> bool:
        """The service runs the installed overlay, a program for this processor."""
        head = self.program().read_bytes()[:20]
        assert int.from_bytes(head[18:20], "little") == MACHINES[platform.machine()]
        wanted = self.program().resolve()
        for process in Path("/proc").glob("[0-9]*/exe"):
            try:
                if process.resolve() == wanted:
                    return True
            except OSError:
                continue
        return False

    def works(self, version: str) -> None:
        assert self.runs(version), self.log()
        # It is read before it is started.
        deadline = time.monotonic() + 60
        while not self.shows() and time.monotonic() < deadline:
            time.sleep(0.5)
        assert self.shows(), self.log()

    def uninstall(self) -> None:
        installer = self.data / "current/share/plasma-assist/packaging/install.sh"
        code, output = self.run("sh", str(installer), "--uninstall")
        assert code == 0, output
        assert not self.data.exists() and (ROOT / "get.sh").is_file()
        assert all(path.read_bytes() == content for path, content in self.config.items())
