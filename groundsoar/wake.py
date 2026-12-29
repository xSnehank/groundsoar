"""Hears "Hey Stella" and "goodbye Stella" while everything else is off. Works on this PC only and keeps nothing.

A small model made for this (sherpa-onnx keyword spotting) listens for these phrases and nothing else. The sound from the
phrase on then goes to the speech engine, which has to agree, and writes down the request."""
from __future__ import annotations

import collections
import difflib
import os
import queue
import re
import struct
import tempfile
import threading
import time

import numpy as np

from . import config

BYTES = 32000            # a second of 16 kHz, 16-bit sound
BOOST, SURE = 2.5, 0.02  # how eagerly it hears the phrase, tried on many voices in quiet, echoing and noisy rooms
LEVEL = -20.0            # it hears best at an even volume, neither quiet nor loud
BEFORE = 30              # pieces of 20 ms that it hears from before a sound
APART = (0.08, 0.16, 0.24, 0.32)  # it works in blocks of 0.32 s and can miss a word cut in two, so four run side by side
GREETING = {"hey", "hay", "hi", "he", "here", "hello", "a", "eh", "ay", "k", "okay"}  # ways the engine writes a quick "hey"
PLAIN = {"hey", "hi", "hello", "okay", "ok"}
FAREWELL = {"goodbye", "bye", "by", "buy"}
POLITE = {"ok", "okay", "alright", "right", "thanks", "thank", "you", "and", "now", "then", "please", "well", "bye"}


def _like(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def after(phrase: str, text: str, reach: int = 0) -> str | None:
    """What follows the phrase in text, or None when text doesn't begin with it. reach: words allowed before it."""
    want = phrase.lower().split()
    words = list(re.finditer(r"[^\s,.!?]+", text))
    for i in range(min(reach + 1, len(words) - len(want) + 1)):
        got = words[i:i + len(want)]
        if all(_like(g[0].lower(), w) >= 0.84 or any(w in s and g[0].lower() in s for s in (GREETING, FAREWELL)) for g, w in zip(got, want)):
            # "A stellar performance": with a greeting that was only guessed, the name has to be right.
            if len(want) == 1 or got[0][0].lower() in PLAIN | FAREWELL | {want[0]} or got[-1][0].lower() == want[-1]:
                return text[got[-1].end():].lstrip(" ,.!?")
    return None


def someone_else(phrase: str, text: str) -> bool:
    """True when text plainly calls another name: "Hey Stephen, are you coming"."""
    words = re.findall(r"[^\s,.!?]+", text.lower())
    return len(words) > 1 and words[0] in PLAIN and _like(words[1], phrase.split()[-1]) < 0.6


def nearly(phrase: str, text: str) -> str | None:
    """What follows the phrase when it was written down wrong: "Hastilla, open Spotify". Only for sound in which the
    small model heard it. "Hey still a long way to go" isn't it: a wrong spelling still has to end like the name."""
    want, words = phrase.lower().replace(" ", ""), list(re.finditer(r"[^\s,.!?]+", text))
    if someone_else(phrase, text):
        return None
    for n in range(1, min(len(phrase.split()), len(words)) + 1):
        got = "".join(w[0].lower() for w in words[:n])
        if got[-1] == want[-1] and _like(got, want) >= 0.7:
            return text[words[n - 1].end():].lstrip(" ,.!?")
    whole = "".join(w[0].lower() for w in words)
    return "" if len(words) <= len(phrase.split()) and _like(whole, want) >= 0.65 else None


def is_bye(phrase: str, text: str) -> bool:
    """True when text is only a goodbye: "okay, goodbye Stella", but not "tell her goodbye Stella"."""
    if not phrase:
        return False
    words = re.findall(r"[^\s,.!?]+", re.sub(r"\bgood[ -]bye\b", "goodbye", text.lower()))
    while words and words[0] in POLITE and (words[0] != "bye" or words[1:2] and words[1] in FAREWELL):
        words.pop(0)
    rest = after(phrase, " ".join(words))
    return rest is not None and all(w in POLITE for w in rest.split())


class Wake:
    """feed() it the microphone. on_maybe(bye) is called when it hears a phrase; from then on it holds the
    sound until release() passes it on, or arm() drops it and starts again."""

    def __init__(self, phrase: str, on_maybe, on_broken=lambda why: None, bye: str = ""):
        self.phrase, self.bye, self.on_maybe, self.on_broken = phrase.lower(), bye.lower(), on_maybe, on_broken
        self.on = False
        self.works = True
        self.lock = threading.Lock()
        self.recent: collections.deque = collections.deque(maxlen=250)  # the last 5 seconds
        self.held: collections.deque | None = None
        self.fed = 0
        self.sound: queue.Queue = queue.Queue()
        threading.Thread(target=self._run, daemon=True, name="wake").start()

    def arm(self) -> None:
        with self.lock:
            self.recent.clear()
            self.sound.put((b"", self.fed))  # what came before doesn't count
            self.held, self.on = None, True

    def disarm(self) -> None:
        with self.lock:
            self.recent.clear()
            self.held, self.on = None, False

    def feed(self, pcm: bytes) -> bool:
        """False when it isn't listening, so the sound is someone else's."""
        with self.lock:
            if not self.on:
                return False
            if self.held is not None:
                self.held.append((pcm, time.perf_counter()))
                return True
            self.recent.append((pcm, time.perf_counter(), self.fed))
            self.sound.put((pcm, self.fed))
            self.fed += len(pcm)
            return True

    def release(self, begin, put) -> None:
        """Hand over the sound from just before the phrase. begin(frames) runs first; later sound isn't ours
        any more."""
        with self.lock:
            held = list(self.held or ())
            begin([pcm for pcm, _ in held])
            for pcm, at in held:
                put(pcm, at)
            self.recent.clear()
            self.held, self.on = None, False

    def close(self) -> None:
        self.disarm()
        self.sound.put((None, 0))

    def _heard(self, start: float, bye: bool) -> None:
        with self.lock:
            if not self.on or self.held is not None:
                return
            kept = [(p, t) for p, t, n in self.recent if n >= start - 0.4 * BYTES]
            self.held = collections.deque(kept, maxlen=1500)  # 30 seconds, plenty for the engine to start
        self.on_maybe(bye)

    # ------------------------------------------------------------ the model

    def _run(self) -> None:
        try:
            self._listen(self._load())
        except Exception as e:
            self.works = False
            self.disarm()
            print("wake phrase:", repr(e)[:300], flush=True)
            self.on_broken(str(e))

    def _load(self):
        folder = config.RUNTIME / "wake"
        parts = {}
        for name in ("encoder", "decoder", "joiner"):
            found = sorted(folder.glob(f"{name}*.onnx"), key=lambda f: "int8" in f.name)
            if not found:
                raise FileNotFoundError(f"The wake phrase model is missing: {folder}")
            parts[name] = str(found[0])
        import sherpa_onnx
        pieces = _pieces((folder / "bpe.model").read_bytes())
        self.byes = {self.bye, re.sub(r"^goodbye\b", "bye", self.bye)} - {""}
        lines = [f"{' '.join(_split(p, pieces))} :{BOOST} #{SURE} @{p.replace(' ', '_')}" for p in [self.phrase, *sorted(self.byes)]]
        fd, path = tempfile.mkstemp(".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        try:
            return sherpa_onnx.KeywordSpotter(tokens=str(folder / "tokens.txt"), keywords_file=path, num_threads=1, **parts)
        finally:
            os.unlink(path)

    def _listen(self, spotter) -> None:
        from .speech import Booster, Vad
        vad, level, before = Vad(), Booster(LEVEL, -30), collections.deque(maxlen=BEFORE)
        level.speech = -32.0  # a guess at how loud they are, until they have spoken
        streams, quiet = [], 0  # each with where its sound begins
        while True:
            pcm, at = self.sound.get()
            if pcm is None:
                return
            if not pcm:
                streams = []
                before.clear()
                continue
            loud = vad(np.frombuffer(pcm, np.int16))
            quiet = 0 if loud else quiet + 1
            fresh = [pcm]
            if not streams:                   # nothing to do in a silent room
                before.append((pcm, at))
                if not loud:
                    continue
                for late in APART:
                    streams.append((spotter.create_stream(), before[0][1] - late * BYTES))
                    streams[-1][0].accept_waveform(16000, np.zeros(int(late * 16000), np.float32))
                fresh = [p for p, _ in before]
                before.clear()
            for p in fresh:
                x = np.frombuffer(level(p, loud), np.int16).astype(np.float32) / 32768
                for stream, _ in streams:
                    stream.accept_waveform(16000, x)
            for stream, begin in streams:
                said = ""
                while not said and spotter.is_ready(stream):
                    spotter.decode_stream(stream)
                    said = spotter.get_result(stream).replace("_", " ")
                if said:
                    first = (spotter.timestamps(stream) or [0])[0]
                    streams = []
                    self._heard(begin + first * BYTES, said in self.byes)
                    break
            if quiet > 50:
                streams = []


def _pieces(model: bytes) -> dict[str, float]:
    """The word pieces the model knows, and how likely each is, from its SentencePiece file."""
    def number(b, i):
        n = shift = 0
        while True:
            n |= (b[i] & 127) << shift
            shift += 7
            i += 1
            if b[i - 1] < 128:
                return n, i

    def fields(b):
        i = 0
        while i < len(b):
            tag, i = number(b, i)
            if tag & 7 == 0:
                value, i = number(b, i)
            else:
                size, i = number(b, i) if tag & 7 == 2 else (4 if tag & 7 == 5 else 8, i)
                value, i = b[i:i + size], i + size
            yield tag >> 3, value

    out = {}
    for kind, value in fields(model):
        if kind == 1:
            piece = dict(fields(value))
            out[piece[1].decode()] = struct.unpack("<f", piece[2])[0] if 2 in piece else 0.0
    return out


def _split(phrase: str, pieces: dict[str, float]) -> list[str]:
    """The likeliest way to build the phrase from the model's pieces."""
    text = "\u2581" + phrase.upper().replace(" ", "\u2581")
    best: list = [(0.0, [])] + [None] * len(text)
    for end in range(1, len(text) + 1):
        for start in range(max(0, end - 16), end):
            piece = text[start:end]
            if best[start] and piece in pieces and (best[end] is None or best[start][0] + pieces[piece] > best[end][0]):
                best[end] = best[start][0] + pieces[piece], best[start][1] + [piece]
    if not best[-1]:
        raise ValueError(f'"{phrase}" has letters that the wake phrase model doesn\'t know. Use plain English words')
    return best[-1][1]
