# Groundsoar

Talk to your PC and it does the work: it sees the screen, clicks, types and opens things.
Speech is turned into text on this PC by NVIDIA's Nemotron streaming model, so words appear as you say them.
Many laptops switch their NVIDIA card off on battery. Speech then runs on the processor by itself, with no setting to change.

![The bar in each of its states](preview.png)

## Set up

You need Windows 11, Python 3 (tested with 3.15), and Claude Code installed and signed in. An NVIDIA graphics card is recommended for
slightly faster speech, but not needed: speech also runs on the processor.

Two parts aren't in this repository:

1. Download the speech engine, `nemo-speech-0.4.0-windows-x86_64-cpu.zip` (7 MB), from
   [NVIDIA's releases](https://github.com/NVIDIA/NeMo-Speech.cpp/releases/tag/v0.4.0) and put the files from its `bin` folder in
   `runtime\cuda`, so that `runtime\cuda\nemo-speech.exe` exists. The folder has that name with or without a graphics card.

   Optional, if you have an NVIDIA card: download `nemo-speech-0.4.0-windows-x86_64-cuda.zip` (544 MB) instead and put its files in the
   same place. It uses the card when it is on, and the processor when it is off.
2. Download `nemotron-speech-streaming-en-0.6b.q8_0.gguf` from
   [NVIDIA's model page](https://huggingface.co/nvidia/nemotron-speech-streaming-en-0.6b/tree/main) into `runtime\models`.

## Use it

Double-click `Groundsoar.cmd`. The bar appears at the bottom of the screen with the microphone off.
After a few seconds it shrinks to three streaks and two buttons. Jade means the microphone is on, amber means it needs you.
Drag the bar anywhere; it opens there next time. Click the model name on it to choose Auto, Haiku, Sonnet or Opus.

Auto picks a model for each request, and the bar shows which one it used last:

| Request | Model |
| --- | --- |
| Opening, clicking, typing, finding things on screen | Haiku |
| Questions, reading, writing, tasks of a few steps | Sonnet |
| Comparing, analysing, planning, code, long tasks | Opus |

The choice is made from your words on this PC, so it adds no wait. Short follow-ups stay with the same model. If a task goes badly it
moves up a model, and if a model can't answer, perhaps because its limit is used up, it uses the next one down for half an hour.
The rules are in `groundsoar/router.py`.

Ask a question and the answer opens in a window attached to the bar. It stays until you say "okay" or "go away", or press its x.
Scroll it with the mouse wheel if it is long.

The bar has its own cursor, a drop of glass that flies out to whatever it is working on and back. Jade means acting or hovering,
amber means pointing something out or waiting for your yes. "Hover over ..." rests your real mouse there too, so tooltips open.

![The cursor hovering, flying, clicking and pointing](cursor.png)

The glass bends a small copy of the screen behind it. That copy stays in memory, and the glass turns plain
in full-screen games and in front of anything listed in `hands_off_apps`.

| Do this | To |
| --- | --- |
| Ctrl+Alt+Space | Turn the microphone on or off, then just say what you want |
| Tap Right Ctrl (or Ctrl+Alt+D) | Dictate at the cursor; tap again to finish |
| Say "stop", press Esc twice, or move the mouse | Stop what it's doing |
| Say "yes" or "no" | Answer when it asks before a risky step |
| Right-click the tray icon | Choose the model, find your microphone, or quit |

The first time you turn the microphone on, it opens every microphone and asks you to say "testing, one, two, three",
then keeps the one that understood you. To redo that, right-click the tray icon and choose Find my microphone.

"Open Spotify", "scroll down", "undo", "new tab" and similar run instantly without Claude.

## What leaves this PC

- Audio: never. Dictated text: never.
- Requests to the agent: your words and a screenshot of the monitor you're using go to Claude, through your
  Claude Code sign-in. They count toward your plan's limits.
- Password managers and Windows security prompts are blacked out of screenshots. Everything else visible is included.

## Safety

These rules are in `groundsoar/safety.py`, outside the AI's control:

- Asks first: send, post, pay, buy, delete, install, submit, accept, sign out and similar buttons; Enter in chat
  boxes and terminals; the Delete key.
- Never: typing into password, card or code fields, or using security windows.
- It can open apps, folders and web addresses, but has no way to run a command or a file directly.

The rules read button names, so an unlabelled or unusually named button can slip past them. Watch it with anything important.

## Settings

Create or edit `config.json` next to `Groundsoar.cmd` and restart. All options, with notes, are in `groundsoar/config.py`. Useful ones: `wake_word`,
`pause_ms`, `boost_words`, `microphone`, and `hands_off_apps` (programs it must never click or type in).

## If it does nothing

`groundsoar.log` has one line per thing it heard: how loud it was and how many words it found, never the words.
`0 words` means the microphone is the problem.

## Personal use

It uses your own Claude sign-in. To give it to other people, switch `groundsoar/brain.py` to an API key first;
Anthropic doesn't allow other products to run on a Claude plan's sign-in.

The speech engine is Apache 2.0. The speech model is under the NVIDIA Open Model License.

## Tests

`python -m unittest discover tests` checks the rules, the choice of model and interruptions. `tests/sim_app.py` and `tests/sim_agent.py` run everything
against a pretend desktop; they use a little of your Claude plan.
