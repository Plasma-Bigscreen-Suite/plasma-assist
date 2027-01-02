# Settings

The settings are in `~/.config/plasma-assist/settings.json`, a JSON object. Every setting has a
default, so the file may be missing or hold only the settings you change:

```json
{"wake_word_enabled": true, "text_scale": 1.25}
```

A value of the wrong type or out of range is not an error: the assistant uses the default for
that setting and writes one warning to its log (`journalctl --user -u plasma-assist`). An unknown
name is ignored the same way. Restart the assistant after changing the file:

```sh
systemctl --user restart plasma-assist
```

`plasma-assist wake-word on|off` and `plasma-assist mute|unmute` change the file themselves; no
restart is needed for those. Neither is it for the settings window below.

## The settings window

**Assist Settings** in the application launcher, `plasma-assist settings`, or
`OpenSettings()` on `org.bigscreen.Assist.Local` opens it. The assistant starts it, so there is
only one: opening it again brings the open one to the front. It does not open while the session
is locked, and closes when the session locks or the assistant stops. `plasma-assist setup` still
works in a terminal.

It is made for the remote and needs six keys:

| Key | Sections | Rows | A list or a question | Typing |
| --- | --- | --- | --- | --- |
| Up, Down | the section | the row | the item | |
| Left, Right | | change the value (held: faster) | | |
| OK | open the section | switch, or open all values (the first is the default), or start | choose | on the field: the on-screen keyboard (save once typed); on a button: press it |
| Back | close the window | back to the sections | cancel | close the on-screen keyboard, then cancel |

### The text entry

The address, the access token and colours of your own are typed into a text field with buttons
under it: **Save** and **Cancel**, and for colours also **Clear** (an empty field, saved, puts the
default colours back).

- The field has the focus when the entry opens, and the on-screen keyboard stays closed: a keyboard
  plugged into the television types straight into the field.
- OK on the field opens the on-screen keyboard; Back closes it again and stays in the entry. While
  it is open, the field, its buttons, the message line and the hint bar move above it.
- Down (or Tab) goes to the buttons, Left and Right move between them, Up returns to the field. OK
  on Save saves; a text that is refused ("Nothing was typed") is explained on the message line
  and the entry stays open. Clear empties the field and returns to it; nothing is saved until
  Save. Cancel, or Back, leaves without saving.
- On the field, Left and Right move the caret and Backspace deletes; they never leave the field.
- Enter (on a keyboard or on the on-screen keyboard) saves once the text has changed since the
  field got the focus (or since the last refusal or Clear); on an unchanged text it opens or
  closes the on-screen keyboard, like OK. A remote's OK arrives as Enter or as Select, so the same
  button opens the keyboard on a fresh field and saves what was typed. Escape closes the on-screen
  keyboard first, then leaves.
- While the on-screen keyboard is open, a remote's arrows and OK move and press its keys; its own
  Enter saves.
- The token field shows dots, starts empty, and the token is never shown, logged or put back.

On top the status: version, whether the assistant and the bridge run, Home Assistant and the
microphone. At the bottom a line says what the keys do on the focused row and its default.
Nothing is cut short at any edge margin: long text wraps and its row grows, a wide value goes
under its row's text, the focused item is always whole on the screen, and the sections scroll
with the focus when a large margin leaves too little room for all six. The preview of the look
gives way when it would leave the rows too little room.

| Section | Rows |
| --- | --- |
| Home Assistant | Address, Access token (typed, never shown), Test connection, Voice assistant (`pipeline`), Speak answers (`tts`), Forget Home Assistant |
| Wake word | Wake word (off, on this TV, Home Assistant: `wake_word_enabled` and `wake_word_mode`), Phrase (`wake_word_model`), Sound before the wake word (`wake_word_lead_ms`), Sound kept while waiting (`preroll_ms`) |
| Microphone | Mute the microphone (`muted`), Device (`microphone`), Test microphone (hold OK), Try it now |
| Listening | Assistant button (what pressing and holding the remote's button do), Wait for speech (`listen_timeout`), Longest hold (`max_hold`), Wait for the answer (`response_timeout`), Follow-up time (`conversation_window`), Turn other sound down (`ducking`), Turned down to (`ducking_level`), Pause what is playing (`pause_playback`), Answering a question (`follow_up`), Time to answer (`reply_window`) |
| Look | Colours (`colors`: a palette, or typed), Glow strength (`intensity`), Text size (`text_scale`), Motion (`motion`), Edge margin (`overscan`), Live captions (`captions`), with a preview |
| Updates and reset | The release that could not be installed, when there is one (below), Installed version, Waiting to be installed (and why), Last check (when, and what came of it), Automatic updates (the nightly timer, through systemd or the suite), Update now, Reset all settings |

A change is checked like the file (the same rules), saved and applied at once: the overlay starts
again with a new look, the microphone or the wake word restarts with a new device, phrase or
voice assistant. A refused change says why and shows what is really set.

- **Credentials.** The address and the token are saved only after Home Assistant accepted them
  ("Test connection" logs in without saving). The saved token is only ever sent to the saved
  address. Plain `http://` gets the same checks and warning as in setup.
- **Test microphone** shows how loud the microphone hears you while OK is held; nothing is
  recorded or sent, and the microphone closes 2 s after the window stops asking.
- **A release that could not be installed** is told with a warning symbol, on "Updates and reset" in
  the list of sections and on a row above the others: which release, why, and what to do. The
  installed version keeps working. It goes away when an update succeeds or that release is installed
  by hand. The window only shows what the updater wrote down (`problem` in `state/update.json`, the
  same words as in the updater's output) and changes nothing by itself. A release page that could not
  be reached is no warning; "Last check" says it. The reasons:

  | "Update to X was not installed: …" | `kind` |
  | --- | --- |
  | its on-screen program cannot run on this TV | `programs` |
  | its on-screen program could not be built on this TV | `build` |
  | it is not made for this TV's system | `no-build` |
  | it could not be downloaded | `download` |
  | what was downloaded is not what was released | `verification` |
  | its installer failed | `install` |
  | the assistant could not be restarted with it | `services` |
  | it did not work here, so the version before is back | `unhealthy` |
- **Forget Home Assistant** and **Reset all settings** ask first, with Cancel selected. Reset
  all puts every setting back to its default except `muted`: a muted microphone stays muted.
- `plasma-assist-settings --screenshot FOLDER` renders every page at 1920x1080 with made-up
  values, without a display, and exits.

A unit test compares this table with the code and fails when they differ.

<!-- settings table -->
| Setting | Default | Allowed values | What it does |
| --- | --- | --- | --- |
| `colors` | `["#3d7bff", "#8f5bff", "#ff5fa2", "#35d0ba"]` | a list of 2 to 6 colours such as #3d7bff | The colours of the glow along the screen edges. |
| `intensity` | `0.8` | a number from 0 to 1 | How strong the glow is. |
| `text_scale` | `1.0` | a number from 0.5 to 2 | The size of the captions, the question and the answer, times the size for the screen. |
| `motion` | `"full"` | one of: full, reduced, none | `reduced` halves the animations, stops the drifting colours, and the answer panel fades in and out instead of sliding from the right edge; `none` switches without animation. |
| `overscan` | `0.05` | a number from 0 to 0.15 | The part of the screen height kept clear at the edges, for televisions that crop the picture; the answer panel sits inside it at the right edge, and gets narrower rather than reach into the middle third of the screen. |
| `captions` | `true` | true or false | Show what you say while you say it, when live captions are installed (`plasma-assist setup --captions`). |
| `listen_timeout` | `15.0` | a number from 3 to 60 | Seconds to wait for you to start and finish speaking. |
| `max_hold` | `30.0` | a number from 5 to 60 | Seconds a turn listens while the remote's assistant button is held (push-to-talk); held longer, what was heard is sent and answered as if the button had been let go. |
| `response_timeout` | `30.0` | a number from 5 to 120 | Seconds to wait for each step of Home Assistant's answer. |
| `conversation_window` | `300.0` | a number from 0 to 900 | Seconds after an answer during which the next question continues the same conversation; 0 starts a new one every time. |
| `follow_up` | `"auto"` | one of: press, auto | When Home Assistant asks a question back (`continue_conversation` in its answer; never guessed from the words). `auto`: once the question has been spoken to its end the microphone opens once more, for at most 15 seconds, in the same conversation; it closes when you stop speaking, and if nobody speaks the exchange ends. It opens only in an exchange started at the television (button, wake word, command line), and never when the question could not be played, the microphone is muted or the turn was stopped. `press` ends the turn once the answer has been spoken and shows "Tap to answer · Back to dismiss"; the next press of the assistant button answers, in the same conversation, and `cancel` (the remote's Back button, see the README) dismisses the question and ends the conversation. A settings file that says `press` keeps it. |
| `reply_window` | `30.0` | a number from 5 to 300 | Seconds the answer prompt stays on screen after a question asked back (`follow_up` `press`); never longer than `conversation_window`. A later press within the conversation window still answers. |
| `pipeline` | `null` | text of 1 to 128 characters, or null | The id of the Home Assistant voice assistant (pipeline) to use; null uses the preferred one. |
| `tts` | `true` | true or false | Speak the answer. Off: the answer is only shown. |
| `microphone` | `null` | text of 1 to 256 characters, or null | The PipeWire node name of the microphone; null uses the default input. |
| `muted` | `false` | true or false | The microphone is closed: nothing is captured, not even for the wake word. |
| `preroll_ms` | `1500` | a whole number from 200 to 5000 | How much audio the local wake word detector keeps while it listens, in milliseconds. |
| `wake_word_enabled` | `false` | true or false | Listen for a wake word. Off: the assistant listens only after a button, a link or `plasma-assist activate`. |
| `wake_word_mode` | `"local"` | one of: local, home_assistant | Where the wake word is detected; see [privacy.md](privacy.md). |
| `wake_word_model` | `"okay_nabu"` | one of: okay_nabu, hey_jarvis, hey_mycroft, alexa | The wake word for `local` mode. |
| `wake_word_lead_ms` | `200` | a whole number from 0 to 1000 | How much audio from just before the wake word is sent, so a command said in the same breath keeps its first sound. |
| `ducking` | `true` | true or false | Turn other programs' sound down while the assistant listens and speaks. |
| `ducking_level` | `0.3` | a number from 0 to 1 | The volume other programs are turned down to, as a share of their volume. |
| `pause_playback` | `true` | true or false | Pause what is playing (media players that take part in MPRIS, such as a film, music or a video in the browser) while the assistant listens and answers, and play it again once the answer has been spoken. With the bridge on the session bus, it is asked first: it pauses the players it knows and has those that can close the sound output, so the answer can be heard, and plays them again afterwards. A player you start again, stop, close or give another track meanwhile is left as you left it. Off: the bridge is not asked for the sound output either, so the answer may not be heard while a film sends its sound to the receiver untouched (passthrough, such as Dolby Atmos). A question asked back keeps them paused until the exchange is over. |
<!-- end of settings table -->
