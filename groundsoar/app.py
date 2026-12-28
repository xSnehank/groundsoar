"""Wires the microphone, the agent and the interface together."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as W
import os
import queue
import sys
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from . import config, safety, speech, ui, wake, win
from .cursor import Cursor
from .agent import Agent
from .commands import is_stop


class Keys(threading.Thread):
    """Global shortcuts. Polls a few keys instead of hooking the keyboard, so typing is never slowed."""

    def __init__(self, cfg, on):
        super().__init__(daemon=True, name="keys")
        self.cfg, self.on = cfg, on

    def run(self):
        mods = {0x11: 2, 0x12: 1, 0x10: 4, 0x5B: 8}
        names = {}
        for i, (key, event) in enumerate((("listen_hotkey", "mic"), ("dictate_hotkey", "dictate")), 1):
            if self.cfg.get(key):
                vks = win.parse_keys(self.cfg[key])
                m = sum(mods.get(v, 0) for v in vks)
                main = [v for v in vks if v not in mods]
                if main and win.user32.RegisterHotKey(None, i, m | 0x4000, main[0]):
                    names[i] = event
                else:
                    self.on("problem", f"Another app is using {self.cfg[key]}. Change {key} in config.json.")
        tap = {"right ctrl": 0xA3, "right alt": 0xA5, "right shift": 0xA1}.get(self.cfg.get("dictate_tap_key") or "")
        down = lambda vk: bool(win.user32.GetAsyncKeyState(vk) & 0x8000)
        msg = W.MSG()
        tap_at, spoiled, esc_was, esc_at = 0.0, False, False, 0.0
        while True:
            while win.user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == 0x312 and msg.wParam in names:
                    self.on(names[msg.wParam])
            now = time.monotonic()
            if tap:
                if down(tap):
                    if not tap_at:
                        tap_at, spoiled = now, False
                    # Held with another key, it's an ordinary shortcut.
                    spoiled = spoiled or any(down(v) for v in range(0x08, 0x100) if v not in (tap, 0x10, 0x11, 0x12))
                elif tap_at:
                    if not spoiled and now - tap_at < 0.4:
                        self.on("dictate")
                    tap_at = 0.0
            esc = down(0x1B)
            if esc and not esc_was:
                if now - esc_at < 0.5:
                    self.on("stop")
                esc_at = now
            esc_was = esc
            time.sleep(0.015)


class Dictation(threading.Thread):
    """Types live text at the cursor. The recogniser never takes words back, so neither do we."""

    def __init__(self, screen, on_refused, hands=win):
        super().__init__(daemon=True, name="dictation")
        self.screen, self.refused, self.hands = screen, on_refused, hands
        self.q: queue.Queue = queue.Queue()
        self.start()

    def begin(self): self.q.put(("begin", ""))
    def text(self, t): self.q.put(("text", t))
    def end_sentence(self, t): self.q.put(("end", t))

    def run(self):
        typed, before, ok = "", "", False
        while True:
            kind, t = self.q.get()
            try:
                if kind == "begin":
                    typed, before, ok = "", "", True
                    f = self.screen.focused()
                    if f and (f[1] or safety.SECRET.search(f[0])):
                        ok = False
                        self.refused("That's a password or card field, so I won't dictate into it")
                    continue
                if ok and len(t) > len(typed):
                    if not typed and before:
                        # Only now is it clear the last phrase was a sentence rather than, say, a search.
                        self.hands.type_text(" " if before[-1] in ".?!,:;" or t[:1].islower() else ". ")
                    self.hands.type_text(t[len(typed):])
                    typed = t
                if kind == "end":
                    before, typed = typed or before, ""
            except OSError as e:
                ok = False
                self.refused(str(e))


class App(QObject):
    event = Signal(str, dict)

    def __init__(self, qt: QApplication, screen=None, hands=win, microphone=speech.Microphone, keys=Keys,
                 finder=speech.find_microphone, asleep=False):
        super().__init__()
        self.finder = finder
        self.qt, self.cfg = qt, config.load()
        self.bar = ui.Capsule()
        self.panel = ui.Answer()
        self.bar.set_brain(self.cfg["model"])
        self.bar.place(self.cfg["bar"])
        for w in (self.bar, self.panel):
            w.hands_off = tuple(x.lower() for x in self.cfg.get("hands_off_apps", []))
            w.see_through()
            w.dropped.connect(self._dropped)
        self.bar.moved.connect(lambda: self.panel.isVisible() and self.panel.attach(self.bar))
        self.bar.model.connect(self.set_model)
        self.panel.dragged.connect(self.bar.drag_by)
        self.panel.closed.connect(self.dismiss)
        self.pointer = Cursor(self.bar)
        self.tray = ui.Tray(self)
        self.tray.show()
        self.mode = "starting"  # starting, muted, listening, dictating, finding, asleep, failed
        self.resume_listening = self.resume_called = False
        self.after_start = ""     # what to do once speech is running: "", checking, listening or dictating
        self.checking = False     # the wake phrase may have been said; the speech engine is deciding
        self.called = False       # the microphone was turned on by the phrase, so it turns off by itself
        self.was_asleep = False
        self.sound_at = self.spoke_at = 0.0
        self.event.connect(self._on_event)
        self.bar.mic.connect(self.toggle_mic)
        self.bar.dictate.connect(self.toggle_dictation)
        self.bar.stop.connect(lambda: self.agent.stop())
        self.bar.answered.connect(lambda yes: self.agent.answer(yes))
        emit = lambda e, **d: self.event.emit(e, d)
        self.request, self.make_mic = "", microphone
        self.agent = Agent(self.cfg, emit, screen=screen, hands=hands)
        self.dictation = Dictation(self.agent.screen, lambda why: emit("refused", text=why), hands)
        self.engine = speech.Engine(self.cfg["speech_port"])
        self.listener: speech.Listener | None = None
        self.mic = self.make_mic(self._sound, self.cfg["microphone"])
        self.phrase = (self.cfg["wake_phrase"] or "").strip()
        self.bye = (self.cfg["bye_phrase"] or "").strip()
        self.wake: wake.Wake | None = None
        self.tray.models.get(self.cfg["model"], self.tray.models["haiku"]).setChecked(True)
        self.linger = QTimer(self, singleShot=True, timeout=self._rest)
        self.meter = QTimer(self, interval=33, timeout=self._meter)
        self.undecided = QTimer(self, singleShot=True, interval=8000, timeout=self._not_called)
        self.put_away = QTimer(self, singleShot=True, interval=round(self.cfg["sleep_minutes"] * 60000), timeout=self._put_away)
        self.watch = QTimer(self, interval=5000, timeout=self._keep_hearing)
        self.watch.start()
        self.bar.TIPS = {**self.bar.TIPS, "mic": f"Microphone ({self._keys_for('listen_hotkey')})"}
        self.tray.wake.setEnabled(bool(self.phrase))
        if self.cfg["wake"] and self.phrase:
            self._make_wake()
        self.tray.wake.setChecked(bool(self.wake))
        keys(self.cfg, lambda e, text="": emit("key_" + e, text=text)).start()
        if asleep and self.wake and self.cfg["microphone"]:
            print("microphone:", self.cfg["microphone"], flush=True)
            self.mode = "asleep"
            self.agent.brain.rest()
            self._doze()
        else:
            self.rouse()

    def rouse(self, then: str = "") -> None:
        """Load everything, from a fresh start or from sleep."""
        self.mode, self.after_start = "starting", then
        if then != "checking":  # a mistaken wake must not use any of their plan
            self.agent.brain.get_ready() if then else self.agent.brain.wake_up()
        self.bar.set("starting", "Getting ready", "Loading the speech engine")
        self.bar.show()
        threading.Thread(target=self._start_speech, daemon=True).start()

    def _start_speech(self):
        emit = lambda e, **d: self.event.emit(e, d)
        try:
            self.engine.start()
        except Exception as e:
            return emit("failed", text=str(e))
        if self.listener:  # it was only asleep
            return emit("ready")

        def utterance(text, info):
            if info["dictating"]:
                self.dictation.end_sentence(text)
            else:
                self.agent.hear(text, info["voice_end"])

        def live(text, dictating):
            if dictating:
                self.dictation.text(text)
            elif self.agent.busy and is_stop(text):
                self.agent.stop()  # don't wait for the pause
            emit("live", text=text, dictating=dictating)

        self.listener = speech.Listener(self.engine, self.cfg["pause_ms"], self.cfg["boost_words"], self.phrase, self.bye, on_text=live,
                                        on_utterance=utterance, on_pause=self.agent.peek,
                                        on_nothing=lambda: emit("no_words"),
                                        on_trouble=lambda: emit("trouble"), is_quick=self.agent.is_quick,
                                        on_called=lambda: emit("called"), on_not_called=lambda: emit("not_called"),
                                        on_bye=lambda: emit("goodbye"))
        print("microphone:", self.cfg["microphone"] or "not chosen yet", flush=True)
        emit("ready")

    # ------------------------------------------------------------ the wake phrase

    def _sound(self, pcm: bytes) -> None:
        self.sound_at = time.monotonic()
        if not (self.wake and self.wake.feed(pcm)) and self.listener:
            self.listener.feed(pcm)

    def _make_wake(self) -> None:
        emit = lambda e, **d: self.event.emit(e, d)
        self.wake = wake.Wake(self.phrase, lambda bye: emit("maybe", bye=bye),
                              lambda why: emit("wake_broken", text=why), self.bye)

    @property
    def waiting(self) -> bool:
        """The microphone is on, but only for the phrase."""
        return bool(self.wake and self.wake.works and self.cfg["microphone"])

    def _doze(self) -> None:
        self.checking = False
        if self.waiting:
            self.wake.arm()
            self.sound_at = time.monotonic()
            try:
                self.mic.start()
            except Exception as e:  # _keep_hearing tries again
                print("wake phrase: no microphone:", repr(e)[:200], flush=True)
        else:
            self.mic.stop()

    def _keep_hearing(self) -> None:
        """The microphone can go away for a while, after sleep or when a headset is unplugged."""
        if self.mode in ("muted", "asleep") and self.waiting and not self.checking and time.monotonic() - self.sound_at > 5:
            try:
                self.mic.restart()
                print("microphone: opened again", flush=True)
            except Exception as e:
                print("microphone: still gone:", repr(e)[:200], flush=True)
            self.sound_at = time.monotonic() + 25  # not every five seconds all night

    @property
    def hidden(self) -> bool:
        return self.mode == "asleep" or self.mode == "muted" and not self.bar.isVisible()

    def _check(self, bye: bool = False) -> None:
        """Let the speech engine decide. Until it agrees, the words are kept from everything else."""
        self.checking = True
        self.undecided.start()
        self.wake.release(lambda frames: self.listener.check(frames, bye), self.listener.feed)

    def _not_called(self) -> None:
        self.undecided.stop()
        if not self.checking:
            return
        print("wake phrase: it was something else", flush=True)
        self.checking = False
        self.listener.set_active(False)
        if self.was_asleep:
            self.sleep()
        else:
            self._doze()

    def set_wake(self, on: bool) -> None:
        self.cfg["wake"] = on
        config.save({"wake": on})
        if on and not self.wake:
            self._make_wake()
        elif not on and self.wake:
            self.wake.close()
            self.wake = None
        self.tray.wake.setChecked(on)
        if self.mode == "asleep" and not on:
            self.rouse()  # otherwise nothing would wake it
        elif self.mode == "muted":
            self._mode("muted")

    def goodbye(self) -> None:
        """Hide until called. What it was doing stops too: nothing should happen on the PC with no bar to show it."""
        if self.mode in ("starting", "failed", "finding", "asleep"):
            return
        self._mode("muted")
        self.agent.stop()
        self.agent.dismiss()
        self.linger.stop()
        self.pointer.clear()
        self.panel.hide()
        self.bar.hide()
        self.put_away.start()

    def _put_away(self) -> None:
        if self.checking:
            self.put_away.start()
        elif self.hidden and self.waiting:
            self.sleep()

    def sleep(self) -> None:
        """Put everything away except the ear for the phrase."""
        if self.mode in ("starting", "failed", "finding", "asleep"):
            return
        if not self.waiting:
            self.show_bar()
            return self.bar.set("error", "I can't sleep yet", "I need a microphone, and the wake phrase turned on, to hear you")
        self.goodbye()
        self.put_away.stop()
        print("mode: asleep", flush=True)
        self.mode = "asleep"
        self.engine.rest()
        self.agent.brain.rest()

    # ------------------------------------------------------------ modes

    def _mode(self, mode: str, called: bool = False) -> None:
        if self.mode in ("starting", "failed", "finding", "asleep"):
            return
        print("mode:", mode, flush=True)
        self.undecided.stop()
        self.put_away.stop()
        self.checking, self.called, self.spoke_at = False, called, time.monotonic()
        self.wordless = 0
        self.opened_at = time.monotonic()
        self.any_sound = False
        try:
            if mode == "muted":
                self.listener.set_active(False)
                self._doze()
            else:
                if self.wake:
                    self.wake.disarm()
                self.mic.start()
                if not called:  # then it is already hearing them out
                    self.listener.set_active(True, mode == "dictating")
        except Exception as e:
            self.mode = "muted"
            self.bar.live = False
            self.listener.set_active(False)
            self.bar.set("error", "I can't use the microphone", str(e)[:120])
            return
        self.mode, self.bar.live = mode, mode != "muted"
        self.meter.start() if mode != "muted" else self.meter.stop()
        self.tray.setIcon(ui.icon(mode != "muted"))
        self.tray.mic.setText("Turn microphone on" if mode == "muted" else "Turn microphone off")
        self._rest()

    def toggle_mic(self) -> None:
        if self.mode == "asleep":
            return self.rouse("listening")
        self.show_bar()
        if self.mode == "muted":
            self.agent.brain.get_ready()
            if self.cfg["microphone"]:
                self._mode("listening")
            else:
                self.find_mic("listening")
        elif self.mode == "finding":
            self.finding.set()
        else:
            self._mode("muted")

    def find_mic(self, then: str = "listening") -> None:
        """Open every microphone, have them say something, and keep the one that understood it."""
        if self.mode == "asleep":
            return self.rouse("finding")
        if self.mode in ("starting", "failed", "finding"):
            return
        self._mode("muted")
        if self.wake:
            self.wake.disarm()
        self.mic.stop()
        self.linger.stop()
        self.mode, self.after_finding, self.finding = "finding", then, threading.Event()
        self.bar.live = True
        self.bar.set("listening", 'Say "testing, one, two, three"', "Finding the microphone that hears you")

        def go(cancel=self.finding):
            try:
                name, seen = self.finder(self.engine, lambda v: setattr(self.bar, "level", v), cancel.is_set)
                self.event.emit("found", {"name": name, "seen": seen, "cancelled": cancel.is_set()})
            except Exception as e:
                print("find microphone:", repr(e), flush=True)
                self.event.emit("found", {"name": None, "seen": {}, "cancelled": False})
        threading.Thread(target=go, daemon=True, name="find-mic").start()

    def use_mic(self, name: str) -> None:
        self._mode("muted")
        self.mic.stop()
        self.cfg["microphone"] = name
        config.save({"microphone": name})
        self.mic = self.make_mic(self._sound, name)
        if self.listener:
            self.listener.boost_volume = speech.Booster()
        if self.mode in ("muted", "asleep"):
            self._doze()

    def _found(self, d: dict) -> None:
        self.mode, self.bar.live = "muted", False
        if d["cancelled"]:
            self._doze()
            return self._rest()
        if d["name"]:
            self.use_mic(d["name"])
            if self.after_finding == "dictating":
                return self.toggle_dictation()
            self._mode("listening")
            self.bar.set("listening", "I can hear you", f"Using {d['name']}. Say what you want done")
            return
        self._doze()
        loudest = max((v[0] for v in d["seen"].values()), default=-99)
        why = ("Every microphone is silent. Check for a mute key or switch, or plug in a headset" if loudest < -65 else
               "I heard sound but no words. Move closer to the microphone and try again")
        self.bar.set("error", "No microphone picked up your voice", why)

    def toggle_dictation(self) -> None:
        if self.mode == "asleep":
            return self.rouse("dictating")
        if self.mode in ("starting", "failed", "finding"):
            return
        if self.mode != "dictating" and not self.cfg["microphone"]:
            return self.find_mic("dictating")
        if self.mode == "dictating":
            back = self.resume_called
            self._mode("listening" if self.resume_listening else "muted")
            self.called = back and self.resume_listening
        else:
            self.resume_listening, self.resume_called = self.mode == "listening", self.called
            self.dictation.begin()
            self._mode("dictating")
            self.show_bar()

    def set_model(self, key: str) -> None:
        if key == self.cfg["model"]:
            self.tray.models[key].setChecked(True)  # clicking a ticked menu entry unticks it
            return
        for k, a in self.tray.models.items():
            a.setChecked(k == key)
        self.bar.set_brain(key)
        self.cfg["model"] = key
        config.save({"model": key})
        self.agent.stop()
        threading.Thread(target=self.agent.brain.set_model, args=(key,), daemon=True).start()

    def _dropped(self) -> None:
        self.bar._settle()
        self.cfg["bar"] = self.bar.saved_place()
        config.save({"bar": self.cfg["bar"]})

    def dismiss(self) -> None:
        self.agent.dismiss()
        self.panel.hide()
        if not self.linger.isActive():
            self._rest()

    def show_bar(self) -> None:
        if self.mode == "asleep":
            return self.rouse()
        self.put_away.stop()
        self.bar.show()

    def quit(self) -> None:
        self._mode("muted")
        if self.wake:
            self.wake.close()
        self.mic.stop()
        self.tray.hide()
        self.agent.close()
        self.engine.stop()
        self.qt.quit()

    # ------------------------------------------------------------ what the bar says

    def _keys_for(self, setting: str) -> str:
        return "+".join(k.strip().capitalize() for k in (self.cfg[setting] or "").split("+"))

    def _rest(self) -> None:
        waiting = f'waiting for "{self.phrase.title()}"' if self.waiting and self.mode in ("muted", "asleep") else ""
        self.tray.setToolTip("Groundsoar" + (": " + waiting if waiting else ""))
        if self.agent.busy or self.mode in ("starting", "failed", "finding", "asleep"):
            return
        if self.mode == "listening":
            if self.panel.isVisible():
                self.bar.set("listening", 'Say "okay" to close')
            else:
                self.bar.set("listening", "Listening", "Say what you want done")
        elif self.mode == "dictating":
            self.bar.set("dictating", "Dictating", "Tap Right Ctrl when you're finished")
        else:
            keys = self._keys_for("listen_hotkey")
            if waiting:
                self.bar.set("muted", f'Say "{self.phrase.title()}"', f"Or press {keys}" if keys else "Then what you want done")
            else:
                self.bar.set("muted", "Microphone off", f"{keys} to talk" if keys else "Press the microphone to talk")

    def _meter(self) -> None:
        self.bar.level = v = self.listener.vad.level if self.listener else 0.0
        self.any_sound = self.any_sound or v > 0.25
        if self.agent.busy or self.panel.isVisible():
            self.spoke_at = time.monotonic()
        elif self.called and self.mode == "listening" and time.monotonic() - self.spoke_at > self.cfg["wake_seconds"]:
            return self._mode("muted")
        if not self.any_sound and self.mode != "muted" and time.monotonic() - self.opened_at > 6:
            self.any_sound = True  # say it once
            if not self.agent.busy:
                self.bar.set("error", f"I can't hear anything from {self.cfg['microphone'] or 'this microphone'}",
                             "Right-click the tray icon and choose Find my microphone")

    def _on_event(self, e: str, d: dict) -> None:
        text, bar = d.get("text", ""), self.bar
        if self.hidden and e not in ("maybe", "called", "not_called", "goodbye", "open", "key_mic", "key_dictate", "wake_broken", "trouble"):
            return  # the last words of something that was put away
        if e == "ready":
            self.mode = "muted"
            then, self.after_start = self.after_start, ""
            if then == "checking" and self.wake:
                return self._check()
            self._doze()
            self._rest()
            if then in ("listening", "dictating", "finding"):
                {"listening": self.toggle_mic, "dictating": self.toggle_dictation, "finding": self.find_mic}[then]()
        elif e == "maybe" and d["bye"] and self.hidden:
            if self.wake:
                self.wake.arm()
        elif e == "goodbye":
            print("wake phrase: goodbye", flush=True)
            self.goodbye()
        elif e == "maybe":
            self.was_asleep = self.mode == "asleep"
            if self.was_asleep:
                self.rouse("checking")
            elif self.mode == "muted" and self.wake:
                self._check(d["bye"])
        elif e == "called":
            if self.checking:
                print("wake phrase: heard", flush=True)
                self.agent.brain.get_ready()
                bar.show()
                self._mode("listening", called=True)
        elif e == "not_called":
            self._not_called()
        elif e == "open":  # Groundsoar was started again while it was running
            self.show_bar()
        elif e == "wake_broken":
            self.tray.wake.setChecked(False)
            if self.mode == "asleep":
                self.rouse()
            bar.set("error", f'I can\'t listen for "{self.phrase.title()}"', "Windows' English speech recogniser isn't available")
        elif e == "failed":
            self.mode = "failed"
            if self.wake:
                self.wake.disarm()
            self.mic.stop()
            bar.set("error", "Speech isn't working", text)
        elif e == "live":
            if text:
                self.wordless, self.spoke_at = 0, time.monotonic()
            if not self.agent.busy and text:
                self.linger.stop()
                bar.set("dictating" if d["dictating"] else "listening", text)
        elif e == "found":
            self._found(d)
        elif e == "trouble":
            self._mode("muted")
            bar.set("error", "I lost the speech engine", "Quit from the tray icon and start Groundsoar again")
        elif e == "no_words":
            self.wordless += 1
            if self.wordless >= 2 and not self.agent.busy and self.mode in ("listening", "dictating"):
                self.linger.stop()
                bar.set("error", "I hear sound, but no words", "Speak closer, or right-click the tray icon: Find my microphone")
        elif e == "heard":
            self.linger.stop()
            self.pointer.clear()
            self.request = text
            self.panel.let_through(True)
            bar.set("thinking", text, "Looking at your screen")
        elif e == "model":
            print("model:", d["key"], flush=True)
            bar.used = d["key"]                # the bar says which one Auto chose
        elif e == "thinking":
            bar.set("thinking", self.request, "Looking at your screen")
        elif e == "checking":
            bar.set("thinking", text or "Checking that it worked")
        elif e == "acting":
            bar.set("acting", self.request, text)
            if d.get("at"):
                hover = d.get("how") == "hover"
                self.pointer.mark(d["at"], kind="hover" if hover else "act", seconds=12 if hover else 20,
                                  rect=d.get("rect"), press=d.get("how") in ("click", "drag"))
        elif e == "aim":
            self.pointer.mark(d["at"])     # set off while the safety check runs
        elif e == "answer":
            if self.agent.showing:             # not if they closed it while it was still being written
                self.panel.attach(self.bar)
                self.panel.show_answer(self.request, text, d["partial"])
        elif e == "dismiss":
            self.dismiss()
        elif e == "say":
            bar.set("acting", text)
        elif e == "point":
            self.pointer.mark(d["at"], text, "point", 12, d.get("rect"))
        elif e == "confirm":
            if d.get("at"):
                self.pointer.mark(d["at"], "", "ask", 90, d.get("rect"))
            bar.show()
            bar.set("confirm", self.request, 'Say "yes" or "no", or press a button', question=text + "?")
        elif e == "confirmed":
            self.pointer.clear()
            bar.set("thinking", self.request, "Carrying on" if d["yes"] else "Leaving that")
        elif e == "idle":
            self.panel.let_through(False)
            self.panel.state = "answer"
            self.pointer.rest()
            if text:
                bar.set("listening" if self.mode == "listening" else "muted", text)
                self.linger.start(max(2500, min(12000, 65 * len(text))))
            else:
                self._rest()
        elif e == "error":
            self.panel.let_through(False)
            self.pointer.clear()
            bar.set("error", "That didn't work", text)
            self.linger.start(9000)
        elif e == "refused":
            # Off, not back to listening: what they say next may be the password itself.
            self._mode("muted")
            bar.set("error", text, "Microphone off")
            self.linger.start(5000)
        elif e == "dictate" and self.mode != "dictating":
            self.toggle_dictation()
        elif e == "timing":
            print("timing:", {k: round(v) if isinstance(v, float) else v for k, v in d.items()}, flush=True)
        elif e == "key_mic":
            self.toggle_mic()
        elif e == "key_dictate":
            self.toggle_dictation()
        elif e == "key_stop" and self.agent.busy:
            self.agent.stop()
        elif e == "key_problem":
            bar.set("error", text)
            self.linger.start(9000)


def main() -> int:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW(None, False, "Groundsoar-single-instance")
    running = ctypes.get_last_error() == 183
    k.CreateEventW.restype, k.CreateEventW.argtypes = W.HANDLE, [ctypes.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR]
    k.SetEvent.argtypes = [W.HANDLE]
    opened = k.CreateEventW(None, False, False, "Groundsoar-open")
    asleep, ask = "--asleep" in sys.argv, "--ask" in sys.argv
    if ask and not win.starts_with_windows():
        phrase = (config.load()["wake_phrase"] or "").title()
        if win.ask("Groundsoar", f'Start Groundsoar whenever you sign in to Windows?\n\nIt stays hidden until you say "{phrase}". '
                                 "To hear that, it keeps the microphone on. The sound stays on this PC."):
            try:
                win.start_with_windows(True)
            except Exception as e:
                win.ask("Groundsoar", f"Windows didn't let me set that up.\n\n{e}", question=False)
    if running:
        if ask or not asleep:
            k.SetEvent(opened)  # it may be asleep, so have it show itself
        return 0
    if sys.stdout is None or os.environ.get("GROUNDSOAR_LOG"):  # started without a console
        sys.stdout = sys.stderr = open(config.ROOT / "groundsoar.log", "w", encoding="utf-8", buffering=1)
    qt = QApplication(sys.argv)
    qt.setQuitOnLastWindowClosed(False)
    app = App(qt, asleep=asleep)
    if ask and app.mode == "asleep":
        app.tray.showMessage("Groundsoar is on", f'Say "{app.phrase.title()}" and the bar appears.', ui.icon(True), 6000)

    def wait_for_open():
        k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
        while k.WaitForSingleObject(opened, 0xFFFFFFFF) == 0:
            app.event.emit("open", {})
    threading.Thread(target=wait_for_open, daemon=True, name="open").start()
    code = qt.exec()
    app.engine.stop()
    return code
