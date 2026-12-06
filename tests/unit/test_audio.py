import math
from array import array

from plasma_assist.core.audio import (
    BYTES_PER_SECOND,
    LevelMeter,
    PreRoll,
    bytes_for,
    level,
    rms,
)


def tone(amplitude: int, samples: int = 1600) -> bytes:
    return array("h", [round(amplitude * math.sin(i / 5)) for i in range(samples)]).tobytes()


def test_bytes_for_whole_samples():
    assert bytes_for(1000) == BYTES_PER_SECOND == 32000
    assert bytes_for(1500) == 48000
    assert bytes_for(0.04) == 0
    assert bytes_for(0.1) == 2


def test_preroll_keeps_the_newest_audio_on_whole_samples():
    roll = PreRoll(9)
    assert roll.capacity == 8
    roll.push(b"ab")
    roll.push(b"cdef")
    assert len(roll) == 6
    roll.push(b"ghij")
    assert len(roll) == 8
    assert roll.drain() == b"cdefghij"
    assert len(roll) == 0
    assert roll.drain() == b""


def test_preroll_cuts_inside_a_chunk_on_a_sample_boundary():
    roll = PreRoll(4)
    roll.push(b"abcdef")
    assert roll.drain() == b"cdef"
    roll.push(b"abcde")  # odd excess of 1 rounds up to a whole sample
    assert roll.drain() == b"cde"


def test_preroll_keep_tail_and_clear():
    roll = PreRoll(100)
    roll.push(b"0123456789")
    roll.keep_tail(5)
    assert roll.drain() == b"6789"
    roll.push(b"abc")
    roll.keep_tail(0)
    assert len(roll) == 0
    roll.push(b"xy")
    roll.clear()
    assert roll.drain() == b""


def test_preroll_with_no_capacity_holds_nothing():
    roll = PreRoll(1)
    roll.push(b"abcd")
    assert roll.capacity == 0
    assert roll.drain() == b""


def test_rms_and_level():
    assert rms(b"") == 0.0
    assert rms(b"\x01") == 0.0
    assert rms(array("h", [3, -3, 3, -3]).tobytes() + b"\x07") == 3.0
    assert level(bytes(320)) == 0.0
    assert level(tone(32767)) == 1.0
    assert level(tone(10)) == 0.0
    middle = level(tone(1500))
    assert 0.3 < middle < 0.7


def test_level_meter_limits_the_rate_and_keeps_the_peak():
    clock = [0.0]
    meter = LevelMeter(lambda: clock[0], interval=0.04)
    assert meter.feed(tone(1500)) is not None
    clock[0] = 0.01
    assert meter.feed(tone(30000)) is None
    clock[0] = 0.02
    assert meter.feed(bytes(320)) is None
    clock[0] = 0.05
    assert meter.feed(bytes(320)) == 1.0  # the loud chunk in between is not lost
    clock[0] = 0.10
    assert meter.feed(bytes(320)) == 0.0
    meter.feed(tone(30000))
    meter.reset()
    assert meter.feed(bytes(320)) == 0.0
