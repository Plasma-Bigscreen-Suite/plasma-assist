"""Push-to-talk in the session: a turn that listens while the remote's button is held, with the
time given by the test."""

from plasma_assist.core import events
from plasma_assist.core.session import (
    IDLE,
    LISTENING,
    MIN_HOLD,
    PROCESSING,
    RESPONDING,
    START_TIMEOUT,
    WAKE,
    CancelRun,
    Duck,
    EndAudio,
    Pause,
    Resume,
    Say,
    Session,
    StartRun,
    Unduck,
)
from plasma_assist.core.settings import Settings

STARTED = events.RunStarted(1, "c1")


def held(**settings) -> Session:
    session = Session(Settings(**settings))
    expected = [Pause()] if session.settings.pause_playback else []
    expected += [Duck()] if session.settings.ducking else []
    assert session.activate("remote", 10.0, "hold") == expected
    return session


def test_a_held_turn_asks_for_its_run_only_after_the_shortest_hold():
    session = held()
    assert (session.state, session.mode, session.deadline) == (WAKE, "hold", 10.0 + MIN_HOLD)
    assert session.holding and session.collecting and not session.streaming
    assert session.tick(10.0 + MIN_HOLD - 0.01) == []
    assert session.tick(10.0 + MIN_HOLD) == [StartRun(1, None, hold=True)]
    assert (session.state, session.deadline) == (WAKE, 10.0 + MIN_HOLD + START_TIMEOUT)
    assert session.update(STARTED, 10.5) == []
    # It listens until the button is let go or max_hold, not listen_timeout.
    assert (session.state, session.deadline) == (LISTENING, 10.0 + 30.0)
    assert session.streaming and session.holding and not session.collecting


def test_a_pause_heard_by_home_assistant_does_not_end_a_held_turn():
    session = held()
    session.tick(10.3)
    session.update(STARTED, 10.4)
    assert session.update(events.SpeechEnded(), 12.0) == []
    assert session.state == LISTENING
    assert session.finish(14.0) == ("sent", [EndAudio(1)])
    assert session.state == PROCESSING
    assert not session.holding and not session.streaming
    # The words Home Assistant heard come later, and the answer as for any turn.
    session.update(events.Transcript("turn on the lights"), 14.5)
    assert session.update(events.IntentDone("Done", True, "c1", False), 15.0) == [Say("Done")]


def test_a_brush_of_the_button_is_cancelled_and_nothing_is_asked_for():
    session = held()
    assert session.finish(10.0 + MIN_HOLD - 0.01) == ("too_short", [Unduck(), Resume()])
    assert session.state == IDLE
    assert session.last_outcome == "cancelled"
    assert session.mode is None


def test_finish_with_no_held_turn_does_nothing():
    session = Session(Settings())
    assert session.finish(1.0) == ("nothing", [])
    session.activate("remote", 1.0)
    assert session.finish(5.0) == ("nothing", [])
    assert session.state == WAKE
    session = held()
    session.tick(10.3)
    session.update(STARTED, 10.4)
    session.finish(11.0)
    assert session.finish(11.5) == ("nothing", [])


def test_let_go_before_the_run_started_sends_once_it_does():
    session = held()
    assert session.tick(10.3) == [StartRun(1, None, hold=True)]
    assert session.finish(10.6) == ("sent", [])
    assert session.state == WAKE
    assert not session.holding and not session.collecting
    # The run starts: what was kept goes, then the end of the audio, at once.
    assert session.update(STARTED, 10.8) == [EndAudio(1)]
    assert session.state == PROCESSING


def test_let_go_after_the_shortest_hold_but_before_the_timer_asks_for_the_run():
    session = held()
    assert session.finish(10.0 + MIN_HOLD + 0.1) == ("sent", [StartRun(1, None, hold=True)])
    assert session.state == WAKE
    assert session.update(STARTED, 10.6) == [EndAudio(1)]


def test_a_held_turn_ends_by_itself_after_max_hold():
    session = held(max_hold=5.0)
    session.tick(10.3)
    session.update(STARTED, 10.4)
    assert session.deadline == 15.0
    assert session.tick(15.0) == [EndAudio(1)]
    assert session.state == PROCESSING
    assert session.finish(15.5) == ("nothing", [])


def test_a_run_that_starts_after_max_hold_ends_its_audio_at_once():
    session = held(max_hold=5.0)
    session.tick(10.3)
    session.update(STARTED, 16.0)
    assert session.deadline == 16.0
    assert session.tick(16.0) == [EndAudio(1)]


def test_cancel_still_aborts_a_held_turn():
    session = held()
    session.tick(10.3)
    session.update(STARTED, 10.4)
    assert session.cancel(11.0) == [CancelRun(1), Unduck(), Resume()]
    assert session.state == IDLE
    assert session.last_outcome == "cancelled"


def test_activate_while_a_turn_runs_does_not_make_it_held():
    session = Session(Settings())
    session.activate("remote", 0.0)
    assert session.activate("remote", 0.1, "hold") == []
    assert session.mode == "listen"


def test_a_follow_up_after_a_held_turn_listens_as_usual():
    session = held(ducking=False, pause_playback=False, follow_up="auto")
    session.tick(10.3)
    session.update(STARTED, 10.4)
    session.finish(12.0)
    session.update(events.Transcript("turn on the light"), 12.4)
    session.update(events.IntentDone("Which room?", False, "c1", True), 12.5)
    session.update(events.RunEnded(), 12.6)
    assert session.state == RESPONDING
    effects = session.tick(session.deadline)
    assert effects == [StartRun(2, "c1")]
    assert session.mode == "listen"
