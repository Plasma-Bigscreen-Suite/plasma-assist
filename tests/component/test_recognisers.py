"""The local recognisers: the real microWakeWord on speech fixtures, the caption engine against a
stand-in for sherpa-onnx (its model is 128 MB; tests/integration runs the real one when present),
and the model download against a local archive."""

import hashlib
import io
import itertools
import os
import random
import sys
import tarfile
import types
import wave
from array import array
from dataclasses import replace
from importlib.metadata import files
from pathlib import Path
from typing import ClassVar

import pytest

from plasma_assist.adapters import recognisers
from plasma_assist.adapters.recognisers import CAPTIONS, DownloadError, MicroWakeWord, download
from plasma_assist.ports import Unavailable

AUDIO = Path(__file__).parent.parent / "fixtures" / "audio"


def pcm(name: str) -> bytes:
    with wave.open(str(AUDIO / name), "rb") as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        return wav.readframes(wav.getnframes())


def fired(detector: MicroWakeWord, audio: bytes) -> list[int]:
    """Indexes of the 20 ms chunks on which the detector fires."""
    return [
        index
        for index, start in enumerate(range(0, len(audio), 640))
        if detector.feed(audio[start : start + 640])
    ]


def test_wake_word_fires_on_the_fixture_and_not_on_the_command():
    detector = MicroWakeWord("okay_nabu")
    assert detector.phrase == "Okay Nabu"
    found = fired(detector, pcm("wake-command.wav"))
    assert found, "the wake word was not detected"
    # One region: the model decides every 30 ms, so a 20 ms chunk in between may have no verdict.
    assert all(later - earlier <= 2 for earlier, later in itertools.pairwise(found))
    # After "okay nabu" and before the end of the command.
    assert 0.6 < found[0] * 0.02 < 2.5
    detector.reset()
    assert fired(detector, pcm("command.wav")) == []
    noise = random.Random(7)
    hiss = array("h", [noise.randint(-3000, 3000) for _ in range(16000 * 5)]).tobytes()
    detector.reset()
    assert fired(detector, hiss) == []


def test_wake_word_reset():
    detector = MicroWakeWord("okay_nabu")
    audio = pcm("wake-command.wav")
    fired(detector, audio)
    detector.reset()
    assert fired(detector, audio[:16000]) == []


def test_wake_word_missing_extra(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "pymicro_wakeword", None)
    with pytest.raises(Unavailable) as error:
        recognisers.wake_word("okay_nabu")
    assert error.value.reason == "not_installed"
    assert len([record for record in caplog.records if "not_installed" in record.message]) == 1
    assert "ModuleNotFoundError" in recognisers.missing("wakeword")
    monkeypatch.undo()
    assert recognisers.wake_word("hey_jarvis").phrase == "Hey Jarvis"
    assert recognisers.missing("wakeword") is None


def test_a_wake_word_library_that_does_not_load_is_reported(monkeypatch, caplog):
    """Installed, but its own compiled library is for another C library or processor."""

    def does_not_load(*arguments, **options):
        raise OSError("libc.so.6: version `GLIBC_2.99' not found")

    from pymicro_wakeword import MicroWakeWord as Detector

    monkeypatch.setattr("ctypes.CDLL", does_not_load)
    monkeypatch.delattr(Detector, "__del__")  # complains about what it never opened
    with pytest.raises(Unavailable) as error:
        recognisers.wake_word("okay_nabu")
    assert error.value.reason == "does_not_load"
    assert "GLIBC_2.99" in caplog.text
    assert recognisers.missing("wakeword") == "OSError: libc.so.6: version `GLIBC_2.99' not found"


@pytest.mark.parametrize("damage", ["garbage", "gone"])
def test_a_damaged_wake_word_model_is_told_from_a_missing_library(monkeypatch, tmp_path, caplog, damage):
    """The library itself would crash the process, so the file is compared with the package's record."""
    [model] = [file for file in files("pymicro-wakeword") if file.name == "okay_nabu.tflite"]
    copy = tmp_path / model.name
    if damage == "garbage":
        copy.write_bytes(model.locate().read_bytes()[:1000])
    monkeypatch.setattr(type(model), "locate", lambda file: copy)
    with pytest.raises(Unavailable) as error:
        recognisers.wake_word("okay_nabu")
    assert error.value.reason == "bad_model"
    assert "not the one that was installed" in caplog.text and "Traceback" in caplog.text


def make_archive(tmp_path: Path, files: dict[str, bytes], name: str = CAPTIONS.name) -> tuple[Path, str]:
    archive = tmp_path / "model.tar.bz2"
    with tarfile.open(archive, "w:bz2") as tar:
        for file, data in files.items():
            info = tarfile.TarInfo(f"{name}/{file}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return archive, hashlib.sha256(archive.read_bytes()).hexdigest()


def opener(path: Path):
    def open_(url, timeout):
        assert timeout == 60
        return path.open("rb")

    return open_


def model_files() -> dict[str, bytes]:
    return {name: name.encode() for name in CAPTIONS.names()} | {"README.md": b"licence"}


def model_for(archive: Path, files: dict[str, bytes] | None = None, **changes):
    """CAPTIONS with the digests of a test archive."""
    files = model_files() if files is None else files
    digests = {
        role: (name, hashlib.sha256(files.get(name, b"")).hexdigest())
        for role, (name, _) in CAPTIONS.files.items()
    }
    values = {
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "size": archive.stat().st_size,
        "files": digests,
    }
    return replace(CAPTIONS, **(values | changes))


def test_download_checks_size_and_hash_before_unpacking(tmp_path):
    archive, _ = make_archive(tmp_path, model_files())
    model = model_for(archive)
    seen = []
    folder = download(
        model, tmp_path / "models", opener=opener(archive), progress=lambda d, t: seen.append(d)
    )
    assert sorted(path.name for path in folder.iterdir()) == sorted(CAPTIONS.names())
    assert seen[-1] == archive.stat().st_size
    for changes, words in (({"sha256": "0" * 64}, "SHA-256"), ({"size": 10}, "larger")):
        with pytest.raises(DownloadError) as error:
            download(model_for(archive, **changes), tmp_path / "other", opener=opener(archive))
        assert words in str(error.value)
        assert not (tmp_path / "other" / CAPTIONS.name).exists()


def test_download_is_a_no_op_when_files_exist(tmp_path):
    archive, _ = make_archive(tmp_path, model_files())
    folder = download(model_for(archive), tmp_path / "models", opener=opener(archive))
    assert download(model_for(archive), tmp_path / "models", opener=None) == folder


def test_download_replaces_a_partial_model(tmp_path):
    archive, _ = make_archive(tmp_path, model_files())
    partial = tmp_path / "models" / CAPTIONS.name
    partial.mkdir(parents=True)
    (partial / "tokens.txt").write_text("old")
    download(model_for(archive), tmp_path / "models", opener=opener(archive))
    assert (partial / "tokens.txt").read_bytes() == b"tokens.txt"


def test_download_refuses_path_tricks(tmp_path):
    archive = tmp_path / "model.tar.bz2"
    with tarfile.open(archive, "w:bz2") as tar:
        for name, data in [*model_files().items(), ("../x", b"evil")]:
            info = tarfile.TarInfo(name if name.startswith("..") else f"{CAPTIONS.name}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    download(model_for(archive), tmp_path / "models", opener=opener(archive))
    assert not (tmp_path / "x").exists()
    assert not (tmp_path / "models" / "x").exists()


def test_download_verifies_each_file(tmp_path):
    files = model_files()
    archive, _ = make_archive(tmp_path, files)
    tampered = model_for(archive, files=files | {"tokens.txt": b"other"})
    with pytest.raises(DownloadError) as error:
        download(tampered, tmp_path / "models", opener=opener(archive))
    assert "tokens.txt does not match" in str(error.value)
    (tmp_path / "small").mkdir()
    incomplete, _ = make_archive(tmp_path / "small", {"tokens.txt": b"x"})
    with pytest.raises(DownloadError) as error:
        download(model_for(incomplete), tmp_path / "models", opener=opener(incomplete))
    assert "does not contain" in str(error.value)


class FakeStream:
    def __init__(self):
        self.samples = []
        self.decoded = 0

    def accept_waveform(self, rate, samples):
        assert rate == 16000
        assert all(-1 <= value < 1 for value in samples)
        self.samples.extend(samples)


class FakeRecogniser:
    """Stands in for sherpa_onnx.OnlineRecognizer: 'hears' one letter per 100 ms."""

    made: ClassVar[dict] = {}

    @classmethod
    def from_transducer(cls, **kwargs):
        cls.made = kwargs
        return cls()

    def create_stream(self):
        return FakeStream()

    def is_ready(self, stream):
        return stream.decoded < len(stream.samples) // 1600

    def decode_stream(self, stream):
        stream.decoded += 1

    def get_result(self, stream):
        return " TURN ON"[: stream.decoded + 1]


def install_fake(monkeypatch):
    module = types.ModuleType("sherpa_onnx")
    module.OnlineRecognizer = FakeRecogniser
    monkeypatch.setitem(sys.modules, "sherpa_onnx", module)


def model_folder(tmp_path: Path) -> Path:
    folder = tmp_path / CAPTIONS.name
    folder.mkdir()
    for name in CAPTIONS.names():
        (folder / name).write_text("x")
    return folder


def test_captions_feed_and_reset(tmp_path, monkeypatch):
    install_fake(monkeypatch)
    folder = model_folder(tmp_path)
    engine = recognisers.captions(folder)
    assert FakeRecogniser.made["encoder"] == str(folder / "encoder-epoch-99-avg-1.int8.onnx")
    assert engine.feed(b"\x00\x80" * 1600 + b"\x01") == "t"
    assert engine.feed(b"\xff\x7f" * 3200) == "tur"
    engine.reset()
    assert engine.feed(b"") == ""


def test_captions_without_model_or_extra(tmp_path, monkeypatch, caplog):
    assert recognisers.captions(tmp_path) is None
    monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
    with pytest.raises(Unavailable) as error:
        recognisers.captions(model_folder(tmp_path))
    assert error.value.reason == "not_installed" and "ModuleNotFoundError" in caplog.text
    assert "ModuleNotFoundError" in recognisers.missing("partials")
    install_fake(monkeypatch)
    assert recognisers.missing("partials") is None


def test_a_damaged_caption_model(tmp_path, monkeypatch, caplog):
    def refuses(**kwargs):
        raise RuntimeError("Protobuf parsing failed")

    install_fake(monkeypatch)
    monkeypatch.setattr(FakeRecogniser, "from_transducer", refuses)
    with pytest.raises(Unavailable) as error:
        recognisers.captions(model_folder(tmp_path))
    assert error.value.reason == "bad_model" and "Protobuf parsing failed" in caplog.text


@pytest.mark.skipif(
    not os.environ.get("PLASMA_ASSIST_CAPTION_MODEL"), reason="the real caption model is not downloaded here"
)
def test_real_caption_model():  # pragma: no cover - runs where the 128 MB model is present
    engine = recognisers.captions(Path(os.environ["PLASMA_ASSIST_CAPTION_MODEL"]))
    audio = pcm("command.wav")
    text = ""
    for start in range(0, len(audio), 3200):
        text = engine.feed(audio[start : start + 3200])
    # Flite's synthetic voice is hard to recognise; that something is heard is what counts here.
    assert text.strip()
