"""Speech keeps working when the NVIDIA card is off, or goes off while running. Uses the real speech engine with the card hidden.
Usage: test_engine.py WAV_DIR (needs downloads.wav, reply.wav)"""
import os, sys, threading, time, wave
os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from groundsoar import speech

d = sys.argv[1]; bad = 0
def check(name, ok, more=""):
    global bad
    bad += not ok; print("PASS" if ok else "FAIL", name, more, flush=True)

# Which one is tried, without running anything
class Pretend(speech.Engine):
    def __init__(s, broken): super().__init__(); s.broken, s.tried = broken, []
    def _launch(s, on, *extra):
        s.tried.append((on, extra))
        if on in s.broken: raise RuntimeError("stopped")
        s.on = on
e = Pretend(()); e.start(); check("card is used when it works", e.tried == [("graphics card", ())])
e = Pretend(("graphics card",)); e.start(); check("processor is used when it doesn't", e.on == "processor" and e.tried[1] == ("processor", ("--device", "cpu")))
e = Pretend(("graphics card", "processor"))
try: e.start(); check("says so when neither works", False)
except RuntimeError: check("says so when neither works", True)

eng = speech.Engine(); t = time.perf_counter(); eng.start()
check("starts without the card", eng.on == "processor", f"in {time.perf_counter()-t:.1f}s")
got, trouble, ev = [], [], threading.Event()
L = speech.Listener(eng, on_utterance=lambda x, i: x and (got.append(x), ev.set()), on_trouble=lambda: trouble.append(1))
rng = np.random.default_rng(1); noise = lambda n: rng.normal(0, 25, n).astype(np.int16)
def say(name):
    got.clear(); ev.clear()
    with wave.open(f"{d}/{name}.wav") as w: x = np.frombuffer(w.readframes(w.getnframes()), np.int16)
    x = np.concatenate([np.clip(x + noise(len(x)), -32768, 32767).astype(np.int16), noise(16000 * 12)]); t0 = time.perf_counter()
    for i in range(0, len(x) - 319, 320):  # a microphone never stops sending, so the room goes on until the request arrives
        L.feed(x[i:i+320].tobytes()); time.sleep(max(0, t0 + (i + 320) / 16000 - time.perf_counter()))
        if ev.is_set(): break
    time.sleep(0.3); return " ".join(got).lower()
try:
    L.set_active(True); time.sleep(0.5)
    check("hears a request", "downloads folder" in say("downloads"), repr(got))
    eng.proc.kill(); eng.proc.wait(); time.sleep(0.5)
    check("engine lost between requests: the next one is still heard whole", "reply to sarah" in say("reply") and "send it" in got[-1].lower(), repr(got))
    check("and nobody is told to restart anything", not trouble)
    old = eng.proc; eng.failed(); check("one error is not a reason to restart", old.poll() is None)
    eng.failed(); time.sleep(0.5); check("two in a row are", old.poll() is not None)
    check("and it hears again", "downloads folder" in say("downloads"), repr(got))
finally: eng.stop()
time.sleep(3); check("stays closed once closed", eng.proc.poll() is not None)
print("OK" if not bad else f"{bad} failed"); sys.exit(bool(bad))
