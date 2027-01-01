"""Local recognisers: the wake word (microWakeWord through `pymicro-wakeword`) and live captions
(a streaming Zipformer through `sherpa-onnx`). Both are optional extras; without them, or where
they do not load, the service runs with the remote button only, or without captions.

Neither sends anything anywhere. The caption model is not shipped: `plasma-assist setup --captions`
downloads it from sherpa-onnx's own releases and checks its SHA-256."""

import base64
import hashlib
import importlib.metadata
import logging
import shutil
import tarfile
import tempfile
import urllib.request
from array import array
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..ports import Unavailable

log = logging.getLogger(__name__)


def _check_model(name: str) -> None:
    """The library crashes the whole process on a damaged model, so compare it with what the package
    says it installed. Raises ValueError, or OSError when it cannot be read."""
    files = importlib.metadata.files("pymicro-wakeword") or []
    for file in files:
        if file.name == f"{name}.tflite" and file.hash:
            digest = hashlib.new(file.hash.mode, file.locate().read_bytes()).digest()
            if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == file.hash.value:
                return
    raise ValueError(f"the model {name} is not the one that was installed")


class MicroWakeWord:
    """A built-in microWakeWord model (Apache-2.0): okay_nabu, hey_jarvis, hey_mycroft, alexa."""

    def __init__(self, model: str) -> None:
        from pymicro_wakeword import MicroWakeWord as Detector
        from pymicro_wakeword import MicroWakeWordFeatures, Model

        _check_model(model)
        self._detector = Detector.from_builtin(Model(model))
        self._features = MicroWakeWordFeatures()
        self.phrase: str = self._detector.wake_word

    def feed(self, pcm: bytes) -> bool:
        detected = False
        for features in self._features.process_streaming(pcm):
            # Every window is processed, also after a detection, so the detector's state stays
            # in step with the audio.
            detected = bool(self._detector.process_streaming(features)) or detected
        return detected

    def reset(self) -> None:
        self._detector.reset()
        self._features.reset()


def missing(part: str) -> str | None:
    """Why the optional part `part` (the name of its extra) cannot be used with this Python, processor
    or C library; None when its library loads."""
    try:
        if part == "wakeword":
            MicroWakeWord("okay_nabu")  # its own library is only loaded for a model
        else:
            import sherpa_onnx  # noqa: F401
    except Exception as error:  # not installed, or a library of its own that does not load here
        return f"{type(error).__name__}: {error}"
    return None


def _unavailable(what: str, library: str, error: Exception) -> Unavailable:
    """Log what happened, and say in a word what get_state tells of it. The service runs on without."""
    if isinstance(error, ModuleNotFoundError) and error.name == library:
        reason = "not_installed"
    elif isinstance(error, ImportError) or (isinstance(error, OSError) and error.errno is None):
        reason = "does_not_load"  # ctypes raises an OSError without a number; a file that is missing has one
    else:
        reason = "bad_model"
    log.warning("no %s (%s): %s: %s", what, reason, type(error).__name__, error, exc_info=error)
    return Unavailable(reason)


def wake_word(model: str) -> MicroWakeWord:
    """The detector. Raises Unavailable when the `wakeword` extra or the model cannot be used."""
    try:
        return MicroWakeWord(model)
    except Exception as error:
        raise _unavailable("local wake word", "pymicro_wakeword", error) from None


@dataclass(frozen=True)
class Model:
    """A streaming recogniser from sherpa-onnx's releases, and the files of it that are used."""

    name: str
    url: str
    sha256: str
    size: int
    licence: str
    # role -> (file name inside the archive, its SHA-256)
    files: dict[str, tuple[str, str]]

    def names(self) -> list[str]:
        return [name for name, _ in self.files.values()]


CAPTIONS = Model(
    name="sherpa-onnx-streaming-zipformer-en-20M-2023-02-17",
    url=(
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
        "sherpa-onnx-streaming-zipformer-en-20M-2023-02-17.tar.bz2"
    ),
    sha256="9c559283e8498d3fe95913c79ca1cb454bb26281ac2b102b41306c7d752765d9",
    size=127887156,
    licence="Apache-2.0",
    # The three model digests are Hugging Face's LFS digests of the same files (independent of the
    # archive); the tokens digest was measured from two downloads of the archive.
    files={
        "tokens": ("tokens.txt", "49e3c2646595fd907228b3c6787069658f67b17377c60aeb8619c4551b2316fb"),
        "encoder": (
            "encoder-epoch-99-avg-1.int8.onnx",
            "3810755ce7c3ab26b42a8bcf39d191308fa27fb0f53358823ba46141d03b7eb3",
        ),
        "decoder": (
            "decoder-epoch-99-avg-1.onnx",
            "45a7f940ecfb53d89fa270ad11b88b961e53a317203eb24b1c8e95ed208b0f30",
        ),
        "joiner": (
            "joiner-epoch-99-avg-1.int8.onnx",
            "e085d73b593cf9b0707f370dbd656d58327d3fe36d80d849202ef81df02cb01e",
        ),
    },
)


class DownloadError(RuntimeError):
    pass


def download(
    model: Model,
    directory: Path,
    *,
    opener: Callable[..., Any] = urllib.request.urlopen,
    progress: Callable[[int, int], None] = lambda done, total: None,
) -> Path:
    """Fetch `model` into `directory/<name>`, keeping only the files used. Checks the SHA-256 of
    the archive before anything is unpacked. Returns the model's folder."""
    target = directory / model.name
    if all((target / file).is_file() for file in model.names()):
        return target
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as work:
        archive = Path(work) / "model.tar.bz2"
        digest = hashlib.sha256()
        done = 0
        with opener(model.url, timeout=60) as response, archive.open("wb") as file:
            while block := response.read(1 << 20):
                done += len(block)
                if done > model.size:
                    raise DownloadError("the download is larger than the model")
                digest.update(block)
                file.write(block)
                progress(done, model.size)
        if digest.hexdigest() != model.sha256:
            raise DownloadError("the download does not match the model's SHA-256; nothing was installed")
        unpacked = Path(work) / "unpacked"
        unpacked.mkdir()
        wanted = {f"{model.name}/{file}" for file in model.names()}
        with tarfile.open(archive, "r:bz2") as tar:
            members = [member for member in tar.getmembers() if member.name in wanted and member.isfile()]
            if len(members) != len(wanted):
                raise DownloadError("the archive does not contain the model's files")
            tar.extractall(unpacked, members=members, filter="data")
        for name, sha256 in model.files.values():
            if hashlib.sha256((unpacked / model.name / name).read_bytes()).hexdigest() != sha256:
                raise DownloadError(f"{name} does not match its SHA-256; nothing was installed")
        if target.exists():
            shutil.rmtree(target)
        (unpacked / model.name).rename(target)
    return target


class SherpaCaptions:
    """Live captions: a guess of what is being said, updated as audio comes in."""

    def __init__(self, folder: Path, model: Model = CAPTIONS) -> None:
        import sherpa_onnx

        files = {key: str(folder / name) for key, (name, _) in model.files.items()}
        self._recogniser = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=files["tokens"],
            encoder=files["encoder"],
            decoder=files["decoder"],
            joiner=files["joiner"],
            num_threads=2,
            sample_rate=16000,
            feature_dim=80,
            decoding_method="greedy_search",
        )
        self._stream = self._recogniser.create_stream()

    def feed(self, pcm: bytes) -> str:
        samples = array("h")
        samples.frombytes(pcm[: len(pcm) - len(pcm) % 2])
        self._stream.accept_waveform(16000, [sample / 32768 for sample in samples])
        while self._recogniser.is_ready(self._stream):
            self._recogniser.decode_stream(self._stream)
        return str(self._recogniser.get_result(self._stream)).strip().lower()

    def reset(self) -> None:
        self._stream = self._recogniser.create_stream()


def captions(folder: Path) -> SherpaCaptions | None:
    """The caption engine; None when its model was never set up. Raises Unavailable when the model is
    there and it or the `partials` extra cannot be used."""
    if not all((folder / name).is_file() for name in CAPTIONS.names()):
        return None
    try:
        return SherpaCaptions(folder)
    except Exception as error:
        raise _unavailable("live captions", "sherpa_onnx", error) from None
