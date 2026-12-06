"""Settings, credentials and extras files, with real file modes in a temporary directory."""

import logging
import os
import stat

import pytest

from plasma_assist.adapters import files
from plasma_assist.adapters.files import CredentialsFile, ExtrasFile, LooseMode, SettingsFile
from plasma_assist.core.settings import Settings

TOKEN = "eyJhbGciOiJIUzI1NiJ9." + "a" * 120


def mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_config_dir_follows_xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert files.config_dir() == tmp_path / "plasma-assist"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert files.config_dir() == tmp_path / ".config" / "plasma-assist"
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    assert files.data_dir() == tmp_path / ".local" / "share" / "plasma-assist"
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert files.data_dir() == tmp_path / "data" / "plasma-assist"
    assert SettingsFile().path.name == "settings.json"
    assert CredentialsFile().path.name == "credentials.json"
    assert ExtrasFile().path.name == "extras"


def test_settings_missing_saved_and_loaded(tmp_path):
    store = SettingsFile(tmp_path / "a" / "settings.json")
    assert store.load() == Settings()
    changed = Settings(muted=True, colors=("#000000", "#ffffff"))
    store.save(changed)
    assert store.load() == changed
    assert not list(store.path.parent.glob(".*tmp"))


def test_settings_problems_are_reported_not_fatal(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"muted": true, "volume": 11}')
    loaded = SettingsFile(path).load()
    assert loaded.muted
    assert loaded.problems == ("volume: unknown setting, ignored",)
    path.write_text("{not json")
    assert SettingsFile(path).load().problems == ("the settings are not valid JSON; using the defaults",)
    path.unlink()
    path.mkdir()
    assert "cannot read the settings" in SettingsFile(path).load().problems[0]


def test_a_failed_write_leaves_no_temporary_file(tmp_path, monkeypatch):
    store = SettingsFile(tmp_path / "settings.json")

    def broken(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", broken)
    with pytest.raises(OSError):
        store.save(Settings())
    assert list(tmp_path.iterdir()) == []


def test_credentials_are_private(tmp_path):
    store = CredentialsFile(tmp_path / "plasma-assist" / "credentials.json")
    assert store.load() is None
    assert store.stamp() is None
    store.check()  # nothing there yet: nothing to complain about
    store.save("http://homeassistant.local:8123/", TOKEN)
    assert mode(store.path) == 0o600
    assert mode(store.path.parent) == 0o700
    target, token = store.load()
    assert target.base == "http://homeassistant.local:8123"
    assert token == TOKEN
    assert store.stamp() is not None


@pytest.mark.parametrize("which", ["file", "directory"])
def test_loose_modes_are_refused(tmp_path, which, caplog):
    store = CredentialsFile(tmp_path / "plasma-assist" / "credentials.json")
    store.save("https://ha.example.org", TOKEN)
    (store.path if which == "file" else store.path.parent).chmod(0o644 if which == "file" else 0o755)
    with pytest.raises(LooseMode):
        store.check()
    assert store.load() is None
    assert "must be" in caplog.text
    assert TOKEN not in caplog.text


def test_garbage_is_not_configured_with_one_warning(tmp_path, caplog):
    store = CredentialsFile(tmp_path / "credentials.json")
    tmp_path.chmod(0o700)
    store.path.write_text(TOKEN + "{")
    store.path.chmod(0o600)
    caplog.set_level(logging.DEBUG)
    assert store.load() is None
    assert store.load() is None
    assert caplog.text.count("cannot be used") == 1
    assert "not valid JSON" in caplog.text
    store.path.write_text('["' + TOKEN + '"]')
    assert store.load() is None
    store.path.write_text('{"url": "https://ha.example.org", "token": "short"}')
    assert store.load() is None
    assert TOKEN not in caplog.text
    assert all(TOKEN not in str(record.args) for record in caplog.records)


def test_save_validates(tmp_path):
    store = CredentialsFile(tmp_path / "credentials.json")
    with pytest.raises(ValueError):
        store.save("ftp://x", TOKEN)
    with pytest.raises(ValueError):
        store.save("https://ha.example.org", "short")
    assert not store.path.exists()


def test_extras(tmp_path):
    extras = ExtrasFile(tmp_path / "extras")
    assert extras.read() == []
    extras.add("partials")
    extras.add("wakeword")
    extras.add("partials")
    assert extras.read() == ["partials", "wakeword"]
    assert extras.path.read_text() == "partials\nwakeword\n"


def test_forget_removes_the_credentials(tmp_path):
    store = CredentialsFile(tmp_path / "plasma-assist" / "credentials.json")
    store.forget()  # nothing to forget: no error
    store.save("https://ha.example", "t" * 40)
    assert store.load() is not None
    store.forget()
    assert not store.path.exists() and store.load() is None


@pytest.mark.parametrize("save", ["settings", "credentials", "extras"])
def test_the_folder_is_created_private_whatever_the_umask(tmp_path, save):
    folder = tmp_path / "config" / "plasma-assist"
    old = os.umask(0o002)
    try:
        if save == "settings":
            SettingsFile(folder / "settings.json").save(Settings())
        elif save == "credentials":
            CredentialsFile(folder / "credentials.json").save("https://ha.example", "t" * 40)
        else:
            ExtrasFile(folder / "extras").add("partials")
    finally:
        os.umask(old)
    assert folder.stat().st_mode & 0o777 == 0o700
    CredentialsFile(folder / "credentials.json").check()
