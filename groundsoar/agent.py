"""Decides what happens with each request: do it locally, or look, ask Claude, act, repeat."""
from __future__ import annotations

import json
import os
import queue
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from . import commands, router, safety, win
from .brain import Brain, BrainError, Interrupted
from .screen import Screen, View

MEDIA_KEYS = {"volumeup", "volumedown", "volumemute", "playpause", "nexttrack", "prevtrack"}
SHOWS = {"click", "type", "key", "scroll", "drag", "open", "focus"}  # what should leave a mark on the screen
ENDS = {"answer", "done", "ask", "ignore", "harder", "stuck"}
ADMIN = "runs as administrator"
TRIES = 3  # goes at a task that turns out not to have worked, before owning up


class Stopped(Exception):
    pass


class GaveUp(Exception):
    """The task could not be done, even after trying again. The person is told what is in the way."""


class Failed(Exception):
    """The action could not be done; Claude is told why."""


class Agent:
    """emit(event, **data) reports to the interface. Events: heard, thinking, acting, checking, confirm, confirmed,
    aim, say, point, answer, dismiss, model, idle, dictate, error, timing."""

    def __init__(self, cfg: dict, emit, screen: Screen | None = None, brain: Brain | None = None, hands=win):
        self.cfg, self.emit, self.hands = cfg, emit, hands
        self.screen = screen or Screen()
        self.brain = brain or Brain(cfg["model"])
        self.apps = win.Apps()
        self.jobs: queue.Queue = queue.Queue()
        self.busy = False
        self.showing = False                # an answer is on screen until they dismiss it
        self._mine = False                  # the request under way has started writing an answer
        self._unwanted = False              # and they closed it
        self._cancel = threading.Event()
        self._steer: str | None = None
        self._answer: bool | None = None
        self._yes: dict = {}               # what they said yes to during this request
        self._proving = False               # a simple command is done; only making sure that it worked
        self._acted_at = 0.0
        self._waiting = threading.Event()   # a yes/no question is on screen
        self._answered = threading.Event()
        self._peek: tuple[float, Future] | None = None
        self._peek_pool = ThreadPoolExecutor(1, "peek")
        self._history: list[str] = []
        self._last_pick: tuple[float, str] | None = None
        self._lock = threading.Lock()
        threading.Thread(target=self._loop, daemon=True, name="agent").start()

    # ------------------------------------------------------------ input from the person

    def peek(self) -> None:
        """Called when they seem to have finished speaking, so the screenshot is ready in time."""
        if not self.busy:
            self._peek = (time.monotonic(), self._peek_pool.submit(self.screen.look))

    def is_quick(self, text: str) -> bool:
        if self._waiting.is_set():  # "yes" gets the full pause, in case "but change the title" follows
            return commands.is_no(text) or commands.is_stop(text)
        return commands.is_stop(text) or ((not self.busy or self._proving) and self._local(text) is not None)

    def _local(self, text: str) -> dict | None:
        return commands.parse(text, lambda name: win.can_open(name, self.apps))

    def hear(self, text: str, voice_end: float | None = None) -> None:
        text = text.strip()
        if self.showing and commands.is_dismiss(text):
            # A bare "okay" closes the answer. It never also approves something waiting for a yes.
            self.dismiss()
            return self.emit("dismiss")
        wake = self.cfg.get("wake_word")
        if wake and text and not self._waiting.is_set() and not commands.is_stop(text):
            low = text.lower().removeprefix("hey ")
            if not low.startswith(wake.lower()):
                self.emit("idle", quiet=True)
                return
            text = text[len(text) - len(low) + len(wake):].lstrip(" ,.")
        if not text:
            if not self.busy:
                self.emit("idle", quiet=True)
            return
        if self._waiting.is_set():
            if commands.is_yes(text):
                return self.answer(True)
            self.answer(False)
            if commands.is_no(text):
                return
        if commands.is_stop(text):
            return self.stop()
        with self._lock:
            if self.busy:  # they are correcting or adding to the task under way
                self._steer = text if self._steer is None else f"{self._steer}. {text}"
                self.emit("heard", text=text)
                return
            self.busy = True
            self._cancel.clear()
        self.emit("heard", text=text)
        self.jobs.put((text, voice_end or time.perf_counter()))

    def answer(self, yes: bool) -> None:
        if self._waiting.is_set():
            self._answer = yes
            self._answered.set()

    def stop(self) -> None:
        self._cancel.set()
        self._answered.set()

    # ------------------------------------------------------------ the loop

    def _loop(self) -> None:
        while True:
            text, voice_end = self.jobs.get()
            message = ""
            try:
                while text is not None:
                    try:
                        message = self._task(text, voice_end) or ""
                    except Interrupted:
                        message = ""
                    except Stopped:
                        if not self._unwanted:
                            raise
                        message = ""                 # they closed the answer; nothing more to say
                    # Anything said during the last moments of a task becomes the next request.
                    with self._lock:
                        text, self._steer = self._steer, None
                        if text is None:
                            self.busy = False
                    voice_end = time.perf_counter()
            except Stopped as e:
                message = str(e) or "Stopped"
            except (BrainError, GaveUp) as e:
                self.emit("error", text=str(e))
                message = None
            except Exception as e:
                print("agent:", repr(e))
                self.emit("error", text=f"Something went wrong: {e}")
                message = None
            with self._lock:
                self.busy, self._steer = False, None
            if message is not None:
                self.emit("idle", text=message)

    def _check(self) -> None:
        if self._cancel.is_set():
            raise Stopped("Stopped")
        at = self.hands.last_agent_pos
        if at and time.monotonic() - self.hands.last_agent_move > 0.05:
            x, y = self.hands.cursor()
            if abs(x - at[0]) + abs(y - at[1]) > 60:
                raise Stopped("You moved the mouse, so I stopped")

    def _halted(self) -> bool:
        self._check()
        return self._steer is not None

    def _look(self) -> View:
        p, self._peek = self._peek, None
        if p and time.monotonic() - p[0] < 1.6:
            v = p[1].result(6)
            if v.hwnd == (self.hands.foreground() or 0):
                return v
        return self.screen.look()

    def _use(self, model: str) -> None:
        if self.brain.auto:
            model = self.brain.use(model)
            if not self._last_pick or self._last_pick[1] != model or not self._told:
                self.emit("model", key=model)
            self._told, self._last_pick = True, (time.monotonic(), model)

    def _task(self, text: str, voice_end: float) -> str | None:
        self.hands.last_agent_pos = None
        with self._lock:
            self._mine = self._unwanted = False
            self._cancel.clear()
        self._yes.clear()
        quick, tried = self._local(text), ""
        if quick:
            if quick["a"] == "dictate":
                self.emit("dictate")
                return None
            before = self._before(quick)
            self.emit("acting", text=label(quick, None))
            try:
                note = self._do(quick, View(hwnd=self.hands.foreground() or 0, title=self.hands.title(self.hands.foreground()),
                                            exe=self.hands.exe_of(self.hands.foreground())), 0, wait=False)
            except Failed as e:
                return str(e)
            self.emit("timing", kind="local", ms=(time.perf_counter() - voice_end) * 1000)
            if self._worked(quick, note, before):
                self._history.append(f'They said "{text}" and it was done.')
                return note or "Done"
            print("check: no sign that it worked, so looking closer", flush=True)
            tried = (f"\nThis was already tried for them: {label(quick, None)}. Afterwards nothing on the screen had changed. If you can see that it "
                     "did work, or there was nothing left to do, finish with done and say so. Otherwise get it done another way.")

        self.emit("thinking")
        view = self.screen.look() if tried else self._look()
        msg = f'They said: "{text}"{tried}'
        today = f"It is {time.strftime('%A %d %B %Y, %H:%M')}.\n"
        if self.brain.fresh_needed():
            self.brain.new_conversation()
            msg = today + msg
            if self._history:
                msg = "Earlier today, for context only:\n" + "\n".join(self._history[-5:]) + "\n\n" + msg
        self._told = False
        last = self._last_pick
        self._use(router.pick(text, last[1] if last and time.monotonic() - last[0] < 180 else None))
        original, acted, bad, picture = text, False, 0, view.jpeg
        checking, tries, pushed, declined = False, 0, False, False
        for step in range(self.cfg["max_steps"]):
            results, final, stats = [], None, {}
            checked, checking, shows, more = checking, False, False, False
            last = checked and tries >= TRIES
            try:
                turn = self.brain.ask(f"{msg}\n\n{view.describe()}", picture, self._halted, stats)
                for i, act in enumerate(turn):
                    if final is not None or (results and results[-1].startswith("FAILED")):
                        continue  # don't build on something that didn't happen
                    if self._halted():
                        break
                    if act.get("partial"):
                        if not any(r.startswith("FAILED") for r in results):
                            self._show(act["text"], partial=True)
                        continue
                    if act["a"] in ENDS:
                        final = act
                        continue
                    if last:
                        more = True  # it would try yet again, so it isn't done
                        continue
                    try:
                        note = self._do(act, view, i)
                        results.append(f"ok: {label(act, view)}" + (f" ({note})" if note else ""))
                        shows = shows or act["a"] in SHOWS and str(act.get("keys", "")).lower() not in MEDIA_KEYS
                    except (Failed, ValueError, KeyError, TypeError, OSError) as e:
                        results.append(f"FAILED: {label(act, view)}: {e}")
                    if not acted:
                        acted = True
                        self.emit("timing", kind="first action", ms=(time.perf_counter() - voice_end) * 1000, **stats)
                turn.close()                         # stops the model too, if we left early
            except Interrupted:
                pass
            except BrainError as e:
                if results or not self.brain.step_down():
                    raise
                print("brain:", str(e)[:160], flush=True)
                self._use(self.brain.want)
                checking = checked
                continue
            self._check()
            if final is not None and final["a"] == "harder":
                if self.brain.auto and not results and self._steer is None and self.brain.want != self.brain.best:
                    self._use(router.step_up(self.brain.want))
                    msg, picture = f'You are the stronger model now. Deal with the request yourself: "{original}"', None
                    continue                    # it has already seen this screen
                final = None
            declined = declined or any("they said no" in r or ADMIN in r for r in results)
            if checked and shows and self._steer is None:
                tries += 1
                print(f"check: it hadn't worked, tried again ({tries})", flush=True)
                if self.brain.auto and tries > 1:
                    self._use(router.step_up(self.brain.want))
            if self._steer is not None:
                with self._lock:
                    said, self._steer = self._steer, None
                msg = (f'Done so far: {"; ".join(results) or "nothing"}.\nWhile you were working they said: "{said}". '
                       "Follow this now; it changes or adds to the request.")
                tries, pushed, declined = 0, False, False
                self._yes.clear()
                original += f'; then "{said}"'
                self._use(router.stronger(self.brain.want, router.pick(said)) if self.brain.auto else "")
            elif final is not None and final["a"] == "stuck" and acted and tries < 2 and not pushed and not declined:
                pushed = checking = True            # one failed go is no reason to give up
                print("check: gave up early, so asking for another way", flush=True)
                if self.brain.auto:
                    self._use(router.step_up(self.brain.want))
                msg = (f'Not done yet: "{original}". What was found: {final.get("text") or "nothing"}. This is the screen now. Try once more, the same way '
                       "or another way: something that did nothing the first time often works the second. Never send, post, buy or delete a second time "
                       "unless the screen shows that the first time failed. Reply stuck only if there is really nothing left to try.")
            elif last and (more or final is None or final["a"] == "harder") or final is not None and final["a"] == "stuck":
                note = "" if more else str((final or {}).get("text") or "").strip()  # it hoped the extra go would work
                self._history.append(f'They asked "{original}". It could not be done. {note}'[:400])
                raise GaveUp(note or f"I tried {tries + 1} times and it still isn't done")
            elif final is not None and final["a"] == "done" and shows and not any(r.startswith("FAILED") for r in results):
                checking = True
                msg = (f'{"; ".join(results)}.\nThis is the screen after that. Check that the request really happened: "{original}". '
                       'If you can see that it did, or it is something that leaves no mark on the screen, reply only with done, '
                       f'with this text if it is right: {json.dumps(final.get("text") or "")}. ')
                msg += ("If it did not, that was the last try: reply only with stuck." if tries >= TRIES else
                        "If it did not happen, never reply done: try again now, once more the same way or a different way. If the screen is still loading, wait first. "
                        "Never send, post, buy or delete a second time unless the screen shows that the first time failed.")
            elif final is not None and not any(r.startswith("FAILED") for r in results):
                note = str(final.get("text") or "").strip()
                if final["a"] == "ignore":
                    return ""
                self._history.append(f'They asked "{original}". You ended with: {final["a"]} {note}'[:400])
                if note and (final["a"] == "answer" or len(note) > 90):  # too long to read in the bar
                    self._show(note)
                    self.emit("timing", kind="answer", ms=(time.perf_counter() - voice_end) * 1000, **stats)
                    return ""
                return note or ("Done" if final["a"] == "done" else "What would you like?")
            else:
                msg = "\n".join(results) if results else "You sent no usable action. Reply with JSON action lines."
                msg += "\nThis is the screen now. Continue, or finish with done."
                bad += not results or any(r.startswith("FAILED") and "they said no" not in r for r in results)
                if self.brain.auto and (bad >= 2 or step == 5):  # going badly, or longer than it sounded
                    bad = 0
                    self._use(router.step_up(self.brain.want))
            if checking:
                self.emit("checking")
                self._cancel.wait(max(0.0, self._acted_at + 0.45 - time.monotonic()))  # what it set off may need a moment to show
                self.screen.settle(0.5, self._cancel.is_set)
            else:
                self.emit("thinking")
                self.screen.settle(cancelled=self._cancel.is_set)
            view = self.screen.look()
            picture = view.jpeg
        return "I stopped because this was taking too many steps. Tell me how to carry on."

    # ------------------------------------------------------------ did a simple command work?

    def _before(self, act: dict) -> dict:
        h = self.hands
        return {"front": h.foreground(), "windows": set(h.top_windows()), "copies": h.copies(),
                "picture": self.screen.glance() if act["a"] != "open" else None}

    def _worked(self, act: dict, name: str | None, before: dict) -> bool:
        """Watch for about a second, longer for an app that is slow to open, until there is a sign that it worked."""
        keys = str(act.get("keys", "")).lower()
        if keys in MEDIA_KEYS:
            return True  # nothing to see
        opening, start, told, again = act["a"] == "open", time.monotonic(), False, False
        self._proving = True
        try:
            while True:
                self._check()
                if self._steer is not None:
                    return True  # they have moved on
                took = time.monotonic() - start
                if opening:
                    if self._opened(name or "", before, took):
                        return True
                    if took > 1 and not told:
                        told = True
                        self.emit("checking", text=f"Waiting for {(name or 'it').removeprefix('Opened ')} to open")
                    if took > 6:
                        return False
                elif keys == "ctrl+c":
                    if self.hands.copies() != before["copies"]:
                        return True
                    if took > 0.6 and not again:  # safe to repeat, unlike paste or undo
                        again = True
                        self.hands.press(keys)
                    if took > 1.2:
                        return False
                elif self.screen.changed(before["picture"]):
                    return True
                elif took > 1:
                    return False
                self._cancel.wait(0.06)
        finally:
            self._proving = False

    def _opened(self, note: str, before: dict, took: float) -> bool:
        h, name = self.hands, note.removeprefix("Opened ").lower()
        alike = lambda w: bool(name) and (name in h.title(w).lower() or name in h.exe_of(w).lower())
        front = h.foreground()
        new = [w for w in h.top_windows() if w not in before["windows"]]
        if front and (front in new or alike(front)):
            return True
        if took > 0.5:  # it is there, but behind something
            for w in new + [w for w in before["windows"] if alike(w)]:
                if h.title(w) and h.focus(w):
                    return True
        return False

    def dismiss(self) -> None:
        with self._lock:
            if self.busy and self._mine:    # closed before it was finished: stop writing it, and don't bring it back
                self._unwanted, self._steer = True, None
                self._cancel.set()
        self.showing = False

    def _show(self, text: str, partial=False) -> None:
        if self._unwanted:
            return
        self._mine = True
        self.showing = True
        self.emit("answer", text=text, partial=partial)

    # ------------------------------------------------------------ doing one thing

    def _point(self, act: dict, view: View, xk="x", yk="y") -> tuple[int, int] | None:
        if xk == "x" and act.get("id") is not None:
            e = view.element(int(act["id"]))
            if not e:
                raise Failed("that control number isn't in the latest list")
            return e.center
        if act.get(xk) is None or act.get(yk) is None:
            return None
        return view.to_screen(float(act[xk]), float(act[yk]))

    def _do(self, act: dict, view: View, index: int, wait: bool = True) -> str | None:
        a, h = act["a"], self.hands
        if a == "say":
            self.emit("say", text=str(act.get("text", "")))
            return None
        if a == "look":
            return None
        if a == "wait":
            self._cancel.wait(min(3000, max(0, int(act.get("ms", 500)))) / 1000)
            return None
        if a not in ("click", "type", "key", "scroll", "drag", "open", "focus", "point", "hover"):
            raise Failed(f"there is no action called {a}")

        at = self._point(act, view) if a in ("click", "scroll", "drag", "point", "hover") else None
        el = view.element(int(act["id"])) if act.get("id") is not None else None
        rect = el.rect if el else None
        if a in ("click", "drag", "point", "hover") and at is None:
            raise Failed("no position given")
        if a == "point":
            self.emit("point", at=at, text=str(act.get("text", "")), rect=rect)
            return None

        fg = self.hands.foreground()
        exe, window = self.hands.exe_of(fg) if fg else "", self.hands.title(fg) if fg else ""
        media = a == "key" and str(act.get("keys", "")).lower() in MEDIA_KEYS
        if a not in ("open", "focus") and not media:
            if exe in (x.lower() for x in self.cfg.get("hands_off_apps", [])) or self.hands.game_in_front():
                raise Failed(f"{window or exe} is a hands-off app, so I can't click or type in it")
        there = self.hands.root_at(*at) if at else fg
        if a not in ("open", "focus", "hover") and not media and self.hands.out_of_reach(there):
            raise Failed(f"{self.hands.title(there) or 'that window'} {ADMIN}, so Windows ignores every click and key from here. They have to do it "
                         "themselves: finish with stuck and tell them so")
        if at:
            self.emit("aim", at=at)
        target, secret, own, focus, unknown = "", False, False, None, False
        if a in ("click", "drag"):
            ends = [at] + ([self._point(act, view, "x2", "y2")] if a == "drag" else [])
            if None in ends:
                raise Failed("a drag needs x2 and y2")
            for p in ends:
                root = self.hands.root_at(*p)
                own = own or self.hands.pid_of(root) == os.getpid()
                exe = self.hands.exe_of(root) if self.hands.exe_of(root) in safety.OFF_LIMITS else exe
                found = self.screen.name_at(*p) or self.screen.name_at(*p)  # a slow app may only need a moment
                if found is None and not index and (e := el or view.under(*p)) and e.name:
                    found = e.name, e.password           # it was in the list a moment ago
                unknown = unknown or found is None
                if found:
                    target, secret = " / ".join(x for x in (target, found[0]) if x), secret or found[1]
            listed = view.element(int(act["id"])) if act.get("id") is not None else None
            if listed:
                if index and target and listed.name and not _alike(listed.name, target):
                    raise Failed("the screen changed before I could click; choose again from the new list")
                target = target or listed.name
        elif a in ("type", "key"):
            focus = self.screen.focused()

        v = safety.check(act, exe=exe, window=window, target=target, target_secret=secret, focus=focus, own_window=own,
                         unknown=unknown)
        if v.kind == safety.REFUSE:
            raise Failed(f"not allowed. {v.why}")
        if v.kind == safety.ASK:
            key = v.sort.lower(), self.hands.exe_of(there) if there else ""
            if not self._already(key, v):
                again = key in self._yes
                self._yes.pop(key, None)
                if not self._confirm(v.why + (". It may have worked the first time" if again else ""), at, rect):
                    raise Failed("they said no")
                self._yes[key] = [0, None, None]
            if a not in ("open", "focus") and self.hands.foreground() != fg:
                h_ok = fg and self.hands.focus(fg)
                if not h_ok:
                    raise Failed("a different window came to the front while waiting; look again")

        self._check()
        if v.kind == safety.ASK:
            self._yes[key] = [self._yes[key][0] + 1, self.screen.glance(), at]
        self.emit("acting", text=label(act, view), at=at, rect=rect, how=a)
        if a == "click":
            h.click(*at, button=str(act.get("button", "left")), count=int(act.get("n", 1)))
        elif a == "hover":
            h.move(*at)
            self._cancel.wait(0.7)              # tooltips and hover menus take a moment to open
        elif a == "drag":
            h.drag(*at, *self._point(act, view, "x2", "y2"))
        elif a == "scroll":
            h.scroll(str(act.get("dir", "down")), int(act.get("amount", 6)), at)
        elif a == "type":
            h.type_text(str(act.get("text", "")), self._cancel.is_set)
        elif a == "key":
            h.press(str(act.get("keys", "")))
        elif a == "focus":
            got = h.focus_by_title(str(act.get("window", "")))
            if not got:
                raise Failed("no open window has that title")
        elif a == "open":
            name = h.open_target(str(act.get("target", "")), self.apps)
            if not wait:
                return f"Opened {name}"
            end = time.monotonic() + 4  # so the next action goes to the new window, not the old one
            while time.monotonic() < end and self.hands.foreground() == fg and not self._cancel.is_set():
                time.sleep(0.03)
            if self.hands.foreground() == fg:
                self._acted_at = time.monotonic()
                return f"asked Windows to open {name}, but no new window is in front yet"
            self.screen.settle(0.8, self._cancel.is_set)
        self._acted_at = time.monotonic()
        time.sleep(0.03)
        return None

    def _already(self, key: tuple, v) -> bool:
        """Does an earlier yes cover this? It does for another go at the same thing, unless that could do it twice."""
        if key not in self._yes:
            return False
        times, picture, at = self._yes[key]
        if times == 0 or v.sort == "unknown":
            return True
        return times <= TRIES and not (v.sort in safety.ONCE and self.screen.changed(picture, at))

    def _confirm(self, why: str, at, rect=None) -> bool:
        self._answer = None
        self._answered.clear()
        self._waiting.set()
        self.emit("confirm", text=why, at=at, rect=rect)
        try:
            self._answered.wait(90)
        finally:
            self._waiting.clear()
        self.hands.last_agent_pos = None  # they may have used the mouse to answer
        self.emit("confirmed", yes=bool(self._answer))
        if self._cancel.is_set():
            raise Stopped("Stopped")
        return bool(self._answer)

    def close(self) -> None:
        self.stop()
        self.brain.close()


def _alike(a: str, b: str) -> bool:
    a, b = a.lower(), b.lower()
    return a in b or any(part and part in a for part in b.split(" / "))


def label(act: dict, view: View | None) -> str:
    """What the person sees while an action runs."""
    a = act["a"]
    e = view.element(act["id"]) if view and isinstance(act.get("id"), int) else None
    if a == "click":
        return f"Clicking {e.name[:40]}" if e and e.name else "Clicking"
    if a == "hover":
        return f"Hovering over {e.name[:40]}" if e and e.name else "Hovering"
    if a == "type":
        t = " ".join(str(act.get("text", "")).split())
        return f"Typing {t[:44]}{'…' if len(t) > 44 else ''}"
    return {"key": f"Pressing {act.get('keys', '')}", "scroll": f"Scrolling {act.get('dir', 'down')}",
            "drag": "Dragging", "open": f"Opening {act.get('target', '')}", "focus": f"Switching to {act.get('window', '')}",
            "point": "Pointing", "say": "Talking", "wait": "Waiting", "look": "Looking"}.get(a, a)
