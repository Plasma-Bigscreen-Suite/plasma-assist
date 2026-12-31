"""The media players adapter against stand-in MPRIS players on the private session bus."""

import asyncio
import hashlib
import json
import logging
import time

import pytest
from dbus_next import Variant
from dbus_next.aio import MessageBus

from plasma_assist.adapters.mpris import MediaPlayers
from tests.fake_mpris import PREFIX, serve
from tests.helpers import until


@pytest.fixture
async def buses():
    """Connections opened by a test, closed after it (a closed one takes its names with it)."""
    opened: list[MessageBus] = []
    yield opened
    for bus in opened:
        bus.disconnect()


@pytest.fixture
async def players(buses, tmp_path):
    bus = await MessageBus().connect()
    buses.append(bus)
    return MediaPlayers(bus, record=tmp_path / "paused.json", timeout=1.0)


def warnings(caplog) -> list[str]:
    """What the adapter warned about (the stand-ins' own errors are logged by asyncio)."""
    return [r.getMessage() for r in caplog.records if r.name == "plasma_assist.adapters.mpris"]


def digest(identity: str) -> str:
    return hashlib.sha256(identity.encode()).hexdigest()


async def player(buses, suffix: str, **state):
    bus, stand_in = await serve(suffix, **state)
    buses.append(bus)
    return bus, stand_in


async def test_only_players_that_play_and_can_pause_are_paused(buses, players, tmp_path):
    film_bus, film = await player(buses, "Sendspin.tv")
    _, paused = await player(buses, "mpv", status="Paused")
    _, stopped = await player(buses, "io.github.shreyasajj.StremioTV", status="Stopped")
    _, stubborn = await player(buses, "chromium.instance42", can_pause=False)
    other = await MessageBus().connect()
    buses.append(other)
    await other.request_name("org.example.NotAPlayer")
    await players.pause()
    assert film.called == ["Pause"] and film.status == "Paused"
    assert paused.called == stopped.called == stubborn.called == []
    record = json.loads((tmp_path / "paused.json").read_text())
    assert record == [
        {
            "name": PREFIX + "Sendspin.tv",
            "owner": film_bus.unique_name,
            "status": "Paused",
            "track": digest("/track/1"),
        }
    ]
    await players.resume()
    assert film.called == ["Pause", "Play"] and film.status == "Playing"
    assert paused.called == stopped.called == stubborn.called == []
    assert not (tmp_path / "paused.json").exists()


async def test_pausing_twice_in_one_turn_pauses_once(buses, players):
    _, film = await player(buses, "Sendspin.tv")
    await players.pause()
    film.status = "Playing"  # someone started it again: it is theirs now, not paused a second time
    await players.pause()
    assert film.called == ["Pause"]


async def test_players_changed_meanwhile_are_left_alone(buses, players):
    _, restarted = await player(buses, "Sendspin.tv")
    gone_bus, gone = await player(buses, "io.github.shreyasajj.StremioTV")
    replaced_bus, replaced = await player(buses, "chromium.instance42")
    kept_bus, kept = await player(buses, "vlc")
    await players.pause()
    assert all(p.called == ["Pause"] for p in (restarted, gone, replaced, kept))
    restarted.status = "Playing"
    gone_bus.disconnect()
    replaced_bus.disconnect()
    # Another program took the name and is paused there too: not the one that was paused here.
    _, newcomer = await player(buses, "chromium.instance42", status="Paused")
    await players.resume()
    assert restarted.called == ["Pause"]
    assert newcomer.called == []
    assert kept.called == ["Pause", "Play"]
    await players.resume()  # nothing remembered any more
    assert kept.called == ["Pause", "Play"]
    assert kept_bus.unique_name != replaced_bus.unique_name


async def test_resume_plays_a_player_that_reports_stopped_for_pause(buses, players, tmp_path):
    """Music Assistant reports a paused Sendspin player as idle: Stopped, not Paused, after Pause;
    Play from there carries on."""
    _, music = await player(buses, "Sendspin.living_room", stopped_when_paused=True)
    await players.pause()
    (entry,) = json.loads((tmp_path / "paused.json").read_text())
    assert (entry["status"], entry["track"]) == ("Stopped", digest("/track/1"))
    await players.resume()
    assert music.called == ["Pause", "Play"] and music.status == "Playing"


async def test_resume_skips_a_player_stopped_after_our_pause(buses, players):
    _, film = await player(buses, "mpv")
    await players.pause()
    assert film.status == "Paused"
    film.status = "Stopped"
    await players.resume()
    assert film.called == ["Pause"]


@pytest.mark.parametrize("stopped_when_paused", [False, True])
@pytest.mark.parametrize(
    ("before", "after"),
    [
        ({"mpris:trackid": Variant("o", "/track/1")}, {"mpris:trackid": Variant("o", "/track/2")}),
        # Without an id of its own a track is known by its address, and else by its title.
        ({"xesam:url": Variant("s", "file:///a")}, {"xesam:url": Variant("s", "file:///b")}),
        ({"xesam:title": Variant("s", "A")}, {"xesam:title": Variant("s", "B")}),
        ({"xesam:title": Variant("s", "A")}, {}),
    ],
)
async def test_resume_skips_a_changed_track(buses, players, before, after, stopped_when_paused):
    _, music = await player(buses, "mpv", stopped_when_paused=stopped_when_paused)
    music.metadata = before
    await players.pause()
    music.metadata = after
    await players.resume()
    assert music.called == ["Pause"]


NO_TRACK = "/org/mpris/MediaPlayer2/TrackList/NoTrack"


@pytest.mark.parametrize(
    "metadata",
    [None, {}, {"mpris:trackid": Variant("o", NO_TRACK), "xesam:title": Variant("s", "A")}],
)
async def test_a_player_without_a_track_id_is_played_again(buses, players, metadata):
    _, music = await player(buses, "mpv")
    music.metadata = metadata
    await players.pause()
    await players.resume()
    assert music.called == ["Pause", "Play"]


async def test_the_status_is_read_once_the_pause_has_settled(buses, players, tmp_path):
    _, music = await player(buses, "Sendspin.tv", stopped_when_paused=True)
    music.pause_delay = 0.2
    await players.pause()
    assert json.loads((tmp_path / "paused.json").read_text())[0]["status"] == "Stopped"
    await players.resume()
    assert music.called == ["Pause", "Play"]


async def test_a_pause_that_does_not_settle_in_time_is_not_a_reason_to_stay_paused(buses, players, tmp_path):
    _, music = await player(buses, "Sendspin.tv")
    music.pause_delay = 0.4
    players.settle = 0.1
    await players.pause()
    assert json.loads((tmp_path / "paused.json").read_text())[0]["status"] is None
    await until(lambda: music.status == "Paused")
    await players.resume()
    assert music.called == ["Pause", "Play"]


async def test_a_player_that_closes_while_its_pause_settles_is_skipped(buses, players, caplog):
    bus, music = await player(buses, "Sendspin.tv")
    music.on_pause = lambda: asyncio.get_running_loop().call_later(0.05, bus.disconnect)
    music.pause_delay = 5
    await players.pause()
    await players.resume()
    assert music.called == ["Pause"]


async def test_what_was_playing_is_not_written_down(buses, players, tmp_path):
    _, music = await player(buses, "mpv")
    music.metadata = {"xesam:url": Variant("s", "https://example.org/film?signature=secret")}
    await players.pause()
    assert "example" not in (tmp_path / "paused.json").read_text()


async def test_players_that_hang_once_paused_do_not_hold_up_the_turn(buses, tmp_path):
    """Both are given up on together, one that answers is known all the same."""
    bus = await MessageBus().connect()
    buses.append(bus)
    first_bus, first = await player(buses, "a")
    second_bus, second = await player(buses, "b")
    _, third = await player(buses, "c")
    hanging = (first_bus.unique_name, second_bus.unique_name)

    class Hanging:
        unique_name = bus.unique_name

        async def call(self, message):
            stand_in = {hanging[0]: first, hanging[1]: second}.get(message.destination)
            if stand_in is not None and stand_in.called and message.member == "Get":
                await asyncio.Event().wait()
            return await bus.call(message)

    players = MediaPlayers(Hanging(), record=tmp_path / "paused.json", timeout=5)  # type: ignore[arg-type]
    players.settle = 0.3
    started = time.monotonic()
    await players.pause()
    assert time.monotonic() - started < 1
    entries = json.loads((tmp_path / "paused.json").read_text())
    assert [entry["status"] for entry in entries] == [None, None, "Paused"]
    players.bus = bus
    await players.resume()
    assert first.called == second.called == third.called == ["Pause", "Play"]


class Odd:
    """A connection on which every player answers for its Metadata with a number."""

    def __init__(self, bus) -> None:
        self.bus = bus
        self.unique_name = bus.unique_name

    async def call(self, message):
        from dbus_next import Message, MessageType

        reply = await self.bus.call(message)
        if message.body[-1:] != ["Metadata"]:
            return reply
        return Message(
            message_type=MessageType.METHOD_RETURN,
            reply_serial=reply.reply_serial,
            signature="v",
            body=[Variant("i", 5)],
        )


@pytest.mark.parametrize("later", [False, True])
async def test_metadata_of_another_shape_is_an_unknown_track(buses, tmp_path, later):
    """Also when it is so only by the time the player is played again."""
    bus = await MessageBus().connect()
    buses.append(bus)
    _, music = await player(buses, "mpv")
    odd = Odd(bus)
    players = MediaPlayers(bus if later else odd, record=tmp_path / "paused.json")  # type: ignore[arg-type]
    await players.pause()
    (entry,) = json.loads((tmp_path / "paused.json").read_text())
    assert (entry["status"], entry["track"]) == ("Paused", digest("/track/1") if later else None)
    players.bus = odd  # type: ignore[assignment]
    await players.resume()
    assert music.called == ["Pause", "Play"]


async def test_a_player_with_an_odd_answer_does_not_keep_the_others_playing(buses, tmp_path, caplog):
    bus = await MessageBus().connect()
    buses.append(bus)
    _, music = await player(buses, "mpv")
    players = MediaPlayers(_shaped(bus, "GetNameOwner", [], ""), record=tmp_path / "paused.json")  # type: ignore[arg-type]
    with caplog.at_level(logging.WARNING, logger="plasma_assist.adapters.mpris"):
        await players.pause()
    assert music.called == [] and len(warnings(caplog)) == 1


async def test_an_unknown_track_keeps_the_status_that_is_known(buses, tmp_path):
    bus = await MessageBus().connect()
    buses.append(bus)
    _, music = await player(buses, "mpv")
    music.metadata = None  # refused
    record = tmp_path / "paused.json"
    players = MediaPlayers(bus, record=record)
    await players.pause()
    (entry,) = json.loads(record.read_text())
    assert (entry["status"], entry["track"]) == ("Paused", None)
    music.status = "Stopped"
    await players.resume()
    assert music.called == ["Pause"]


async def test_a_track_that_is_not_answered_for_is_not_a_reason_to_stay_paused(buses, tmp_path):
    bus = await MessageBus().connect()
    buses.append(bus)
    _, music = await player(buses, "Sendspin.tv")

    class Silent:
        unique_name = bus.unique_name

        async def call(self, message):
            if message.body[-1:] == ["Metadata"]:
                await asyncio.Event().wait()
            return await bus.call(message)

    players = MediaPlayers(Silent(), record=tmp_path / "paused.json", timeout=0.2)  # type: ignore[arg-type]
    await players.pause()
    (entry,) = json.loads((tmp_path / "paused.json").read_text())
    assert (entry["status"], entry["track"]) == ("Paused", None)
    await players.resume()
    assert music.called == ["Pause", "Play"]


async def test_old_paused_file_is_still_honoured(buses, players, tmp_path):
    """Written by an earlier release, which kept no status and no track: whatever does not play is
    played again, so an update in the middle of a turn leaves no music behind."""
    entries, stand_ins = [], []
    for suffix, status in (("a", "Paused"), ("b", "Stopped"), ("c", "Playing")):
        bus, stand_in = await player(buses, suffix, status=status)
        entries.append({"name": PREFIX + suffix, "owner": bus.unique_name})
        stand_ins.append(stand_in)
    record = tmp_path / "paused.json"
    record.write_text(json.dumps(entries))
    await players.recover()
    assert [stand_in.called for stand_in in stand_ins] == [["Play"], ["Play"], []]
    assert not record.exists()


async def test_resume_skips_a_player_the_bridge_holds(buses, players, tmp_path):
    """The bridge paused it before this service looked: it is the bridge's to play again."""
    _, film = await player(buses, "io.github.shreyasajj.StremioTV", status="Paused")
    _, music = await player(buses, "mpv")
    await players.pause()
    assert len(json.loads((tmp_path / "paused.json").read_text())) == 1
    await players.resume()
    assert film.called == [] and film.status == "Paused"
    assert music.called == ["Pause", "Play"]


async def test_recover_skips_a_player_stopped_after_our_pause(buses, players, tmp_path):
    bus, film = await player(buses, "mpv", status="Stopped")
    record = tmp_path / "paused.json"
    entry = {
        "name": PREFIX + "mpv",
        "owner": bus.unique_name,
        "status": "Paused",
        "track": digest("/track/1"),
    }
    record.write_text(json.dumps([entry]))
    await players.recover()
    assert film.called == []
    assert not record.exists()


async def test_its_own_connection_is_never_paused(buses, tmp_path):
    bus, own = await serve("plasma_assist")
    buses.append(bus)
    _, film = await player(buses, "Sendspin.tv")
    players = MediaPlayers(bus, record=tmp_path / "paused.json")
    await players.pause()
    assert own.called == []
    assert film.called == ["Pause"]


async def test_failures_are_swallowed_and_warned_about_once_a_turn(buses, players, caplog):
    _, refusing = await player(buses, "mpv")
    _, hanging = await player(buses, "chromium.instance42")
    _, film = await player(buses, "Sendspin.tv")
    refusing.refuse = True
    hanging.hold = asyncio.Event()
    players.timeout = 0.2
    with caplog.at_level(logging.WARNING, logger="plasma_assist.adapters.mpris"):
        await players.pause()
    assert film.called == ["Pause"]
    assert refusing.called == hanging.called == ["Pause"]
    assert len(warnings(caplog)) == 1
    assert "was not answered" in warnings(caplog)[0] or "refused" in warnings(caplog)[0]
    # Only the player that was really paused is played again; its refusal is warned about once.
    film.refuse = True
    with caplog.at_level(logging.WARNING, logger="plasma_assist.adapters.mpris"):
        await players.resume()
    assert film.called == ["Pause", "Play"]
    assert len(warnings(caplog)) == 1  # the same turn: no second warning
    caplog.clear()
    film.refuse = False
    film.status = "Playing"
    refusing.refuse = False
    refusing.status = "Stopped"
    with caplog.at_level(logging.WARNING, logger="plasma_assist.adapters.mpris"):
        await players.pause()  # the next turn warns again when something fails
    hanging.hold.set()
    assert film.called == ["Pause", "Play", "Pause"]
    assert len(warnings(caplog)) == 1


async def test_no_bus_is_one_warning_and_no_exception(buses, tmp_path, caplog):
    bus = await MessageBus().connect()
    bus.disconnect()
    players = MediaPlayers(bus, record=tmp_path / "paused.json")
    with caplog.at_level(logging.WARNING, logger="plasma_assist.adapters.mpris"):
        await players.pause()
        await players.resume()
    assert len(warnings(caplog)) == 1
    assert not (tmp_path / "paused.json").exists()


async def test_nothing_remembered_means_no_bus_calls(tmp_path):
    class NoBus:
        unique_name = ":1.0"

        async def call(self, message):
            raise AssertionError(f"{message.member} was called")

    players = MediaPlayers(NoBus(), record=tmp_path / "paused.json")  # type: ignore[arg-type]
    await players.resume()
    await players.recover()


async def test_players_paused_by_a_service_that_died_are_played_again(buses, tmp_path):
    record = tmp_path / "plasma-assist" / "paused.json"
    film_bus, film = await player(buses, "Sendspin.tv")
    first = await MessageBus().connect()
    buses.append(first)
    await MediaPlayers(first, record=record).pause()  # this service "dies" here, before it resumes
    assert film.called == ["Pause"]
    assert record.exists()
    again = await MessageBus().connect()
    buses.append(again)
    await MediaPlayers(again, record=record).recover()
    assert film.called == ["Pause", "Play"]
    assert not record.exists()
    await MediaPlayers(again, record=record).recover()  # nothing written down: nothing to do
    assert film.called == ["Pause", "Play"]
    assert film_bus.unique_name


async def test_a_player_paused_is_written_down_before_the_next_one_is_asked(buses, tmp_path):
    """A service that dies while a slow player has not answered yet still plays again, when it
    starts, the players it had paused before that one."""
    record = tmp_path / "plasma-assist" / "paused.json"
    _, film = await player(buses, "Sendspin.tv")
    _, slow = await player(buses, "vlc")
    slow.hold = asyncio.Event()
    first = await MessageBus().connect()
    buses.append(first)
    pausing = asyncio.create_task(MediaPlayers(first, record=record, timeout=5.0).pause())
    await until(lambda: slow.called == ["Pause"])
    assert film.called == ["Pause"]
    # The service dies here: nothing after this point of pause() runs.
    pausing.cancel()
    await asyncio.gather(pausing, return_exceptions=True)
    first.disconnect()
    slow.hold.set()
    again = await MessageBus().connect()
    buses.append(again)
    await MediaPlayers(again, record=record).recover()
    assert film.called == ["Pause", "Play"]
    assert not record.exists()


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        '{"name": "x"}',
        '[{"name": "org.example.Other", "owner": ":1.5"}]',
        '[{"name": "org.mpris.MediaPlayer2.mpv", "owner": "mpv"}]',
        '[{"name": "org.mpris.MediaPlayer2.mpv"}]',
        '[{"name": "org.mpris.MediaPlayer2.mpv", "owner": ":1.5", "status": 3}]',
        '[{"name": "org.mpris.MediaPlayer2.mpv", "owner": ":1.5", "status": "Paused", "track": 3}]',
        "[3]",
    ],
)
async def test_a_damaged_record_is_ignored(buses, tmp_path, content):
    _, film = await player(buses, "Sendspin.tv", status="Paused")
    record = tmp_path / "paused.json"
    record.write_text(content)
    bus = await MessageBus().connect()
    buses.append(bus)
    await MediaPlayers(bus, record=record).recover()
    assert film.called == []


async def test_recover_in_the_same_run_resumes_what_it_paused(buses, players):
    _, film = await player(buses, "Sendspin.tv")
    await players.pause()
    await players.recover()
    assert film.called == ["Pause", "Play"]


async def test_a_player_that_closes_between_the_list_and_the_pause_is_skipped(buses, tmp_path, caplog):
    """The bus lists a name whose player closed just after: skipped, without a warning."""
    from dbus_next import Message, MessageType

    bus = await MessageBus().connect()
    buses.append(bus)
    _, film = await player(buses, "Sendspin.tv")

    class Racing:
        unique_name = bus.unique_name

        async def call(self, message):
            reply = await bus.call(message)
            if message.member != "ListNames":
                return reply
            (names,) = reply.body
            return Message(
                message_type=MessageType.METHOD_RETURN,
                reply_serial=reply.reply_serial,
                signature="as",
                body=[[*names, PREFIX + "closed"]],
            )

    with caplog.at_level(logging.WARNING, logger="plasma_assist.adapters.mpris"):
        await MediaPlayers(Racing(), record=tmp_path / "paused.json").pause()  # type: ignore[arg-type]
    assert film.called == ["Pause"]
    assert warnings(caplog) == []


async def test_nothing_playing_pauses_nothing_and_writes_nothing(buses, players, tmp_path):
    _, music = await player(buses, "mpv", status="Stopped")
    await players.pause()
    await players.resume()
    assert music.called == []
    assert not (tmp_path / "paused.json").exists()


async def test_the_processes_of_the_players_paused_are_known(buses, players):
    """So that their streams are not ducked: the stand-ins run in this process. (A bus on macOS
    does not know the process of a connection.)"""
    import os
    import sys

    _, film = await player(buses, "Sendspin.instance270")
    _, idle = await player(buses, "mpv", status="Paused")
    assert players.processes() == set()
    await players.pause()
    assert players.processes() == ({os.getpid()} if sys.platform == "linux" else set())
    await players.resume()
    assert players.processes() == set()
    assert film.called == ["Pause", "Play"] and idle.called == []


def _shaped(bus, member: str, body: list, signature: str):
    """A connection on which every `member` call is answered with `body`."""
    from dbus_next import Message, MessageType

    class Shaped:
        unique_name = bus.unique_name

        async def call(self, message):
            reply = await bus.call(message)
            if message.member != member:
                return reply
            return Message(
                message_type=MessageType.METHOD_RETURN,
                reply_serial=reply.reply_serial,
                signature=signature,
                body=body,
            )

    return Shaped()


async def test_a_process_that_is_not_known_is_left_out(buses, tmp_path, caplog):
    bus = await MessageBus().connect()
    buses.append(bus)
    _, film = await player(buses, "Sendspin.tv")
    odd = MediaPlayers(_shaped(bus, "GetConnectionUnixProcessID", ["x"], "s"), record=tmp_path / "a.json")  # type: ignore[arg-type]
    await odd.pause()
    assert film.called == ["Pause"] and odd.processes() == set()
    await odd.resume()

    class Refusing:
        unique_name = bus.unique_name

        async def call(self, message):
            if message.member == "GetConnectionUnixProcessID":
                raise OSError("refused")
            return await bus.call(message)

    with caplog.at_level(logging.WARNING, logger="plasma_assist.adapters.mpris"):
        refusing = MediaPlayers(Refusing(), record=tmp_path / "b.json")  # type: ignore[arg-type]
        await refusing.pause()
    assert film.called == ["Pause", "Play", "Pause"] and refusing.processes() == set()
    assert warnings(caplog) == []


async def test_a_resume_that_meets_an_odd_answer_still_clears_the_record(buses, tmp_path, caplog):
    bus = await MessageBus().connect()
    buses.append(bus)
    _, film = await player(buses, "Sendspin.tv")
    _, music = await player(buses, "vlc")
    record = tmp_path / "paused.json"
    players = MediaPlayers(bus, record=record)
    await players.pause()
    assert record.exists()
    # The first player answers GetNameOwner with nothing at all: skipped, with a warning.
    players.bus = _shaped(bus, "GetNameOwner", [], "")  # type: ignore[assignment]
    with caplog.at_level(logging.WARNING, logger="plasma_assist.adapters.mpris"):
        await players.resume()
    assert not record.exists()
    assert len(warnings(caplog)) == 1
    assert film.called == music.called == ["Pause"]
