"""A press of the button by state, a question asked back answered with a press, and the microphone
open only while a turn takes audio."""

import pytest

from plasma_assist.core import events
from plasma_assist.core.session import (
    CANCEL,
    ERROR,
    EXECUTING,
    HOLD,
    IDLE,
    LISTENING,
    MIN_HOLD,
    PROCESSING,
    REPLY,
    RESPONDING,
    SEND,
    WAKE,
    CancelRun,
    Duck,
    EndAudio,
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
QUESTION = events.IntentDone("Which room?", False, "c1", True)
ANSWER = events.IntentDone("Done", True, "c1", False)


def asked_back(**settings) -> Session:
    """A turn whose answer asks a question back, spoken and finished, at 3 s."""
    session = Session(Settings(**settings))
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(QUESTION, 1)
    session.update(events.SpeechReady("/q.mp3"), 1)
    session.update(events.RunEnded(), 1.1)
    session.playback_finished(3)
    return session


# The microphone.


def test_the_microphone_is_wanted_only_while_a_turn_takes_audio():
    session = Session(Settings())
    assert not session.hearing
    session.activate("remote", 0)
    assert (session.state, session.hearing) == (WAKE, True)
    session.update(STARTED, 0.1)
    assert (session.state, session.hearing) == (LISTENING, True)
    session.update(events.SpeechEnded(), 1)
    assert (session.state, session.hearing) == (PROCESSING, False)
    session.update(QUESTION, 2)
    assert (session.state, session.hearing) == (RESPONDING, False)
    session.update(events.Failed("timeout", ""), 3)
    assert (session.state, session.hearing) == (ERROR, False)
    executing = Session(Settings())
    executing.activate("remote", 0)
    executing.update(STARTED, 0.1)
    executing.update(ANSWER, 1)
    assert (executing.state, executing.hearing) == (EXECUTING, False)


def test_a_turn_let_go_before_its_run_started_no_longer_needs_the_microphone():
    session = Session(Settings())
    session.activate("remote", 0)
    assert session.toggle(0.5) == (SEND, [])
    assert (session.state, session.collecting, session.hearing) == (WAKE, False, False)
    # The run starts: what was kept goes, then the end, at once.
    assert session.update(STARTED, 1) == [EndAudio(1)]
    assert session.state == PROCESSING


# toggle.


def test_toggle_while_listening_sends_what_was_heard():
    session = Session(Settings())
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    assert session.toggle(2) == (SEND, [EndAudio(1)])
    assert session.state == PROCESSING
    assert session.update(events.SpeechEnded(), 2.1) == []  # sent once


def test_toggle_on_a_held_turn_sends_it():
    session = Session(Settings())
    session.activate("remote", 0, HOLD)
    assert session.toggle(MIN_HOLD / 2) == (SEND, [StartRun(1, None, hold=True)])
    assert session.update(STARTED, 1) == [EndAudio(1)]


@pytest.mark.parametrize("state", [PROCESSING, ERROR, WAKE])
def test_toggle_while_thinking_failing_or_waiting_for_the_run_to_send_cancels(state):
    session = Session(Settings())
    session.activate("remote", 0)
    if state == PROCESSING:
        session.update(STARTED, 0.1)
        session.update(events.SpeechEnded(), 1)
    elif state == ERROR:
        session.update(events.Failed("stt-no-text-recognized", ""), 1)
    else:
        session.toggle(0.5)  # sent already: only waiting for Home Assistant to take it
    assert session.state == state
    action, effects = session.toggle(2)
    assert action == CANCEL
    assert effects[-2:] == [Unduck(), Resume()]
    assert session.state == IDLE


def test_toggle_while_speaking_stops_and_listens_for_the_reply_in_the_same_conversation():
    session = Session(Settings())
    assert session.activate("remote", 0) == [Pause(), Duck(), StartRun(1, None)]
    session.update(STARTED, 0.1)
    session.update(QUESTION, 1)
    assert session.update(events.SpeechReady("/q.mp3"), 1) == [Play("/q.mp3")]
    action, effects = session.toggle(2)
    # The answer stops; the players stay paused and the sound ducked: no Unduck, Resume or Pause.
    assert (action, effects) == (REPLY, [CancelRun(1), StopPlayback(), StartRun(2, "c1")])
    assert (session.state, session.turn, session.hearing) == (WAKE, 2, True)
    assert session.last_outcome == "done"
    assert session.playback_finished(2.1) == []  # the stopped answer's end changes nothing
    session.update(events.RunStarted(2, "c1"), 2.5)
    session.update(events.SpeechEnded(), 4)
    session.update(ANSWER, 5)
    session.update(events.RunEnded(), 5)
    assert session.tick(session.deadline) == [Unduck(), Resume()]


def test_toggle_while_acting_after_the_run_ended_listens_for_the_reply():
    session = Session(Settings(ducking=False, pause_playback=False))
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(ANSWER, 1)
    session.update(events.RunEnded(), 1)
    assert session.state == EXECUTING
    assert session.toggle(2) == (REPLY, [StartRun(2, "c1")])


def test_toggle_while_a_streamed_answer_comes_in():
    session = Session(Settings(pause_playback=False, ducking=False))
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(events.ResponseDelta("It is"), 1)
    assert session.state == RESPONDING
    assert session.toggle(1.5) == (REPLY, [CancelRun(1), StartRun(2, None)])


def test_toggle_when_idle_is_left_to_the_caller():
    assert Session().toggle(0) == (CANCEL, [])


# A question asked back, answered with a press (the default).


def test_a_question_asked_back_ends_the_turn_and_waits_for_a_press():
    session = asked_back(reply_window=30)
    assert not session.awaiting_reply
    ended = session.deadline
    effects = session.tick(ended)
    assert effects == []  # the exchange goes on: players stay paused, other sound ducked
    assert (session.state, session.turn) == (IDLE, None)
    assert session.awaiting_reply
    assert session.deadline == pytest.approx(ended + 30)
    assert session.conversation(session.deadline)
    # The window passes: no longer waiting, the conversation still continues on a later press.
    assert session.tick(session.deadline - 0.1) == []
    assert session.awaiting_reply
    assert session.tick(session.deadline) == [Unduck(), Resume()]  # the exchange is over
    assert not session.awaiting_reply
    assert session.deadline is None
    assert session.cancel(59) == []
    # A later press still continues the conversation, and gives way again.
    assert session.activate("remote", 60) == [Pause(), Duck(), StartRun(2, "c1")]


def test_a_press_while_waiting_answers_in_the_same_conversation():
    session = asked_back()
    session.tick(session.deadline)
    assert session.awaiting_reply
    # Players are still paused and other sound ducked: the reply turn does not do it again.
    assert session.activate("remote", 10) == [StartRun(2, "c1")]
    assert not session.awaiting_reply
    assert session.deadline != pytest.approx(10 + 30)  # the turn's own timers, not the wait


def test_a_wake_word_turn_also_ends_the_wait():
    session = asked_back()
    session.tick(session.deadline)
    session.heard_by_home_assistant(10)
    assert not session.awaiting_reply


def test_the_wait_is_no_longer_than_the_conversation():
    session = asked_back(conversation_window=10, reply_window=60)
    session.tick(session.deadline)
    assert session.awaiting_reply
    assert session.deadline == session.conversation_until


def test_no_wait_without_a_conversation_or_without_a_question():
    session = asked_back(conversation_window=0)
    session.tick(session.deadline)
    assert not session.awaiting_reply and session.deadline is None
    answered = Session(Settings(tts=False))
    answered.activate("remote", 0)
    answered.update(STARTED, 0.1)
    answered.update(ANSWER, 1)
    answered.update(events.RunEnded(), 1)
    answered.tick(answered.deadline)
    assert not answered.awaiting_reply


def test_a_cancelled_question_is_not_waited_for():
    session = Session(Settings())
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(QUESTION, 1)
    session.cancel(2)
    assert not session.awaiting_reply


def test_automatic_follow_up_listens_again_by_itself_as_before():
    session = asked_back(follow_up="auto")
    assert session.tick(session.deadline) == [StartRun(2, "c1")]
    assert (session.state, session.hearing) == (WAKE, True)
    assert not session.awaiting_reply


# Dismissing a question asked back (the remote's Back button sends cancel).


def test_dismissing_a_question_asked_back_ends_the_wait_and_the_conversation():
    session = asked_back()
    session.tick(session.deadline)
    assert session.awaiting_reply
    assert session.dismiss() == (True, [Unduck(), Resume()])
    assert not session.awaiting_reply
    assert session.deadline is None
    assert not session.conversation(session.conversation_until - 1)
    assert session.conversation_id is None
    # Nothing to put back: the turn had ended already.
    assert session.cancel(20) == []
    assert session.dismiss() == (False, [])
    # The next press starts a new conversation, and gives way again.
    assert session.activate("remote", 21) == [Pause(), Duck(), StartRun(2, None)]


def test_nothing_to_dismiss_during_a_turn_or_without_a_question():
    assert Session().dismiss() == (False, [])
    session = Session(Settings())
    session.activate("remote", 0)
    assert session.dismiss() == (False, [])
    assert session.turn == 1


# One exchange, one pause: a question asked back keeps other programs paused and ducked.


def replied(**settings) -> Session:
    """A question asked back, waited for, and answered with a press at 10 s: the reply listens."""
    session = asked_back(**settings)
    session.tick(session.deadline)
    session.activate("remote", 10)
    session.update(events.RunStarted(2, "c1"), 10.1)
    return session


@pytest.mark.parametrize(
    "end",
    [
        # Answered without a further question.
        lambda s: (
            s.update(events.SpeechEnded(), 11),
            s.update(ANSWER, 12),
            s.update(events.RunEnded(), 12),
            s.tick(s.deadline),
        )[-1],
        lambda s: s.cancel(11),
        lambda s: (s.update(events.Failed("stt-no-text-recognized", ""), 11), s.tick(s.deadline))[-1],
        lambda s: (s.update(events.SpeechEnded(), 11), s.tick(s.deadline), s.tick(s.deadline))[-1],
    ],
    ids=["answered", "cancelled", "error", "timeout"],
)
def test_the_reply_turn_ending_gives_way_back_once(end):
    session = replied()
    effects = end(session)
    assert effects[-2:] == [Unduck(), Resume()]
    assert effects.count(Resume()) == effects.count(Unduck()) == 1
    assert not session.awaiting_reply
    assert session.cancel(100) == []


def test_another_question_asked_back_keeps_waiting_paused():
    session = replied()
    session.update(events.SpeechEnded(), 11)
    session.update(events.IntentDone("Which lamp?", False, "c1", True), 12)
    session.update(events.RunEnded(), 12)
    assert session.tick(session.deadline) == []
    assert session.awaiting_reply
    assert session.dismiss() == (True, [Unduck(), Resume()])


def test_without_pausing_or_ducking_there_is_nothing_to_give_back():
    session = asked_back(pause_playback=False, ducking=False)
    assert session.tick(session.deadline) == []
    assert session.dismiss() == (True, [])
    ducking_only = asked_back(pause_playback=False)
    ducking_only.tick(ducking_only.deadline)
    assert ducking_only.tick(ducking_only.deadline) == [Unduck()]
