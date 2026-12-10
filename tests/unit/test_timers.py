"""The television's timers, read from the events of Home Assistant's Bigscreen integration."""

from plasma_assist.core import timers
from plasma_assist.core.cards import Card
from plasma_assist.core.timers import Timer, Timers, interpret

DEVICE = "4f1d0c3a9b8e4d7f8a6b5c4d3e2f1a0b"


def state(timer_id="01T1", **changes):
    return {
        "id": timer_id,
        "name": "pasta",
        "seconds_left": 300,
        "total_seconds": 300,
        "active": True,
        "ends_at": 1_765_290_300.25,
        "language": "en",
        **changes,
    }


def test_a_started_timer():
    event = interpret({"type": "started", "device_id": DEVICE, "timer": state()})
    assert event == timers.TimerEvent(
        "started", DEVICE, (Timer("01T1", "pasta", 300, 1_765_290_300.25, True),)
    )
    assert event.timers[0].running


def test_a_paused_timer_has_no_end():
    event = interpret({"type": "updated", "device_id": DEVICE, "timer": state(active=False, ends_at=None)})
    assert event.timers[0] == Timer("01T1", "pasta", 300, None, False)
    assert not event.timers[0].running
    # An end given for a timer that is not active is not one.
    event = interpret({"type": "updated", "timer": state(active=False)})
    assert event.timers[0].ends_at is None and event.device_id is None


def test_a_snapshot():
    event = interpret(
        {"type": "timers", "device_id": DEVICE, "timers": [state("01T1"), "odd", state("01T2", name=None)]}
    )
    assert event.kind == "timers"
    assert [timer.id for timer in event.timers] == ["01T1", "01T2"]
    assert event.timers[1].name is None
    assert interpret({"type": "timers", "device_id": DEVICE, "timers": []}).timers == ()


def test_what_is_not_understood():
    for event in (
        None,
        [],
        {"type": "timers", "timers": None},
        {"type": "started"},
        {"type": "started", "timer": state(id="")},
        {"type": "started", "timer": state(id="x" * 129)},
        {"type": "started", "timer": state(total_seconds=-1)},
        {"type": "started", "timer": state(total_seconds=1.5)},
        {"type": "started", "timer": state(active="yes")},
        {"type": "started", "timer": state(ends_at="soon")},
        {"type": "started", "timer": state(ends_at=float("nan"))},
        {"type": "renamed", "timer": state()},
    ):
        assert interpret(event) is None, event
    # A device id of another shape is not taken; the event still is.
    assert interpret({"type": "started", "device_id": "a b", "timer": state()}).device_id is None
    assert interpret({"type": "started", "device_id": 5, "timer": state()}).device_id is None


def test_the_table_follows_the_events():
    table = Timers()
    paused = state("01T2", active=False, ends_at=None)
    table.apply(interpret({"type": "timers", "timers": [state("01T1"), paused]}))
    assert len(table) == 2
    assert table.running("01T1").name == "pasta"
    assert table.running("01T2") is None  # paused
    assert table.running("01T3") is None
    table.apply(interpret({"type": "updated", "timer": state("01T1", ends_at=1_765_290_360.0)}))
    assert table.running("01T1").ends_at == 1_765_290_360.0
    table.apply(interpret({"type": "finished", "timer": state("01T1", active=False, seconds_left=0)}))
    table.apply(interpret({"type": "cancelled", "timer": state("01T9", active=False)}))  # unknown: nothing
    assert table.running("01T1") is None and len(table) == 1
    # A snapshot replaces everything (the integration reloaded).
    table.apply(interpret({"type": "timers", "timers": [state("01T5")]}))
    assert len(table) == 1 and table.running("01T5")


def test_the_table_has_a_limit():
    table = Timers()
    for number in range(timers.MAX_TIMERS + 3):
        table.apply(interpret({"type": "started", "timer": state(f"01T{number}")}))
    assert len(table) == timers.MAX_TIMERS
    # One it has still changes.
    table.apply(interpret({"type": "updated", "timer": state("01T0", ends_at=1.0)}))
    assert table.running("01T0").ends_at == 1.0


def test_the_countdown_card():
    timer = Timer("01T1", "pasta", 300, 1_765_290_300.25, True)
    assert timers.card(timer) == Card(
        "timer", {"ends_at": 1_765_290_300, "duration": 300, "label": "pasta"}, "interactive"
    )
    # Glance takes at most a day, and at least a second; a timer without a name has no label.
    assert timers.card(Timer("01T2", None, 90_000, 2.0, True)).params == {"ends_at": 2, "duration": 86400}
    assert timers.card(Timer("01T3", "", 0, 2.0, True)).params["duration"] == 1
    assert timers.card(Timer("01T4", None, 300, None, False)) is None
    assert timers.card(None) is None
