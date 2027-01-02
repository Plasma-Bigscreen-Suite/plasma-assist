import pytest

from plasma_assist.core.versions import newer, tag_of, unsolved

PAGE = "https://github.com/Plasma-Bigscreen-Suite/plasma-assist/releases/tag/"


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("0.1.1", "0.1.0"),
        ("0.2.0", "0.1.9"),
        ("1.0.0", "0.99.99"),
        ("0.10.0", "0.9.0"),
        ("v1.2.3", "1.2.2"),
        ("1.0.0", "1.0.0-rc.1"),
        ("1.0.0-rc.2", "1.0.0-rc.1"),
        ("1.0.0-rc.10", "1.0.0-rc.9"),
        ("1.0.0-rc.1", "1.0.0-beta"),
        ("1.0.0-beta", "1.0.0-1"),
        ("1.0.0-rc.1.1", "1.0.0-rc.1"),
    ],
)
def test_newer(one, other):
    assert newer(one, other)
    assert not newer(other, one)


def test_the_same_version_is_not_newer():
    assert not newer("0.1.0", "v0.1.0")
    assert not newer("1.0.0-rc.1", "1.0.0-rc.1")


@pytest.mark.parametrize(
    "bad", ["", "1", "1.2", "1.2.3.4", "one.two.three", "1.2.3-", "1.2.3+build", " 1.2.3"]
)
def test_what_is_not_a_version(bad):
    with pytest.raises(ValueError, match="not a release version"):
        newer(bad, "0.1.0")


def test_tag_of_the_redirect():
    assert tag_of(PAGE + "v1.2.3") == "v1.2.3"
    assert tag_of(PAGE + "1.2.3-rc.1") == "1.2.3-rc.1"


@pytest.mark.parametrize(
    "page",
    [
        "https://github.com/Plasma-Bigscreen-Suite/plasma-assist/releases",
        "https://github.com/login",
        "https://github.com/someone-else/plasma-assist/releases/tag/v9.9.9",
        "http://github.com/Plasma-Bigscreen-Suite/plasma-assist/releases/tag/v9.9.9",
        PAGE + "v9.9.9/../../evil",
        PAGE + "v9.9.9?x=1",
    ],
)
def test_a_redirect_that_is_not_a_release(page):
    with pytest.raises(ValueError, match="did not lead to a release"):
        tag_of(page)


def test_a_tag_that_is_not_a_version():
    with pytest.raises(ValueError, match="not a release version"):
        tag_of(PAGE + "latest")


@pytest.mark.parametrize(
    ("problem", "stands"),
    [
        ({"version": "0.2.0", "kind": "build"}, True),
        ({"version": "0.1.0", "kind": "build"}, False),
        ({"version": "0.0.9", "kind": "build"}, False),
        ({"version": "soon"}, False),
        ({"version": 2}, False),
        ({}, False),
        ("broken", False),
        (None, False),
    ],
)
def test_a_problem_with_a_release_ends_when_it_is_installed(problem, stands):
    assert unsolved(problem, "0.1.0") == (problem if stands else None)
