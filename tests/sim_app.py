"""The whole app, end to end: recorded speech in, pretend desktop out. No real microphone, mouse or keyboard.
Usage: sim_app.py WAV_DIR (needs reply.wav, yes.wav, downloads.wav, dictate1.wav, dictate2.wav)"""
import os, sys, threading, time, wave
os.environ["QT_QPA_PLATFORM"] = "offscreen"; os.environ["QT_QPA_FONTDIR"] = r"C:\Windows\Fonts"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from pretend import Desk, FakeScreen, Hands
from groundsoar import app as M, config
config.save = lambda *_: None
config.FILE = config.ROOT / "no-config-in-tests.json"; config.DEFAULTS["wake"] = False  # sim_wake.py tests that
d = sys.argv[1]; rng = np.random.default_rng(3); noise = lambda n: rng.normal(0, 25, n).astype(np.int16)

class Mic:
    def __init__(s, sink, device): s.sink, s.q, s.on = sink, [], False; threading.Thread(target=s.run, daemon=True).start()
    def start(s): s.on = True
    def stop(s): s.on = False
    def say(s, name):
        with wave.open(f"{d}/{name}.wav") as w: x = np.frombuffer(w.readframes(w.getnframes()), np.int16)
        i = np.flatnonzero(np.abs(x) > 300); s.q.append(x[i[0]:]); return (i[-1] - i[0]) / 16000  # keep the quiet end of the last word
    def run(s):
        buf, t = np.zeros(0, np.int16), time.perf_counter()
        while True:
            if len(buf) < 320: buf = np.concatenate([buf, s.q.pop(0) if s.q else np.zeros(320, np.int16)])
            f, buf = buf[:320], buf[320:]
            if s.on: s.sink((np.clip(f.astype(int) + noise(320), -32768, 32767)).astype(np.int16).tobytes())
            t += 0.02; time.sleep(max(0, t - time.perf_counter()))

class NoKeys:
    def __init__(s, cfg, on): pass
    def start(s): pass

qt = QApplication([]); desk = Desk("mail"); hands = Hands(desk); log = []
real_type = hands.type_text; hands.type_text = lambda t, c=None: (log.append((time.perf_counter(), t)), real_type(t))
app = M.App(qt, FakeScreen(desk, hands), hands, Mic, NoKeys, lambda *a: ("Pretend mic", {}))
seen = []; app.event.connect(lambda e, x: seen.append((time.perf_counter(), e, x)))
def wait(f, s=30):
    end = time.monotonic() + s
    while not f():
        if time.monotonic() > end: return False
        time.sleep(0.005)
    return True
last = lambda e: next((t for t, k, _ in reversed(seen) if k == e), 0)
res = []
def script():
    ui = lambda f: QTimer.singleShot(0, app, f)
    try:
        res.append(("speech engine started", wait(lambda: app.mode == "muted")))
        ui(app.toggle_mic); wait(lambda: app.mode == "listening"); time.sleep(4)
        n = app.mic.say("downloads"); t = time.perf_counter() + n; wait(lambda: any(x[0] == "open" for x in desk.log))
        res.append((f"instant command: opened {(time.perf_counter()-t)*1000:.0f}ms after last sound", desk.log[-1:] == [("open", "my downloads folder")])); time.sleep(1.5)
        n = app.mic.say("question"); t = time.perf_counter() + n
        wait(lambda: last("answer")); a = time.perf_counter() - t; wait(lambda: not app.agent.busy); b = time.perf_counter() - t; time.sleep(0.5)
        parts = sum(1 for _, e, x in seen if e == "answer" and x["partial"]); text = app.panel.page.toPlainText()
        res.append((f"question: answer starts {a:.2f}s, complete {b:.2f}s, grew {parts} times, {len(text.split())} words", app.panel.isVisible() and parts > 2 and "blue" in text))
        time.sleep(9); res.append(("answer still there 9s later, bar says how to close it", app.panel.isVisible() and app.bar.main == 'Say "okay" to close'))
        app.mic.say("downloads"); wait(lambda: len([x for x in desk.log if x[0] == "open"]) > 1, 8); time.sleep(1)
        res.append(("answer stays while other commands run", app.panel.isVisible()))
        n = app.mic.say("okay"); t = time.perf_counter() + n; ok = wait(lambda: not app.panel.isVisible(), 6)
        res.append((f'"okay" closes it, {(time.perf_counter()-t)*1000:.0f}ms after the word', ok and not app.agent.busy)); time.sleep(1)
        app.mic.say("question2"); wait(lambda: last("answer") > t + 1 and app.panel.isVisible()); app.mic.say("goaway"); ok = wait(lambda: not app.panel.isVisible(), 8)
        wait(lambda: not app.agent.busy); time.sleep(1); res.append(('"go away" closes it, and a half-written answer does not come back', ok and not app.panel.isVisible()))
        n = app.mic.say("reply"); t = time.perf_counter() + n
        wait(lambda: ("click", "Reply") in desk.log); a = time.perf_counter() - t
        asked = wait(lambda: last("confirm")); b = time.perf_counter() - t; before = desk.scene; time.sleep(0.5)
        n = app.mic.say("yes"); t2 = time.perf_counter() + n; sent = wait(lambda: desk.scene == "sent", 10); c = time.perf_counter() - t2
        res.append((f"Claude task: first click {a:.2f}s, whole draft ready and asking {b:.2f}s, sent {c*1000:.0f}ms after 'yes'", asked and before == "reply" and sent))
        wait(lambda: not app.agent.busy); time.sleep(0.5); desk.scene, desk.body = "reply", ""; desk.focus_name = "Message body"; log.clear()
        ui(app.toggle_dictation); wait(lambda: app.mode == "dictating"); time.sleep(0.3)
        s0 = time.perf_counter(); n = app.mic.say("dictate1"); time.sleep(n + 2.2); n2 = app.mic.say("dictate2"); time.sleep(n2 + 2.2)
        during = sum(1 for t, _ in log if t < s0 + n)
        res.append((f"dictation: first word typed {(log[0][0]-s0)*1000:.0f}ms after speech began, {during} bursts typed while still talking: {desk.body!r}", during > 3))
        ui(app.toggle_dictation); wait(lambda: app.mode == "listening"); desk.focus_name = "Password"; k = len(log)
        ui(app.toggle_dictation); time.sleep(0.5); app.mic.say("dictate2"); time.sleep(3)
        res.append(("refuses to dictate into a password box", len(log) == k and last("refused") > 0))
        res.append(("microphone turned off after refusing", app.mode == "muted" and not any(e == "heard" and "anything else" in x["text"] for _, e, x in seen)))
        k = len(seen); app.mic.say("downloads"); time.sleep(2.5)
        res.append(("hears nothing while the microphone is off", app.mode == "muted" and len(seen) == k and not app.mic.on))
        res.append(("soft last word kept", any(e == "heard" and x["text"].rstrip(".").endswith("send it") for _, e, x in seen)))
    except Exception as e: import traceback; traceback.print_exc(); res.append((repr(e), False))
    ui(app.quit)
threading.Thread(target=script, daemon=True).start(); qt.exec()
for name, ok in res: print("PASS" if ok else "FAIL", name)
if not all(ok for _, ok in res): print([(e, x) for _, e, x in seen if e not in ("live",)][-25:], desk.log)
