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

from . import config, safety, speech, ui, win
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
                 finder=speech.find_microphone):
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
        self.mode = "starting"  # starting, muted, listening, dictating, failed
        self.resume_listening = False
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
        self.mic: speech.Microphone | None = None
        self.tray.models.get(self.cfg["model"], self.tray.models["haiku"]).setChecked(True)
        self.linger = QTimer(self, singleShot=True, timeout=self._rest)
        self.meter = QTimer(self, interval=33, timeout=self._meter)
        self.bar.set("starting", "Getting ready", "Loading the speech engine")
        self.bar.show()
        keys(self.cfg, lambda e, text="": emit("key_" + e, text=text)).start()
        threading.Thread(target=self._start_speech, daemon=True).start()

    def _start_speech(self):
        emit = lambda e, **d: self.event.emit(e, d)
        try:
            self.engine.start()
        except Exception as e:
            return emit("failed", text=str(e))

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

        self.listener = speech.Listener(self.engine, self.cfg["pause_ms"], self.cfg["boost_words"], on_text=live,
                                        on_utterance=utterance, on_pause=self.agent.peek,
                                        on_nothing=lambda: emit("no_words"),
                                        on_trouble=lambda: emit("trouble"), is_quick=self.agent.is_quick)
        self.mic = self.make_mic(self.listener.feed, self.cfg["microphone"])
        print("microphone:", self.cfg["microphone"] or "not chosen yet", flush=True)
        emit("ready")

    # ------------------------------------------------------------ modes

    def _mode(self, mode: str) -> None:
        if self.mode in ("starting", "failed", "finding"):
            return
        print("mode:", mode, flush=True)
        self.wordless = 0
        self.opened_at = time.monotonic()
        self.any_sound = False
        try:
            if mode == "muted":
                self.listener.set_active(False)
                self.mic.stop()
            else:
                self.mic.start()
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
        if self.mode in ("starting", "failed", "finding"):
            return
        self._mode("muted")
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
        self.cfg["microphone"] = name
        config.save({"microphone": name})
        self.mic = self.make_mic(self.listener.feed, name)
        self.listener.boost_volume = speech.Booster()

    def _found(self, d: dict) -> None:
        self.mode, self.bar.live = "muted", False
        if d["cancelled"]:
            return self._rest()
        if d["name"]:
            self.use_mic(d["name"])
            if self.after_finding == "dictating":
                return self.toggle_dictation()
            self._mode("listening")
            self.bar.set("listening", "I can hear you", f"Using {d['name']}. Say what you want done")
            return
        loudest = max((v[0] for v in d["seen"].values()), default=-99)
        why = ("Every microphone is silent. Check for a mute key or switch, or plug in a headset" if loudest < -65 else
               "I heard sound but no words. Move closer to the microphone and try again")
        self.bar.set("error", "No microphone picked up your voice", why)

    def toggle_dictation(self) -> None:
        if self.mode in ("starting", "failed", "finding"):
            return
        if self.mode != "dictating" and not self.cfg["microphone"]:
            return self.find_mic("dictating")
        if self.mode == "dictating":
            self._mode("listening" if self.resume_listening else "muted")
        else:
            self.resume_listening = self.mode == "listening"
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
        self.bar.show()

    def quit(self) -> None:
        self._mode("muted")
        self.tray.hide()
        self.agent.close()
        self.engine.stop()
        self.qt.quit()

    # ------------------------------------------------------------ what the bar says

    def _rest(self) -> None:
        if self.agent.busy or self.mode in ("starting", "failed", "finding"):
            return
        if self.mode == "listening":
            if self.panel.isVisible():
                self.bar.set("listening", 'Say "okay" to close')
            else:
                self.bar.set("listening", "Listening", "Say what you want done")
        elif self.mode == "dictating":
            self.bar.set("dictating", "Dictating", "Tap Right Ctrl when you're finished")
        else:
            self.bar.set("muted", "Microphone off", "Ctrl+Alt+Space to talk")

    def _meter(self) -> None:
        self.bar.level = v = self.listener.vad.level if self.listener else 0.0
        self.any_sound = self.any_sound or v > 0.25
        if not self.any_sound and self.mode != "muted" and time.monotonic() - self.opened_at > 6:
            self.any_sound = True  # say it once
            if not self.agent.busy:
                self.bar.set("error", f"I can't hear anything from {self.cfg['microphone'] or 'this microphone'}",
                             "Right-click the tray icon and choose Find my microphone")

    def _on_event(self, e: str, d: dict) -> None:
        text, bar = d.get("text", ""), self.bar
        if e == "ready":
            self.mode = "muted"
            self._rest()
        elif e == "failed":
            self.mode = "failed"
            bar.set("error", "Speech isn't working", text)
        elif e == "live":
            if text:
                self.wordless = 0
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
    if ctypes.get_last_error() == 183:
        return 0  # already running
    if sys.stdout is None or os.environ.get("GROUNDSOAR_LOG"):  # started without a console
        sys.stdout = sys.stderr = open(config.ROOT / "groundsoar.log", "w", encoding="utf-8", buffering=1)
    qt = QApplication(sys.argv)
    qt.setQuitOnLastWindowClosed(False)
    app = App(qt)
    code = qt.exec()
    app.engine.stop()
    return code
