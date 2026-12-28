"""Leaves the listener idle, as a real person does, then speaks. Usage: test_idle.py WAV_DIR [seconds ...]"""
import os, sys, time, wave
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from groundsoar import speech
eng = speech.Engine(8179); eng.start(); got = []; seen = []
L = speech.Listener(eng, on_utterance=lambda t, i: got.append(t), on_speech=lambda: seen.append(1))
rng = np.random.default_rng(1); noise = lambda n: rng.normal(0, 25, n).astype(np.int16)
def play(x):
    t0 = time.perf_counter()
    for i in range(0, len(x) - 319, 320):
        L.feed(x[i:i+320].tobytes()); time.sleep(max(0, t0 + (i + 320) / 16000 - time.perf_counter()))
bad = 0
try:
    with wave.open(sys.argv[1] + "/downloads.wav") as w: x = np.frombuffer(w.readframes(w.getnframes()), np.int16)
    for idle in [float(a) for a in sys.argv[2:]] or [2, 25, 35, 70]:
        L.set_active(False); time.sleep(idle); L.set_active(True); got.clear(); seen.clear()
        play(np.concatenate([noise(8000), x, noise(24000)])); time.sleep(4)
        ok = any("downloads" in g for g in got); bad += not ok
        print(f"{'PASS' if ok else 'FAIL'} after {idle:.0f}s idle: voice detected {len(seen)}x, heard {got}", flush=True)
finally: eng.stop()
sys.exit(bool(bad))
