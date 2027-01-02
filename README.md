# Couchloom Assist

> **Independent project:** Couchloom Assist is part of the [Couchloom](https://github.com/Plasma-Bigscreen-Suite), an unofficial, independent project for Linux television setups. It is not affiliated with or endorsed by KDE. Existing repository, release, package, command and service identifiers remain unchanged during the naming transition.

A voice assistant for KDE Plasma Bigscreen, backed by Home Assistant Assist. Press a button (or
say the wake word), speak, and Home Assistant carries it out and answers. A glow along the screen
edges shows that the television listens; a compact panel at the right edge, clear of the middle
of the picture, shows what you say while you say it, then your question above the answer, which
is also spoken. An answer with more to show (a forecast) opens in full on Glance.

Part of the [Couchloom](https://github.com/Plasma-Bigscreen-Suite/plasma-bigscreen-suite).
It implements `org.bigscreen.Assist` as described in that repository's `docs/contracts.md`.

- [Setting up Home Assistant](docs/home-assistant.md)
- [What leaves the television](docs/privacy.md): the wake word modes and the security model
- [Settings](docs/settings.md)

## Install

For the current user, without root:

```sh
curl -fsSL https://github.com/Plasma-Bigscreen-Suite/plasma-assist/releases/latest/download/get.sh | sh
plasma-assist setup
```

`get.sh` downloads the latest release, checks every file against the release's `SHA256SUMS`, and
runs its installer. That puts each release in `~/.local/share/plasma-assist/releases/`, starts
the assistant as a user service (`plasma-assist.service`) of systemd, or without systemd through the
[suite](https://github.com/Plasma-Bigscreen-Suite/plasma-bigscreen-suite), and registers the
`plasma-assist://` links. Needs Python 3.12 or newer, PipeWire and, for the overlay, Qt 6 with LayerShellQt (as in
Plasma 6).

**The overlay and the settings window** are compiled, and the release's are for 64-bit Intel and AMD.
Before one of them is started, the installer reads the files and compares them with the system: the
processor, the C library and its version, and the libraries and versions they need. A program for
another system is never started. Where the release's do not fit, they are built on the television from
the release's source, which `get.sh` checked like the rest. That needs cmake, a C++ compiler and the
development packages of Qt, its shader tools and LayerShellQt; when they are missing, the installer says
what does not fit and prints the line that installs them, for a person to run as root. Without the shader
tools none is built, as it would look simpler than the release's. The assistant then works by voice
without visuals, until the packages are there and the line above is run again. The service compares the
files too before it starts the overlay. When there is none, `plasma-assist state` says why (`overlay` in
`unavailable`), and so does the settings window, under **Updates and reset**.

Each release brings a Python environment of its own with the exact libraries it was tested with, on
Python 3.12 and 3.15, checked by hash and never compiled on the television.
The installer switches to a release only if this Python loads it. Where the library of the wake word
or of live captions has no build (there is none for musl) or does not load, it says so and the rest
works; `plasma-assist state` shows the feature as off, with the reason in `unavailable`. When the library
of one you use could not be fetched, nothing is switched and the next update tries again. Running the
line above again fetches what is missing. On a system without a build of the libraries (they exist for
64-bit Intel, AMD, ARM and RISC-V) the installed release stays, and the updater says so. After a system update that replaces Python, run the line above again: it makes
the environment anew and keeps your settings.

Options go after `sh -s --`: `--no-auto-update`, `--no-start`. Remove it again with
`sh ~/.local/share/plasma-assist/current/share/plasma-assist/packaging/uninstall.sh`; your
settings and credentials in `~/.config/plasma-assist` are kept. If stopping an installed service
or timer fails, the uninstaller keeps the installed files and reports the failed unit. Correct
the user-service error and run the same uninstall command again.

**Without systemd** the suite's command runs the service and the nightly update, with what the system has
(dinit, runit or the desktop's autostart); install the suite first. Where the commands here say
`systemctl --user`, use `bigscreen-suite service`, such as `bigscreen-suite service restart
plasma-assist.service`. With neither, the installer says that it installed the assistant without its
services, and how to start it by hand. An installation that systemd runs stays with systemd.

**Updates.** The updater looks for a newer release, downloads it, checks it against the release's
checksums and stages it beside the running one. It switches to it only while the assistant is
idle, then checks that the new version answers; when it does not, it switches back and never tries
that version again. It never installs an older version.

Where the release's overlay does not fit, the update builds it, also at night: at the lowest priority,
on half of the processors (four at most) and for two hours at most. An update never takes a working
overlay away, and one that runs at that moment counts as working, whatever its file looks like. When the
new one cannot be had (no compiler, or the build fails), the installed release stays as it is, and the
reason, with the line that installs what is missing, is in the updater's output and in the settings
window. At night that is not a failure: it is tried once. When tools or packages were missing, the release
is not even downloaded again until something was installed; a build that failed is not repeated either.
**Update now**, an installation by hand or a newer release tries again.

The release before stays in `releases/`; to
go back to it by hand and keep the newer one from being installed again (here from 2.0.1 to 2.0.0):

```sh
cd ~/.local/share/plasma-assist
mkdir -p state && echo v2.0.1 >> state/bad-versions
sh current/share/plasma-assist/packaging/activate.sh "$PWD/releases/2.0.0"
systemctl --user restart plasma-assist.service
```

The script of the newer release also looks at the programs of the one it goes back to, as the installer
does: when they do not fit this system, it says so and moves them from `bin` to `bin.unfit`, where nothing
starts them. Every installation and update does that with the releases it keeps.

The updater runs:

- every night between 04:40 and 05:10 (a night missed while the television was off or asleep is
  made up when it is next on);
- 2 minutes after every start of the session (the computer starting, or a login), up to 30
  minutes later at random;
- when the computer wakes from suspend (the television's power button suspends it): the service
  hears logind's `PrepareForSleep(false)` and starts `plasma-assist-update.service`;
- when the assistant is idle again after it was busy, while a release staged earlier still waits
  to be switched to (at most once every 10 minutes);
- when you choose **Update now** in the settings window.

A release that was staged but could not be switched to (the assistant was busy, or the switch
failed) is remembered in `~/.local/share/plasma-assist/state/update.json` with the reason, and the
next run switches to it, even when the release page cannot be reached. The settings window's
**Updates and reset** section shows the installed version, the release that waits and why, and
when the last check was and what came of it. A release that was found and could not be installed is
shown there with a warning symbol, the reason and what to do, until an update succeeds. Turn automatic updates off with the **Automatic
updates** switch there, with `--no-auto-update` when installing, or with
`systemctl --user disable --now plasma-assist-update.timer`: then only **Update now** updates.
Installing again leaves them off.

## Use

```sh
plasma-assist activate          # listen now (what a remote button does)
plasma-assist cancel            # stop listening or speaking
plasma-assist back              # what Back does: close the card, else take the assistant off the screen
plasma-assist expand            # open the answer's card (a forecast, a timer) on Glance
plasma-assist toggle            # what a press of the button does: listen, send, answer or stop
plasma-assist mute | unmute     # close or open the microphone
plasma-assist wake-word on [--mode local|home_assistant] | off
plasma-assist state             # everything, as JSON
plasma-assist settings          # the settings window, for the remote
```

**Settings window.** *Assist Settings* in the launcher (or `plasma-assist settings`) shows the
status and every setting, the Home Assistant address and token included, and works with the
six keys of a remote; see [settings.md](docs/settings.md#the-settings-window).

Links do the same from anywhere that opens URLs: `plasma-assist://activate`, `://cancel`,
`://mute`, `://unmute`, `://wake-word/on`, `://wake-word/off`.

**Wake word.** Off by default: the assistant listens only when asked. `local` detects the wake
word ("Okay Nabu" by default) on the television and sends nothing before it; `home_assistant`
sends all audio to Home Assistant continuously and shows a microphone dot while it does. Details
in [privacy.md](docs/privacy.md).

**What is playing** pauses while the assistant listens and answers (`pause_playback`, on by
default): every media player that takes part in MPRIS on the session bus (Couchside's Sendspin
player, Stremio, a video in Chromium, mpv) and is playing is paused when a turn starts, and played
again once the answer has been spoken. A player you start again, stop, close or give another track
meanwhile is left as you left it (some players, Sendspin among them, report a pause as stopped: one
that said so when it was paused is played again). With
[bigscreen-bridge](https://github.com/Plasma-Bigscreen-Suite/bigscreen-bridge) on the session bus
the assistant asks it first: the bridge pauses the players it knows, has those that can (Stremio)
close the sound output, which a paused film otherwise may keep, and plays them again when the
exchange is over; the assistant pauses only the players that still play then. The answer is spoken
once the bridge has answered, or after 4.5 seconds without it, and is shown either way; the
microphone never waits. `sound` in `get_state` says what came of it while the output is held:
`free`, `busy` (a player did not close it) or `unknown`, else `null`. With `pause_playback` off the
bridge is not asked, so the voice may not be heard over a film that sends its sound to the receiver
untouched (passthrough, such as Dolby Atmos). A question asked back keeps them paused, and other
sound turned down, while "Tap to answer · Back to dismiss" shows and while you answer: they come
back once, when the exchange is over (answered without a further question, cancelled, dismissed, or
the prompt's time ran out). Sound that does not come from such a player is turned down instead
(`ducking`, to `ducking_level`), and the assistant's own voice never is. PipeWire (WirePlumber)
remembers a program's volume for its next stream, so a turned-down volume must not outlive its turn:
the stream of a player the assistant paused itself is not turned down, every stream of a turned-down
program that still has the lowered volume is put back (also one it opened during the turn), and a
program that closed its turned-down stream meanwhile gets its volume back on the next one it opens,
however much later (the assistant looks for it every few seconds, for up to 30 days). What was
turned down is written to `~/.local/state/plasma-assist/ducked.json` before it is, so a crash, a
stop or a restart of the computer mid-turn is no reason to stay turned down either: the next start
of the assistant puts the volumes back (and plays the paused players again). A volume someone
changed meanwhile is left as it is. The journal has one line when other sound is turned down and one
when it is put back, with the programs' names only.

**Live captions** (optional, English only): `plasma-assist setup --captions` installs a small
speech recogniser (sherpa-onnx, about 128 MB with its model) that shows your words while you
speak. Home Assistant's own transcript replaces them when you stop.

### A Bigscreen Remote button

[Bigscreen Remote](https://github.com/Plasma-Bigscreen-Suite/bigscreen-remote) offers these as
ready-made actions in its settings app. One button can do both:

- **Press** it to start listening. Press it again while your own turn listens to send what you
  said at once, without waiting for the end of speech to be heard. Press it at any other moment
  of a turn (Home Assistant thinks, the answer is spoken or carried out, an error shows, a
  follow-up listens) to start over: the old turn stops, its voice is silenced at once, and the
  assistant listens for a new request on that same press, from a microphone opened afresh.
  Nothing of the old turn is shown, spoken or acted on afterwards, and its conversation is not
  continued. That is the `toggle` command; its result says what it did (`activate`, `send` or
  `restart`; `cancel` when no new turn could start, for example with the microphone muted).
  `cancel` always stops.
- **A question asked back** (Home Assistant wants to know more, and says so with
  `continue_conversation` in its answer): once the question has been spoken to its end the
  microphone opens once more by itself, for at most 15 seconds, in the same conversation. It
  closes when you stop speaking; if you say nothing the exchange ends. The microphone stays
  closed while Home Assistant thinks and while it speaks. One question opens one such turn: a
  further one needs a further answer from you and a further question from Home Assistant. It
  does not open when the question could not be played, the microphone is muted, the turn was
  stopped or dismissed, or the exchange was not started at the television. With `follow_up` set
  to `press` the assistant instead shows "Tap to answer · Back to dismiss" for `reply_window`
  (30 s) and the next press answers, in the same conversation; `cancel` while it waits dismisses
  the question (its result is `{"action": "dismissed"}`); see the Back button below.
- **Hold** it to talk: the assistant listens for exactly as long as the button is down, however
  long you pause, and answers when you let go. A brush shorter than 0.3 s sends nothing. A hold
  ends by itself after `max_hold` (30 s), and when the remote's program stops while the button
  is down, as if it had been let go.

Bigscreen Remote waits `hold_ms` (600 ms) to tell a press from a hold. So that the first word
of a hold is not lost, the button's `press` action sends `prepare` the moment it goes down: the
assistant opens the microphone and keeps what it hears in memory (at most 3 s, never sent unless
a turn starts); the hold's `activate` with `"mode": "hold"` then starts the turn with that sound
first, and letting go sends `finish`. A press shorter than `hold_ms` sends `toggle`, which starts
an ordinary turn with that sound first, or sends, answers or stops as above.

The microphone is open only while the assistant takes in what you say (and for the wake word, if
it is on): it closes while Home Assistant thinks and answers, and the next turn opens it again.
Some USB microphones in remotes send only silence once their stream has been open for about
15 seconds, so a turn that reused an old stream would hear nothing.

Written in the remote's config, for the assistant button (`KEY_VOICECOMMAND` on many remotes):

```toml
[buttons.voicecommand]
key = "KEY_VOICECOMMAND"

[buttons.voicecommand.default]
press = { dbus = { service = "org.bigscreen.Assist", path = "/org/bigscreen/Assist", interface = "org.bigscreen.Assist", method = "Execute", args = ['{"id": "{id}", "command": "prepare"}'] } }
tap = { dbus = { service = "org.bigscreen.Assist", path = "/org/bigscreen/Assist", interface = "org.bigscreen.Assist", method = "Execute", args = ['{"id": "{id}", "command": "toggle", "source": "remote"}'] } }
hold = { dbus = { service = "org.bigscreen.Assist", path = "/org/bigscreen/Assist", interface = "org.bigscreen.Assist", method = "Execute", args = ['{"id": "{id}", "command": "activate", "source": "remote", "mode": "hold"}'] } }
release = { dbus = { service = "org.bigscreen.Assist", path = "/org/bigscreen/Assist", interface = "org.bigscreen.Assist", method = "Execute", args = ['{"id": "{id}", "command": "finish"}'] } }
```

`press` and `release` need a Bigscreen Remote release that has them; an older one refuses the
whole file. Only a press, with `tap` alone, is the older single action:

```toml
tap = { dbus = { service = "org.bigscreen.Assist", path = "/org/bigscreen/Assist", interface = "org.bigscreen.Assist", method = "Execute", args = ['{"id": "{id}", "command": "activate", "source": "remote"}'] } }
```

### Back

The overlay never takes the keyboard: it is a layer-shell surface with an empty input region, so
the application underneath keeps the focus all along. Back reaches the assistant only as the
`back` command, which the remote sends while the assistant is on screen (its `Presented`
property is `true`: a turn, an answer still being read, a question waiting for a press, or a
card it opened). One press does one thing:

| On screen | `back` | Result |
| --- | --- | --- |
| A card the assistant opened on Glance (a forecast, a timer) | The card closes; the compact panel shows the same question and answer again, for the time it takes to read them. Nothing is asked again, nothing is spoken again; a timer keeps running | `{"action": "collapsed"}` |
| The compact panel | The turn stops, the microphone closes, the voice is silenced, the panel goes, and the conversation ends (the next press starts a new one) | `{"action": "dismissed"}` |
| Nothing of the assistant | Nothing | `{"action": "none"}` |

While a card is open it has the keyboard (Glance's `State` is `interactive`), so the physical
Back goes to Glance, which closes it; the assistant sees the card gone (Glance's `StateChanged`) and
brings the compact panel back by itself, as `back` would have. `cancel` still stops a turn and
dismisses a question waiting for a press (`{"action": "dismissed"}`), as before.

In the remote's config (Bigscreen Remote's switch **Back closes the assistant** writes exactly
this):

```toml
[state.glance]
service = "org.bigscreen.Glance"
path = "/org/bigscreen/Glance"
interface = "org.bigscreen.Glance"
property = "State"

[state.assist_presented]
service = "org.bigscreen.Assist"
path = "/org/bigscreen/Assist"
interface = "org.bigscreen.Assist"
property = "Presented"

[buttons.back]
key = "KEY_BACK"
when = [
    { state = "glance", in = ["interactive", "fullscreen"], normal = true },
    { state = "assist_presented", equals = "true", tap = { dbus = { service = "org.bigscreen.Assist", path = "/org/bigscreen/Assist", interface = "org.bigscreen.Assist", method = "Execute", args = ['{"id": "{id}", "command": "back"}'] } } },
]
```

Glance first: while a Glance card or menu has the keyboard, Back is the key as normal and Glance
closes it. Then the assistant. Otherwise Back does what it always does. An older remote config
that sends `cancel` while `AwaitingReply` is true keeps working.

### Cards

Some answers say more as a card. The assistant does not draw them: it opens them as Glance
experiences with Glance's `open` and `"presentation": "interactive"`: centred over what plays,
half the width of the screen, with the programme still visible around it, and with the keyboard
until it closes. Never fullscreen. A card is offered only when Glance is on the bus and lists the
experience in its `get_state` (`experiences`) with the `interactive` presentation. Without Glance,
the answer stays compact. A Glance that refuses the card (one from before `presentation` on
`open` answers `invalid_request`) has its refusal passed on by `expand`; the compact answer stays
on screen.

- **A forecast** (Glance's `weather`): for a weather question. Home Assistant's `intent-end`
  names the weather entity and nothing of the forecast, so the assistant asks Home Assistant for
  the entity's state (`get_states`) and its hourly forecast (`weather.get_forecasts`) on the
  connection it already has: the current conditions and the next six hours.
- **A timer** (Glance's `timer`, a large countdown): for a timer set or changed in the turn,
  "set a timer for five minutes", or "set a timer", "How long?", "five minutes" in the
  follow-up. It needs the Bigscreen Bridge integration with voice timers in Home Assistant: see
  [docs/home-assistant.md](docs/home-assistant.md), "Voice timers". A countdown the assistant
  opened follows its timer, also after later turns ("pause the timer"): it closes when the timer
  is paused, cancelled or finished (if it is the card of the answer on screen, that answer comes
  back, as after Back) and opens again with the new end when time is added. Closing it never
  stops the timer. A finished timer is announced on the television by the integration, through
  Glance, not by the assistant. Timers changed outside a turn (from another device, or from an
  automation) are not shown.
- **A video** (Glance's `video`): the mechanism is there, the data is not; see "Limits".

While the answer on screen has a card, the panel says "Expand for more" and the
`Expandable` property is `true`. The `expand` command opens it; the panel steps aside while the
card is open (`Expanded` names the experience), and Back brings it back. The panel takes no
keys, so a remote button sends `expand`; for example the Info button, only while there is
something to expand (before Glance's own Info entries, if any):

```toml
[state.assist_expandable]
service = "org.bigscreen.Assist"
path = "/org/bigscreen/Assist"
interface = "org.bigscreen.Assist"
property = "Expandable"

[buttons.info]
key = "KEY_INFO"
when = [
    { state = "assist_expandable", equals = "true", tap = { dbus = { service = "org.bigscreen.Assist", path = "/org/bigscreen/Assist", interface = "org.bigscreen.Assist", method = "Execute", args = ['{"id": "{id}", "command": "expand"}'] } } },
]
```

A card belongs to its answer: once that turn is over, cancelled, dismissed or followed by another,
it is no longer offered, and one Glance opens too late is closed at once. A new turn leaves a card
that is already open on Glance, as Glance's own.

The remote replaces `{id}` with a new id on every press. A fixed id would not work: requests with
the same id are answered once, so every press after the first would get the first reply back and
do nothing. A remote that cannot do this can run `plasma-assist activate` as a command instead.

## Limits

- Not an Assist satellite: Home Assistant shows no `assist_satellite` entity for the television
  and cannot make it announce something.
- Live captions are English only and need the optional extra; without them the words appear when
  Home Assistant has understood them.
- In the `home_assistant` wake word mode the dot is always on screen while idle. Any overlay on
  screen takes video off the graphics card's direct path to the display, which costs some power
  and may cost smoothness in demanding video; the other modes have that cost only during a turn.
- One microphone turn at a time; a second `activate` during a turn is ignored. Holding the button
  while the assistant answers does not interrupt it: press it to start over, or press and then
  hold.
- Whether a question is asked back is Home Assistant's decision (`continue_conversation`). The
  assistant never reads it out of the words of an answer; how Home Assistant arrives at it for a
  given conversation agent is Home Assistant's business.
- Timers need the Bigscreen Bridge integration with voice timers (ha-bigscreen-bridge) in Home
  Assistant. Without it, "set a timer for five minutes" is answered "Sorry, timers are not
  supported on this device", as before. Home Assistant's built-in sentences for a timer all name
  a duration, so "set a timer" alone is not understood by the built-in conversation agent; only
  a conversation integration that asks back ("How long?") gets there in two turns.
- No video cards: no Home Assistant answer carries a video to show.
- Push-to-talk asks Home Assistant not to end the audio at a pause with `input.no_vad`, which Home
  Assistant reads for every audio run but documents nowhere and names in its schema only for runs
  that start at the wake word. If a Home Assistant refuses it, the run is asked for again without
  it; then a long pause during a hold may end the turn early.

## Validation log

What was checked, and how.

Measured with fixtures (in CI and on the television's own Python and Qt, never with its
microphone, speakers or display):

- The service's commands, states, timing, pre-roll, wake word handling and every Home Assistant
  event, against a fake Home Assistant written from Home Assistant's source
  (`tests/fake_ha.py`), with stand-ins for the PipeWire tools that play WAV fixtures.
- Whole turns with the real service and command line as programs (`tests/integration`), with
  stand-in MPRIS media players and a fake bridge on the private session bus.
- The suite's contract checks (`bigscreen-contract check assist`), against the real service.
- The local wake word detector on recorded fixtures, and live captions with the real model once
  on the television.
- The overlay: model, appearance, views and layer-shell configuration under Qt's offscreen
  platform; the built program's self-test, demo and following of the real service. The panel's
  geometry at 1280x720 and 1920x1080 (right edge, inside the margin, the centre third clear,
  checked on the rendered pixels too), the question kept while the answer streams in, the slide
  and the fade, and that the surface asks for no keyboard. Offscreen pictures:
  [docs/screenshots](docs/screenshots).
- Back and cards: every `back` result, the card closed on Glance itself, a card for a turn that
  is over never opened, at the service level with fakes and with the real service program, the
  fake Home Assistant (a weather question with its forecast, a question asked back and answered
  in the follow-up turn) and a fake Glance on the private bus.
- Voice timers: the timer subscription with and without the bridge's id, `device_id` in every
  run once the integration answers, a Home Assistant without the integration or refusing it (runs
  as before, asked again only on the next connection), the snapshot sent again after the
  integration reloads; the countdown offered for a timer of the turn, closed when the timer is
  paused, cancelled or finished, opened again when time is added, and never offered for a turn
  that was interrupted or dismissed, at the service level, and with the real service program,
  the fake Home Assistant speaking the integration's command, a fake Glance and a fake bridge:
  the weather, a press, "set a timer", "five minutes" in the follow-up, the countdown, Back twice,
  and the timer still running.
- The installer, the updater and `get.sh` with every outside tool replaced by a stand-in.
- That a program for another processor is never started, on installation, update, rollback and start of
  the service: with a program that writes down being started, and with the real release on Fedora 45 on
  aarch64, where the kernel reports every attempt (`tests/platforms`).
- Installation, update, rollback and uninstallation on Alpine Linux (musl, busybox), with the services
  run by the suite, and without it (`tests/platforms`).
- The release build (wheel, overlay, source, checksums) on the television's toolchain.

Not yet checked on the television itself:

- A real turn with its microphone, speakers and Home Assistant. That a spoken answer is heard
  in full is checked by hand: [docs/home-assistant.md](docs/home-assistant.md), section 5. In
  tests, the answer is fetched whole from a fake Home Assistant that streams it in pieces, a
  `pw-play` that fails is reported, and an answer still downloading when the turn is interrupted
  is never played.
- Push-to-talk with the real remote and a real Home Assistant (that it honours `no_vad` for a run
  that starts at speech to text).
- How the overlay looks and that it never takes focus, under KWin on the real display; Back
  twice from an open card with the real remote; a voice timer with the real integration:
  [docs/tv-checks.md](docs/tv-checks.md).
- A press to send, to answer while the assistant speaks, and to answer a question asked back,
  with the real remote and its USB microphone (that a reopened microphone hears sound again).
- Ducking of a playing video, and pausing and playing again the real players (Sendspin,
  Stremio, Chromium, mpv) through MPRIS.
- That the voice is heard over HDMI after the real bridge had Stremio close the sound output of a
  film with Dolby Atmos.
- The installer, the nightly update and a rollback, run for real.

### Shared Qt settings controls

Settings text entry uses Qt Quick Controls Basic TextField, matching the editor migration in
Glance. Qt provides placeholder rendering and the accessible editable-text interface; the
existing settings controller still owns remote keys, validation, Save/Cancel, focus return and
on-screen-keyboard policy. The application keeps its TV focus outline, sizing and overscan.
QuickControls2 is required explicitly at configure/link time. Password masking and write-only
secret handling stay in place; accessible labels use the field title, never its secret value.
This advances audit finding LRS-12 without introducing a shared service or changing settings.
Physical remote, deployed input-method and screen-reader checks remain rollout validation.
