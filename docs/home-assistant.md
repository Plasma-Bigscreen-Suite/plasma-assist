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

## What it is not

Plasma Assist is not an Assist satellite: Home Assistant shows no `assist_satellite` entity for
the television, and cannot start a conversation on it or make it announce something.
