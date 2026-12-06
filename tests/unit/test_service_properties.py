"""Random sequences of everything that can happen to the service: no audio is ever sent twice."""

import random
from collections import Counter

import pytest

from plasma_assist.core.settings import Settings
from tests.fakes import World, settle
from tests.unit.test_service_turn import INTENT, STARTED

EVENTS = [
    ("run-start", STARTED),
    ("stt-vad-end", {}),
    ("stt-end", {"stt_output": {"text": "turn on"}}),
    ("intent-end", INTENT),
    ("tts-end", {"tts_output": {"url": "/x"}}),
    ("run-end", None),
    ("error", {"code": "timeout", "message": ""}),
    ("wake_word-end", {"wake_word_output": {"wake_word_phrase": "Okay Nabu"}}),
]


@pytest.mark.parametrize("seed", range(200))
async def test_a_turn_never_sends_audio_twice(seed):
    rng = random.Random(seed)
    mode = rng.choice(["off", "local", "home_assistant"])
    settings = Settings(wake_word_enabled=mode != "off", wake_word_mode=mode if mode != "off" else "local")
    w = World(settings)
    await w.start()
    number = 0
    for _ in range(120):
        choice = rng.randrange(10)
        if choice <= 2 and w.capture.running:
            number += 1
            prefix = b"WAKE" if rng.random() < 0.05 else b"NUMB"
            w.capture.emit(prefix + number.to_bytes(4, "big") + bytes(632))
        elif choice == 3:
            await w.execute("activate")
        elif choice == 4 and rng.random() < 0.3:
            await w.execute("cancel")
        elif choice == 5 and w.ha.runs:
            w.ha.runs[-1].emit(*rng.choice(EVENTS))
        elif choice == 6:
            await w.clock.advance(rng.choice([0.1, 1, 5, 30]))
        elif choice == 7:
            w.player.finish()
        elif choice == 8 and rng.random() < 0.2:
            await w.lock.set(not w.lock.locked)
        await settle(rng.choice([1, 5, 30]))
    sent = Counter()
    for run in w.ha.runs:
        audio = b"".join(run.audio)
        assert len(audio) % 640 == 0
        for at in range(0, len(audio), 640):
            sent[audio[at + 4 : at + 8]] += 1
        assert run.ended <= 1
    assert all(count == 1 for count in sent.values()), "a chunk of audio was sent twice"
