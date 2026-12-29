# Setting up Home Assistant

Plasma Assist uses a Home Assistant voice assistant ("Assist pipeline") as its brain: Home
Assistant turns speech into text, understands it, carries it out and answers, optionally aloud.
The television only captures audio, shows what happens and plays the answer.

## 1. A voice assistant in Home Assistant

In Home Assistant, **Settings → Voice assistants**:

1. Use the preferred assistant or add one. It needs a **speech-to-text** engine (for example
   Whisper through the Wyoming integration, or Home Assistant Cloud) and a **conversation agent**
   (the built-in one is enough for controlling devices).
2. For spoken answers, choose a **text-to-speech** engine (for example Piper). Without one, set
   `tts` to `false` in the [settings](settings.md); answers are then shown only.
3. For the `home_assistant` wake word mode only: choose a **wake word engine** (for example
   openWakeWord through Wyoming). The `local` mode does not need one.

To use an assistant other than the preferred one, put its id in the `pipeline` setting.

Expose the devices you want to control: **Settings → Voice assistants → Expose**.

## 2. An access token

In Home Assistant, open your **profile → Security → Long-lived access tokens → Create token**.
The assistant can do whatever that user can do: a separate, non-administrator user for the
television is a good idea.

## 3. Connect the television

```sh
plasma-assist setup
```

It asks for the address (for example `https://homeassistant.local:8123`) and the token (the
prompt does not show what you type), logs in once to check them, and saves them. `--url` gives the
address on the command line; the token is read from standard input when that is not a terminal:

```sh
plasma-assist setup --url https://homeassistant.local:8123 < token.txt
```

A token that Home Assistant rejects is tried once, then not again until you run setup: Home
Assistant counts failed logins and may block the television's address otherwise.

`http://` addresses work only inside your home network; see [privacy.md](privacy.md).

## 4. Check

```sh
plasma-assist state      # "home_assistant": {"configured": true, "connected": true}
plasma-assist activate   # the overlay appears; say "turn on the kitchen light"
```

## 5. Check that the answer is spoken

The answer is fetched from Home Assistant (`tts-end`, a path under `/api/tts_proxy/`), written to
a private file and played with `pw-play` on PipeWire's default output, with the media role
`Assistant` and the node name `plasma-assist-speech`. The assistant never turns its own stream
down: ducking skips every node whose name starts with `plasma-assist`.

Tests cannot hear a television. After an update, and whenever an answer shows but is not heard,
check on the television itself:

1. Ask something with a long answer ("what's the weather") and listen: the whole answer is
   spoken, not only its first word. Home Assistant streams the audio in pieces; up to 0.8.4 only
   the first piece was fetched, which plays as a click or as nothing.
2. While it speaks, `pw-dump | grep -c plasma-assist-speech` prints 1 or more, and
   `wpctl status` shows the stream under the output you expect (the television's speakers or the
   receiver, not a headset left paired).
3. If the overlay shows "Couldn't play the answer", the text stays to be read and the reason is
   in the log: `journalctl --user -u plasma-assist.service -g "could not be played"`.
   `exit code 1` from `pw-play` means it could not decode the file or reach an output.
4. Press the button while it speaks, then let the next turn end. Afterwards the volume of what
   was playing is what it was before the first press (`wpctl get-volume <id>` of that stream),
   and the answer that was cut off is not heard again.
5. Your own mute and volume are not touched: mute the output, ask again, and it stays muted.

## Speaking or typing from a phone

Nothing more to set up in Home Assistant: a phone paired with Couchloom Cast uses the same
connection, pipeline and television device as the remote's button. A spoken request is an ordinary
pipeline run; a typed one is a run that starts at the conversation agent (`start_stage: intent`), so it
works without speech to text. **Settings → Voice assistants → Assist → debug** shows both.

What the assistant can do is decided by Home Assistant: the entities you expose, and the agent of the
pipeline. The built-in agent pauses or skips only a player that plays. So a phone's turn does not pause
the players, it only turns them down; a turn at the television does pause them, and there "pause" and
"next" usually do not match with the built-in agent.

## Voice timers

Home Assistant sets a timer by voice only for a device that can take one: "set a timer for five
minutes" is otherwise answered "Sorry, timers are not supported on this device". The Bigscreen
Bridge integration (ha-bigscreen-bridge, the release with voice timers) makes the television's
device in Home Assistant such a device, and announces a finished timer on the television through
Glance. Nothing to set up in the assistant:

- On every connection to Home Assistant, the assistant asks the integration for the television's
  timers (`bigscreen_bridge/timers/subscribe`, with the bridge's device id when the bridge is
  running, so that the right television is meant when there are several). The answer gives the
  television's device id in Home Assistant, which then goes with every pipeline run
  (`device_id`), and every change of its timers.
- A Home Assistant without the integration, or one that does not find the television, answers
  with an error: the assistant runs exactly as before, without `device_id` and without timers,
  and asks again only the next time it connects. The log says
  `No voice timers on this Home Assistant (<code>)`.
- When the timer is set in the turn, the answer offers the countdown (Glance's `timer`); see the
  README, "Cards".

**With the device id, the television's area becomes the default area.** Home Assistant treats a
pipeline run with a `device_id` as coming from that device, as it does for every voice satellite:
a command that names no area ("turn on the lights") is carried out in the area of the
television's device (`conversation/default_agent.py`). Put the television's device in the room
it is in (**Settings → Devices → the television → area**), or name the area in such commands.
Before the integration answered, the same command went to every light the user may control.

The device id is not a secret; it is not shown in `plasma-assist state` and not logged.

## What it is not

Plasma Assist is not an Assist satellite: Home Assistant shows no `assist_satellite` entity for
the television, and cannot start a conversation on it or make it announce something.
