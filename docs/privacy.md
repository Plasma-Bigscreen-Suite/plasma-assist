# What leaves the television

Plasma Assist sends audio, from the television's microphone or from a phone you allowed, and typed
requests to one place only: the Home Assistant server you entered with `plasma-assist setup`. It does not record to disk, and it has no cloud service of its own.
What Home Assistant does with the audio (its speech-to-text and conversation agent, local or in
a cloud) is set up in Home Assistant, not here.

## The wake word modes

| Mode | Setting | What leaves the television |
| --- | --- | --- |
| Off (default) | `wake_word_enabled: false` | Nothing, until you press the button, open a `plasma-assist://activate` link or run `plasma-assist activate`. Then one turn: audio from that moment until you stop speaking. |
| Local | `wake_word_enabled: true`, `wake_word_mode: "local"` | Nothing, until the wake word is detected on the television. Then one turn: audio from `wake_word_lead_ms` (200 ms) before the detection until you stop speaking. |
| Home Assistant | `wake_word_enabled: true`, `wake_word_mode: "home_assistant"` | Everything, continuously, while the assistant is idle: Home Assistant listens for the wake word. A small microphone dot stays in the bottom-right corner for as long as audio is being sent. |

**The remote's assistant button.** When the button goes down, the remote sends `prepare`: the
microphone opens and what it hears is kept in memory only, for at most 3 seconds, until the
remote says whether it was a press or a hold. Nothing leaves the television unless a turn then
starts; otherwise the microphone closes again (in the Off mode) and the sound is forgotten. A
press starts an ordinary turn: audio from the moment the button went down until you stop
speaking. A hold (push-to-talk) streams audio from the moment the button went down until you
let go of it, and only once it has been held for 0.3 s: a brush sends nothing. A hold never
streams longer than `max_hold` (30 s), and stops when the remote's program goes away.

In local mode the microphone is open while the assistant is idle, and the last `preroll_ms`
(1.5 s) of audio is kept in memory only, so the detector can look back. It is overwritten all the
time and never written anywhere. The detector is a small model that runs on the television
(microWakeWord, the `wakeword` extra, installed by default).

In every mode:

- `plasma-assist mute` (or the `muted` setting) closes the microphone: no capture process runs,
  not even for the wake word, until `plasma-assist unmute`.
- While the screen is locked the assistant does not listen: a running turn is cancelled, and
  `activate` is refused with `locked`.
- The assistant's own voice cannot wake it: the detector is not fed while it speaks, nor for a
  short moment after.
- The overlay shows whenever a turn is in progress. In Home Assistant mode the dot shows the
  rest of the time.

## A phone as the microphone

With Couchloom Cast on the television, a paired phone can speak or type to the assistant. That is
off for every phone until you allow it, for that phone, on the television (Couchloom Cast → Phones).

- **The way of the audio.** The phone sends it to Couchloom Cast on the television, which checks the
  phone and passes it to the assistant over a private socket. The assistant keeps at most 5 seconds
  of it in memory while Home Assistant starts, and sends it to Home Assistant over the connection it
  has anyway. Typed text goes the same way. Nothing of it is written to disk.
- **What comes back** (what was heard, and the answer as text) goes only to Couchloom Cast, for the
  phone that asked.
- **Who may ask.** The assistant takes such a turn only from the program that owns
  `org.bigscreen.Cast` on your session bus at that moment, which it asks the bus each time. It still
  opens no network port.
- **On the screen** a turn shows as any other, with the phone's name. A phone can also ask silently: the
  assistant then shows and says nothing on the television, and what was asked still happens.
- **The television's microphone** is not used for a phone's turn, and is not listened to while one runs.
  `plasma-assist mute` is about the television's microphone only: it does not stop a phone. Locking
  the screen does, and so do Back, `cancel` and the assistant button.
- **The log** has one line per turn: its id, whether it was audio or text, where the answer went, how
  long it took, how many bytes, and how it ended. Never what was said, typed or answered.
- **Conversations** stay apart: a phone never continues the television's, nor the other way round.

Live captions (`plasma-assist setup --captions`) run a speech recogniser on the television; the
audio they read is the same audio that goes to Home Assistant, sent once. For a phone's turn the
phone sees them too.

## Security model

- **Credentials.** The Home Assistant address and a long-lived access token are in
  `~/.config/plasma-assist/credentials.json`, readable by you only (file mode 0600 in a 0700
  folder), written in one step. The service refuses to start when either is readable by others
  (exit status 78; it is not restarted). The token is entered at a prompt that does not echo it,
  on standard input or in the settings window, never on the command line. It is never written
  to the log and never returned by `plasma-assist state`.
- **Plain HTTP.** `https://` is used as given, with certificate checks always on. `http://` is
  accepted only when every address the name resolves to is on your own network (loopback,
  private, link-local or carrier-grade NAT ranges); this is checked again on every connection,
  so a name that later resolves to a public address is refused. Setup warns that the token
  travels unencrypted on your network.
- **Nothing runs on request.** The assistant never runs a command for Home Assistant or for a
  request on the bus: the only programs it starts are the fixed PipeWire tools (`pw-record`,
  `pw-play`, `wpctl`, `pw-dump`), its overlay and its settings window. Home Assistant carries out
  what you ask.
- **No root, no listener.** Nothing is installed or run as root. The assistant opens no network
  port; it only connects out to Home Assistant. Other programs talk to it over your session bus
  (`org.bigscreen.Assist`).
- **The input interface.** `org.bigscreen.Assist.Input` takes a turn from Couchloom Cast with a socket
  passed over the session bus. The request is checked strictly, the caller must own
  `org.bigscreen.Cast`, one turn runs at a time, and what waits in memory is bounded.
- **The settings interface.** `org.bigscreen.Assist.Local`, on the same session bus, is what the
  settings window uses: it reads and changes the settings with the same checks as the file, and
  saves the address and token only after Home Assistant accepted them. Any program of yours can
  call it, as it can read your files; no method ever returns the token, and the saved token is
  only sent to the saved address. It refuses to open the window while the session is locked.
  It can also start the update unit and turn automatic updates on and off (through systemd's user
  manager on the session bus).
- **Timers.** On each connection the assistant asks Home Assistant's Bigscreen Bridge
  integration for the television's timers, sending the bridge's device id (read from the
  bridge's status on your session bus, which needs no token). It gets back the television's
  device id in Home Assistant, sends it with every pipeline run, and gets each timer's name,
  length and end. Nothing of that is stored, logged or shown in `plasma-assist state`.
- **Waking from suspend.** The service listens on the system bus for logind's `PrepareForSleep`
  signal, only to look for an update when the computer wakes. It sends nothing there.
- **Turned-down volumes.** While other sound is turned down for a turn, and until it is put back,
  `~/.local/state/plasma-assist/ducked.json` holds, for each stream turned down, the program's
  name and binary (`application.name`, `application.process.binary`), its PipeWire node id, its
  volume before and after, and when. Never what it plays. The journal logs the programs' names
  when they are turned down and put back. `uninstall.sh` removes the file.
- **Spoken answers** are fetched from Home Assistant's text-to-speech address into a file in
  `$XDG_RUNTIME_DIR/plasma-assist/` (a folder only you can read, in memory), played and removed.
