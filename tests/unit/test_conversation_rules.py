"""The rules of a conversation in one place: what is remembered between turns and for how long, who
decides that the microphone opens again, what a cancel ends, how much of an answer is kept, and that
a turn asks nothing of the television itself. Home Assistant answers and acts; the session only
listens, shows and speaks."""

from typing import get_args

import pytest

from plasma_assist.core import events, session
from plasma_assist.core.session import (
    IDLE,
    RESPONDING,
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
    reading_time,
)
from plasma_assist.core.settings import Settings


def ask(
    talk: Session, now: float, question: str, answer: str, *, conversation: str = "c1", back: bool = False
) -> list[session.Effect]:
    """A turn started with the remote at `now`, heard, answered and spoken to its end 3 s later: its
    effects, all of them."""
    effects = talk.activate("remote", now)
    effects += talk.update(events.RunStarted(1, conversation), now + 0.1)
    return effects + reply(talk, now, question, answer, conversation=conversation, back=back)


def reply(
    talk: Session, now: float, question: str, answer: str, *, conversation: str = "c1", back: bool = False
) -> list[session.Effect]:
    """The same from the moment the turn listens."""
    effects = talk.update(events.SpeechStarted(), now + 0.2)
    effects += talk.update(events.SpeechEnded(), now + 0.8)
    effects += talk.update(events.Transcript(question), now + 0.9)
    effects += talk.update(events.IntentDone(answer, False, conversation, back), now + 1)
    effects += talk.update(events.SpeechReady("/answer.mp3"), now + 1)
    effects += talk.update(events.RunEnded(), now + 1.1)
    return effects + talk.playback_finished(now + 3)


def finished(talk: Session) -> float:
    """The answer has been read too: the time at which the turn ended."""
    ended = talk.deadline
    assert ended is not None
    talk.tick(ended)
    assert talk.state == IDLE
    return ended


def runs(effects: list[session.Effect]) -> list[StartRun]:
    return [effect for effect in effects if isinstance(effect, StartRun)]


# What is remembered between turns.


def test_conversation_id_is_reused_inside_the_window():
    assert Settings().conversation_window == 300
    talk = Session(Settings())
    ask(talk, 0, "Is the door locked?", "Yes")  # answered at 1 s
    finished(talk)
    assert runs(talk.activate("remote", 300.9)) == [StartRun(2, "c1")]


def test_conversation_id_is_dropped_after_it():
    talk = Session(Settings())
    ask(talk, 0, "Is the door locked?", "Yes")
    finished(talk)
    assert runs(talk.activate("remote", 301)) == [StartRun(2, None)]


def test_follow_up_question_keeps_the_conversation():
    talk = Session(Settings())
    first = ask(talk, 0, "Who directed Dune?", "Denis Villeneuve", conversation="dune")
    assert runs(first) == [StartRun(1, None)]
    finished(talk)
    second = ask(talk, 20, "What else did he direct?", "Arrival", conversation="dune")
    assert runs(second) == [StartRun(2, "dune")]
    assert Caption("What else did he direct?", True) in second and Say("Arrival") in second


# Who opens the microphone again.


@pytest.mark.parametrize("continues", [False, True])
def test_microphone_reopens_only_on_continue_conversation(continues):
    """Home Assistant's decision, never the question mark."""
    talk = Session(Settings())
    effects = ask(talk, 0, "Turn on the lamp", "Which one?", back=continues)
    if continues:
        assert runs(effects) == [StartRun(1, None), StartRun(2, "c1")]
        assert (talk.state, talk.turn, talk.hearing) == (WAKE, 2, True)
        # One decision, one follow-up: answered without another, the exchange is over.
        talk.update(events.RunStarted(1, "c1"), 3.1)
        assert runs(reply(talk, 4, "The kitchen one", "Done")) == []
    else:
        assert runs(effects) == [StartRun(1, None)]
        assert not talk.hearing
    finished(talk)
    assert not talk.awaiting_reply and not talk.hearing
    assert talk.deadline is None


@pytest.mark.parametrize(("conversation_window", "until"), [(300, 30), (10, None)])
def test_follow_up_press_waits_reply_window(conversation_window, until):
    assert Settings().reply_window == 30
    talk = Session(Settings(follow_up="press", conversation_window=conversation_window))
    effects = ask(talk, 0, "Turn on the lamp", "Which one?", back=True)
    assert runs(effects) == [StartRun(1, None)]  # no microphone without a press
    ended = finished(talk)
    assert talk.awaiting_reply and not talk.hearing
    # Never longer than the conversation, which began with the answer at 1 s.
    assert talk.deadline == pytest.approx(1 + conversation_window if until is None else ended + until)
    assert talk.tick(talk.deadline - 0.01) == [] and talk.awaiting_reply
    assert talk.tick(talk.deadline) == [Unduck(), Resume()]
    assert not talk.awaiting_reply


# What a cancel ends.


def test_cancel_ends_turn_wait_and_conversation():
    """Back on the remote: `end` in a turn, and in the wait for a press."""
    speaking = Session(Settings())
    speaking.activate("remote", 0)
    speaking.update(events.RunStarted(1, "c1"), 0.1)
    speaking.update(events.Transcript("Turn on the lamp"), 0.9)
    speaking.update(events.IntentDone("Which one?", False, "c1", True), 1)
    speaking.update(events.SpeechReady("/answer.mp3"), 1)
    assert speaking.end(2) == (True, [CancelRun(1), StopPlayback(), Unduck(), Resume()])
    waiting = Session(Settings(follow_up="press"))
    ask(waiting, 0, "Turn on the lamp", "Which one?", back=True)
    finished(waiting)
    assert waiting.awaiting_reply
    assert waiting.end(12) == (True, [Unduck(), Resume()])
    for talk in (speaking, waiting):
        assert (talk.state, talk.turn, talk.deadline) == (IDLE, None, None)
        assert not talk.awaiting_reply and not talk.hearing
        assert talk.playback_finished(12) == []  # the voice that was stopped asks nothing back
        assert runs(talk.activate("remote", 13)) == [StartRun(2, None)]


# The answer.


def test_long_answer_is_cut_to_4000_characters_and_still_spoken():
    assert events.MAX_TEXT == 4000
    talk = Session(Settings())
    talk.activate("remote", 0)
    talk.update(events.RunStarted(1, "c1"), 0.1)
    talk.update(events.Transcript("Tell me everything"), 0.9)
    long = "a" * 4000 + "b" * 1000
    answer = {"response": {"speech": {"plain": {"speech": long}}}, "conversation_id": "c1"}
    update = events.interpret("intent-end", {"intent_output": answer})
    assert update is not None
    assert talk.update(update, 1) == [Say("a" * 4000)]
    ready = events.interpret("tts-end", {"tts_output": {"url": "/answer.mp3"}})
    assert ready is not None
    assert talk.update(ready, 1) == [Play("/answer.mp3")]


def test_text_only_answer_stays_for_its_reading_time():
    talk = Session(Settings())
    talk.activate("remote", 0)
    talk.update(events.RunStarted(1, "c1"), 0.1)
    talk.update(events.Transcript("Who directed Dune?"), 0.9)
    answer = "Denis Villeneuve directed it"
    assert talk.update(events.IntentDone(answer, False, "c1", False), 1) == [Say(answer)]
    talk.update(events.RunEnded(), 2)  # and no tts-end before it
    assert talk.deadline == 2 + reading_time(answer)
    assert talk.tick(talk.deadline - 0.01) == [] and talk.state == RESPONDING
    assert talk.tick(talk.deadline) == [Unduck(), Resume()]
    assert (talk.state, talk.last_outcome) == (IDLE, "done")


# What a turn may do.


def test_a_turn_never_commands_the_tv():
    """Every effect there is, by name: the run and its audio, the voice, the sound of other programs,
    and the words on screen. One that opened, played or switched something would have to be added
    here."""
    known = {StartRun, EndAudio, CancelRun, Play, StopPlayback, Duck, Unduck, Pause, Resume, Caption, Say}
    assert set(get_args(session.Effect)) == known
    talk = Session(Settings())
    effects = ask(talk, 0, "Play Dune", "Playing Dune")
    assert talk.deadline is not None
    effects += talk.tick(talk.deadline)
    assert effects == [
        Pause(),
        Duck(),
        StartRun(1, None),
        EndAudio(1),
        Caption("Play Dune", True),
        Say("Playing Dune"),
        Play("/answer.mp3"),
        Unduck(),
        Resume(),
    ]
