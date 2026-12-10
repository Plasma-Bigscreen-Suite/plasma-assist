"""The service with fakes: a timer said in a turn offers its countdown on Glance, and the countdown
follows the timer (paused, changed, cancelled, finished) without ever touching it."""

from plasma_assist.core.settings import Settings
from tests.fakes import World, settle

STARTED = {"conversation_id": "c1", "runner_data": {"stt_binary_handler_id": 1}}
DEVICE = "4f1d0c3a9b8e4d7f8a6b5c4d3e2f1a0b"
SET = "Timer set for five minutes."
ENDS = 1_765_290_300.0


def timer(timer_id="01T1", **changes):
    return {
        "id": timer_id,
        "name": None,
        "seconds_left": 300,
        "total_seconds": 300,
        "active": True,
        "ends_at": ENDS,
        "language": "en",
        **changes,
    }


def event(kind, timer_id="01T1", **changes):
    return {"type": kind, "device_id": DEVICE, "timer": timer(timer_id, **changes)}


def intent(text, question=False):
    response = {
        "speech": {"plain": {"speech": text}},
        "response_type": "action_done",
        "data": {"success": [], "failed": []},
    }
    output = {"response": response, "conversation_id": "c1", "continue_conversation": question}
    return {"intent_output": output}


async def world() -> World:
    w = World(Settings(follow_up="auto"), detector=False)
    await w.start()
    return w


async def heard(w: World, text: str, *, press=True):
    """A turn whose words Home Assistant heard; its answer is still to come."""
    if press:
        assert (await w.execute("toggle", source="remote"))["ok"]
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    await settle()
    run.emit("stt-vad-start", {"timestamp": 0})
    run.emit("stt-vad-end", {"timestamp": 1})
    run.emit("stt-end", {"stt_output": {"text": text}})
    await settle()
    return run


async def answered(w: World, run, text: str, question=False):
    run.emit("intent-end", intent(text, question))
    run.emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/a.mp3"}})
    run.emit("run-end")
    await settle()


async def timer_turn(w: World, timer_id="01T1", **changes):
    run = await heard(w, "set a timer for five minutes")
    assert w.state == "processing"
    w.service.timer_event(event("started", timer_id, **changes))
    await answered(w, run, SET)
    return run


async def test_a_timer_said_in_a_turn_offers_its_countdown():
    w = await world()
    await timer_turn(w)
    state = w.service.get_state()
    assert state["expandable"] == "timer"
    assert "device_id" not in str(state)
    assert (await w.execute("expand"))["result"] == {"experience": "timer"}
    assert w.glance.opened == [("timer", {"ends_at": int(ENDS), "duration": 300}, "interactive")]
    assert w.glance.active["presentation"] == "interactive"
    # Back: the compact answer of the timer's turn, and the timer is not touched.
    runs = len(w.ha.runs)
    assert (await w.execute("back"))["result"] == {"action": "collapsed"}
    assert w.publisher.transcripts[-1] == ("set a timer for five minutes", True)
    assert w.publisher.responses[-1] == SET
    assert len(w.ha.runs) == runs and w.service.timers.running("01T1") is not None
    assert w.service.get_state()["expandable"] == "timer"
    assert (await w.execute("back"))["result"] == {"action": "dismissed"}
    assert w.service.timers.running("01T1") is not None


async def test_a_named_timer_is_labelled_and_a_long_one_shown_as_a_day():
    w = await world()
    await timer_turn(w, name="pasta", total_seconds=90_000)
    await w.execute("expand")
    assert w.glance.opened[-1][1] == {"ends_at": int(ENDS), "duration": 86400, "label": "pasta"}


async def test_a_paused_timer_closes_its_countdown_and_is_offered_again_when_it_runs():
    w = await world()
    await timer_turn(w)
    await w.execute("expand")
    w.service.timer_event(event("updated", active=False, ends_at=None))
    await settle()
    assert w.glance.dismissed == ["o1"] and w.glance.active is None
    state = w.service.get_state()
    assert (state["expanded"], state["expandable"], state["presented"]) == (None, None, True)
    assert w.publisher.responses[-1] == SET
    assert (await w.execute("expand"))["error"]["code"] == "not_found"
    w.service.timer_event(event("updated", ends_at=ENDS + 60))
    assert w.service.get_state()["expandable"] == "timer"
    await w.execute("expand")
    assert w.glance.opened[-1][1]["ends_at"] == int(ENDS + 60)


async def test_time_added_opens_the_countdown_again_with_the_new_end():
    w = await world()
    await timer_turn(w)
    await w.execute("expand")
    w.service.timer_event(event("updated", ends_at=ENDS + 60, total_seconds=360))
    await settle()
    assert w.glance.dismissed == ["o1"]
    assert w.glance.opened[-1] == ("timer", {"ends_at": int(ENDS + 60), "duration": 360}, "interactive")
    assert w.glance.active["overlay_id"] == "o2"
    assert w.service.get_state()["expanded"] == "timer"
    # The same end again changes nothing; Back closes the new one.
    w.service.timer_event(event("updated", ends_at=ENDS + 60, total_seconds=360))
    await settle()
    assert len(w.glance.opened) == 2
    assert (await w.execute("back"))["result"] == {"action": "collapsed"}
    assert w.glance.dismissed == ["o1", "o2"]


async def test_a_countdown_glance_will_not_open_again_gives_the_answer_back():
    w = await world()
    await timer_turn(w)
    await w.execute("expand")
    w.glance.refuse = "busy"
    w.service.timer_event(event("updated", ends_at=ENDS + 60))
    await settle()
    state = w.service.get_state()
    assert (state["expanded"], state["presented"]) == (None, True)
    assert w.publisher.responses[-1] == SET
    # Opened, but queued behind something else: closed again.
    w.glance.refuse = None
    await w.execute("expand")
    w.glance.queue_behind = "camera"
    w.service.timer_event(event("updated", ends_at=ENDS + 120))
    await settle()
    assert w.glance.dismissed[-1] == "o3"
    assert w.service.get_state()["expanded"] is None


async def test_the_countdown_closed_while_it_opened_again_stays_closed():
    w = await world()
    await timer_turn(w)
    await w.execute("expand")
    gate = w.glance.gate = __import__("asyncio").Event()
    w.service.timer_event(event("updated", ends_at=ENDS + 60))
    await settle()
    assert (await w.execute("back"))["result"] == {"action": "collapsed"}
    gate.set()
    await settle()
    # The one opened meanwhile is closed at once.
    assert w.glance.active is None and w.glance.dismissed[-1] == "o2"
    assert w.service.get_state()["expanded"] is None


async def test_cancelled_or_finished_closes_the_countdown_and_ends_the_offer():
    w = await world()
    await timer_turn(w)
    w.service.timer_event(event("cancelled", active=False, ends_at=None, seconds_left=0))
    assert w.service.get_state()["expandable"] is None
    assert (await w.execute("expand"))["error"]["code"] == "not_found"
    w = await world()
    await timer_turn(w)
    await w.execute("expand")
    w.service.timer_event(event("finished", active=False, ends_at=None, seconds_left=0))
    await settle()
    assert w.glance.dismissed == ["o1"]
    state = w.service.get_state()
    assert (state["expanded"], state["expandable"], state["presented"]) == (None, None, True)


async def test_a_timer_stopped_and_back_pressed_before_the_countdown_closes():
    w = await world()
    await timer_turn(w)
    await w.execute("expand")
    w.service.timer_event(event("cancelled", active=False, ends_at=None))
    assert (await w.execute("back"))["result"] == {"action": "collapsed"}
    await settle()
    assert w.glance.dismissed == ["o1"]  # once
    # Changed, then stopped before the countdown opened again.
    await w.execute("back")
    w = await world()
    await timer_turn(w)
    await w.execute("expand")
    w.service.timer_event(event("updated", ends_at=ENDS + 60))
    w.service.timer_event(event("cancelled", active=False, ends_at=None))
    await settle()
    assert w.glance.opened[1:] == [] and w.glance.dismissed == ["o1"]
    assert w.service.get_state()["expanded"] is None


async def test_several_timers_each_turn_its_own():
    w = await world()
    await timer_turn(w, "01T1")
    await w.execute("expand")
    # Another timer, said elsewhere, changes nothing here.
    w.service.timer_event(event("started", "01T2", ends_at=ENDS + 600))
    w.service.timer_event(event("cancelled", "01T2", active=False, ends_at=None))
    await settle()
    assert w.service.get_state()["expanded"] == "timer" and len(w.glance.opened) == 1
    await w.execute("back")
    await w.execute("back")
    # The next turn starts the other one: its countdown is that one's.
    await timer_turn(w, "01T3", ends_at=ENDS + 900)
    await w.execute("expand")
    assert w.glance.opened[-1][1]["ends_at"] == int(ENDS + 900)


async def test_events_outside_the_turn_being_answered_offer_nothing():
    w = await world()
    # No turn.
    w.service.timer_event(event("started"))
    assert w.service.get_state()["expandable"] is None
    assert len(w.service.timers) == 1
    # A turn still listening (a press interrupted the one that set it).
    assert (await w.execute("toggle", source="remote"))["ok"]
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    await settle()
    assert w.state == "listening"
    w.service.timer_event(event("started", "01T2"))
    run.emit("stt-end", {"stt_output": {"text": "what time is it"}})
    await settle()
    await answered(w, run, "It is ten.")
    assert w.service.get_state()["expandable"] is None
    # After the answer came, while it is spoken.
    run = await heard(w, "turn on the light")
    await answered(w, run, "Done.")
    w.service.timer_event(event("started", "01T3"))
    assert w.service.get_state()["expandable"] is None
    # A paused timer changed in a turn is not offered.
    await w.execute("back")
    run = await heard(w, "pause the timer")
    w.service.timer_event(event("updated", "01T3", active=False, ends_at=None))
    await answered(w, run, "Timer paused.")
    assert w.service.get_state()["expandable"] is None


async def test_a_dismissed_turn_offers_nothing_when_its_timer_comes_late():
    w = await world()
    run = await heard(w, "set a timer for five minutes")
    w.service.timer_event(event("started"))
    assert (await w.execute("back"))["result"] == {"action": "dismissed"}
    await answered(w, run, SET)
    assert w.service.get_state()["expandable"] is None
    assert w.glance.opened == []


async def test_a_snapshot_without_the_timer_closes_its_countdown():
    w = await world()
    await timer_turn(w)
    await w.execute("expand")
    w.service.timer_event({"type": "timers", "device_id": DEVICE, "timers": [timer("01T9")]})
    await settle()
    assert w.glance.dismissed == ["o1"]
    assert w.service.get_state()["expanded"] is None
    # Events not understood are dropped.
    w.service.timer_event({"type": "started"})
    w.service.timer_event("nonsense")
    assert len(w.service.timers) == 1


async def test_without_glance_the_timer_answer_stays_compact():
    w = await world()
    w.glance.present = False
    await timer_turn(w)
    assert w.service.get_state()["expandable"] is None


async def test_a_timer_stopped_before_the_answer_is_not_offered():
    w = await world()
    run = await heard(w, "set a timer for five minutes")
    w.service.timer_event(event("started"))
    w.service.timer_event(event("cancelled", active=False, ends_at=None))
    await answered(w, run, SET)
    assert w.service.get_state()["expandable"] is None
    assert w.cards.asked == []  # Home Assistant is not asked for another card instead


async def test_a_follow_up_turn_sets_the_timer():
    """ "Set a timer", Home Assistant asks how long, the follow-up hears "five minutes"."""
    w = await world()
    run = await heard(w, "set a timer")
    await answered(w, run, "How long?", question=True)
    w.player.finish()
    await settle()
    assert len(w.ha.runs) == 2  # listening again by itself
    run = await heard(w, "five minutes", press=False)
    w.service.timer_event(event("started"))
    await answered(w, run, SET)
    assert w.service.get_state()["expandable"] == "timer"


async def test_pausing_by_voice_closes_the_countdown_left_on_glance():
    # Pausing or cancelling a timer is a turn of its own, which leaves the open countdown to
    # Glance; the countdown still follows its timer.
    w = await world()
    await timer_turn(w)
    await w.execute("expand")
    run = await heard(w, "pause the timer")
    assert w.service.get_state()["expanded"] is None
    w.service.timer_event(event("updated", active=False, ends_at=None))
    await settle()
    assert w.glance.dismissed == ["o1"] and w.glance.active is None
    await answered(w, run, "Timer paused.")
    # The pause's own answer is on screen, untouched; nothing to expand.
    assert w.publisher.responses[-1] == "Timer paused."
    assert w.service.get_state()["expandable"] is None


async def test_time_added_by_voice_opens_the_countdown_again():
    w = await world()
    await timer_turn(w)
    await w.execute("expand")
    run = await heard(w, "add a minute to the timer")
    # Said in this turn: the timer is this turn's too.
    w.service.timer_event(event("updated", ends_at=ENDS + 60))
    await settle()
    assert w.glance.opened[-1][1]["ends_at"] == int(ENDS + 60)
    assert w.glance.active["overlay_id"] == "o2"
    await answered(w, run, "Added a minute.")
    assert w.service.get_state()["expandable"] == "timer"
    # Closed on Glance meanwhile: not opened again.
    w.glance.back()
    w.service.timer_event(event("updated", ends_at=ENDS + 120))
    await settle()
    assert len(w.glance.opened) == 2


async def test_each_countdown_follows_its_own_timer():
    w = await world()
    await timer_turn(w, "01T1")
    await w.execute("expand")
    await timer_turn(w, "01T2", ends_at=ENDS + 600)
    await w.execute("expand")
    assert w.glance.active["overlay_id"] == "o2"
    # The first timer ends: its countdown goes; the second one, on screen, stays.
    w.service.timer_event(event("finished", "01T1", active=False, ends_at=None))
    await settle()
    assert w.glance.dismissed == ["o1"]
    assert w.service.get_state()["expanded"] == "timer"
    w.service.timer_event(event("cancelled", "01T2", active=False, ends_at=None))
    await settle()
    assert w.glance.dismissed == ["o1", "o2"]
    assert w.service.get_state()["expanded"] is None


async def test_locking_forgets_the_countdowns():
    w = await world()
    await timer_turn(w)
    await w.execute("expand")
    await w.lock.set(True)
    w.service.timer_event(event("cancelled", active=False, ends_at=None))
    await settle()
    assert w.glance.dismissed == []
