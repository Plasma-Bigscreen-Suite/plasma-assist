"""The settings window's side of the real service: `plasma-assist settings` starts the window once,
org.bigscreen.Assist.Local reads and changes the settings file and the credentials, against the fake
Home Assistant, with the stub window, overlay and audio tools (see conftest.py)."""

import json

from dbus_fast.aio import MessageBus

from tests.integration.conftest import TOKEN, alive

NAME = "org.bigscreen.Assist"
PATH = "/org/bigscreen/Assist"


class Window:
    """What the settings window does on the bus, from this test."""

    def __init__(self, bus: MessageBus, local) -> None:
        self.bus = bus
        self.local = local

    @classmethod
    async def connect(cls) -> "Window":
        bus = await MessageBus().connect()
        introspection = await bus.introspect(NAME, PATH)
        return cls(bus, bus.get_proxy_object(NAME, PATH, introspection).get_interface(f"{NAME}.Local"))

    async def ask(self, method: str, *arguments):
        reply = json.loads(await getattr(self.local, f"call_{method}")(*arguments))
        return reply


async def test_the_window_opens_once_and_changes_apply(harness):
    url = await harness.home_assistant()
    harness.credentials(url)
    await harness.start()
    code, _, err = await harness.command("settings")
    assert code == 0, err
    await harness.until(lambda state: len(harness.stubs("plasma-assist-settings")) == 1, what="the window")
    window = await Window.connect()
    raised = []
    window.local.on_raise(lambda: raised.append(1))
    try:
        # Asked again: raised, not a second window.
        assert (await harness.command("settings"))[0] == 0
        await harness.until(lambda state: raised == [1], what="the raise")
        assert len(harness.stubs("plasma-assist-settings")) == 1

        reply = await window.ask("get_settings")
        assert TOKEN not in json.dumps(reply)
        assert reply["result"]["home_assistant"]["address"] == url
        assert reply["result"]["home_assistant"]["token_saved"] is True

        # A change is checked, saved in the file and applied: the overlay starts with the new look.
        reply = await window.ask("configure", json.dumps({"text_scale": 1.5, "motion": "none"}))
        assert reply["ok"], reply
        saved = json.loads((harness.tmp / "config" / "plasma-assist" / "settings.json").read_text())
        assert saved["text_scale"] == 1.5 and saved["motion"] == "none"
        await harness.until(lambda state: len(harness.stubs("plasma-assist-overlay")) == 2, what="overlay")
        assert "1.5" in harness.stubs("plasma-assist-overlay")[-1]["argv"]
        refused = await window.ask("configure", json.dumps({"text_scale": 9}))
        assert refused["error"]["code"] == "invalid_request"

        reply = await window.ask("pipelines")
        assert reply["ok"] and reply["result"]["pipelines"]
        assert (await window.ask("microphones"))["ok"]

        # A wrong token is not saved; the right one is, and the service connects with it again.
        bad = await window.ask("save_credentials", url, "x" * 40)
        assert bad["error"]["message"] == "Home Assistant rejected the access token"
        assert (await window.ask("test_connection", "", ""))["ok"]
        good = await window.ask("save_credentials", url, TOKEN)
        assert good["ok"] and good["result"]["warning"].startswith("the connection")
        await harness.until(lambda state: state["home_assistant"]["connected"], what="reconnected")

        # Forgotten: the file is gone and the service is no longer set up.
        assert (await window.ask("forget_home_assistant"))["ok"]
        assert not (harness.tmp / "config" / "plasma-assist" / "credentials.json").exists()
        await harness.until(lambda state: not state["home_assistant"]["configured"], what="forgotten")
        assert (await window.ask("reset", "[]"))["result"]["settings"]["text_scale"] == 1.0
    finally:
        window.bus.disconnect()
    (started,) = harness.stubs("plasma-assist-settings")
    assert await harness.stop() == 0
    assert not alive(started["pid"])
    assert TOKEN not in harness.service_log()


async def test_a_window_that_closed_by_itself_opens_again(harness):
    harness.env["STUB_SETTINGS_EXIT"] = "1"
    await harness.start(connected=False)
    assert (await harness.command("settings"))[0] == 0
    await harness.until(lambda state: len(harness.stubs("plasma-assist-settings")) == 1, what="the window")
    await harness.until(
        lambda state: not alive(harness.stubs("plasma-assist-settings")[0]["pid"]), what="exit"
    )
    assert (await harness.command("settings"))[0] == 0
    await harness.until(lambda state: len(harness.stubs("plasma-assist-settings")) == 2, what="again")
    assert await harness.stop() == 0


async def test_why_there_is_no_overlay_is_said_by_the_state_and_to_the_window(harness):
    harness.env["PLASMA_ASSIST_OVERLAY"] = str(harness.tmp / "nowhere")
    await harness.start(connected=False)
    state = await harness.until(lambda state: state["unavailable"], what="the reason")
    assert state["unavailable"] == {"overlay": "it is not installed"}
    window = await Window.connect()
    try:
        reply = await window.ask("get_settings")
        assert reply["result"]["state"]["unavailable"] == {"overlay": "it is not installed"}
    finally:
        window.bus.disconnect()
