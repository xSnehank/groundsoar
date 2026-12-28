"""Picks the right microphone out of several. Usage: test_find_mic.py WAV_DIR"""
import os, sys, threading, time, wave
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from groundsoar import speech
rng = np.random.default_rng(2)
with wave.open(sys.argv[1] + "/downloads.wav") as w: V = np.frombuffer(w.readframes(w.getnframes()), np.int16) / 32768
def mic(kind):
    n = 16000 * 14; x = np.zeros(n)
    if kind == "hum": x = rng.normal(0, 10 ** (-45 / 20), n)
    if kind == "clicks": x[::4000] = 0.5
    if kind in ("faint", "clear"): x = rng.normal(0, 10 ** (-80 / 20), n); x[24000:24000 + len(V)] += V * (0.01 if kind == "faint" else 0.5)
    return np.clip(x * 32768, -32768, 32767).astype(np.int16)
class S:
    def __init__(s, x, put): s.go = True; threading.Thread(target=s.run, args=(x, put), daemon=True).start()
    def run(s, x, put):
        t = time.perf_counter()
        for i in range(0, len(x), 320):
            if not s.go: return
            put(x[i:i+320].tobytes()); t += 0.02; time.sleep(max(0, t - time.perf_counter()))
    def stop(s): s.go = False
    def close(s): pass
eng = speech.Engine(8179); eng.start(); bad = 0
try:
    for kinds, want in ((["silent", "hum", "faint"], "faint"), (["faint", "clear"], "clear"), (["clicks", "clear", "silent"], "clear"), (["silent", "hum", "clicks"], None)):
        t = time.perf_counter(); got, seen = speech.find_microphone(eng, names=kinds, opener=lambda sinks: [S(mic(k), p) for k, p in sinks.items()])
        bad += got != want; print("PASS" if got == want else "FAIL", kinds, "->", got, f"{time.perf_counter()-t:.1f}s")
    names = [n for _, n in speech.microphones()]; got = {n: 0 for n in names}
    st = speech.open_all({n: (lambda b, n=n: got.__setitem__(n, got[n] + 1)) for n in names}); time.sleep(1); [(s.stop(), s.close()) for s in st]
    ok = st and all(v > 20 for v in got.values()); bad += not ok; print("PASS" if ok else "FAIL", "real microphones open together:", got)
finally: eng.stop()
sys.exit(bool(bad))
