"""Settings. Edit config.json next to the groundsoar folder; missing keys use these defaults."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "runtime"
FILE = ROOT / "config.json"

DEFAULTS = {
    "model": "auto",               # auto picks for each request; or always haiku, sonnet or opus
    "bar": None,                   # where the bar was last dragged to
    "microphone": None,            # None = Windows default, or part of a device name
    "listen_hotkey": "ctrl+shift+o",
    "dictate_hotkey": "ctrl+alt+d",
    "dictate_tap_key": "right ctrl",  # tap to start or stop dictation; null to turn off
    "wake": True,                  # listen for the phrase below while the microphone is off
    "wake_phrase": "hey stella",
    "bye_phrase": "goodbye stella",  # hides the bar
    "sleep_minutes": 5,            # after goodbye, also free the memory it uses. Until then it wakes faster
    "wake_seconds": 30,            # after being called, turn the microphone off when it has been quiet this long
    "wake_word": None,             # e.g. "computer": ignore speech that doesn't start with it
    "pause_ms": 500,               # silence that ends a request
    "speech_port": 0,              # 0 = any free port
    "boost_words": [],             # names and jargon to listen for
    "max_steps": 25,
    "hands_off_apps": [],          # programs to never click or type in, e.g. online games ["game.exe"]
}


def load() -> dict:
    cfg = dict(DEFAULTS)
    if FILE.exists():
        cfg.update(json.loads(FILE.read_text(encoding="utf-8")))
    return cfg


def save(changes: dict) -> None:
    cur = json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {}
    cur.update(changes)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    os.replace(tmp, FILE)
