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

## A timer (once Home Assistant can set one for the television)

Not possible yet: see the README, "Limits". When it is:

10. Say "set a timer for five minutes", open the countdown with `expand`, press Back twice.
    - First Back: the countdown closes and the panel shows "set a timer for five minutes" and the
      answer again. Second Back: the panel goes.
    - The timer still runs (Home Assistant's timer list shows it) and is announced when it ends.

Write the result of each step, with the date and the release, in the README's validation log.
