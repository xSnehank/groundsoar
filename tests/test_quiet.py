"""How quiet can speech get before it stops working? Usage: test_quiet.py WAV_DIR"""
import os, sys, time, wave
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from groundsoar import speech
eng = speech.Engine(8179); eng.start(); got = []; seen = []
L = speech.Listener(eng, on_utterance=lambda t, i: got.append(t), on_speech=lambda: seen.append(1))
rng = np.random.default_rng(1)
def play(x):
    t0 = time.perf_counter()
    for i in range(0, len(x) - 319, 320):
        L.feed(x[i:i+320].tobytes()); time.sleep(max(0, t0 + (i + 320) / 16000 - time.perf_counter()))
bad = 0
try:
    clips = []
    for f in ("downloads", "reply"):
        with wave.open(f"{sys.argv[1]}/{f}.wav") as w: clips.append(np.frombuffer(w.readframes(w.getnframes()), np.int16) / 32768)
    db = lambda x: 10 * np.log10(np.percentile(np.mean(x[:len(x)//320*320].reshape(-1, 320) ** 2, 1), 90) + 1e-12)
    L.set_active(True)
    for level in (-15, -25, -32, -38, -44, -50, -56, -62):
        for x in clips:
            got.clear(); seen.clear(); y = np.concatenate([np.zeros(12000), x * 10 ** ((level - db(x)) / 20), np.zeros(28000)])
            y = y + rng.normal(0, 10 ** (-78 / 20), len(y)); play(np.clip(y * 32768, -32768, 32767).astype(np.int16)); time.sleep(1)
            want = "folder" if x is clips[0] else "send it"; ok = len([g for g in got if g]) == 1 and got[0].rstrip(".").endswith(want); bad += not ok
            print(f"{'PASS' if ok else 'FAIL'} speech at {level} dB: voice detected {len(seen)}x, heard {got}", flush=True)
    got.clear(); print("steady room noise at -62 dB:"); play((rng.normal(0, 10 ** (-62 / 20), 16000 * 15) * 32768).astype(np.int16)); time.sleep(1)
    ok = not any(got); bad += not ok; print("PASS" if ok else "FAIL", "no invented words", got)
finally: eng.stop()
sys.exit(bool(bad))
