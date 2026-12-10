"""A press of the button by state, a question asked back answered with a press, and the microphone
open only while a turn takes audio."""

import pytest

from plasma_assist.core import events
from plasma_assist.core.session import (
    CANCEL,
    ERROR,
    EXECUTING,
    FOLLOW_UP_WINDOW,
    HOLD,
    IDLE,
    LISTENING,
    MIN_HOLD,
    PROCESSING,
    RESPONDING,
    RESTART,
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
HEARD = events.Transcript("turn on the light")


def asked_back(**settings) -> Session:
    """A turn whose answer asks a question back, spoken and finished, at 3 s. Answered with a
    press unless `follow_up` says otherwise."""
    settings.setdefault("follow_up", "press")
    session = Session(Settings(**settings))
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(HEARD, 0.9)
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
def test_toggle_while_thinking_failing_or_waiting_for_the_run_to_send_starts_over(state):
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
    assert session.restarts
    action, effects = session.toggle(2)
    # One press is enough to speak again: the old run is cancelled (unless it had failed), a new
    # one is asked for, and nothing is given back in between.
    assert action == RESTART
    assert effects == ([] if state == ERROR else [CancelRun(1)]) + [StartRun(2, None)]
    assert (session.state, session.turn, session.hearing) == (WAKE, 2, True)
    assert session.last_outcome == ("error" if state == ERROR else "cancelled")


def test_toggle_while_speaking_silences_it_and_listens_for_a_new_request():
    session = Session(Settings())
    assert session.activate("remote", 0) == [Pause(), Duck(), StartRun(1, None)]
    session.update(STARTED, 0.1)
    session.update(QUESTION, 1)
    assert session.update(events.SpeechReady("/q.mp3"), 1) == [Play("/q.mp3")]
    action, effects = session.toggle(2)
    # The answer stops; the players stay paused and the sound ducked: no Unduck, Resume or Pause.
    # What is said next is a new request: the old conversation is not continued.
    assert (action, effects) == (RESTART, [CancelRun(1), StopPlayback(), StartRun(2, None)])
    assert (session.state, session.turn, session.hearing) == (WAKE, 2, True)
    assert session.last_outcome == "cancelled"
    assert not session.conversation(2)
    assert session.playback_finished(2.1) == []  # the stopped answer's end changes nothing
    assert (session.state, session.turn) == (WAKE, 2)
    session.update(events.RunStarted(2, "c1"), 2.5)
    session.update(events.SpeechEnded(), 4)
    session.update(ANSWER, 5)
    session.update(events.RunEnded(), 5)
    assert session.tick(session.deadline) == [Unduck(), Resume()]


def test_toggle_while_acting_after_the_run_ended_listens_for_a_new_request():
    session = Session(Settings(ducking=False, pause_playback=False))
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(ANSWER, 1)
    session.update(events.RunEnded(), 1)
    assert session.state == EXECUTING
    assert session.toggle(2) == (RESTART, [StartRun(2, None)])


def test_toggle_while_a_streamed_answer_comes_in():
    session = Session(Settings(pause_playback=False, ducking=False))
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(events.ResponseDelta("It is"), 1)
    assert session.state == RESPONDING
    assert session.toggle(1.5) == (RESTART, [CancelRun(1), StartRun(2, None)])


def test_toggle_when_idle_is_left_to_the_caller():
    assert Session().toggle(0) == (CANCEL, [])
    assert not Session().restarts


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


# A question asked back, listened for once (the default).


def spoken_question(source="remote", **settings) -> tuple[Session, list]:
    """A question asked back, up to the moment its speech ends at 3 s: the session and what the
    end of the speech makes happen."""
    session = Session(Settings(**settings))
    session.activate(source, 0)
    session.update(STARTED, 0.1)
    session.update(HEARD, 0.9)
    session.update(QUESTION, 1)
    session.update(events.SpeechReady("/q.mp3"), 1)
    session.update(events.RunEnded(), 1.1)
    return session, session.playback_finished(3)


def test_a_follow_up_turn_listens_as_soon_as_the_question_has_been_spoken():
    session, effects = spoken_question()
    # At the end of the speech, not after the time it takes to read; same conversation; other
    # programs stay as they are.
    assert effects == [StartRun(2, "c1")]
    assert (session.state, session.turn, session.hearing) == (WAKE, 2, True)
    assert not session.awaiting_reply
    assert not session.hearing or session.collecting


def test_the_microphone_stays_closed_while_the_question_is_thought_of_and_spoken():
    session = Session(Settings())
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(events.SpeechEnded(), 0.8)
    assert not session.hearing
    session.update(HEARD, 0.9)
    session.update(QUESTION, 1)
    assert not session.hearing
    session.update(events.SpeechReady("/q.mp3"), 1)
    session.update(events.RunEnded(), 1.1)
    assert not session.hearing
    session.tick(2)  # nothing is due while it speaks
    assert (session.state, session.hearing) == (RESPONDING, False)


def test_a_follow_up_turn_listens_for_fifteen_seconds_at_most():
    session, _ = spoken_question(listen_timeout=40)
    session.update(events.RunStarted(2, "c1"), 3.2)
    assert session.state == LISTENING
    assert session.deadline == pytest.approx(3.2 + FOLLOW_UP_WINDOW)
    short, _ = spoken_question(listen_timeout=5)
    short.update(events.RunStarted(2, "c1"), 3.2)
    assert short.deadline == pytest.approx(3.2 + 5)


def test_a_follow_up_nobody_answers_ends_the_exchange_without_a_word():
    session, _ = spoken_question()
    session.update(events.RunStarted(2, "c1"), 3.2)
    effects = session.tick(session.deadline)
    # The run is cancelled, nothing is sent as a command, nothing is said, and the players and
    # the volume come back.
    assert effects == [CancelRun(2), Unduck(), Resume()]
    assert (session.state, session.turn, session.hearing) == (IDLE, None, False)
    assert session.last_outcome == "done"
    assert session.deadline is None and not session.awaiting_reply


def test_a_follow_up_still_being_answered_at_the_end_of_its_window_is_sent():
    session, _ = spoken_question()
    session.update(events.RunStarted(2, "c1"), 3.2)
    assert session.update(events.SpeechStarted(), 17) == []
    assert session.tick(session.deadline) == [EndAudio(2)]
    assert session.state == PROCESSING


def test_the_follow_up_ends_early_when_the_person_stops_speaking():
    session, _ = spoken_question()
    session.update(events.RunStarted(2, "c1"), 3.2)
    session.update(events.SpeechStarted(), 4)
    assert session.update(events.SpeechEnded(), 5) == [EndAudio(2)]
    assert (session.state, session.hearing) == (PROCESSING, False)


def test_each_decision_opens_one_follow_up_and_the_next_needs_a_new_one():
    session, _ = spoken_question()
    session.update(events.RunStarted(2, "c1"), 3.2)
    # A second end of the same speech, or a late event of the first run, opens nothing more.
    assert session.playback_finished(3.3) == []
    assert session.turn == 2
    session.update(events.SpeechEnded(), 5)
    session.update(events.Transcript("five minutes"), 5.5)
    # Answered without a further question: the exchange ends.
    session.update(events.IntentDone("Timer set.", True, "c1", False), 6)
    session.update(events.SpeechReady("/a.mp3"), 6)
    session.update(events.RunEnded(), 6.1)
    assert session.playback_finished(8) == []
    assert session.tick(session.deadline) == [Unduck(), Resume()]
    assert (session.state, session.turn) == (IDLE, None)


def test_a_second_question_asked_back_opens_a_second_follow_up_after_a_new_answer():
    session, _ = spoken_question()
    session.update(events.RunStarted(2, "c1"), 3.2)
    session.update(events.SpeechEnded(), 5)
    session.update(events.Transcript("the kitchen"), 5.5)
    session.update(events.IntentDone("Which lamp?", False, "c1", True), 6)
    session.update(events.SpeechReady("/b.mp3"), 6)
    session.update(events.RunEnded(), 6.1)
    assert session.playback_finished(8) == [StartRun(3, "c1")]


def test_a_follow_up_turn_in_which_nothing_was_understood_cannot_ask_back():
    session, _ = spoken_question()
    session.update(events.RunStarted(2, "c1"), 3.2)
    # No words from the person in this turn (an empty transcript), yet a question back: not a
    # decision about anything the person said.
    session.update(events.Transcript("  "), 5)
    session.update(events.IntentDone("Are you there?", False, "c1", True), 6)
    session.update(events.SpeechReady("/c.mp3"), 6)
    session.update(events.RunEnded(), 6.1)
    assert session.playback_finished(8) == []
    assert session.tick(session.deadline) == [Unduck(), Resume()]


def test_no_follow_up_in_an_exchange_home_assistant_started():
    session, effects = spoken_question(source="home_assistant")
    assert effects == []
    assert session.tick(session.deadline) == [Unduck(), Resume()]
    assert (session.state, session.hearing) == (IDLE, False)
    assert not session.awaiting_reply


def test_a_wake_word_heard_by_home_assistant_is_the_persons_own_exchange():
    session = Session(Settings())
    session.heard_by_home_assistant(0)
    session.update(HEARD, 0.9)
    session.update(QUESTION, 1)
    session.update(events.SpeechReady("/q.mp3"), 1)
    session.update(events.RunEnded(), 1.1)
    assert session.playback_finished(3) == [StartRun(2, "c1")]


def test_no_follow_up_while_no_turn_could_start():
    session = Session(Settings())
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(HEARD, 0.9)
    session.update(QUESTION, 1)
    session.update(events.SpeechReady("/q.mp3"), 1)
    session.update(events.RunEnded(), 1.1)
    session.can_listen = False  # muted, unplugged, locked or Home Assistant gone meanwhile
    # The answer stays to be read, as any other; then the exchange ends.
    assert session.playback_finished(3) == []
    assert session.tick(session.deadline) == [Unduck(), Resume()]
    assert (session.state, session.hearing) == (IDLE, False)


def test_no_follow_up_after_the_conversation_ran_out_or_the_turn_was_stopped():
    expired, effects = spoken_question(conversation_window=1)
    assert effects == [Unduck(), Resume()] and expired.state == IDLE
    stopped = Session(Settings())
    stopped.activate("remote", 0)
    stopped.update(STARTED, 0.1)
    stopped.update(HEARD, 0.9)
    stopped.update(QUESTION, 1)
    stopped.update(events.SpeechReady("/q.mp3"), 1)
    assert stopped.cancel(2) == [CancelRun(1), StopPlayback(), Unduck(), Resume()]
    # The speech it stopped ends, the run ends, the timer fires: nothing listens.
    assert stopped.playback_finished(2.1) == []
    assert stopped.update(events.RunEnded(), 2.2) == []
    assert stopped.tick(100) == []
    assert (stopped.state, stopped.hearing) == (IDLE, False)


def test_a_question_that_only_looks_like_one_opens_nothing():
    session = Session(Settings())
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(HEARD, 0.9)
    # A question mark, and no decision from Home Assistant.
    session.update(events.IntentDone("Shall I turn it off?", False, "c1", False), 1)
    session.update(events.SpeechReady("/q.mp3"), 1)
    session.update(events.RunEnded(), 1.1)
    assert session.playback_finished(3) == []
    assert session.tick(session.deadline) == [Unduck(), Resume()]


def test_a_question_read_instead_of_spoken_is_listened_for_after_the_reading_time():
    session = Session(Settings(tts=False))
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(HEARD, 0.9)
    session.update(QUESTION, 1)
    assert session.update(events.RunEnded(), 1.1) == []
    assert session.tick(session.deadline) == [StartRun(2, "c1")]


def test_a_press_during_a_follow_up_turn_starts_over_with_a_new_request():
    session, _ = spoken_question()
    session.update(events.RunStarted(2, "c1"), 3.2)
    assert session.state == LISTENING and session.restarts
    # Not an answer to the question: the old conversation is forgotten.
    assert session.toggle(5) == (RESTART, [CancelRun(2), StartRun(3, None)])
    assert (session.state, session.turn, session.hearing) == (WAKE, 3, True)
    # The new turn is the person's own: a press while it listens sends it.
    session.update(events.RunStarted(3, "c2"), 5.2)
    assert not session.restarts
    assert session.toggle(7) == (SEND, [EndAudio(3)])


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
    session.update(events.Transcript("the kitchen"), 11.5)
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


# Back: everything of the exchange goes.


def test_back_ends_a_turn_and_its_conversation():
    session = asked_back(follow_up="auto")
    # The question was spoken: the follow-up turn listens, in the same conversation.
    assert session.state == WAKE and session.conversation_id == "c1"
    ended, effects = session.end(3.5)
    assert ended
    assert effects == [CancelRun(2), Unduck(), Resume()]
    assert session.state == IDLE and session.last_outcome == "cancelled"
    assert session.conversation_id is None and not session.conversation(3.6)
    # The next press starts a new conversation.
    assert session.activate("remote", 4) == [Pause(), Duck(), StartRun(3, None)]


def test_back_silences_an_answer_being_spoken():
    session = Session(Settings())
    session.activate("remote", 0)
    session.update(STARTED, 0.1)
    session.update(HEARD, 0.9)
    session.update(ANSWER, 1)
    session.update(events.SpeechReady("/a.mp3"), 1)
    assert session.end(1.5) == (True, [CancelRun(1), StopPlayback(), Unduck(), Resume()])
    assert not session.accepts_wake_word(1.6)


def test_back_dismisses_a_question_waiting_for_a_press():
    session = asked_back()
    session.tick(session.deadline)
    assert session.awaiting_reply
    assert session.end(10) == (True, [Unduck(), Resume()])
    assert not session.awaiting_reply and session.conversation_id is None
    assert session.end(11) == (False, [])
