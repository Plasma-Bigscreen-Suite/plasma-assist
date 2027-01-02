"""What the nightly update compares to know that nothing was installed since it lacked a tool."""

import pytest

from plasma_assist.adapters.tools import fingerprint


@pytest.fixture
def system(tmp_path):
    for folder in ("usr/include/qt6", "usr/lib/cmake", "usr/lib64", "usr/bin", "profile/bin", "one", "two"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "usr/lib/plain").touch()
    return tmp_path


def look(system, **environ) -> str:
    return fingerprint({"PATH": f"{system}/usr/bin:{system}/profile/bin:relative", **environ}, system / "usr")


def test_the_same_system_looks_the_same(system):
    assert look(system) == look(system)
    (system / "usr/bin/firefox").touch()  # has nothing to do with it
    assert look(system) == look(system)
    assert look(system, LANG="C") == look(system)


@pytest.mark.parametrize(
    "installed",
    [
        "usr/include/layer.h", "usr/include/qt6/QtQuick", "usr/lib/cmake/LayerShellQt",
        "usr/lib64/libQt6Core.so.6.12.1", "usr/lib/x86_64-linux-gnu/cmake/Qt6", "profile/lib/cmake/Qt6",
    ],
)  # fmt: skip
def test_what_building_needs_makes_a_difference(system, installed):
    before = look(system)
    (system / installed).mkdir(parents=True)
    assert look(system) != before


def test_so_does_a_tool_or_another_one_of_that_name(system):
    seen = {look(system), look(system, CMAKE_PREFIX_PATH="/opt/qt")}
    for version in ("one", "two"):
        program = system / version / "cmake"
        program.touch()
        program.chmod(0o755)
        link = system / "usr/bin/cmake"
        link.unlink(missing_ok=True)
        link.symlink_to(program)
        seen.add(look(system))
    assert len(seen) == 4


def test_a_folder_that_cannot_be_read_is_left_out(system):
    (system / "usr/lib/cmake").rmdir()
    (system / "usr/lib/cmake").touch()
    assert look(system)
