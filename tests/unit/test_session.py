import random
from collections import Counter

import pytest

from plasma_assist.core import events
from plasma_assist.core.session import (
    ERROR,
    ERROR_HOLD,
    EXECUTING,
    IDLE,
    LISTENING,
    PLAYBACK_MAX,
    PROCESSING,
    READ_BASE,
    RESPONDING,
    SPEECH_QUIET,
    START_TIMEOUT,
    WAKE,
    CancelRun,
    Caption,
    Duck,
    EndAudio,
    Pause,
    Play,
    Resume,
    Say,
    Session,
    StartRun,
    StopPlayback,
    Unduck,
)
from plasma_assist.core.settings import Settings

STARTED = events.RunStarted(1, "c1")
DONE = events.IntentDone("Done", True, "c1", False)
ANSWER = events.IntentDone("It is 21 degrees", False, "c1", False)


def listening(**settings) -> Session:
    session = Session(Settings(**settings))
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    return session


def test_a_whole_turn_with_speech():
    session = Session(Settings())
    assert session.activate("remote", 0) == [Pause(), Duck(), StartRun(1, None)]
    assert (session.state, session.turn, session.deadline) == (WAKE, 1, START_TIMEOUT)
    assert not session.streaming
    assert session.update(STARTED, 0.2) == []
    assert session.state == LISTENING
    assert session.streaming
    assert session.caption("turn on") == [Caption("turn on", False)]
    assert session.update(events.SpeechEnded(), 1.5) == [EndAudio(1)]
    assert session.state == PROCESSING
    assert not session.streaming
    assert session.caption("late") == []
    assert session.update(events.Transcript("turn on the lights"), 1.8) == [
        Caption("turn on the lights", True)
    ]
    assert session.update(DONE, 2.0) == [Say("Done")]
    assert session.state == EXECUTING
    assert session.conversation(2.0)
    assert session.update(events.SpeechReady("/api/tts_proxy/x.mp3"), 2.1) == [Play("/api/tts_proxy/x.mp3")]
    assert session.update(events.SpeechReady("/again"), 2.1) == []
    assert session.update(events.RunEnded(), 2.2) == []
    assert session.deadline == 2.2 + PLAYBACK_MAX  # speaking: the end of the speech ends the turn
    assert session.tick(100) == []
    assert not session.accepts_wake_word(2.5)
    assert session.playback_finished(3.0) == []
    assert session.playback_finished(3.0) == []
    assert session.state == EXECUTING
    assert session.deadline == pytest.approx(3.0 + READ_BASE + 0.05 * 4)
    assert session.tick(4.0) == []
    assert session.tick(session.deadline) == [Unduck(), Resume()]
    assert (session.state, session.turn) == (IDLE, None)
    assert not session.accepts_wake_word(3.0 + SPEECH_QUIET - 0.01)
    assert session.accepts_wake_word(3.0 + SPEECH_QUIET)


def test_a_question_answered_without_speech_settles_on_run_end():
    session = listening(tts=False, ducking=False, pause_playback=False)
    assert session.update(events.Transcript("how warm is it"), 1) == [
        EndAudio(1),
        Caption("how warm is it", True),
    ]
    assert session.update(ANSWER, 2) == [Say("It is 21 degrees")]
    assert session.state == RESPONDING
    assert session.update(events.SpeechReady("/x"), 2) == []
    assert session.update(events.RunEnded(), 3) == []
    assert session.tick(session.deadline) == []
    assert session.state == IDLE


def test_streamed_response_then_intent_end():
    session = listening()
    assert session.update(events.ResponseDelta("It is "), 1) == [EndAudio(1), Say("It is ")]
    assert session.state == RESPONDING
    assert session.update(events.ResponseDelta("warm"), 1.1) == [Say("It is warm")]
    assert session.update(events.IntentDone("", False, None, False), 1.2) == [Say("It is warm")]
    assert session.update(events.ResponseDelta("late"), 1.3) == [Say("It is warmlate")]


def test_response_delta_outside_a_turn_or_in_the_wrong_state():
    session = Session()
    assert session.update(events.ResponseDelta("x"), 0) == []
    session.activate("cli", 0)
    assert session.update(events.ResponseDelta("x"), 0) == []  # still waiting for run-start


def test_activate_twice_starts_one_run():
    session = Session(Settings(ducking=False, pause_playback=False))
    assert session.activate("remote", 0) == [StartRun(1, None)]
    assert session.activate("remote", 0.1) == []
    session.update(STARTED, 0.2)
    assert session.activate("wake_word", 0.3) == []
    assert session.update(STARTED, 0.4) == []  # a second run-start is ignored
    assert session.turns == 1


def test_run_start_without_a_handler_fails():
    session = Session(Settings(ducking=False, pause_playback=False))
    session.activate("remote", 0)
    assert session.update(events.RunStarted(None, None), 1) == [
        CancelRun(1),
        Say(events.DEFAULT_MESSAGE),
    ]
    assert session.state == ERROR


def test_wake_times_out():
    session = Session(Settings(ducking=False, pause_playback=False))
    session.activate("remote", 0)
    assert session.tick(START_TIMEOUT - 0.1) == []
    assert session.tick(START_TIMEOUT) == [CancelRun(1), Say("Home Assistant took too long.")]
    assert session.state == ERROR
    assert session.update(STARTED, START_TIMEOUT + 0.1) == []  # nothing changes an error
    assert session.tick(START_TIMEOUT + ERROR_HOLD) == []
    assert session.state == IDLE


def test_listening_times_out_into_processing_then_processing_times_out():
    session = listening(listen_timeout=5, response_timeout=10, ducking=False, pause_playback=False)
    assert session.tick(5.1) == [EndAudio(1)]
    assert session.state == PROCESSING
    assert session.update(events.SpeechEnded(), 5.2) == []
    assert session.tick(15.1) == [CancelRun(1), Say("Home Assistant took too long.")]


def test_answer_whose_run_never_ends_times_out():
    session = listening(response_timeout=10, ducking=False, pause_playback=False)
    session.update(ANSWER, 1)
    assert session.tick(11) == [CancelRun(1), Say("Home Assistant took too long.")]


def test_an_error_event_and_the_run_end_after_it():
    session = listening(ducking=False, pause_playback=False)
    failed = events.Failed("stt-no-text-recognized", "No text recognized")
    assert session.update(failed, 1) == [CancelRun(1), Say("I didn't catch that.")]
    assert session.update(events.RunEnded(), 1.1) == []
    assert session.state == ERROR


def test_run_end_before_an_answer_is_an_error():
    session = listening(ducking=False, pause_playback=False)
    assert session.update(events.RunEnded(), 1) == [Say(events.DEFAULT_MESSAGE)]


def test_cancel_from_every_state():
    session = Session()
    assert session.cancel(0) == []
    for steps in (
        [],
        [STARTED],
        [STARTED, events.SpeechEnded()],
        [STARTED, ANSWER],
        [STARTED, DONE, events.SpeechReady("/x")],
    ):
        session = Session()
        session.activate("remote", 0)
        for step in steps:
            session.update(step, 0.5)
        effects = session.cancel(1)
        assert effects[0] == CancelRun(1)
        assert effects[-2:] == [Unduck(), Resume()]
        assert session.state == IDLE
    assert StopPlayback() in effects


def test_cancel_after_the_run_ended_while_speaking():
    session = listening()
    session.update(DONE, 1)
    session.update(events.SpeechReady("/x"), 1)
    session.update(events.RunEnded(), 1)
    assert session.cancel(2) == [StopPlayback(), Unduck(), Resume()]


def test_cancel_in_error_state():
    session = listening()
    session.update(events.Failed("timeout", ""), 1)
    assert session.cancel(2) == [Unduck(), Resume()]


def test_follow_up_listens_again_in_the_same_conversation():
    session = listening(tts=False, follow_up="auto")
    session.update(events.Transcript("turn on the light"), 0.9)
    session.update(events.IntentDone("Which room?", False, "c1", True), 1)
    session.update(events.RunEnded(), 1)
    assert session.tick(session.deadline) == [StartRun(2, "c1")]
    assert (session.state, session.turn) == (WAKE, 2)
    session.update(events.RunStarted(2, "c1"), 6)
    session.update(events.IntentDone("Done", True, "c1", False), 7)
    session.update(events.RunEnded(), 7)
    assert session.tick(session.deadline) == [Unduck(), Resume()]


def test_follow_up_needs_a_conversation_window():
    session = listening(tts=False, conversation_window=0)
    session.update(events.IntentDone("Which room?", False, "c1", True), 1)
    session.update(events.RunEnded(), 1)
    assert session.tick(session.deadline) == [Unduck(), Resume()]


def test_the_next_activation_continues_the_conversation_within_the_window():
    session = listening(tts=False, conversation_window=60)
    session.update(ANSWER, 1)
    session.update(events.RunEnded(), 1)
    session.tick(100)
    assert session.activate("remote", 50)[-1] == StartRun(2, "c1")
    session.cancel(51)
    assert session.activate("remote", 62)[-1] == StartRun(3, None)
    assert not session.conversation(62)


def test_home_assistant_wake_word_turn_uses_the_streaming_run():
    session = Session()
    assert session.update(STARTED, 0) == []  # the wake word run starting is not a turn
    assert session.heard_by_home_assistant(1) == [Pause(), Duck()]
    assert (session.state, session.streaming) == (LISTENING, True)
    assert session.heard_by_home_assistant(1.1) == []
    assert session.update(events.WakeWordDetected("Okay Nabu"), 1.1) == []
    assert session.update(events.SpeechEnded(), 2) == [EndAudio(1)]
    assert session.cancel(3) == [CancelRun(1), Unduck(), Resume()]
    assert Session(Settings(ducking=False, pause_playback=False)).heard_by_home_assistant(0) == []


def test_captions_only_while_listening():
    session = listening()
    assert session.caption("") == []
    assert Session().caption("x") == []


def test_playback_finished_without_playback():
    assert Session().playback_finished(0) == []


def test_speech_that_never_finishes_is_stopped():
    session = listening()
    session.update(DONE, 1)
    session.update(events.SpeechReady("/x"), 1)
    session.update(events.RunEnded(), 1)
    assert session.tick(1 + PLAYBACK_MAX - 0.1) == []
    assert session.tick(1 + PLAYBACK_MAX) == [StopPlayback(), Unduck(), Resume()]
    assert session.state == IDLE


def test_cancel_while_speaking_starts_the_quiet_window():
    session = listening()
    session.update(DONE, 1)
    session.update(events.SpeechReady("/x"), 1)
    session.cancel(10)
    assert not session.accepts_wake_word(10.5)
    assert session.accepts_wake_word(10.76)


def test_duplicate_wake_up_ends_silently():
    session = listening()
    effects = session.update(events.Failed("duplicate_wake_up_detected", "Duplicate wake-up detected"), 1)
    assert CancelRun(1) in effects
    assert not any(isinstance(effect, Say) for effect in effects)
    assert session.state == IDLE


def test_last_outcome_is_set_before_the_state_returns_to_idle():
    session = Session(Settings(tts=False))
    assert session.last_outcome is None
    session.activate("remote", 0)
    assert session.last_outcome is None
    session.cancel(1)
    assert (session.state, session.last_outcome) == (IDLE, "cancelled")
    session.activate("remote", 2)
    session.update(STARTED, 2)
    session.update(ANSWER, 3)
    session.update(events.RunEnded(), 3)
    assert session.last_outcome == "cancelled"  # still answering: the earlier outcome stands
    session.tick(session.deadline)
    assert (session.state, session.last_outcome) == (IDLE, "done")
    session.activate("remote", 20)
    session.tick(20 + START_TIMEOUT)
    assert (session.state, session.last_outcome) == (ERROR, "error")
    session.tick(20 + START_TIMEOUT + ERROR_HOLD)
    assert (session.state, session.last_outcome) == (IDLE, "error")
    session.activate("remote", 40)
    session.update(events.Failed("timeout", ""), 41)
    session.cancel(42)  # dismissing the error does not make it a cancel
    assert session.last_outcome == "error"
    session = listening()
    session.update(events.Failed("duplicate_wake_up_detected", ""), 1)
    assert session.last_outcome == "cancelled"


def test_tick_without_deadline():
    assert Session().tick(5) == []


def random_input(rng: random.Random, session: Session, now: float):
    choice = rng.randrange(14)
    if choice == 0:
        return session.activate(rng.choice(["remote", "cli", "wake_word"]), now)
    if choice == 1:
        return session.heard_by_home_assistant(now)
    if choice == 2:
        return session.cancel(now)
    if choice == 3:
        return session.tick(now)
    if choice == 4:
        return session.playback_finished(now)
    if choice == 5:
        return session.caption("x")
    update = rng.choice(
        [
            events.RunStarted(rng.choice([1, None]), "c"),
            events.SpeechEnded(),
            events.Transcript("t"),
            events.ResponseDelta("r"),
            events.IntentDone("d", rng.random() < 0.5, "c", rng.random() < 0.5),
            events.SpeechReady("/u"),
            events.RunEnded(),
            events.Failed("timeout", ""),
        ]
    )
    return session.update(update, now)


@pytest.mark.parametrize("seed", range(200))
def test_a_turn_never_starts_two_runs_nor_ends_its_audio_twice(seed):
    rng = random.Random(seed)
    session = Session(Settings(conversation_window=rng.choice([0, 300])))
    started, ended = Counter(), Counter()
    now = 0.0
    for _ in range(300):
        now += rng.choice([0.01, 0.5, 3, 20])
        before = session.state
        for effect in random_input(rng, session, now):
            if isinstance(effect, StartRun):
                started[effect.turn] += 1
            if isinstance(effect, EndAudio):
                ended[effect.turn] += 1
        assert session.state in (IDLE, WAKE, LISTENING, PROCESSING, RESPONDING, EXECUTING, ERROR)
        if session.state == IDLE and before != IDLE:
            assert session.last_outcome in ("done", "cancelled", "error")
    assert all(count == 1 for count in started.values())
    assert all(count == 1 for count in ended.values())
