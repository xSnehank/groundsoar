"""Asleep until called: recorded speech in, pretend desktop out. No real microphone, mouse or keyboard.
Usage: sim_wake.py WAV_DIR (needs wake.wav "Hey Stella", wakecmd.wav "Hey Stella, open my downloads folder", downloads.wav,
bye.wav "Goodbye Stella", bye2.wav "Okay, goodbye Stella", and no1.wav, no2.wav ... with anything that isn't the phrase)"""
import glob, os, sys, tempfile, threading, time, wave
from pathlib import Path
os.environ["QT_QPA_PLATFORM"] = "offscreen"; os.environ["QT_QPA_FONTDIR"] = r"C:\Windows\Fonts"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from pretend import Desk, FakeScreen, Hands
from groundsoar import app as M, config
config.save = lambda *_: None
config.FILE = config.ROOT / "no-config-in-tests.json"; config.ROOT = Path(tempfile.mkdtemp())
config.DEFAULTS.update(microphone="Pretend mic", wake_seconds=4, sleep_minutes=0.1)
d = sys.argv[1]; rng = np.random.default_rng(3); quiet = float(sys.argv[2]) if len(sys.argv) > 2 else 1

class Mic:
    def __init__(s, sink, device): s.sink, s.q, s.on = sink, [], False; threading.Thread(target=s.run, daemon=True).start()
    def start(s): s.on = True
    def stop(s): s.on = False
    def restart(s): s.on = True
    def say(s, name, pause=0.0):
        with wave.open(f"{d}/{name}.wav") as w: x = np.frombuffer(w.readframes(w.getnframes()), np.int16)
        i = np.flatnonzero(np.abs(x) > 300); s.q.append(np.concatenate([np.zeros(int(16000 * pause), np.int16), (x[i[0]:] * quiet).astype(np.int16)]))
        return pause + (i[-1] - i[0]) / 16000
    def run(s):
        buf, t = np.zeros(0, np.int16), time.perf_counter()
        while True:
            if len(buf) < 320: buf = np.concatenate([buf, s.q.pop(0) if s.q else np.zeros(320, np.int16)])
            f, buf = buf[:320], buf[320:]
            if s.on: s.sink(np.clip(f + rng.normal(0, 25, 320), -32768, 32767).astype(np.int16).tobytes())
            t += 0.02; time.sleep(max(0, t - time.perf_counter()))

class NoKeys:
    def __init__(s, cfg, on): pass
    def start(s): pass

qt = QApplication([]); qt.setQuitOnLastWindowClosed(False); desk = Desk("mail"); hands = Hands(desk)
app = M.App(qt, FakeScreen(desk, hands), hands, Mic, NoKeys, lambda *a: ("Pretend mic", {}), asleep=True)
seen = []; app.event.connect(lambda e, x: seen.append((time.perf_counter(), e, x)))
def wait(f, s=20):
    end = time.monotonic() + s
    while not f():
        if time.monotonic() > end: return False
        time.sleep(0.005)
    return True
def count(e): return sum(1 for _, k, _ in seen if k == e)
opened = lambda: sum(1 for x in desk.log if x[0] == "open")
off = lambda: not (app.engine.proc and app.engine.proc.poll() is None)
res = []
def check(name, ok): res.append(ok); print("PASS" if ok else "FAIL", name, flush=True)
def script():
    ui = lambda f, *a: QTimer.singleShot(0, app, lambda: f(*a))
    others = sorted(Path(f).stem for f in glob.glob(d + "/no*.wav"))
    try:
        time.sleep(3)
        check("asleep: no bar, no speech engine, no Claude, only the ear", app.mode == "asleep" and off() and not app.bar.isVisible()
              and app.mic.on and not app.agent.brain.spare)
        for n in others:
            before = count("maybe"); time.sleep(app.mic.say(n) + 1); looked = count("maybe") > before
            wait(lambda: app.mode == "asleep"); time.sleep(0.3)
            check(f"{n}: stays asleep{', after a closer look' if looked else ''}", app.mode == "asleep" and off() and not app.bar.isVisible())
        check("none of those words went anywhere", not count("live") and not count("heard"))
        n = app.mic.say("wakecmd"); t = time.perf_counter() + n; ok = wait(lambda: opened() == 1)
        check(f"asleep, called with a request in one breath: done {time.perf_counter()-t:.2f}s after it", ok and desk.log[-1] == ("open", "my downloads folder"))
        check("the bar is there and listening", app.bar.isVisible() and app.mode == "listening")
        check("the phrase isn't part of the request", not any("stella" in x.get("text", "").lower() for _, e, x in seen if e in ("live", "heard")))
        check("microphone back to only the phrase once it has been quiet", wait(lambda: app.mode == "muted", 9) and app.mic.on and app.wake.on)
        k = len(seen); time.sleep(app.mic.say("downloads") + 2); check("a request without the phrase is ignored", opened() == 1 and not any(e == "live" for _, e, _ in seen[k:]))
        for n in others: time.sleep(app.mic.say(n) + 1.5)
        wait(lambda: not app.checking); check("so is everything else", app.mode == "muted" and not any(e in ("live", "heard") for _, e, _ in seen[k:]))
        n = app.mic.say("wake"); t = time.perf_counter() + n; ok = wait(lambda: app.mode == "listening", 6); a = time.perf_counter() - t
        check(f"awake, called: listening {a:.2f}s after the phrase", ok); time.sleep(0.6)
        app.mic.say("downloads"); check("then does what is asked", wait(lambda: opened() == 2, 8))
        away = lambda: app.mode == "muted" and not app.bar.isVisible() and not app.panel.isVisible()
        n = app.mic.say("bye"); t = time.perf_counter() + n; ok = wait(away, 6); a = time.perf_counter() - t
        check(f"goodbye while listening: bar gone {a:.2f}s after it, still ready to be called", ok and app.mic.on and app.wake.on and not off())
        time.sleep(0.5); n = app.mic.say("wake"); t = time.perf_counter() + n; ok = wait(lambda: app.mode == "listening" and app.bar.isVisible(), 6)
        check(f"called again: bar back {time.perf_counter()-t:.2f}s after the phrase", ok)
        wait(lambda: app.mode == "muted", 9); check("quiet: the bar stays until goodbye", app.bar.isVisible())
        for n in others: time.sleep(app.mic.say(n) + 1.5)
        wait(lambda: not app.checking); check("nothing else hides it", app.bar.isVisible())
        n = app.mic.say("bye2"); t = time.perf_counter() + n; ok = wait(away, 6); check(f"goodbye while only waiting: bar gone {time.perf_counter()-t:.2f}s after it", ok)
        check("goodbye is never a request", not any("bye" in x.get("text", "").lower() for _, e, x in seen if e == "heard"))
        k = count("goodbye"); app.mic.say("bye"); time.sleep(4); check("a second goodbye changes nothing", away() and count("goodbye") == k)
        check("then everything is put away by itself", wait(lambda: app.mode == "asleep" and off(), 12))
        app.mic.say("bye"); time.sleep(4); check("goodbye doesn't wake it", app.mode == "asleep" and off() and not app.bar.isVisible())
        app.mic.say("wake"); check("the phrase does", wait(lambda: app.mode == "listening" and app.bar.isVisible())); time.sleep(0.6)
        ui(app.sleep); check("put to sleep", wait(lambda: app.mode == "asleep") and wait(off, 3) and not app.bar.isVisible()); time.sleep(1)
        app.mic.say("wake"); n = app.mic.say("downloads", 1.2)
        check("asleep, called, and the request comes while it is still loading", wait(lambda: opened() == 3))
        ui(app.sleep); wait(lambda: app.mode == "asleep"); time.sleep(0.5); ui(app.toggle_mic); ok = wait(lambda: app.mode == "listening"); time.sleep(6)
        check("the shortcut wakes it too, and then the microphone stays on", ok and app.mode == "listening")
        ui(app.toggle_mic); wait(lambda: app.mode == "muted"); check("resting bar says what to say", wait(lambda: app.bar.main == 'Say "Hey Stella"', 3))
        ui(app.set_wake, False); time.sleep(0.5); check("turned off: the microphone is really off", not app.mic.on and app.bar.main == "Microphone off")
        ui(app.set_wake, True); time.sleep(1.5); app.mic.say("wake"); check("and on again", wait(lambda: app.mode == "listening", 6))
    except Exception: import traceback; traceback.print_exc(); res.append(False)
    ui(app.quit)
threading.Thread(target=script, daemon=True).start(); qt.exec()
if not all(res): print([(e, x) for _, e, x in seen][-25:], desk.log)
sys.exit(not all(res))
