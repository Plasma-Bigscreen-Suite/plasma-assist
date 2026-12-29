"""How other programs give way to a turn from Couchloom Cast: what plays is not paused, so a request
about it finds it playing, and everything comes back exactly once."""

import json

import pytest

from plasma_assist.core import remote
from plasma_assist.core.events import IntentDone, RunEnded, RunStarted, SpeechReady, Transcript
from plasma_assist.core.session import (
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
from tests.input_fixtures import load

GIVING_WAY = (Pause, Duck, Unduck, Resume, Play)


def request(name: str) -> remote.OpenRequest:
    return remote.parse(json.dumps(load(name)))


def answer(session: Session) -> list:
    """The effects of the turn's run up to its spoken answer, those of giving way only."""
    updates = (
        RunStarted(1, None),
        Transcript("pause"),
        IntentDone("Paused", True, None, False),
        SpeechReady("/a.mp3"),
        RunEnded(),
    )
    effects = [effect for update in updates for effect in session.update(update, 1)]
    return [effect for effect in effects if isinstance(effect, GIVING_WAY)]


def end(session: Session) -> list:
    return [*session.playback_finished(2), *session.tick(session.deadline)]


def test_a_phone_that_listens_ducks_and_pauses_nothing():
    session = Session(Settings())
    assert session.open(request("open-audio-hold"), 0) == [Duck(), StartRun(1, None, hold=True)]
    assert answer(session) == [Play("/a.mp3")]  # ducked already
    assert end(session) == [Unduck()]


def test_a_typed_request_ducks_only_for_the_spoken_answer():
    session = Session(Settings())
    (start,) = session.open(request("open-text"), 0)
    assert isinstance(start, StartRun)
    assert answer(session) == [Duck(), Play("/a.mp3")]
    assert end(session) == [Unduck()]


@pytest.mark.parametrize("name", ["open-audio-hold", "open-text"])
def test_without_ducking_players_pause_for_the_spoken_answer(name):
    session = Session(Settings(ducking=False))
    assert not {Pause(), Duck()} & set(session.open(request(name), 0))
    assert answer(session) == [Pause(), Play("/a.mp3")]
    assert end(session) == [Resume()]


@pytest.mark.parametrize("name", ["open-audio-hold", "open-text"])
def test_neither(name):
    session = Session(Settings(ducking=False, pause_playback=False))
    assert len(session.open(request(name), 0)) == 1
    assert answer(session) == [Play("/a.mp3")]
    assert end(session) == []


def test_ducking_turned_off_while_the_phone_listens_does_not_pause_as_well():
    session = Session(Settings())
    session.open(request("open-audio-hold"), 0)
    session.settings = Settings(ducking=False)
    assert answer(session) == [Play("/a.mp3")]
    assert end(session) == [Unduck()]


def shown() -> Session:
    """A turn at the television whose spoken answer is only still shown."""
    session = Session(Settings())
    assert session.activate("remote", 0)[:2] == [Pause(), Duck()]
    assert answer(session) == [Play("/a.mp3")]
    assert session.playback_finished(2) == []
    assert session.showing
    return session


def test_what_the_television_had_paused_plays_again_first():
    session = shown()
    assert session.open(request("open-audio-hold"), 3)[:-1] == [Unduck(), Resume(), Duck()]
    assert session.cancel(4) == [CancelRun(2), Unduck()]
    session = shown()
    assert session.open(request("open-text"), 3)[:-1] == [Unduck(), Resume()]
    assert session.cancel(4) == [CancelRun(2)]


def test_a_second_request_of_a_phone_does_not_duck_twice():
    session = Session(Settings())
    session.open(request("open-audio-hold"), 0)
    answer(session)
    session.playback_finished(2)
    assert session.open(request("open-audio-hold"), 3) == [StartRun(2, None, hold=True)]
    assert session.cancel(4) == [CancelRun(2), Unduck()]


def test_the_television_takes_over_and_pauses_as_ever():
    session = Session(Settings())
    session.open(request("open-audio-hold"), 0)
    assert session.hand_over(1) == [CancelRun(1)]
    assert session.activate("remote", 1) == [Pause(), StartRun(2, None)]
    assert session.cancel(2) == [CancelRun(2), Unduck(), Resume()]


def test_a_cancel_while_the_answer_is_spoken_puts_everything_back():
    session = Session(Settings())
    session.open(request("open-audio-hold"), 0)
    session.update(RunStarted(1, None), 1)
    assert session.end_audio(1) == [EndAudio(1)]
    answer(session)
    assert session.cancel(2) == [StopPlayback(), Unduck()]
