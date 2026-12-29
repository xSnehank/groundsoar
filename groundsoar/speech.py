"""Microphone to text. Audio only ever goes to the speech engine on this PC (127.0.0.1)."""
from __future__ import annotations

import asyncio
import collections
import json
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.request

import numpy as np
import websockets

from . import config, wake

RATE = 16000
FRAME = 320  # 20 ms
MODEL = "nemotron-speech-streaming-en-0.6b.q8_0.gguf"


class Engine:
    """Runs NVIDIA's speech server as a child process, reachable from this PC only."""

    def __init__(self, port: int = 0):
        if not port:  # a fixed port could already belong to something else, which would look ready but never hear us
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
        self.port = port
        # Other programs on this PC can reach a local port, so require a random key.
        self.key = secrets.token_urlsafe(24)
        self.proc: subprocess.Popen | None = None
        self.on = ""          # "graphics card" or "processor"
        self.closed = False
        self.errors = 0       # in a row, from an engine that is still running
        self._starting = threading.Lock()

    def start(self) -> None:
        """Use the NVIDIA card, or the processor when there is none. Many laptops switch the card off on battery."""
        with self._starting:
            if self.closed or (self.proc and self.proc.poll() is None):
                return
            try:
                self._launch("graphics card")
            except RuntimeError:
                self._kill()
                self._launch("processor", "--device", "cpu")
            self.errors = 0
            print("speech engine: using the", self.on, flush=True)

    def _launch(self, on: str, *extra: str) -> None:
        import os
        exe = config.RUNTIME / "cuda" / "nemo-speech.exe"
        model = config.RUNTIME / "models" / MODEL
        for f in (exe, model):
            if not f.exists():
                raise FileNotFoundError(f"The speech engine is missing: {f}")
        # Keep the reason the card couldn't be used above the processor's own lines.
        log = open(config.ROOT / "speech-engine.log", "a" if extra else "w", encoding="utf-8")
        # 160 ms chunks: the 80 ms setting returns empty text in this engine version (0.4.0, CUDA).
        self.proc = subprocess.Popen(
            [str(exe), "serve", "--asr-model", str(model), "--port", str(self.port), "--no-ui",
             "--threads", "12", "--asr.streaming.rnnt_right_context", "1", *extra],
            stdout=log, stderr=log, env={**os.environ, "NEMO_SPEECH_HTTP_API_KEY": self.key},
            creationflags=subprocess.CREATE_NO_WINDOW)
        _kill_with_parent(self.proc)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("The speech engine stopped while starting. See speech-engine.log.")
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/ready", timeout=1).close()
                if self.proc.poll() is None:
                    # The processor-only engine starts happily without a card, so go by what it says it is using.
                    said = (config.ROOT / "speech-engine.log").read_text(encoding="utf-8", errors="replace")
                    self.on = "processor" if "backend=CPU" in said else on
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("The speech engine did not start within a minute. See speech-engine.log.")

    def stop(self) -> None:
        self.closed = True
        self._kill()

    def rest(self) -> None:
        """Free the memory it uses. The next connection starts it again."""
        self._kill()

    def _kill(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(5)

    def failed(self) -> None:
        """It answered with an error. Twice in a row may mean the card went away under it, so start afresh."""
        self.errors += 1
        if self.errors >= 2 and not self.closed:
            self.errors = 0
            self._kill()

    async def connect(self):
        if self.proc and self.proc.poll() is not None and not self.closed:  # e.g. the card went off during sleep
            print("speech engine: stopped, starting it again", flush=True)
            await asyncio.to_thread(self.start)
        ws = await websockets.connect(
            f"ws://127.0.0.1:{self.port}/v1/audio/transcriptions/realtime",
            additional_headers={"Authorization": f"Bearer {self.key}"}, compression=None, proxy=None)
        await ws.recv()  # session.created
        return ws


_job = None


def _kill_with_parent(proc: subprocess.Popen) -> None:
    """Put the child in a job object so Windows ends it even if we crash."""
    import ctypes as C
    import ctypes.wintypes as W
    global _job
    k = C.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = W.HANDLE
    k.SetInformationJobObject.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD]
    k.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    if _job is None:
        _job = k.CreateJobObjectW(None, None)
        info = (C.c_byte * 144)()  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on 64-bit
        C.cast(C.byref(info, 16), C.POINTER(W.DWORD))[0] = 0x2000  # KILL_ON_JOB_CLOSE
        k.SetInformationJobObject(_job, 9, info, 144)
    k.AssignProcessToJobObject(_job, int(proc._handle))


def loudness(frame: np.ndarray) -> float:
    x = frame.astype(np.float32) / 32768
    return 10 * float(np.log10(float(np.mean(x * x)) + 1e-10))


class Booster:
    """Brings quiet speech up to a normal level. The recogniser drops soft words otherwise."""
    TARGET, MOST = -20.0, 36.0

    def __init__(self, target: float = TARGET, least: float = 0.0):
        self.target, self.least = target, least  # least below 0: loud speech is turned down too
        self.speech = None  # running loudness of this person on this microphone
        self.gain = 0.0

    def __call__(self, pcm: bytes, speech: bool) -> bytes:
        x = np.frombuffer(pcm, np.int16)
        db = loudness(x)
        if speech and db > -75:
            # Rise at once, so a sudden loud word isn't distorted; forget slowly.
            self.speech = db if self.speech is None or db > self.speech else self.speech + (db - self.speech) * 0.01
        want = 0.0 if self.speech is None else min(self.MOST, max(self.least, self.target - self.speech))
        self.gain += (want - self.gain) * (1.0 if want < self.gain else 0.25)
        if abs(self.gain) < 0.5:
            return pcm
        return np.clip(x * 10 ** (self.gain / 20), -32768, 32767).astype(np.int16).tobytes()


class Vad:
    """Loudness against a moving noise floor. Only decides when to stream; the recogniser
    decides whether there were words."""

    def __init__(self):
        self.floor = -60.0
        self.recent = collections.deque(maxlen=5)
        self.level = 0.0

    def __call__(self, frame: np.ndarray) -> bool:
        db = loudness(frame)
        loud = db > max(self.floor + 9, -68)
        # Fall quickly to quiet, rise slowly, slower still while someone may be talking.
        self.floor += (db - self.floor) * 0.2 if db < self.floor else (0.01 if loud else 0.06)
        # Some USB adapters send pure zeros between sounds; don't treat that as the room's noise.
        self.floor = min(max(self.floor, -80), -25)
        self.level = float(np.clip((db - self.floor) / 40, 0, 1))
        self.recent.append(loud)
        return sum(self.recent) >= 3


UNFINISHED = re.compile(
    r"(?:,|\b(?:and|or|but|the|a|an|to|of|in|on|at|for|with|from|that|then|my|your|is|are|if|because|so|um|uh|"
    r"called|saying|named|please))$", re.I)


class Listener:
    """Turns microphone frames into utterances.

    on_text(text, dictating)   live text; it only ever grows within one utterance
    on_utterance(text, info)   the finished request
    is_quick(text)             True when text is already a complete local command
    """

    def __init__(self, engine: Engine, pause_ms=500, boost=(), phrase="", bye="", on_text=None, on_utterance=None,
                 on_speech=None, on_pause=None, on_nothing=None, on_trouble=None,
                 on_called=None, on_not_called=None, on_bye=None, is_quick=lambda t: False):
        self.engine, self.pause, self.boost = engine, pause_ms / 1000, list(boost)
        self.on_text = on_text or (lambda *a: None)
        self.on_utterance = on_utterance or (lambda *a: None)
        self.on_speech = on_speech or (lambda: None)
        self.on_pause = on_pause or (lambda: None)  # probably finished; a good time to look at the screen
        self.on_nothing = on_nothing or (lambda: None)  # there was sound, but no words in it
        self.on_trouble = on_trouble or (lambda: None)  # the speech engine keeps refusing us
        self.on_called = on_called or (lambda: None)          # it really was the phrase
        self.on_not_called = on_not_called or (lambda: None)  # it only sounded like it
        self.on_bye = on_bye or (lambda: None)                # they said goodbye, and nothing else
        self.phrase = phrase     # taken off the front of whatever is said
        self.bye = bye
        self.expect_bye = False
        self.gate = False        # while True, words are kept back until the phrase is among them
        self.boost_volume = Booster()
        self.is_quick = is_quick
        self.active = False       # nothing is heard, kept or sent unless this is True
        self.dictating = False
        self.vad = Vad()
        self.loop = asyncio.new_event_loop()
        self.frames: asyncio.Queue = asyncio.Queue()
        threading.Thread(target=self._run, daemon=True, name="listener").start()

    # called from the audio thread
    def feed(self, pcm: bytes, at: float | None = None) -> None:
        if self.active:
            self.loop.call_soon_threadsafe(self.frames.put_nowait, (pcm, at or time.perf_counter()))

    def check(self, frames: list[bytes], bye: bool = False) -> None:
        """Listen for the phrase. frames, already heard, tell how loud this person is."""
        if frames:
            self.boost_volume.speech = float(np.percentile([loudness(np.frombuffer(f, np.int16)) for f in frames], 90))
        self.expect_bye = bye
        self.set_active(True, gate=True)

    def set_active(self, on: bool, dictating: bool = False, gate: bool = False) -> None:
        self.active, self.dictating, self.gate = on, dictating, gate
        self.loop.call_soon_threadsafe(self.frames.put_nowait, (None, time.perf_counter()))

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.create_task(self._main())
        self.loop.run_forever()

    async def _main(self) -> None:
        fails, last = 0, 0.0
        while True:
            try:
                await self._listen()
            except Exception as e:
                fails = fails + 1 if time.monotonic() - last < 5 else 1
                last = time.monotonic()
                if fails <= 3:
                    print("speech: reconnecting after", repr(e)[:200], flush=True)
                if fails == 3:
                    self.on_trouble()
                await asyncio.sleep(min(0.5 * fails, 4))

    async def _open(self):
        ws = await self.engine.connect()
        s = {"sample_rate": RATE}
        if self.boost:
            s["speech_contexts"] = [{"phrases": self.boost, "boost": 3.0}]
        await ws.send(json.dumps({"type": "session.update", "session": s}))
        return ws

    async def _listen(self) -> None:
        pre = collections.deque(maxlen=20)  # 400 ms kept so the first syllable isn't clipped
        spare = asyncio.ensure_future(self._open())
        utt: _Utterance | None = None
        try:
            while True:
                pcm, at = await self.frames.get()
                if pcm is None:  # muted, unmuted or switched mode
                    if utt:
                        asyncio.ensure_future(self._finish(utt))
                        utt = None
                    pre.clear()
                    continue
                speech = self.vad(np.frombuffer(pcm, np.int16))
                if utt is None:
                    pre.append(pcm)
                    if not speech:
                        continue
                    try:
                        ws = await spare
                    except (OSError, websockets.ConnectionClosed):
                        ws = None
                    if ws is None or ws.state.name != "OPEN":
                        ws = await self._open()
                    spare = asyncio.ensure_future(self._open())
                    utt = _Utterance(ws, self, self.dictating)
                    self.on_speech()
                    for p in pre:
                        utt = await self._send(utt, p, at, True)
                    pre.clear()
                    continue
                utt = await self._send(utt, pcm, at, speech)
                if speech:
                    utt.hinted = False
                elif not utt.hinted and utt.text and not utt.gate and at - utt.last_voice_at > 0.14:
                    utt.hinted = True
                    self.on_pause()
                if utt.over(at) and utt.gate and not utt.text and utt.speech_end < 0.3:
                    asyncio.ensure_future(utt.drop())  # a click just before the phrase. Keep waiting for it
                    utt = None
                elif utt.over(at):
                    # A complete local command can go now. Anything else waits about 0.1 s for the engine to
                    # close the audio, because a soft last word ("send it") only appears then.
                    if utt.gate:
                        await self._finish(utt)  # what follows is only for us if this was the phrase
                    else:
                        if utt.quick:
                            utt.deliver()
                        asyncio.ensure_future(self._finish(utt))
                    utt = None
        finally:
            spare.cancel()

    async def _send(self, utt: "_Utterance", *frame) -> "_Utterance":
        """If the engine went away before any words came back, repeat what was said to a new one."""
        try:
            await utt.send(*frame)
            return utt
        except websockets.ConnectionClosed:
            if utt.text or utt.repeated:
                raise
            print("speech: repeating the start to a new connection", flush=True)
            utt.reader.cancel()
            new = _Utterance(await self._open(), self, utt.dictating)
            new.repeated = True
            for f in utt.heard:
                await new.send(*f)
            return new

    async def _finish(self, utt: "_Utterance") -> None:
        await utt.finish()
        utt.deliver()


class _Utterance:
    def __init__(self, ws, owner: Listener, dictating: bool):
        self.ws, self.owner, self.dictating = ws, owner, dictating
        self.gate, self.called = owner.gate and not dictating, False
        self.text = ""
        self.sent = 0.0
        self.loudest = -99.0
        self.processed = 0.0
        self.speech_end = 0.0
        self.last_voice_at = self.last_text_at = self.started = time.perf_counter()
        self.delivered = self.hinted = self.repeated = False
        self.heard: list[tuple] = []  # kept only until the first words come back
        self.done = asyncio.Event()
        self.reader = asyncio.ensure_future(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                kind = m["type"]
                self.processed = m.get("audio_processed", self.processed)
                if kind.endswith("transcription.delta") and m["delta"]:
                    self._grow(self.text + m["delta"])
                elif kind.endswith("transcription.completed"):
                    self.owner.engine.errors = 0
                    final = m.get("transcript", "").strip()
                    if self.delivered and final != self.text.strip():
                        print("speech: words arrived too late to use:", len(final) - len(self.text.strip()), "characters")
                    if final.startswith(self.text.strip()):
                        self._grow(final)
                    return
                elif kind == "error":
                    print("speech engine:", m.get("message") or m, flush=True)
                    self.owner.engine.failed()
                    return
        except websockets.ConnectionClosed:
            pass
        finally:
            self.done.set()

    def _grow(self, text: str) -> None:
        text = text.lstrip()
        if len(text) > len(self.text) and not self.delivered:
            self.text, self.last_text_at = text, time.perf_counter()
            self.heard.clear()
            if self._let_in(len(text.split()) > 7):
                self.owner.on_text(self.said, self.dictating)

    def _let_in(self, last_chance: bool) -> bool:
        phrase = self.owner.phrase
        if self.gate and (wake.after(phrase, self.text, 3) is not None or last_chance
                          and not self.owner.expect_bye and wake.nearly(phrase, self.text) is not None):
            self.gate = self.owner.gate = False
            self.called = True
            self.owner.on_called()
        elif self.gate and last_chance:
            self.delivered = True  # not a request: the words go nowhere
            self.owner.on_bye() if wake.is_bye(self.owner.bye, self.text) else self.owner.on_not_called()
        return not self.gate

    @property
    def farewell(self) -> bool:
        return not self.dictating and wake.is_bye(self.owner.bye, self.said)

    @property
    def quick(self) -> bool:
        return not self.gate and (self.farewell or self.owner.is_quick(self.said))

    @property
    def said(self) -> str:
        """The words without the phrase in front."""
        text = self.text.strip()
        if self.dictating or not self.owner.phrase:
            return text
        rest = wake.after(self.owner.phrase, text, 3 if self.called else 0)
        if rest is None and self.called:
            rest = wake.nearly(self.owner.phrase, text)
        return text if rest is None else rest

    async def send(self, pcm: bytes, at: float, speech: bool) -> None:
        if not self.text:
            self.heard.append((pcm, at, speech))
        if speech:
            self.loudest = max(self.loudest, loudness(np.frombuffer(pcm, np.int16)))
        await self.ws.send(self.owner.boost_volume(pcm, speech))
        self.sent += len(pcm) / 2 / RATE
        if speech:
            self.speech_end, self.last_voice_at = self.sent, at

    @property
    def settled(self) -> bool:
        return self.processed >= self.speech_end + 0.08

    def over(self, now: float) -> bool:
        quiet = now - self.last_voice_at
        t = self.text.strip()
        if not t:  # a noise, not words
            return quiet > 0.8 or now - self.started > 4
        if self.dictating:
            return quiet > 1.5
        # Steady background sound can hide the pause, so also stop when no words arrive.
        if now - self.last_text_at > 1.8:
            return True
        if self.quick:
            return quiet > 0.22 and self.settled
        need = self.owner.pause + (0.7 if UNFINISHED.search(t) else 0.0)
        return quiet > need

    def deliver(self) -> None:
        if not self.delivered and self._let_in(True):
            self.delivered = True
            # Never the words themselves, only enough to see where a request got lost.
            print(f"speech: {self.sent:.1f}s, loudest {self.loudest:.0f} dB, boosted {self.owner.boost_volume.gain:.0f} dB, "
                  f"{len(self.text.split())} words{', dictating' if self.dictating else ''}", flush=True)
            if not self.text.strip() and self.speech_end > 0.6:
                self.owner.on_nothing()
            if self.farewell:
                return self.owner.on_bye()
            self.owner.on_utterance(self.said, {
                "dictating": self.dictating, "voice_end": self.last_voice_at,
                "delivered": time.perf_counter()})

    async def drop(self) -> None:
        self.reader.cancel()
        await self.ws.close()

    async def finish(self) -> None:
        try:
            await self.ws.send('{"type":"input_audio_buffer.commit"}')
            await asyncio.wait_for(self.done.wait(), 3)
        except (websockets.ConnectionClosed, asyncio.TimeoutError):
            pass
        self.reader.cancel()
        await self.ws.close()


class Microphone:
    """Open only while listening, if only for the wake phrase, so Windows' microphone light is truthful."""

    def __init__(self, sink, device=None):
        self.sink, self.device, self.stream = sink, device, None

    def _find(self):
        import sounddevice as sd
        if not self.device:
            return None
        want = str(self.device).lower()
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0 and want in d["name"].lower():
                return i
        return None

    def start(self) -> None:
        import sounddevice as sd
        if self.stream:
            return

        def cb(data, _frames, _time, status):
            self.sink(bytes(data))

        extra = None
        dev = self._find()
        info = sd.query_devices(dev, "input")
        if "WASAPI" in sd.query_hostapis(info["hostapi"])["name"]:
            extra = sd.WasapiSettings(auto_convert=True)
        self.stream = sd.RawInputStream(samplerate=RATE, blocksize=FRAME, device=dev, channels=1, dtype="int16",
                                        latency="low", callback=cb, extra_settings=extra)
        self.stream.start()

    def stop(self) -> None:
        if self.stream:
            stream, self.stream = self.stream, None
            stream.stop()
            stream.close()

    def restart(self) -> None:
        """Open it afresh, noticing microphones that came or went."""
        import sounddevice as sd
        try:
            self.stop()
        except sd.PortAudioError:
            pass  # it was already gone
        sd._terminate()
        sd._initialize()
        self.start()


def microphones() -> list[tuple[int, str]]:
    """Each microphone once, by its Windows name."""
    import sounddevice as sd
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and sd.query_hostapis(d["hostapi"])["name"] == "MME" and "Sound Mapper" not in d["name"]:
            out.append((i, d["name"]))
    return out


def open_all(sinks: dict) -> list:
    """Start every microphone that will open. sinks: name -> function taking bytes."""
    import sounddevice as sd
    streams = []
    for i, name in microphones():
        try:
            s = sd.RawInputStream(samplerate=RATE, blocksize=FRAME, device=i, channels=1, dtype="int16",
                                  callback=lambda data, _f, _t, _s, put=sinks[name]: put(bytes(data)))
            s.start()
            streams.append(s)
        except Exception as e:
            print(f"microphone {name}: could not open: {e}", flush=True)
    return streams


def find_microphone(engine: Engine, on_level=lambda v: None, cancelled=lambda: False, names=None, opener=open_all,
                    limit=12.0) -> tuple[str | None, dict]:
    """Listen on every microphone while the person speaks; return the one that understood the most.
    Also returns {name: (loudest dB, words understood)}. The sound is dropped as soon as this returns."""
    names = names if names is not None else [n for _, n in microphones()]
    heard = {n: [] for n in names}
    vads = {n: Vad() for n in names}
    voiced = {n: 0 for n in names}
    last = {n: 0.0 for n in names}

    def sink(n):
        def put(b):
            heard[n].append(b)
            if vads[n](np.frombuffer(b, np.int16)) and len(heard[n]) > 10:  # skip the click as it opens
                voiced[n] += 1
                last[n] = time.monotonic()
        return put

    streams = opener({n: sink(n) for n in names})
    begun = time.monotonic()
    try:
        while time.monotonic() - begun < limit and not cancelled():
            time.sleep(0.03)
            on_level(max((v.level for v in vads.values()), default=0.0))
            spoke = [n for n in names if voiced[n] > 40]  # 0.8 s of sound
            if spoke and time.monotonic() - begun > 3 and time.monotonic() - max(last[n] for n in spoke) > 1.0:
                break
    finally:
        for s in streams:
            s.stop()
            s.close()
    if cancelled():
        return None, {}

    async def words(frames: list[bytes]) -> int:
        ws = await engine.connect()
        try:
            b = Booster()
            b.speech = max(-60.0, float(np.percentile([loudness(np.frombuffer(f, np.int16)) for f in frames], 95)))
            for f in frames + [b"\0" * FRAME * 2] * 30:
                await ws.send(b(f, False))
            await ws.send('{"type":"input_audio_buffer.commit"}')
            async with asyncio.timeout(8):
                async for raw in ws:
                    m = json.loads(raw)
                    if m["type"].endswith("transcription.completed"):
                        return len(m.get("transcript", "").split())
                    if m["type"] == "error":
                        return 0
        finally:
            await ws.close()
        return 0

    async def judge():
        out = {}
        for n in names:
            frames = heard[n][10:]
            loud = max((loudness(np.frombuffer(f, np.int16)) for f in frames), default=-99.0)
            out[n] = (loud, await words(frames) if len(frames) > 25 else 0)
        return out

    result = asyncio.run(judge())
    print("microphones:", {n: f"{l:.0f} dB, {w} words" for n, (l, w) in result.items()}, flush=True)
    best = max(result, key=lambda n: (result[n][1], result[n][0]), default=None)
    return (best if best and result[best][1] >= 2 else None), result
