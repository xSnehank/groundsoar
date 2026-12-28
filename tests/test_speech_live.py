"""Plays recorded speech through the real listener at real speed. Usage: test_speech_live.py WAV_DIR"""
import os, sys, time, wave, threading, statistics as st
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from groundsoar import speech

d = sys.argv[1]
eng = speech.Engine(8178); t = time.perf_counter(); eng.start(); print(f"engine ready in {time.perf_counter()-t:.1f}s")
got, first, ev = [], [], threading.Event()
def on_utt(text, info): got.append((text, info, time.perf_counter())); ev.set()
quick = {"stop", "open my downloads folder"}
L = speech.Listener(eng, on_utterance=on_utt, on_text=lambda t, dic: first.append(time.perf_counter()),
                    is_quick=lambda t: t.lower().strip(".") in quick)
rng = np.random.default_rng(1)
noise = lambda n: (rng.normal(0, 25, n)).astype(np.int16)
def play(x):
    t0 = time.perf_counter()
    for i in range(0, len(x) - 319, 320):
        L.feed(x[i:i+320].tobytes()); dt = t0 + (i + 320) / 16000 - time.perf_counter()
        if dt > 0: time.sleep(dt)
try:
    L.feed(b"\0" * 640); assert L.frames.empty(), "audio was accepted while muted"
    L.set_active(True); play(noise(16000)); lat = []; bad = 0
    for i in range(6):
        with wave.open(f"{d}/{i}.wav") as w: x = np.frombuffer(w.readframes(w.getnframes()), np.int16).copy()
        ref = open(f"{d}/{i}.txt").read().strip().rstrip(".?")
        idx = np.flatnonzero(np.abs(x) > 300); n = idx[-1] - idx[0]; x = x[idx[0]:]; x = np.clip(x + noise(len(x)), -32768, 32767).astype(np.int16)
        ev.clear(); got.clear(); first.clear(); s = time.perf_counter(); end = s + n / 16000
        play(np.concatenate([x, noise(24000)])); ev.wait(2)
        text, _, at = got[0]; ok = text.rstrip(".?").lower() == ref.lower() and len(got) == 1; bad += not ok; lat.append((at - end) * 1000)
        print(f"{'ok ' if ok else 'BAD'} live text +{(first[0]-s)*1000:.0f}ms | request ready {lat[-1]:.0f}ms after last sound | {[g[0] for g in got]}")
    ev.clear(); got.clear(); play(noise(32000)); print("silence produced:", [g[0] for g in got])
    print(f"median {st.median(lat):.0f}ms, wrong {bad}/6")
finally: eng.stop()
