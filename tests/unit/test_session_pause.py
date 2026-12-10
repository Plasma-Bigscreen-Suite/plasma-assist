"""Players are paused when a turn starts and played again when it ends, on every way it can end;
a follow-up turn of the same conversation neither pauses them again nor plays them early."""

import pytest

from plasma_assist.core import events
from plasma_assist.core.session import (
    HOLD,
    MIN_HOLD,
    PLAYBACK_MAX,
    CancelRun,
    Duck,
    Pause,
    Play,
    Resume,
    Session,
    StartRun,
    StopPlayback,
    Unduck,
)
from plasma_assist.core.settings import Settings

STARTED = events.RunStarted(1, "c1")
DONE = events.IntentDone("Done", True, "c1", False)


def test_a_turn_pauses_first_then_ducks_and_resumes_after_it_unducks():
    session = Session(Settings())
    assert session.activate("remote", 0) == [Pause(), Duck(), StartRun(1, None)]
    session.update(STARTED, 0.1)
    session.update(DONE, 1)
    assert session.update(events.SpeechReady("/api/tts_proxy/x.mp3"), 1) == [Play("/api/tts_proxy/x.mp3")]
    assert session.update(events.RunEnded(), 1.1) == []
    # The answer is being spoken: nothing is played again yet, whatever the clock says.
    assert session.tick(1.1 + PLAYBACK_MAX - 1) == []
    assert session.playback_finished(5) == []
    assert session.tick(session.deadline) == [Unduck(), Resume()]
    assert session.cancel(100) == []


def test_pausing_without_ducking_and_neither():
    session = Session(Settings(ducking=False))
    assert session.activate("remote", 0) == [Pause(), StartRun(1, None)]
    assert session.cancel(1) == [CancelRun(1), Resume()]
    session = Session(Settings(ducking=False, pause_playback=False))
    assert session.activate("remote", 0) == [StartRun(1, None)]
    assert session.cancel(1) == [CancelRun(1)]


def test_the_setting_off_pauses_nothing():
    session = Session(Settings(pause_playback=False))
    assert session.activate("remote", 0) == [Duck(), StartRun(1, None)]
    assert session.cancel(1) == [CancelRun(1), Unduck()]


def test_what_was_paused_or_ducked_comes_back_even_if_the_settings_went_off_meanwhile():
    session = Session(Settings())
    session.activate("remote", 0)
    session.settings = Settings(pause_playback=False, ducking=False)
    assert session.cancel(1) == [CancelRun(1), Unduck(), Resume()]


@pytest.mark.parametrize(
    "end",
    [
        # Cancelled (the button, the command line, the screen locking, the service stopping).
        lambda s: s.cancel(1),
        # An error, shown for a while.
        lambda s: (s.update(events.Failed("stt-no-text-recognized", ""), 1), s.tick(s.deadline))[1],
        # Home Assistant never started the run.
        lambda s: (s.tick(s.deadline), s.tick(s.deadline))[1],
        # Another satellite took the wake-up.
        lambda s: s.update(events.Failed("duplicate_wake_up_detected", ""), 1),
        # An answer whose speech never ends.
        lambda s: (
            s.update(STARTED, 0.1),
            s.update(DONE, 1),
            s.update(events.SpeechReady("/x"), 1),
            s.update(events.RunEnded(), 1),
            s.tick(1 + PLAYBACK_MAX),
        )[-1],
    ],
)
def test_every_end_plays_the_players_again_once(end):
    session = Session(Settings())
    session.activate("remote", 0)
    effects = end(session)
    assert effects[-2:] == [Unduck(), Resume()]
    assert effects.count(Resume()) == 1
    assert session.cancel(50) == []


def test_speech_that_never_ends_is_stopped_before_the_players_play_again():
    session = Session(Settings())
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(DONE, 1)
    session.update(events.SpeechReady("/x"), 1)
    session.update(events.RunEnded(), 1)
    assert session.tick(1 + PLAYBACK_MAX) == [StopPlayback(), Unduck(), Resume()]


def test_a_follow_up_turn_neither_pauses_again_nor_resumes_early():
    session = Session(Settings(tts=False, follow_up="auto"))
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(events.Transcript("turn on the light"), 0.9)
    session.update(events.IntentDone("Which room?", False, "c1", True), 1)
    session.update(events.RunEnded(), 1)
    follow_up = session.tick(session.deadline)
    assert follow_up == [StartRun(2, "c1")]
    session.update(events.RunStarted(2, "c1"), 6)
    session.update(events.IntentDone("Done", True, "c1", False), 7)
    session.update(events.RunEnded(), 7)
    assert session.tick(session.deadline) == [Unduck(), Resume()]
    # The next turn is a new one: it pauses again.
    assert session.activate("remote", 100)[:2] == [Pause(), Duck()]


def test_home_assistant_wake_word_and_held_turns_pause_too():
    session = Session(Settings())
    assert session.heard_by_home_assistant(1) == [Pause(), Duck()]
    assert session.cancel(2) == [CancelRun(1), Unduck(), Resume()]
    held = Session(Settings())
    assert held.activate("remote", 10, HOLD) == [Pause(), Duck()]
    assert held.finish(10 + MIN_HOLD / 2) == ("too_short", [Unduck(), Resume()])
