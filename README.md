# Groundsoar: a free, open-source alternative to ChatGPT and OpenAI Skydive for Windows

**Talk to your PC and it does the work.** Groundsoar is a voice assistant and AI agent for Windows 11. It sees your screen, clicks, types,
opens apps, takes dictation and answers questions, hands-free. Say "Hey Stella" to start and "Goodbye Stella" to send it away.

**Use the Claude plan you already pay for. No API key, no bill per request.** Groundsoar works through your own Claude Code sign-in, so requests
count toward your Pro or Max plan's limits.

![The Groundsoar bar in each of its states](preview.png)

## Why Groundsoar

- **Free and open source.** MIT licensed. The only thing you pay for is the Claude plan you connect.
- **Links to Claude's paid plans instead of an API.** Haiku, Sonnet and Opus, picked automatically for each request.
- **Fast, private speech to text.** NVIDIA's Nemotron streaming model runs on your PC, so words appear as you say them and your voice never leaves it.
  No graphics card needed.
- **Controls real apps.** It reads the screen, then clicks, types, scrolls, drags and opens things, with its own cursor so you can follow along.
- **Checks its own work.** It looks again after each task, and tries another way if it didn't happen.
- **Hands-free.** A wake phrase, a bar that stays hidden until you call it, and an option to start with Windows.
- **Dictation anywhere.** Tap Right Ctrl and talk into any text box.
- **Asks before risky steps** such as sending, buying or deleting, and never types into password or card fields.

## Which AI it works with

| Connect it with | Status |
| --- | --- |
| Claude Pro or Max plan, through Claude Code | Works now |
| Claude API key | In development |
| OpenAI Codex | In development |

## Set up

You need Windows 11, Python 3 (tested with 3.15), and [Claude Code](https://code.claude.com/docs/en/setup) installed and signed in with your Claude plan. An NVIDIA graphics card is recommended for
slightly faster speech, but not needed: speech also runs on the processor. Many laptops switch the card off on battery, and Groundsoar then moves
to the processor by itself.

Download this repository with Code > Download ZIP, or `git clone https://github.com/xSnehank/groundsoar.git`.

Three parts aren't in this repository:

1. Download the speech engine, `nemo-speech-0.4.0-windows-x86_64-cpu.zip` (7 MB), from
   [NVIDIA's releases](https://github.com/NVIDIA/NeMo-Speech.cpp/releases/tag/v0.4.0) and put the files from its `bin` folder in
   `runtime\cuda`, so that `runtime\cuda\nemo-speech.exe` exists. The folder has that name with or without a graphics card.

   Optional, if you have an NVIDIA card: download `nemo-speech-0.4.0-windows-x86_64-cuda.zip` (544 MB) instead and put its files in the
   same place. It uses the card when it is on, and the processor when it is off.
2. Download `nemotron-speech-streaming-en-0.6b.q8_0.gguf` from
   [NVIDIA's model page](https://huggingface.co/nvidia/nemotron-speech-streaming-en-0.6b/tree/main) into `runtime\models`.
3. For "Hey Stella", download `sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2` (18 MB) from
   [sherpa-onnx's models](https://github.com/k2-fsa/sherpa-onnx/releases/tag/kws-models) and put the files from the folder inside it in
   `runtime\wake`, so that `runtime\wake\tokens.txt` exists.

If you are updating from an earlier version, also run `.venv\Scripts\python -m pip install -r requirements.txt` once.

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

### Hey Stella, goodbye Stella

To have it ready whenever the laptop is on:

1. Run `Groundsoar.cmd` once. It builds `Groundsoar.exe` next to itself.
2. Turn the microphone on once by hand, so that it can find the right one.
3. Double-click `Groundsoar.exe` and choose Yes when it asks to start with Windows.

From then on it starts by itself when you sign in, with nothing on the screen except its icon near the clock.

- **"Hey Stella"** brings up the bar. Say what you want next, or in one breath: "Hey Stella, open Spotify".
- **"Goodbye Stella"** puts the bar away and stops what it was doing. "Bye Stella" works too.

After 30 quiet seconds the microphone goes back to waiting for "Hey Stella", and the bar stays until you say goodbye. Five minutes after a goodbye the speech
engine and Claude are put away as well, so the next "Hey Stella" takes a few seconds instead of under one.

Keep `Groundsoar.exe` in this folder, because it starts the program from here. For the desktop, right-click it and make a shortcut.
Double-clicking it while Groundsoar is running shows the bar. Right-click the icon near the clock to turn **Start with Windows** or
**Listen for "Hey Stella"** off, to put it to sleep at once, or to quit. After Quit nothing is left running to hear you.

Loud music, a fan or a lot of echo can hide the phrase, and anyone near the microphone can say it. A small model made only for wake phrases listens for it,
and the speech engine then checks it. If it was something else, the words go nowhere, though the bar may show for a moment.

### It checks its own work

After each task it looks at the screen again, usually within a second, to see whether the task really happened. If not, it tries again, the same way or
another way, up to three more times, with a stronger model if needed. If it still can't, it says what is in the way instead of "Done".
It never sends, buys or deletes twice without asking you, and a "no" from you is final.

Instant commands such as "open Spotify" are checked on this PC. Claude only gets involved when nothing happened. Volume and media keys are not
checked, because they leave nothing to see.

The bar has its own cursor, a drop of glass that flies out to whatever it is working on and back. Jade means acting or hovering,
amber means pointing something out or waiting for your yes. "Hover over ..." rests your real mouse there too, so tooltips open.

![The cursor hovering, flying, clicking and pointing](cursor.png)

The glass bends a small copy of the screen behind it. That copy stays in memory, and the glass turns plain
in full-screen games and in front of anything listed in `hands_off_apps`.

| Do this | To |
| --- | --- |
| Say "Hey Stella" | Bring up the bar and start listening |
| Say "Goodbye Stella" | Put the bar away |
| Ctrl+Shift+O | Turn the microphone on or off, then just say what you want |
| Tap Right Ctrl (or Ctrl+Alt+D) | Dictate at the cursor; tap again to finish |
| Say "stop", press Esc twice, or move the mouse | Stop what it's doing |
| Say "yes" or "no" | Answer when it asks before a risky step |
| Right-click the tray icon | Choose the model, find your microphone, or quit |

The first time you turn the microphone on, it opens every microphone and asks you to say "testing, one, two, three",
then keeps the one that understood you. To redo that, right-click the tray icon and choose Find my microphone.

"Open Spotify", "scroll down", "undo", "new tab" and similar run instantly without Claude.

## What leaves this PC

- Audio: never. Dictated text: never.
- While it waits for "Hey Stella" the microphone is on, so Windows shows its microphone sign. The sound stays in memory for a few
  seconds and is never saved or sent.
- Requests to the agent: your words and a screenshot of the monitor you're using go to Claude, through your
  Claude Code sign-in, with one more screenshot to check the result. They count toward your plan's limits.
- Password managers and Windows security prompts are blacked out of screenshots. Everything else visible is included.

## Safety

These rules are in `groundsoar/safety.py`, outside the AI's control:

- Asks once: your yes also covers trying the same step again if it didn't work. Sending, paying and deleting are asked about again if the
  screen changed after the first try, because it may have worked.
- Programs that run as administrator ignore clicks and keys from Groundsoar. It tells you so instead of trying.
- Asks first: send, post, pay, buy, delete, install, submit, accept, sign out and similar buttons; Enter in chat
  boxes and terminals; the Delete key.
- Never: typing into password, card or code fields, or using security windows.
- It can open apps, folders and web addresses, but has no way to run a command or a file directly.

The rules read button names, so an unlabelled or unusually named button can slip past them. Watch it with anything important.

## Settings

Create or edit `config.json` next to `Groundsoar.cmd` and restart. All options, with notes, are in `groundsoar/config.py`. Useful ones: `wake_phrase`,
`bye_phrase`, `sleep_minutes` (how long after a goodbye everything is put away), `pause_ms`, `boost_words`, `microphone`, and `hands_off_apps` (programs it must never click or type in).

## If it does nothing

`groundsoar.log` has one line per thing it heard: how loud it was and how many words it found, never the words.
`0 words` means the microphone is the problem.

## Questions

**Is there a free alternative to OpenAI Skydive for Windows?**
Groundsoar is one. The app is free and open source, and it uses a Claude plan for its thinking.

**Can I use it instead of ChatGPT?**
For asking questions by voice, writing, and getting things done on your PC, yes. Answers come from Claude. It doesn't make images.

**Do I need an API key?**
No. You sign in to Claude Code with your own Claude plan. Support for API keys is in development.

**Can I use my ChatGPT plan?**
Not yet. Codex support is in development.

**Does it work on Mac or Linux?**
No, only Windows 11.

**What languages does it understand?**
English.

## Your Claude sign-in

Groundsoar runs the Claude Code that you installed and signed in to yourself. It never asks for, reads or stores your sign-in. Each person needs their own
plan, and [Anthropic's rules](https://code.claude.com/docs/en/legal-and-compliance) for it apply. They ask developers who build products on Claude to
use API keys, so don't resell this or run it for other people on your plan.

## License

Groundsoar is under the MIT License. The speech engine, sherpa-onnx and its wake phrase model are Apache 2.0, and the speech model is under the NVIDIA Open Model License.

Groundsoar is an independent project. It isn't made or endorsed by OpenAI, Anthropic or NVIDIA. ChatGPT, Skydive, Codex and Claude belong to their owners.

## Tests

`python -m unittest discover tests` checks the rules, the choice of model, interruptions, the wake phrase, and checking and trying again. `tests/sim_wake.py` tests being called and sent away. `tests/sim_app.py` and `tests/sim_agent.py` run everything
against a pretend desktop; they use a little of your Claude plan.
