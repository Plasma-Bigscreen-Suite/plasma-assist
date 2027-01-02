"""packaging/fits.awk: whether a program can run here, read from its file. Every case is a small
system under a folder. With SUITE_PROBE (the suite's bigscreen_probe.py) the probe judges each case
too and must name the same reasons: the rules are its rules."""

import hashlib
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.elf import ARM64, GLIBC, MUSL, elf, loader_cache

PACKAGING = Path(__file__).parents[2] / "packaging"
LIBC = {"libc.so.6": ["GLIBC_2.2.5", "GLIBC_2.34"]}
QT = {"libQt6Core.so.6": ["Qt_6", "Qt_6.8"]}
NEEDS = {**LIBC, **QT, "libplain.so.1": []}


def probe():
    path = os.environ.get("SUITE_PROBE")
    if not path:
        return None
    spec = importlib.util.spec_from_file_location("bigscreen_probe", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write(path: Path, content: str | bytes, mode: int = 0o644) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    path.chmod(mode)
    return path


class Fits(unittest.TestCase):
    probe = probe()

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="fits-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.release = self.root / "release"
        self.system(GLIBC, "/usr/lib64")

    def system(self, loader: str, libraries: str, **about) -> None:
        """A system whose programs use `loader`, with its libraries in one folder."""
        self.at = self.root / "system"
        shutil.rmtree(self.at, ignore_errors=True)
        self.libraries = libraries
        for name in ("python3", "sh"):
            write(self.at / f"usr/bin/{name}", elf(interpreter=loader, **about), 0o755)
        write(self.at / loader[1:], elf(**about), 0o755)
        self.library("libc.so.6", "GLIBC_2.2.5", "GLIBC_2.34", "GLIBC_2.39", **about)
        self.library("libQt6Core.so.6", "Qt_6", "Qt_6.8", "Qt_6.9", "Qt_6.12", "Qt_6.12_PRIVATE_API", **about)
        self.library("libplain.so.1", **about)

    def library(self, name: str, *defines: str, folder: str = "", **about) -> None:
        write(self.at / (folder or self.libraries)[1:] / name, elf(defines=defines, **about))

    def awk(self, *arguments: str, **extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["awk", "-f", str(PACKAGING / "fits.awk"), str(self.at / "usr/bin/sh"), *arguments],
            env={"PATH": os.environ["PATH"], "LC_ALL": "C", "AMBIENT_ROOT": str(self.at), **extra},
            capture_output=True,
            text=True,
        )

    def judge(self, program: bytes, **extra: str) -> list[str]:
        """The codes for one program; the probe has to give the same."""
        shutil.rmtree(self.release, ignore_errors=True)
        file = write(self.release / "bin/program", program, 0o755)
        done = self.awk("--", str(file), **extra)
        self.assertEqual(done.stderr, "")
        codes = [line.split("\t")[0] for line in done.stdout.splitlines()]
        self.assertEqual(done.returncode, 1 if codes else 0)
        self.said = done.stdout
        if self.probe:
            host = self.probe.Host({"BIGSCREEN_PROBE_ROOT": str(self.at), "PATH": "/usr/bin", **extra})
            theirs = [code for code, _ in self.probe.unpacked(host, str(self.release))]
            self.assertEqual(sorted(codes), sorted(theirs), "the suite's probe says otherwise")
        return codes

    def test_a_program_that_fits(self) -> None:
        self.assertEqual(self.judge(elf(interpreter=GLIBC, requires=NEEDS)), [])

    def test_a_script_has_nothing_to_compare(self) -> None:
        self.assertEqual(self.judge(b"#!/bin/sh\nexit 0\n"), [])
        self.assertEqual(self.judge(b"\x7fEL"), [])

    def test_another_processor(self) -> None:
        self.assertEqual(self.judge(elf(ARM64, interpreter=GLIBC)), ["binary.machine-mismatch"])
        self.assertIn("program: it is for aarch64 and this system runs x86_64", self.said)
        self.assertEqual(
            self.judge(elf(3, 32, interpreter="/lib/ld-linux.so.2")), ["binary.machine-mismatch"]
        )
        self.assertEqual(
            self.judge(elf(22, 64, ">", interpreter="/lib/ld64.so.1")), ["binary.machine-mismatch"]
        )
        self.assertEqual(self.judge(elf(9999, interpreter=GLIBC)), ["binary.machine-mismatch"])

    def test_another_c_library(self) -> None:
        self.assertEqual(self.judge(elf(interpreter=MUSL)), ["binary.libc-mismatch"])
        self.system(MUSL, "/usr/lib")
        glibc = elf(interpreter=GLIBC, requires=NEEDS)
        self.assertEqual(self.judge(glibc), ["binary.libc-mismatch"])
        self.assertIn("it is for glibc and this system has musl", self.said)
        # A compatibility layer brings the loader and changes nothing.
        write(self.at / GLIBC[1:], elf())
        self.assertEqual(self.judge(glibc), ["binary.libc-mismatch"])

    def test_a_loader_that_is_not_there(self) -> None:
        other = "/opt/ld-linux-x86-64.so.2"
        self.assertEqual(self.judge(elf(interpreter=other)), ["binary.loader-missing"])

    def test_libraries_and_versions_that_are_not_there(self) -> None:
        needs = {"libnone.so.1": [], "libc.so.6": ["GLIBC_2.40", "GLIBC_2.34"], **QT}
        self.assertEqual(
            self.judge(elf(interpreter=GLIBC, requires=needs)),
            ["binary.library-missing", "binary.version-missing"],
        )
        self.assertIn("libc.so.6 has no GLIBC_2.40\n", self.said)

    def test_qt_too_old_and_qt_private_symbols(self) -> None:
        newer = {"libQt6Core.so.6": ["Qt_6", "Qt_6.13"]}
        self.assertEqual(self.judge(elf(interpreter=GLIBC, requires=newer)), ["binary.version-missing"])
        private = {"libQt6Core.so.6": ["Qt_6_PRIVATE_API"]}
        self.assertEqual(self.judge(elf(interpreter=GLIBC, requires=private)), ["qt.private-api-tag"])
        same = {"libQt6Core.so.6": ["Qt_6.12_PRIVATE_API"]}
        self.assertEqual(self.judge(elf(interpreter=GLIBC, requires=same)), [])

    def test_a_version_that_is_only_wished_for(self) -> None:
        needs = {"libc.so.6": ["GLIBC_2.34", "GLIBC_ABI_DT_X"]}
        program = elf(interpreter=GLIBC, requires=needs, weak=("GLIBC_ABI_DT_X",))
        self.assertEqual(self.judge(program), [])
        self.assertEqual(self.judge(elf(interpreter=GLIBC, requires=needs)), ["binary.version-missing"])

    def test_a_library_for_another_processor_is_passed_over(self) -> None:
        self.library("libonly32.so.1", machine=3, bits=32)
        self.assertEqual(
            self.judge(elf(interpreter=GLIBC, requires={"libonly32.so.1": []})), ["binary.library-missing"]
        )
        self.library("libonly32.so.1", folder="/usr/lib")
        self.assertEqual(self.judge(elf(interpreter=GLIBC, requires={"libonly32.so.1": []})), [])

    def test_a_library_that_is_no_library_is_passed_over(self) -> None:
        """The loader would refuse it. The file before it must not lend it its processor."""
        needs = elf(interpreter=GLIBC, requires={"libplain.so.1": [], "libfar.so.1": []})
        write(self.at / "usr/lib64/libfar.so.1", "INPUT(libother.so)" + " " * 64)
        file = write(self.release / "bin/program", needs)
        self.assertEqual(
            self.awk("--", str(file)).stdout,
            "binary.library-missing\tprogram: libfar.so.1 is not installed\n",
        )
        write(
            file, elf(interpreter=GLIBC, requires={"libplain.so.1": [], "libfar.so.1": []}, search="/opt/far")
        )
        write(self.at / "opt/far/libfar.so.1", "no library" * 10)
        self.assertEqual(self.awk("--", str(file)).stdout.count("libfar.so.1 is not installed"), 1)
        self.library("libfar.so.1", folder="/usr/lib")
        self.assertEqual(self.awk("--", str(file)).stdout, "")

    def test_a_damaged_program(self) -> None:
        whole = elf(interpreter=GLIBC, requires=NEEDS)
        self.assertEqual(self.judge(whole[:150]), ["binary.unreadable"])
        self.assertEqual(self.judge(whole[:-20]), ["binary.unreadable"])

    def test_the_folders_libraries_are_in(self) -> None:
        needs = elf(interpreter=GLIBC, requires={"libfar.so.1": ["FAR_2"]})
        self.assertEqual(self.judge(needs), ["binary.library-missing"])
        # The loader's cache knows folders nobody else names, and takes the first copy in it.
        self.library("libfar.so.1", "FAR_2", folder="/opt/far")
        self.library("libfar.so.1", "FAR_1", folder="/usr/lib64")
        self.library("libfar.so.1", "FAR_0", folder="/opt/far/glibc-hwcaps/x86-64-v3")
        paths = [
            "/opt/far/glibc-hwcaps/x86-64-v3/libfar.so.1",
            "/opt/far/libfar.so.1",
            "/usr/lib64/libfar.so.1",
        ]
        for old in (False, True):
            write(self.at / "etc/ld.so.cache", loader_cache(paths, old))
            self.assertEqual(self.judge(needs), [])
        write(self.at / "etc/ld.so.cache", b"garbled")
        self.assertEqual(self.judge(needs), ["binary.version-missing"])
        # Debian's folder.
        self.system(GLIBC, "/usr/lib/x86_64-linux-gnu")
        self.assertEqual(self.judge(elf(interpreter=GLIBC, requires=NEEDS)), [])

    def test_a_program_for_musl(self) -> None:
        self.system(MUSL, "/usr/lib")
        needs = {"libc.musl-x86_64.so.1": [], **QT}
        write(self.at / "usr/lib/libc.musl-x86_64.so.1", elf())
        self.assertEqual(self.judge(elf(interpreter=MUSL, requires=needs)), [])
        # Its own path file.
        self.library("libfar.so.1", folder="/opt/far")
        far = elf(interpreter=MUSL, requires={"libfar.so.1": []})
        self.assertEqual(self.judge(far), ["binary.library-missing"])
        write(self.at / "etc/ld-musl-x86_64.path", "/usr/lib\n/opt/far\n")
        self.assertEqual(self.judge(far), [])

    def test_the_environments_folders_come_first(self) -> None:
        mine = self.root / "mine"
        write(mine / "libfar.so.1", elf(defines=("FAR_2",)))
        needs = elf(interpreter=GLIBC, requires={"libfar.so.1": ["FAR_2"]})
        file = write(self.release / "bin/program", needs)
        self.assertEqual(self.awk("--", str(file)).returncode, 1)
        self.assertEqual(self.awk("--", str(file), BIGSCREEN_SUITE_LIBDIRS=f"/none:{mine}").returncode, 0)
        shutil.copytree(mine, self.at / "mine")
        self.assertEqual(self.awk("--", str(file), LD_LIBRARY_PATH="/mine:relative").returncode, 0)

    def test_the_programs_own_folders_come_before_all(self) -> None:
        needs = {"libfar.so.1": ["FAR_2"]}
        self.library("libfar.so.1", "FAR_1")
        self.library("libfar.so.1", "FAR_2", folder="/opt/far")
        self.assertEqual(self.judge(elf(interpreter=GLIBC, requires=needs)), ["binary.version-missing"])
        for about in ({"search": "/nowhere:/opt/far"}, {"rpath": "/opt/far"}):
            self.assertEqual(self.judge(elf(interpreter=GLIBC, requires=needs, **about)), [])
        # The newer way to name them is the one that counts, and the program's folder may be meant.
        both = elf(interpreter=GLIBC, requires=needs, search="/nowhere", rpath="/opt/far")
        self.assertEqual(self.judge(both), ["binary.version-missing"])
        self.library("libfar.so.1", "FAR_2", folder=f"{self.release}/lib")
        write(self.at / str(self.release)[1:] / "bin/program", b"")
        for word in ("$ORIGIN", "${ORIGIN}"):
            self.assertEqual(self.judge(elf(interpreter=GLIBC, requires=needs, search=f"{word}/../lib")), [])
        # Not for the programs checked after it.
        file = write(self.root / "one", elf(interpreter=GLIBC, requires=needs, search="/opt/far"))
        other = write(self.root / "two", elf(interpreter=GLIBC, requires=needs))
        self.assertEqual(
            self.awk("--", str(file), str(other)).stdout.count("two: libfar.so.1 has no FAR_2"), 1
        )

    def test_a_system_that_cannot_be_read_fits_nothing(self) -> None:
        write(self.at / "usr/bin/sh", b"#!/bin/something\n", 0o755)
        write(self.at / "usr/bin/python3", b"#!/bin/something\n", 0o755)
        self.assertEqual(self.judge(elf(interpreter=GLIBC)), ["binary.system-unknown"])

    def test_the_first_program_that_says_something_stands_for_the_system(self) -> None:
        # A static busybox has no loader; the next program does.
        write(self.at / "usr/bin/static", elf())
        file = write(self.release / "bin/program", elf(interpreter=GLIBC, requires=NEEDS))
        done = subprocess.run(
            [
                "awk",
                "-f",
                str(PACKAGING / "fits.awk"),
                str(self.at / "none"),
                str(self.at / "usr/bin/static"),
                str(self.at / "usr/bin/sh"),
                "--",
                str(file),
            ],
            env={"PATH": os.environ["PATH"], "LC_ALL": "C", "AMBIENT_ROOT": str(self.at)},
            capture_output=True,
            text=True,
        )
        self.assertEqual((done.stdout, done.returncode), ("", 0))

    def test_several_files_and_names_with_quotes(self) -> None:
        good = write(self.root / "it's/a program", elf(interpreter=GLIBC, requires=NEEDS))
        bad = write(self.root / "it's/another", elf(ARM64, interpreter=GLIBC))
        done = self.awk("--", str(good), str(bad))
        self.assertEqual(done.stdout.count("\n"), 1)
        self.assertTrue(done.stdout.startswith("binary.machine-mismatch\tanother: "))

    def test_the_newest_version_a_library_defines(self) -> None:
        done = self.awk("--highest", "libQt6Core.so.6", "Qt_6.")
        self.assertEqual((done.stdout, done.returncode), ("12\n", 0))
        for library, prefix in (("libQt6Core.so.6", "X_"), ("libnone.so.6", "Qt_6.")):
            done = self.awk("--highest", library, prefix)
            self.assertEqual((done.stdout, done.returncode), ("", 1))


class TheSameAsAmbients(unittest.TestCase):
    def test_the_copy_is_unchanged(self) -> None:
        """Ambient's, Glance's and this installer ask with the same rules: packaging/ci/fits.txt."""
        lines = (PACKAGING / "ci" / "fits.txt").read_text().splitlines()
        wanted = next(line for line in lines if line.endswith(".awk"))
        found = hashlib.sha256((PACKAGING / "fits.awk").read_bytes()).hexdigest()
        self.assertEqual(f"{found}  packaging/fits.awk", wanted)


if __name__ == "__main__":
    unittest.main()
