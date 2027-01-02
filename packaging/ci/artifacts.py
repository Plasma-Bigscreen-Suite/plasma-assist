"""What a release says of its prebuilt programs: writes DIST/artifacts.json for the archives that
are in DIST (the suite's docs/contracts.md, section 18), read from the built files.

    python3 packaging/ci/artifacts.py --suite bigscreen-suite-X.Y.Z.pyz --version X.Y.Z [--cpu-level L] DIST

The files are read, and the result, services.json.in, requirements.json and capabilities.toml checked,
by the suite's own code (suite.sh gets it), so what passes here is what it accepts.
"""

import argparse
import hashlib
import json
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

NAME = "plasma-assist"
PACKAGING = Path(__file__).resolve().parents[1]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fail(message: str) -> None:
    raise SystemExit(f"artifacts.py: {message}")


def contents(archive: Path) -> dict[str, bytes]:
    """{path without the first folder: bytes} of an archive's files."""
    with tarfile.open(archive) as tar:
        return {m.name.partition("/")[2]: tar.extractfile(m).read() for m in tar if m.isfile()}


def describe(probe, archive: Path, cpu_level: str) -> dict:
    """The entry of one archive."""
    files = contents(archive)
    about = dict(line.split(" ", 1) for line in files["BUILD-INFO"].decode().splitlines())
    programs = {name: probe.read_elf(data) for name, data in files.items() if data[:4] == b"\x7fELF"}
    if not programs or None in programs.values():
        fail(f"{archive.name} has no programs, or one that cannot be read")
    # install.sh compares the files in bin/ with the system, so one elsewhere would go unseen.
    if outside := [name for name in programs if not name.startswith("bin/")]:
        fail(f"{archive.name} has programs outside bin/: {outside}")
    kinds = {(e.machine, e.bits, e.endianness, e.interpreter) for e in programs.values()}
    if len(kinds) != 1:
        fail(f"{archive.name} mixes programs for different systems: {sorted(kinds)}")
    machine, bits, endianness, loader = kinds.pop()
    if machine != about["arch"]:
        fail(f"{archive.name} is for {machine}, and its BUILD-INFO says {about['arch']}")
    needs: dict[str, set[str]] = {}
    for elf in programs.values():
        for library in elf.needed:
            needs.setdefault(library, set()).update(elf.requires.get(library, []))
    versions = {version for names in needs.values() for version in names}
    return {
        "asset": archive.name,
        "sha256": digest(archive),
        "target": {
            "machine": machine,
            "bits": bits,
            "endianness": endianness,
            "libc": {"kind": probe.libc_kind(loader), "min": probe.highest(versions, "GLIBC_") or ""},
            "cpu_level": cpu_level,
        },
        "loader": loader,
        "needs": [{"soname": name, "versions": sorted(needs[name])} for name in sorted(needs)],
        "qt": {
            "min": about["qt"],
            "private_api": any("PRIVATE_API" in version for version in versions),
            "plugins": [],
        },
        "built": {"qt": about["qt"]},
    }


def check(text: str) -> None:
    """The files of the contract, by the code that reads them on a television."""
    from bigscreen_suite import instructions, programs, requirements
    from bigscreen_suite.services import spec

    programs.builds(text, NAME)
    with tempfile.TemporaryDirectory() as folder:
        services = Path(folder) / "services.json"
        text = (PACKAGING / "services.json.in").read_text()
        services.write_text(text.replace("@DATA@", "/home/tv/data").replace("@BACKEND@", "suite"))
        names = [service.name for service in spec.shipped(services, NAME)]
    if names != [NAME, f"{NAME}-update"]:
        fail(f"services.json.in describes {names}")
    needs = requirements.check(json.loads((PACKAGING / "requirements.json").read_text()))
    if needs["component"] != NAME:
        fail(f"requirements.json is about {needs['component']}")
    ours = tomllib.loads((PACKAGING / "capabilities.toml").read_text())["capabilities"]
    data = Path(instructions.__file__).parent / "data/capabilities.toml"
    theirs = tomllib.loads(suite_file(data))["capabilities"]
    wanted = {c for item in requirements.every({NAME: needs}) for c in item["remedy"].get("capabilities", [])}
    if unknown := wanted - theirs.keys():
        fail(f"requirements.json asks for {sorted(unknown)}, which the suite cannot name packages for")
    for name in ours.keys() & theirs.keys():
        for family, package in ours[name]["packages"].items():
            if (named := theirs[name]["packages"][family]) != package:
                fail(f"{name} is {package} for {family} here, and in the suite {named}")


def suite_file(path: Path) -> str:
    """A file inside the suite's program, which is a zip."""
    import zipfile

    program = next(p for p in path.parents if p.suffix == ".pyz")
    with zipfile.ZipFile(program) as inside:
        return inside.read(str(path.relative_to(program))).decode()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--suite", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--cpu-level", default="")
    parser.add_argument("dist", type=Path)
    options = parser.parse_args()
    sys.path.insert(0, str(options.suite.resolve()))
    from bigscreen_suite import probe

    release = f"{NAME}-{options.version}"
    source = options.dist / f"{release}-source.tar.gz"
    archives = sorted(p for p in options.dist.glob(f"{release}-*.tar.gz") if p != source)
    if not archives:
        fail(f"no archives of {release} in {options.dist}")
    found = {
        "schema": 1,
        "component": NAME,
        "version": options.version,
        "source": {"asset": source.name, "sha256": digest(source)},
        "artifacts": [describe(probe, archive, options.cpu_level) for archive in archives],
    }
    text = json.dumps(found, indent=1) + "\n"
    check(text)
    (options.dist / "artifacts.json").write_text(text)
    print(f"artifacts.json: {', '.join(archive.name for archive in archives)}")


if __name__ == "__main__":
    main()
