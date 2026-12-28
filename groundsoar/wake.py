"""Hears "Hey Stella" and "goodbye Stella" while everything else is off. Works on this PC only and keeps nothing.

Two steps. The small speech recogniser that comes with Windows listens all the time, for these phrases and nothing else.
It is light but easily fooled, so when it thinks it heard the phrase, the sound since then goes to the speech engine,
which decides (see Listener.gate in speech.py). Nothing is shown or acted on until it agrees."""
from __future__ import annotations

import collections
import ctypes as C
import ctypes.wintypes as W
import difflib
import os
import queue
import re
import threading
import time

BYTES = 32000            # a second of 16 kHz, 16-bit sound
SURE = 0.5
GREETING = {"hey", "hay", "hi", "he", "here", "hello", "a", "eh", "ay", "k", "okay"}  # ways the engine writes a quick "hey"
# Other ways a sentence can go on after "hey". Without them the recogniser hears the phrase in all of these.
OTHERS = ("sweetheart", "steve", "steven", "stephen", "stacy", "still a", "still", "stay", "stop", "siri", "alexa",
          "google", "there", "guys", "what", "that", "you", "is", "it", "tell her", "style", "stanley")
FAREWELL = {"goodbye", "bye", "by", "buy"}
BYES = ("goodbye", "goodbye everyone", "goodbye for now", "goodbye steve", "goodbye steven", "goodbye to", "good boy", "good day",
        "bye", "bye bye", "by the")
POLITE = {"ok", "okay", "alright", "right", "thanks", "thank", "you", "and", "now", "then", "please", "well", "bye"}


def after(phrase: str, text: str, reach: int = 0) -> str | None:
    """What follows the phrase in text, or None when text doesn't begin with it. reach: words allowed before it."""
    want = phrase.lower().split()
    words = list(re.finditer(r"[^\s,.!?]+", text))
    like = lambda a, b: difflib.SequenceMatcher(None, a, b).ratio()
    for i in range(min(reach + 1, len(words) - len(want) + 1)):
        got = words[i:i + len(want)]
        if all(like(g[0].lower(), w) >= 0.84 or any(w in s and g[0].lower() in s for s in (GREETING, FAREWELL)) for g, w in zip(got, want)):
            return text[got[-1].end():].lstrip(" ,.!?")
    return None


def only_name(phrase: str, text: str) -> bool:
    """A soft "hey" can get lost, leaving just the name."""
    return after(phrase.split()[-1], text) == ""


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
    """feed() it the microphone. on_maybe(bye) is called when it thinks it heard a phrase; from then on it holds the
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
            self.fed += len(pcm)
            self.sound.put(pcm)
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
        self.sound.put(None)

    def _heard(self, start: int, bye: bool) -> None:
        with self.lock:
            if not self.on or self.held is not None:
                return
            kept = [(p, t) for p, t, n in self.recent if n >= start - 0.4 * BYTES]
            self.held = collections.deque(kept, maxlen=1500)  # 30 seconds, plenty for the engine to start
        self.on_maybe(bye)

    # ------------------------------------------------------------ Windows' recogniser

    def _run(self) -> None:
        try:
            self._recognise()
        except Exception as e:
            self.works = False
            self.disarm()
            print("wake phrase:", repr(e)[:300], flush=True)
            self.on_broken(str(e))

    def _recognise(self) -> None:
        import comtypes
        import comtypes.client as cc
        comtypes.CoInitialize()
        S = cc.GetModule(os.path.join(os.environ["SystemRoot"], r"System32\Speech\Common\sapi.dll"))
        make = lambda name, kind: cc.CreateObject("SAPI." + name, interface=kind)

        rec = make("SpInprocRecognizer", S.ISpeechRecognizer)
        rec.SetPropertyNumber("AdaptationOn", 0)  # don't let it learn from what it hears
        form = make("SpAudioFormat", S.ISpeechAudioFormat)
        form.Type = 18                            # 16 kHz, 16-bit, mono
        stream = make("SpCustomStream", S.ISpeechCustomStream)
        stream.Format = form
        source = _source(self.sound)
        stream.BaseStream = source.QueryInterface(comtypes.IUnknown)
        rec.AllowAudioInputFormatChangesOnNextSet = False
        rec.AudioInputStream = stream

        ctx = rec.CreateRecoContext()
        grammar = ctx.CreateGrammar(1)
        rule = grammar.Rules.Add("wake", 1 | 32, 1)  # top level, changeable
        first, _, name = self.phrase.rpartition(" ")
        close = lambda o: difflib.SequenceMatcher(None, o, name).ratio() > 0.6
        byes = {self.bye, re.sub(r"^goodbye\b", "bye", self.bye)} - {""}
        byes |= {f"{a} {b}" for a in ("okay", "alright", "thanks", "thank you") for b in byes}
        for p in {self.phrase, *byes, *(f"{first} {o}" for o in OTHERS if first and not close(o)), *(BYES if byes else ())}:
            rule.InitialState.AddWordTransition(None, p, " ", 1, "", 0, None, 1.0)
        grammar.Rules.Commit()

        wake = self

        class Events:
            def Recognition(self, _stream, _pos, _kind, result):
                info = result.PhraseInfo
                words = [info.Elements.Item(i) for i in range(info.Elements.Count)]
                said = " ".join(w.DisplayText for w in words).lower()
                if (said == wake.phrase or said in byes) and min(w.EngineConfidence for w in words) >= SURE:
                    wake._heard(int(info.AudioStreamPosition), said in byes)

        link = cc.GetEvents(ctx, Events(), interface=S._ISpeechRecoContextEvents)
        grammar.CmdSetRuleState("wake", 1)
        user, msg = C.WinDLL("user32"), W.MSG()
        while not source.ended:
            user.MsgWaitForMultipleObjects(0, None, False, 250, 0x4FF)
            while user.PeekMessageW(C.byref(msg), None, 0, 0, 1):
                user.TranslateMessage(C.byref(msg))
                user.DispatchMessageW(C.byref(msg))
        del link


def _source(sound: queue.Queue):
    """A Windows stream that waits for the next bit of microphone sound."""
    from comtypes import COMMETHOD, GUID, HRESULT, COMObject, IUnknown
    ptr, u32, u64 = C.c_void_p, C.c_ulong, C.c_ulonglong
    m = lambda name, *args: COMMETHOD([], HRESULT, name, *[(["in"], a, f"a{i}") for i, a in enumerate(args)])

    class ISequentialStream(IUnknown):
        _iid_ = GUID("{0C733A30-2A1C-11CE-ADE5-00AA0044773D}")
        _methods_ = [m("Read", ptr, u32, C.POINTER(u32)), m("Write", ptr, u32, C.POINTER(u32))]

    class IStream(ISequentialStream):
        _iid_ = GUID("{0000000C-0000-0000-C000-000000000046}")
        _methods_ = [m("Seek", C.c_longlong, u32, C.POINTER(u64)), m("SetSize", u64), m("CopyTo", ptr, u64, ptr, ptr),
                     m("Commit", u32), m("Revert"), m("LockRegion", u64, u64, u32), m("UnlockRegion", u64, u64, u32),
                     m("Stat", ptr, u32), m("Clone", ptr)]

    class Source(COMObject):
        _com_interfaces_ = [IStream, ISequentialStream]

        def __init__(self):
            super().__init__()
            self.left, self.at, self.ended = b"", 0, False

        def ISequentialStream_Read(self, this, into, size, got):
            while len(self.left) < size and not self.ended:
                bit = sound.get()
                if bit is None:
                    self.ended = True
                else:
                    self.left += bit
            out, self.left = self.left[:size], self.left[size:]
            C.memmove(into, out, len(out))
            self.at += len(out)
            if got:
                got[0] = len(out)
            return 0

        def IStream_Seek(self, this, _move, _origin, now):
            if now:
                now[0] = self.at
            return 0

    return Source()
