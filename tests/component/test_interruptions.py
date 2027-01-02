"""The bridge's interruptions against a fake bridge on the private session bus."""

import asyncio
import json
import logging
import time

import pytest
from dbus_fast import Message
from dbus_fast.aio import MessageBus
from dbus_fast.constants import ErrorType

from plasma_assist.adapters import interruptions as adapter
from plasma_assist.adapters.interruptions import Hold, Interruptions
from tests.fake_bridge import FakeBridge
from tests.fake_bridge import Interruptions as FakeInterruptions
from tests.helpers import until

FULL = '{"release_audio":true,"resume":true}'
RELEASE = '{"release_audio":true}'
KEEP = '{"release_audio":true,"resume":true,"display":"keep"}'
REASON = "assist_speech"


@pytest.fixture
async def bus():
    connection = await MessageBus().connect()
    yield connection
    connection.disconnect()


@pytest.fixture
async def fake():
    bridge = await FakeBridge(interruptions=FakeInterruptions()).start()
    yield bridge.interruptions
    bridge.stop()


@pytest.fixture
def sound(bus):
    return Interruptions(bus, timeout=0.3, plain_timeout=0.3, end_timeout=0.3)


def test_the_deadlines():
    """The bridge answers within 3 s with options and 1 s without: nobody gives up sooner."""
    assert (adapter.BEGIN_TIMEOUT, adapter.PLAIN_TIMEOUT, adapter.END_TIMEOUT) == (4.5, 1.5, 5.0)


@pytest.mark.parametrize(
    ("released", "output"),
    [
        ([], "free"),
        ([True, True], "free"),
        ([True, None], "unknown"),
        ([None, False, True], "busy"),
    ],
)
async def test_take_parses_players_and_output(fake, sound, released, output):
    fake.released = released
    hold = await sound.take(REASON)
    assert hold == Hold(
        interruption_id="i1",
        options=True,
        output=output,
        players=tuple(
            {"player": f"p{number}", "app": "stremio", "released": value}
            for number, value in enumerate(released, 1)
        ),
    )
    assert fake.begun == [("assist", REASON, FULL)]


async def test_unknown_method_falls_back_to_plain_begin(fake, sound):
    fake.no_options = True
    hold = await sound.take(REASON)
    assert hold == Hold("i1", options=False, output="unknown", players=())
    assert fake.begun == [("assist", REASON, None)]
    await sound.release(hold)
    assert fake.ended == ["i1"] and fake.active == {}


async def test_invalid_args_retries_without_resume_once(fake, sound):
    fake.no_resume = True
    hold = await sound.take(REASON)
    assert hold is not None and hold.options and hold.output == "free"
    assert [options for _, _, options in fake.begun] == [FULL, RELEASE]
    fake.begun.clear()
    fake.refuse = ErrorType.INVALID_ARGS.value
    assert await sound.take(REASON) is None
    assert [options for _, _, options in fake.begun] == [FULL, RELEASE]


async def test_a_film_may_keep_the_display(fake, sound):
    hold = await sound.take(REASON, keep_display=True)
    assert hold is not None and hold.output == "free"
    assert [options for _, _, options in fake.begun] == [KEEP]


async def test_a_bridge_that_does_not_know_the_display_is_asked_without_it(fake, sound):
    fake.no_display = True
    assert await sound.take(REASON, keep_display=True) is not None
    assert [options for _, _, options in fake.begun] == [KEEP, FULL]
    fake.begun.clear()
    fake.no_resume = True
    assert await sound.take(REASON, keep_display=True) is not None
    assert [options for _, _, options in fake.begun] == [KEEP, FULL, RELEASE]
    fake.begun.clear()
    assert await sound.take(REASON, wanted=lambda: False, keep_display=True) is None
    assert [options for _, _, options in fake.begun] == [KEEP]


async def test_timeout_sends_no_second_begin(fake, sound):
    fake.silent_begin = True
    assert await sound.take(REASON) is None
    await asyncio.sleep(0.1)
    assert [options for _, _, options in fake.begun] == [FULL]


async def test_a_plain_begin_that_is_not_answered_is_not_asked_again(fake, sound):
    fake.no_options = fake.silent_begin = True
    assert await sound.take(REASON) is None
    assert [options for _, _, options in fake.begun] == [None]


async def test_late_reply_is_reconciled(fake, sound):
    """Given up on, then begun after all: ended as soon as the bridge answers, without a hold of
    another component being touched."""
    fake.active["other"] = ("glance", "glance_fullscreen")
    fake.hold_begin = asyncio.Event()
    assert await sound.take(REASON) is None
    assert set(fake.active) == {"other", "i1"} and fake.ended == []
    fake.hold_begin.set()
    await until(lambda: fake.ended == ["i1"])
    assert set(fake.active) == {"other"}


async def test_a_begin_that_is_never_answered_is_ended_once_by_reconcile(fake, sound):
    gate = fake.hold_begin = asyncio.Event()
    late: list[Hold] = []
    assert await sound.take(REASON, late.append) is None
    await sound.reconcile(set())
    assert fake.ended == ["i1"]
    gate.set()  # answered after all: there is nothing left to hold or to end
    await until(lambda: not sound._tasks)
    assert fake.ended == ["i1"] and late == []


async def test_a_late_hold_is_given_to_who_asked(fake, sound):
    fake.hold_begin = asyncio.Event()
    fake.released = [False]
    late: list[Hold] = []
    assert await sound.take(REASON, late.append) is None
    fake.hold_begin.set()
    await until(lambda: late)
    assert (late[0].interruption_id, late[0].output) == ("i1", "busy")
    assert fake.ended == []
    await sound.release(late[0])
    assert fake.ended == ["i1"]


async def test_a_late_answer_without_an_id_is_left_to_reconcile(fake, sound):
    """What asked may still be active, and its film must not play again under it."""
    gate = fake.hold_begin = asyncio.Event()
    fake.answer = "not json"
    late: list[Hold] = []
    assert await sound.take(REASON, late.append) is None
    gate.set()
    await until(lambda: not sound._tasks)
    assert (fake.lists, fake.ended, late) == (0, [], [])
    assert sound.unclear
    await sound.reconcile(set())
    assert fake.ended == ["i1"] and not sound.unclear


@pytest.mark.parametrize(
    "error", [ErrorType.NO_REPLY.value, ErrorType.DISCONNECTED.value, "org.example.Error.Unheard"]
)
async def test_an_unclear_error_is_treated_as_a_timeout(fake, sound, error):
    """It may have begun: no second `Begin`, and no `List` before what asked has ended."""
    fake.fail_begun = error
    assert await sound.take(REASON) is None
    assert [options for _, _, options in fake.begun] == [FULL]
    assert (fake.lists, fake.ended) == (0, [])
    assert sound.unclear
    await sound.reconcile(set())
    assert (fake.lists, fake.ended) == (1, ["i1"])
    assert not sound.unclear


@pytest.mark.parametrize("error", [adapter.BUSY, ErrorType.INVALID_ARGS.value])
async def test_a_refusal_leaves_nothing_to_reconcile(fake, sound, error):
    fake.refuse = error
    assert await sound.take(REASON) is None
    assert len(fake.begun) == (1 if error == adapter.BUSY else 2)
    assert fake.lists == 0 and not sound.unclear


async def test_a_late_answer_with_an_id_leaves_nothing_to_reconcile(fake, sound):
    gate = fake.hold_begin = asyncio.Event()
    late: list[Hold] = []
    assert await sound.take(REASON, late.append) is None
    assert sound.unclear
    gate.set()
    await until(lambda: late)
    assert not sound.unclear


async def test_a_list_that_failed_is_still_to_be_done(fake, sound):
    fake.active["left"] = ("assist", REASON)
    fake.refuse_list = True
    await sound.reconcile(set())
    assert sound.unclear and fake.ended == []
    fake.refuse_list = False
    await sound.reconcile(set())
    assert not sound.unclear and fake.ended == ["left"]


@pytest.mark.parametrize("older", ["no_options", "no_resume"])
async def test_an_older_bridge_is_not_asked_again_once_nobody_wants_it(fake, sound, older):
    setattr(fake, older, True)
    assert await sound.take(REASON, wanted=lambda: False) is None
    assert [options for _, _, options in fake.begun] == ([] if older == "no_options" else [FULL])
    assert fake.active == {} and not sound.unclear


async def test_an_id_is_never_ended_twice_while_the_bridge_stays(bus, sound):
    """However many came after it, and although the bridge lists it still; a new bridge counts its
    interruptions afresh."""
    await sound.watch()
    first = await FakeBridge(interruptions=FakeInterruptions()).start()
    old = first.interruptions
    try:
        await until(lambda: sound._present is True)
        old.refuse_end = True
        for _ in range(70):
            hold = await sound.take(REASON)
            assert hold is not None
            await sound.release(hold)
        assert len(old.active) == len(old.ended) == 70
        await sound.reconcile(set())
        assert len(old.ended) == 70
    finally:
        first.stop()
    await until(lambda: not sound.present)
    again = await FakeBridge(interruptions=FakeInterruptions()).start()
    try:
        await until(lambda: sound.present)
        hold = await sound.take(REASON)
        assert hold is not None and hold.interruption_id == "i1"
        await sound.release(hold)
        assert again.interruptions.ended == ["i1"]
    finally:
        again.stop()


async def test_a_take_that_is_cancelled_does_not_lose_what_it_began(fake, sound):
    gate = fake.hold_begin = asyncio.Event()
    taking = asyncio.create_task(sound.take(REASON))
    await until(lambda: fake.active)
    taking.cancel()
    with pytest.raises(asyncio.CancelledError):
        await taking
    assert fake.ended == []
    gate.set()
    await until(lambda: fake.ended == ["i1"])


async def test_reconcile_waits_for_a_begin_on_its_way(fake, sound):
    """`List` shows it before its id is known here: it must not be taken for one left behind."""
    sound.timeout = 5
    gate = fake.hold_begin = asyncio.Event()
    taking = asyncio.create_task(sound.take(REASON))
    await until(lambda: fake.active)
    held: set[str] = set()
    reconciling = asyncio.create_task(sound.reconcile(held))
    await asyncio.sleep(0.1)
    assert not reconciling.done() and fake.ended == []
    taking.add_done_callback(lambda done: held.add(done.result().interruption_id))
    gate.set()
    hold = await taking
    await reconciling
    assert hold is not None and set(fake.active) == {hold.interruption_id}
    assert fake.ended == []
    await sound.release(hold)
    assert fake.ended == [hold.interruption_id]


async def test_whether_the_bridge_is_there_is_followed(bus, sound):
    assert sound.present  # not known yet: worth asking
    await sound.watch()
    assert not sound.present
    first = await FakeBridge(interruptions=FakeInterruptions()).start()
    await until(lambda: sound.present)
    second = Interruptions(bus)
    await second.watch()
    assert second.present
    first.stop()
    await until(lambda: not sound.present and not second.present)


async def test_a_bridge_that_starts_while_the_bus_is_asked_is_there(bus):
    bridge = FakeBridge(interruptions=FakeInterruptions())

    class Slow:
        add_message_handler = bus.add_message_handler

        async def call(self, message):
            reply = await bus.call(message)
            if message.member == "NameHasOwner":
                await bridge.start()
                await until(lambda: sound._present is True)
            return reply

    sound = Interruptions(Slow())  # type: ignore[arg-type]
    try:
        await sound.watch()
        assert sound.present
    finally:
        bridge.stop()


async def test_what_reconcile_ended_is_not_ended_again_by_release(fake, sound):
    fake.silent_begin = True
    assert await sound.take(REASON) is None
    await sound.reconcile(set())
    await sound.release(Hold("i1", options=True, output="free", players=()))
    assert fake.ended == ["i1"]


async def test_what_release_ended_is_not_ended_again_by_reconcile(fake, sound):
    hold = await sound.take(REASON)
    assert hold is not None
    fake.refuse_end = True
    await sound.release(hold)
    assert set(fake.active) == {"i1"}  # listed still
    await sound.reconcile(set())
    assert fake.ended == ["i1"]


async def test_reconcile_never_ends_what_is_held_here(fake, sound):
    """The one at the start knows of no hold, and a turn may have asked before its turn comes."""
    fake.active["left"] = ("assist", REASON)
    hold, _ = await asyncio.gather(sound.take(REASON), sound.reconcile(set()))
    assert hold is not None
    assert fake.ended == ["left"] and set(fake.active) == {hold.interruption_id}
    await sound.release(hold)
    assert fake.ended == ["left", hold.interruption_id]


class Partly:
    """The bus, but the calls to the bus itself in `silent` are not answered, and those in
    `refused` are answered with an error."""

    def __init__(self, bus, silent=(), refused=()):
        self.bus, self.silent, self.refused = bus, silent, refused
        self.add_message_handler = bus.add_message_handler

    async def call(self, message):
        if message.member in self.silent:
            await asyncio.Event().wait()
        if message.member in self.refused:
            message.serial, message.sender = 1, ":1.1"
            return Message.new_error(message, ErrorType.LIMITS_EXCEEDED.value, "too many")
        return await self.bus.call(message)


def partly(bus, **kwargs) -> Interruptions:
    return Interruptions(Partly(bus, **kwargs), timeout=0.3, plain_timeout=0.1, end_timeout=0.3)  # type: ignore[arg-type]


@pytest.mark.parametrize("how", ["silent", "refused"])
@pytest.mark.parametrize("member", ["AddMatch", "NameHasOwner"])
async def test_presence_that_is_not_known_is_learned_from_a_call(fake, bus, how, member):
    sound = partly(bus, **{how: (member,)})
    await sound.watch()
    assert sound.present and sound._present is None
    assert await sound.take(REASON) is not None
    assert sound._present is True


async def test_absence_is_learned_from_a_call_and_a_bridge_that_starts_is_seen(bus):
    sound = partly(bus, silent=("NameHasOwner",))
    await sound.watch()
    assert sound.present
    assert await sound.take(REASON) is None
    assert not sound.present
    bridge = await FakeBridge(interruptions=FakeInterruptions()).start()
    try:
        await until(lambda: sound.present)
    finally:
        bridge.stop()


async def test_absence_is_not_taken_for_lasting_when_changes_are_not_followed(bus):
    """Else nothing would say that the bridge started, and it would never be asked."""
    sound = partly(bus, silent=("AddMatch",))
    await sound.watch()
    assert await sound.take(REASON) is None
    assert sound.present
    bridge = await FakeBridge(interruptions=FakeInterruptions()).start()
    try:
        assert await sound.take(REASON) is not None
    finally:
        bridge.stop()


@pytest.mark.parametrize("there", [False, True])
async def test_a_turn_after_a_watch_that_failed_asks_the_bridge(bus, there):
    from tests.fakes import World
    from tests.unit.test_service_pause import answered

    interruptions = FakeInterruptions()
    bridge = await FakeBridge(interruptions=interruptions).start() if there else None
    w = World(sound=True)
    w.service.sound = partly(bus, silent=("AddMatch", "NameHasOwner"))
    await w.start()
    try:
        await answered(w)
        # The clock stands still: the voice did not wait out its limit, with or without a bridge.
        await until(lambda: "speech" in w.order, limit=2)
        assert w.service.get_state()["sound"] == ("free" if there else None)
        assert len(interruptions.begun) == there
    finally:
        World.started.remove(w)
        await w.service.stop()
        if bridge is not None:
            bridge.stop()
    assert interruptions.ended == (["i1"] if there else [])


async def test_a_bus_that_does_not_say_leaves_the_bridge_to_be_asked():
    class Broken:
        def add_message_handler(self, handler):
            pass

        async def call(self, message):
            raise OSError("closed")

    sound = Interruptions(Broken())  # type: ignore[arg-type]
    await sound.watch()
    assert sound.present
    assert await sound.take(REASON) is None
    assert sound.present


async def test_a_late_reply_in_the_service_is_held_until_the_exchange_is_over(fake, bus, sound):
    """The service with this client: a film the bridge paused late stays paused while the answer is
    spoken, and is ended once."""
    from tests.fakes import World
    from tests.unit.test_service_pause import answered

    w = World(sound=True)
    w.service.sound = sound
    gate = fake.hold_begin = asyncio.Event()
    await w.start()
    try:
        await answered(w)
        await until(lambda: "speech" in w.order)
        assert w.service.get_state()["sound"] is None
        gate.set()
        await until(lambda: w.service.get_state()["sound"] == "free")
        assert fake.ended == []
        w.player.finish()
        await w.clock.advance(20)
        await until(lambda: fake.ended == ["i1"])
    finally:
        World.started.remove(w)
        await w.service.stop()
    assert fake.ended == ["i1"]


@pytest.mark.parametrize("late", [False, True])
async def test_an_unclear_error_in_the_service_is_reconciled_when_the_exchange_is_over(
    fake, bus, sound, late
):
    """Also one that comes after `Begin` was given up on, as D-Bus's own does after a while."""
    from tests.fakes import World

    w = World(sound=True)
    w.service.sound = sound
    fake.fail_begun = ErrorType.NO_REPLY.value
    gate = fake.hold_begin = asyncio.Event() if late else None
    await w.start()
    try:
        await until(lambda: fake.lists == 1)  # the one at the start
        await w.execute("activate", source="remote")
        await until(lambda: "duck" in w.order)
        if gate is not None:
            assert sound._tasks  # still on its way
            gate.set()
        await until(lambda: not sound._tasks)
        await asyncio.sleep(0.1)
        assert w.service.get_state()["sound"] is None
        assert (fake.lists, fake.ended) == (1, [])
        await w.execute("cancel")
        await until(lambda: fake.ended == ["i1"])
        assert fake.lists == 2 and len(fake.begun) == 1
    finally:
        World.started.remove(w)
        await w.service.stop()
    assert fake.ended == ["i1"]


async def test_a_late_reply_does_not_end_the_next_hold(fake, sound):
    gate = fake.hold_begin = asyncio.Event()
    assert await sound.take(REASON) is None
    fake.hold_begin = None
    hold = await sound.take(REASON)
    assert hold is not None and hold.interruption_id == "i2"
    gate.set()
    await until(lambda: fake.ended == ["i1"])
    assert set(fake.active) == {"i2"}


async def test_reconcile_ends_what_is_ours_and_not_held(fake, sound):
    fake.active.update({"old": ("assist", REASON), "kept": ("assist", REASON), "cast": ("cast", "cast")})
    await sound.reconcile({"kept"})
    assert fake.ended == ["old"]
    assert set(fake.active) == {"kept", "cast"}


@pytest.mark.parametrize(
    "listing", ["not json", "{}", '[3, {"owner": "assist"}, {"owner": "assist", "id": 5}]']
)
async def test_a_list_of_another_shape_ends_nothing(fake, sound, listing):
    fake.listing = listing
    await sound.reconcile(set())
    assert fake.ended == []


async def test_bridge_absent_returns_none_quickly(bus, caplog):
    sound = Interruptions(bus)
    started = time.monotonic()
    with caplog.at_level(logging.INFO, logger=adapter.log.name):
        assert await sound.take(REASON) is None
        await sound.reconcile(set())
        await sound.release(Hold("i1", options=True, output="free", players=()))
    assert time.monotonic() - started < 1
    assert caplog.records == []  # most televisions without a bridge: nothing to say every turn


async def test_the_bridge_is_never_started(bus):
    """Every call says so: a bus that could start the bridge must not."""
    from dbus_fast import MessageFlag

    sent: list[Message] = []

    class Watched:
        async def call(self, message):
            sent.append(message)
            return await bus.call(message)

    sound = Interruptions(Watched())  # type: ignore[arg-type]
    assert await sound.take(REASON) is None
    await sound.reconcile(set())
    assert [message.member for message in sent] == ["Begin", "List"]
    assert all(message.flags & MessageFlag.NO_AUTOSTART for message in sent)


async def test_a_bridge_without_interruptions_holds_nothing(bus, sound):
    bridge = await FakeBridge().start()
    try:
        assert await sound.take(REASON) is None
    finally:
        bridge.stop()


@pytest.mark.parametrize(
    "answer",
    ["not json", "[]", "{}", '{"interruption_id": ""}', '{"interruption_id": 5, "players": []}'],
)
async def test_an_answer_without_an_id_is_left_to_reconcile(fake, sound, answer):
    fake.answer = answer
    assert await sound.take(REASON) is None
    assert fake.lists == 0 and sound.unclear
    await sound.reconcile(set())
    await until(lambda: fake.ended == ["i1"])


@pytest.mark.parametrize("players", [None, "x", [3]])
async def test_players_of_another_shape_are_not_known_to_be_free(fake, sound, players):
    fake.answer = json.dumps({"interruption_id": "i1", "players": players})
    assert await sound.take(REASON) == Hold("i1", options=True, output="unknown", players=())


async def test_bridge_restart_forgets_the_hold(bus, sound):
    first = await FakeBridge(interruptions=FakeInterruptions()).start()
    hold = await sound.take(REASON)
    assert hold is not None
    first.stop()
    again = await FakeBridge(interruptions=FakeInterruptions()).start()
    try:
        await sound.release(hold)
        assert again.interruptions.ended == ["i1"]  # unknown there: does nothing
        assert await sound.take(REASON) is not None
    finally:
        again.stop()


async def test_a_hold_of_a_bridge_that_went_is_not_ended_at_the_next_one(bus, sound):
    """Its id may be another interruption's there."""
    await sound.watch()
    first = await FakeBridge(interruptions=FakeInterruptions()).start()
    try:
        await until(lambda: sound._present is True)
        hold = await sound.take(REASON)
        assert hold is not None
    finally:
        first.stop()
    await until(lambda: not sound.present)
    again = await FakeBridge(interruptions=FakeInterruptions()).start()
    try:
        await until(lambda: sound.present)
        again.interruptions.active[hold.interruption_id] = ("cast", "cast")
        await sound.release(hold)
        assert again.interruptions.ended == []
    finally:
        again.stop()


async def test_a_bridge_that_restarts_during_a_turn_leaves_nothing_held(bus, sound):
    from tests.fakes import World

    first = await FakeBridge(interruptions=FakeInterruptions()).start()
    w = World(sound=True)
    w.service.sound = sound
    await w.start()
    again = FakeBridge(interruptions=FakeInterruptions())
    try:
        try:
            await w.execute("activate", source="remote")
            await until(lambda: w.service.get_state()["sound"] == "free")
        finally:
            changes = w.publisher.changes
            first.stop()
        await until(lambda: w.service.get_state()["sound"] is None)
        assert w.publisher.changes > changes and w.state == "wake"
        await again.start()
        await until(lambda: sound.present)
        await w.execute("cancel")
        await until(lambda: "resume" in w.order)
        assert again.interruptions.ended == []
    finally:
        World.started.remove(w)
        await w.service.stop()
        if again.bus is not None:
            again.stop()


async def test_an_id_given_out_again_can_be_ended_again(sound):
    """By a bridge that restarted while the bus does not tell (`watch` failed, or was not called)."""
    for _ in range(2):
        bridge = await FakeBridge(interruptions=FakeInterruptions()).start()
        try:
            hold = await sound.take(REASON)
            assert hold is not None and hold.interruption_id == "i1"
            await sound.release(hold)
            assert bridge.interruptions.ended == ["i1"]
        finally:
            bridge.stop()


async def test_release_ends_exactly_once(fake, sound):
    hold = await sound.take(REASON)
    assert hold is not None
    await asyncio.gather(sound.release(hold), sound.release(hold))
    await sound.release(hold)
    assert fake.ended == ["i1"]


async def test_an_end_that_is_refused_is_logged_and_not_raised(fake, sound, caplog):
    hold = await sound.take(REASON)
    assert hold is not None
    fake.refuse_end = True
    with caplog.at_level(logging.WARNING, logger=adapter.log.name):
        await sound.release(hold)
    assert fake.ended == ["i1"]
    assert "End" in caplog.text


async def test_a_list_and_an_end_that_are_not_answered_are_given_up_on(bus, caplog):
    class Silent:
        async def call(self, message):
            if message.member == "Begin":
                return await bus.call(message)
            await asyncio.Event().wait()

    bridge = await FakeBridge(interruptions=FakeInterruptions()).start()
    try:
        sound = Interruptions(Silent(), plain_timeout=0.1, end_timeout=0.1)  # type: ignore[arg-type]
        hold = await sound.take(REASON)
        assert hold is not None
        await sound.reconcile(set())
        await sound.release(hold)
        assert "End: not answered" in caplog.text
    finally:
        bridge.stop()


async def test_a_broken_connection_holds_nothing_and_raises_nothing():
    class Broken:
        async def call(self, message):
            raise OSError("closed")

    sound = Interruptions(Broken())  # type: ignore[arg-type]
    assert await sound.take(REASON) is None
    await sound.reconcile(set())
