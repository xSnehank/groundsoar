"""Requests simple enough to do instantly on this PC, without asking the AI."""
from __future__ import annotations

import re

STOP = re.compile(r"(?:please )?(?:stop|cancel|never ?mind|abort|halt|stop (?:it|that|now)|hold on|wait stop)(?: please)?", re.I)
YES = re.compile(r"(?:yes|yeah|yep|yup|sure|ok|okay|do it|go ahead|confirm|yes (?:please|do it|go ahead))", re.I)
NO = re.compile(r"(?:no|nope|don'?t|do not|stop|cancel|no (?:thanks|don'?t))", re.I)

# Only used while an answer is on screen.
DISMISS = re.compile(
    r"(?:(?:ok|okay|alright|all right|got it|thanks|thank you)[ ,.]*){1,3}|"
    r"(?:(?:ok|okay|alright|thanks|thank you|please|now|bar)[ ,.]*){0,2}"
    r"(?:(?:you can |make (?:it|that|this) |make the (?:bar|window|answer|box) )?go away|dismiss|hide|close|disappear|"
    r"(?:close|hide|dismiss|clear|get rid of|remove)(?: (?:it|that|this|(?:the |this |that )?(?:bar|window|answer|box|panel|sticky|"
    r"sticky (?:bar|window)|answer window))))(?:[ ,.]*(?:now|bar|please|thanks|thank you)){0,2}", re.I)

KEYS = {
    "undo": "ctrl+z", "undo that": "ctrl+z", "redo": "ctrl+y", "copy": "ctrl+c", "copy that": "ctrl+c",
    "paste": "ctrl+v", "select all": "ctrl+a", "new tab": "ctrl+t", "open a new tab": "ctrl+t",
    "next tab": "ctrl+tab", "previous tab": "ctrl+shift+tab", "go back": "alt+left", "go forward": "alt+right",
    "refresh": "f5", "zoom in": "ctrl+plus", "zoom out": "ctrl+minus", "page down": "pagedown",
    "page up": "pageup", "show desktop": "win+d", "show the desktop": "win+d", "volume up": "volumeup",
    "volume down": "volumedown", "mute": "volumemute", "pause music": "playpause", "play music": "playpause",
    "next song": "nexttrack", "previous song": "prevtrack", "press escape": "esc", "press tab": "tab",
    "press enter": "enter", "scroll to the top": "ctrl+home", "scroll to the bottom": "ctrl+end",
}


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("’", "'")).strip(" .,!?")


def is_stop(text): return bool(STOP.fullmatch(clean(text)))
def is_yes(text): return bool(YES.fullmatch(clean(text)))
def is_dismiss(text): return bool(DISMISS.fullmatch(clean(text)))
def is_no(text): return bool(NO.fullmatch(clean(text)))


def parse(text: str, find_app=lambda name: None) -> dict | None:
    """The local action for text, or None when the AI should handle it."""
    t = re.sub(r"^(?:please|can you|could you) ", "", clean(text))
    t = re.sub(r" please$", "", t)
    if t in ("start dictation", "start dictating", "dictate", "take dictation"):
        return {"a": "dictate"}
    if t in KEYS:
        return {"a": "key", "keys": KEYS[t]}
    if m := re.fullmatch(r"scroll (up|down|left|right)(?: (?:a (little|bit|lot)|more|again))?", t):
        return {"a": "scroll", "dir": m[1], "amount": {"little": 3, "bit": 3, "lot": 15}.get(m[2], 6)}
    if m := re.fullmatch(r"(?:open|launch|start)(?: up)? (.{2,40})", t):
        what = m[1]
        if " and " not in what and " then " not in what and find_app(what):
            return {"a": "open", "target": what}
    return None
