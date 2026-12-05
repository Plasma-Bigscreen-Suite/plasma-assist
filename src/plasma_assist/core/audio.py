"""Audio helpers without I/O: the pre-roll buffer and the level meter.

All audio in this program is raw PCM: 16 kHz, mono, signed 16-bit in the machine's byte order
(little-endian on every supported machine)."""

import math
from array import array
from collections import deque
from collections.abc import Callable

SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2
BYTES_PER_SECOND = SAMPLE_RATE * SAMPLE_WIDTH

# The level shown on screen: this many dBFS and quieter is 0, LEVEL_CEILING_DB and louder is 1.
LEVEL_FLOOR_DB = -55.0
LEVEL_CEILING_DB = -12.0
LEVEL_INTERVAL_S = 1 / 25


def bytes_for(milliseconds: float) -> int:
    """How many bytes `milliseconds` of audio take, on a whole sample."""
    return int(SAMPLE_RATE * milliseconds / 1000) * SAMPLE_WIDTH


class PreRoll:
    """The most recent audio, at most `capacity` bytes of it.

    Audio captured while a pipeline run is being set up waits here, so nothing spoken between the
    activation and the moment Home Assistant is ready is lost; the oldest audio is dropped first.
    """

    def __init__(self, capacity: int) -> None:
        self.capacity = max(0, capacity - capacity % SAMPLE_WIDTH)
        self._chunks: deque[bytes] = deque()
        self._size = 0

    def __len__(self) -> int:
        return self._size

    def push(self, chunk: bytes) -> None:
        self._chunks.append(chunk)
        self._size += len(chunk)
        self._trim(self.capacity)

    def keep_tail(self, size: int) -> None:
        """Forget everything but the last `size` bytes."""
        self._trim(max(0, size - size % SAMPLE_WIDTH))

    def clear(self) -> None:
        self._chunks.clear()
        self._size = 0

    def drain(self) -> bytes:
        """Everything that is buffered, oldest first; the buffer is empty afterwards."""
        audio = b"".join(self._chunks)
        self.clear()
        return audio

    def _trim(self, limit: int) -> None:
        while self._size > limit:
            excess = self._size - limit
            oldest = self._chunks[0]
            if len(oldest) <= excess:
                self._chunks.popleft()
                self._size -= len(oldest)
            else:
                # Cut on a whole sample, so what stays is still aligned.
                cut = excess + excess % SAMPLE_WIDTH
                self._chunks[0] = oldest[cut:]
                self._size -= cut


def rms(pcm: bytes) -> float:
    """Root mean square of the samples in `pcm`, 0..32768. A trailing odd byte is ignored."""
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) - len(pcm) % SAMPLE_WIDTH])
    if not samples:
        return 0.0
    return math.sqrt(sum(sample * sample for sample in samples) / len(samples))


def level(pcm: bytes) -> float:
    """How loud `pcm` is, from 0 (silence) to 1 (loud speech), on a decibel scale."""
    value = rms(pcm)
    if value <= 0:
        return 0.0
    decibels = 20 * math.log10(value / 32768)
    scaled = (decibels - LEVEL_FLOOR_DB) / (LEVEL_CEILING_DB - LEVEL_FLOOR_DB)
    return min(1.0, max(0.0, scaled))


class LevelMeter:
    """Turns audio into level readings, at most one every `interval` seconds.

    Between two readings the loudest chunk counts, so a short peak is not lost."""

    def __init__(self, now: Callable[[], float], interval: float = LEVEL_INTERVAL_S) -> None:
        self._now = now
        self._interval = interval
        self._next = 0.0
        self._peak = 0.0

    def feed(self, pcm: bytes) -> float | None:
        """The level to report now, or None when the last reading is too recent."""
        self._peak = max(self._peak, level(pcm))
        now = self._now()
        if now < self._next:
            return None
        self._next = now + self._interval
        reading, self._peak = self._peak, 0.0
        return round(reading, 3)

    def reset(self) -> None:
        self._next = 0.0
        self._peak = 0.0
