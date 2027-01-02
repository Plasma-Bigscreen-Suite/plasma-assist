# Checks on the television

What software cannot check: the panel under KWin on the real display, and Back with the real
remote. Each step says what to look for. Run them with Home Assistant connected, Glance installed
(a release with the `weather` experience), and the remote's Back set up as in the README ("Back").

## The panel

1. Start a video in an app (Stremio, a browser), full screen. Press the assistant button and ask
   "what is the weather".
   - The panel slides in from the right edge (with `motion` `full`), inside the edge margin, at
     the bottom right. The middle of the picture stays uncovered; the glow runs along the edges.
   - While you speak: the waveform and, with live captions installed, your words.
   - Then your question at the top, smaller and greyer, and the answer beneath it, larger. Both
     read from the sofa, at 1080p and, if the television can be switched to it, at 720p.
   - The answer, if it arrives in pieces, grows below the question; the question never changes.
2. While the panel shows, press Up, Down, OK on the remote.
   - They go to the app underneath (the video's controls react), never to the panel. The app's
     window stays the active one (its title bar or task entry does not change).
3. Set Motion to Reduced in Assist Settings, ask again: the panel fades in and out instead of
   sliding. Set it back.
4. Unplug the network of the television's speaker, or set the volume output to a missing device,
   and ask something: "Couldn't play the answer" shows under the answer.

## Back

5. Ask "what is the weather". When "Expand for more" shows, send `expand` (the button
   bound to it, or `plasma-assist expand`).
   - The forecast opens on Glance as a card in the middle, half the width of the screen, with the
     video still visible around it; the panel steps aside. The card has the keyboard.
6. Press Back.
   - The forecast closes; the panel comes back with the same question and answer. Nothing is
     spoken again, nothing is asked again (Home Assistant's Assist debug shows no new run).
7. Press Back again.
   - The panel goes. The microphone is closed (no microphone indicator in the panel of Plasma),
     the voice stops if it was still speaking, and the next press of the assistant button starts
     a new conversation.
8. Press Back once more: the app underneath gets it, as without the assistant.
9. Repeat 5 and close the forecast with Glance's own handling (Back while it has the keyboard, if
   the remote's Back passes the key to Glance first): the panel comes back by itself, as in 6.

## A timer

Needs the Bigscreen Bridge integration with voice timers in Home Assistant, and the bridge
running on the television.

10. `journalctl --user -u plasma-assist.service -g "Timers are set"` shows the line after the
    assistant connected (otherwise `-g "No voice timers"` says why).
11. Start a video. Say "set a timer for five minutes".
    - The answer is spoken and the panel says "Expand for more". Home Assistant's **Settings →
      Voice assistants → Assist → debug** shows the run with the television's device.
12. Send `expand`.
    - The countdown opens over the video, in the middle, half the width of the screen; the video
      is still visible around it; the panel steps aside.
13. Press Back.
    - The countdown closes; the panel shows "set a timer for five minutes" and the answer again.
      Nothing is spoken again.
14. Press Back again.
    - The panel goes; the video has the remote again (play/pause works).
    - The timer still runs: Home Assistant's timer of the device, or "how much time is left on my
      timer", says so.
15. Set another one and open its countdown. Press the assistant button and say "add a minute to
    the timer": the countdown opens again with a minute more. Then say "pause the timer" (or
    "cancel the timer"): the countdown closes, and the answer to that request is shown.
16. Let a timer end with the countdown closed: the television shows "Timer finished" (from the
    integration, through Glance) once, and the assistant says nothing.
17. A command without an area ("turn on the lights") now goes to the television's area.

## A phone's turn

Needs a Couchloom Cast with voice on the television and a paired phone that is allowed to use the
assistant, to speak and to type.

18. Start a video. On the phone press the microphone button and say "turn on the lights".
    - The panel shows on the television with the phone's name; the video goes on, turned down; the
      answer is spoken on the television and shown on the phone; then the video is as loud as before.
    - Say "pause", then "next song" with music playing: each is done, and the video stays paused.
19. The same with the answer set to silent: nothing shows or sounds on the television and the video goes
    on; the light changes; the phone shows the answer.
20. Type a request on the phone: the panel shows it as the question.
21. While the phone listens, press Back on the remote: the panel goes and the phone says that the turn
    was stopped at the television.
22. While the phone listens, press the assistant button on the remote: the phone's turn ends and the
    television listens itself.
23. `plasma-assist mute`, then step 18 again: it works. `plasma-assist unmute`.
24. Lock the screen while the phone listens: the turn ends, and the phone cannot start another.
25. `journalctl --user -u plasma-assist.service -g "from cast"` shows one line per turn, without a word of
    what was said.

Write the result of each step, with the date and the release, in the README's validation log.
