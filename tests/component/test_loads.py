"""The load check the installer runs with the new environment's Python before it switches."""

import sys

from plasma_assist import loads
from plasma_assist.adapters import recognisers


def test_this_release_loads_and_says_nothing(capsys):
    assert loads.main([]) == 0
    assert loads.main(["wakeword"]) == 0
    assert capsys.readouterr() == ("", "")


def test_a_module_that_does_not_load_fails_it(monkeypatch, capsys):
    monkeypatch.delitem(sys.modules, "plasma_assist.adapters.mpris")
    monkeypatch.setitem(sys.modules, "dbus_fast", None)
    assert loads.main([]) == 1
    assert "plasma_assist.adapters.mpris: ModuleNotFoundError" in capsys.readouterr().err


def test_an_optional_part_that_does_not_load_is_reported_and_no_failure(monkeypatch, capsys):
    monkeypatch.setattr(recognisers, "missing", lambda part: f"OSError: no {part}")
    assert loads.main(["wakeword", "partials"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "The local wake word is not available here (OSError: no wakeword). Everything else works.",
        "Live captions are not available here (OSError: no partials). Everything else works.",
    ]
