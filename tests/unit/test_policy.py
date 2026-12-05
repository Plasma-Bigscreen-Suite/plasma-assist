import pytest

from plasma_assist.core.policy import Conditions, activation_refusal, capture_wanted

READY = Conditions(configured=True, connected=True)


@pytest.mark.parametrize(
    ("conditions", "code", "words"),
    [
        (Conditions(locked=True, muted=True), "locked", "locked"),
        (Conditions(muted=True), "unavailable", "muted"),
        (Conditions(microphone=False), "unavailable", "no microphone"),
        (Conditions(), "unavailable", "plasma-assist setup"),
        (Conditions(configured=True), "unavailable", "not reachable"),
    ],
)
def test_activation_refusals(conditions, code, words):
    refusal = activation_refusal(conditions)
    assert refusal.code == code
    assert words in refusal.message


def test_activation_allowed():
    assert activation_refusal(READY) is None


def test_capture_never_runs_muted_locked_or_without_a_microphone():
    for conditions in (
        Conditions(muted=True, wake_word="local"),
        Conditions(locked=True, wake_word="local"),
        Conditions(microphone=False, wake_word="local"),
    ):
        assert not capture_wanted(conditions, active=True)


def test_capture_during_a_turn_and_for_the_wake_word():
    assert capture_wanted(Conditions(), active=True)
    assert not capture_wanted(Conditions(), active=False)
    assert capture_wanted(Conditions(wake_word="local"), active=False)
    assert not capture_wanted(Conditions(wake_word="home_assistant"), active=False)
    assert capture_wanted(Conditions(wake_word="home_assistant", connected=True), active=False)
