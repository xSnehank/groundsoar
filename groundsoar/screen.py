"""What is on screen: a small screenshot plus the real buttons and fields of the front window."""
from __future__ import annotations

import base64
import ctypes as C
import ctypes.wintypes as W
import io
import os
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout
from dataclasses import dataclass, field

import mss
import numpy as np
from PIL import Image, ImageDraw

from . import win
from .safety import OFF_LIMITS

KINDS = {50000: "button", 50002: "checkbox", 50003: "dropdown", 50004: "field", 50005: "link",
         50007: "item", 50011: "menu", 50013: "radio", 50015: "slider", 50016: "spinner", 50019: "tab",
         50024: "tree item", 50030: "document", 50031: "split button", 50029: "row"}
TEXTUAL = {"field", "document"}
MAX_ELEMENTS = 140
IMAGE_WIDTH = 1280


@dataclass
class Element:
    id: int
    kind: str
    name: str
    rect: tuple[int, int, int, int]
    password: bool = False
    focused: bool = False

    @property
    def center(self) -> tuple[int, int]:
        l, t, r, b = self.rect
        return (l + r) // 2, (t + b) // 2


@dataclass
class View:
    jpeg: str = ""
    size: tuple[int, int] = (1, 1)
    origin: tuple[int, int] = (0, 0)
    scale: float = 1.0
    hwnd: int = 0
    title: str = ""
    exe: str = ""
    elements: list[Element] = field(default_factory=list)
    windows: list[str] = field(default_factory=list)
    ms: float = 0.0

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        x = min(max(0, x), self.size[0] - 1)
        y = min(max(0, y), self.size[1] - 1)
        return round(self.origin[0] + x / self.scale), round(self.origin[1] + y / self.scale)

    def element(self, i) -> Element | None:
        return next((e for e in self.elements if e.id == i), None)

    def under(self, x: int, y: int) -> Element | None:
        """The smallest listed control at a place on the screen."""
        hit = [e for e in self.elements if e.rect[0] <= x < e.rect[2] and e.rect[1] <= y < e.rect[3]]
        return min(hit, key=lambda e: (e.rect[2] - e.rect[0]) * (e.rect[3] - e.rect[1]), default=None)

    def describe(self) -> str:
        lines = [f'Front window: "{self.title}" ({self.exe})',
                 "Other windows: " + ("; ".join(self.windows) or "none"),
                 f"Screenshot size: {self.size[0]}x{self.size[1]}. Controls (id kind name @x,y in screenshot):"]
        for e in self.elements:
            x = round((e.center[0] - self.origin[0]) * self.scale)
            y = round((e.center[1] - self.origin[1]) * self.scale)
            extra = " [password: off limits]" if e.password else " [focused]" if e.focused else ""
            lines.append(f'{e.id} {e.kind} "{e.name}" @{x},{y}{extra}')
        if not self.elements:
            lines.append("(none readable; use the screenshot and x,y)")
        return "\n".join(lines)


class Screen:
    """All accessibility calls run on one thread, because the COM objects belong to it."""

    def __init__(self):
        self._uia_pool = ThreadPoolExecutor(1, "uia", initializer=self._init_uia)
        self._shot_pool = ThreadPoolExecutor(1, "shot")
        self._sct = None
        self._uia = None
        self._uia_pool.submit(lambda: None)

    # ------------------------------------------------------------ accessibility

    def _init_uia(self):
        import comtypes
        import comtypes.client
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U
        self.U = U
        uia = comtypes.client.CreateObject(U.CUIAutomation8, interface=U.IUIAutomation2)
        uia.ConnectionTimeout = 500
        uia.TransactionTimeout = 700
        kinds = None
        for k in KINDS:
            c = uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, k)
            kinds = c if kinds is None else uia.CreateOrCondition(kinds, c)
        visible = uia.CreateAndCondition(uia.CreatePropertyCondition(U.UIA_IsOffscreenPropertyId, False),
                                         uia.CreatePropertyCondition(U.UIA_IsEnabledPropertyId, True))
        self._cond = uia.CreateAndCondition(visible, kinds)
        cr = uia.CreateCacheRequest()
        for p in (U.UIA_NamePropertyId, U.UIA_ControlTypePropertyId, U.UIA_BoundingRectanglePropertyId,
                  U.UIA_IsPasswordPropertyId, U.UIA_HasKeyboardFocusPropertyId, U.UIA_HelpTextPropertyId):
            cr.AddProperty(p)
        self._cache = cr
        self._uia = uia

    def _elements(self, hwnd, clip) -> list[Element]:
        roots = [hwnd]
        pid = win.pid_of(hwnd)
        for h in win.top_windows()[:12]:  # menus and popups are separate windows
            if h != hwnd and (win.class_name(h) == "#32768" or win.pid_of(h) == pid) \
                    and not win.user32.IsIconic(h) and len(roots) < 4:
                roots.insert(0, h) if win.class_name(h) == "#32768" else roots.append(h)
        out: list[Element] = []
        seen = set()
        for root in roots:
            try:
                found = self._uia.ElementFromHandle(root).FindAllBuildCache(
                    self.U.TreeScope_Descendants, self._cond, self._cache)
            except Exception:  # the window closed or did not answer in time
                continue
            for i in range(min(found.Length, 1200)):
                e = found.GetElement(i)
                r = e.CachedBoundingRectangle
                box = (max(r.left, clip[0]), max(r.top, clip[1]), min(r.right, clip[2]), min(r.bottom, clip[3]))
                if box[2] - box[0] < 4 or box[3] - box[1] < 4:
                    continue
                kind = KINDS[e.CachedControlType]
                name = " ".join((e.CachedName or e.CachedHelpText or "").split())[:80]
                if (not name and kind not in TEXTUAL) or (name, box) in seen:
                    continue
                seen.add((name, box))
                out.append(Element(len(out) + 1, kind, name, box, bool(e.CachedIsPassword),
                                   bool(e.CachedHasKeyboardFocus)))
                if len(out) >= MAX_ELEMENTS:
                    return out
        return out

    def _call(self, fn, *args, timeout=1.0, default=None):
        try:
            return self._uia_pool.submit(fn, *args).result(timeout)
        except FutTimeout:
            return default
        except Exception as e:
            print("screen:", repr(e)[:200])
            return default

    def _name_at(self, x, y):
        e = self._uia.ElementFromPoint(self.U.tagPOINT(int(x), int(y)))
        names = [e.CurrentName or ""]
        secret = bool(e.CurrentIsPassword)
        walker = self._uia.ControlViewWalker
        for _ in range(2):  # an icon or label inside a button reports its own name
            e = walker.GetParentElement(e)
            if not e or e.CurrentControlType not in KINDS or e.CurrentControlType == 50030:
                break
            names.append(e.CurrentName or "")
        return " / ".join(n for n in names if n)[:200], secret

    def name_at(self, x, y) -> tuple[str, bool] | None:
        """(names under the point, is a password box). None when Windows could not tell us."""
        return self._call(self._name_at, x, y, timeout=0.6)

    def _focused(self):
        e = self._uia.GetFocusedElement()
        return (e.CurrentName or ""), bool(e.CurrentIsPassword), KINDS.get(e.CurrentControlType, "")

    def focused(self) -> tuple[str, bool, str] | None:
        """(name, is a password box, kind) of whatever would receive typing."""
        return self._call(self._focused, timeout=0.6)

    # ------------------------------------------------------------ picture

    def _monitor(self, hwnd):
        self._sct = self._sct or mss.mss()
        mons = self._sct.monitors[1:]
        l, t, r, b = win.rect(hwnd) if hwnd else (0, 0, 2, 2)
        cx, cy = (l + r) // 2, (t + b) // 2
        return next((m for m in mons if m["left"] <= cx < m["left"] + m["width"]
                     and m["top"] <= cy < m["top"] + m["height"]), mons[0])

    def _shot(self, hwnd):
        m = self._monitor(hwnd)
        raw = self._sct.grab(m)
        im = Image.frombuffer("RGB", raw.size, raw.bgra, "raw", "BGRX")
        for h in win.top_windows():  # password managers and security prompts never leave this PC
            if not win.user32.IsIconic(h) and win.exe_of(h) in OFF_LIMITS:
                l, t, r, b = win.rect(h)
                ImageDraw.Draw(im).rectangle((l - m["left"], t - m["top"], r - m["left"], b - m["top"]), fill="black")
        scale = min(1.0, IMAGE_WIDTH / im.width)
        if scale < 1:
            im = im.resize((IMAGE_WIDTH, round(im.height * scale)), Image.Resampling.BILINEAR, reducing_gap=1.5)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=68)
        return base64.b64encode(buf.getvalue()).decode(), im.size, (m["left"], m["top"]), scale

    def look(self) -> View:
        t0 = time.perf_counter()
        hwnd = win.foreground()
        if hwnd and win.pid_of(hwnd) == os.getpid():
            others = win.top_windows()
            hwnd = others[0] if others else hwnd
        shot = self._shot_pool.submit(self._shot, hwnd)
        els = []
        if hwnd and win.exe_of(hwnd) not in OFF_LIMITS:
            m = self._shot_pool.submit(self._monitor, hwnd).result(5)
            clip = (m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"])
            els = self._call(self._elements, hwnd, clip, timeout=0.9, default=[])
        jpeg, size, origin, scale = shot.result(5)
        front = win.title(hwnd) if hwnd else ""
        wins = [t[:70] for h, t in win.app_windows() if h != hwnd][:10]
        return View(jpeg, size, origin, scale, hwnd or 0, front, win.exe_of(hwnd) if hwnd else "", els, wins,
                    (time.perf_counter() - t0) * 1000)

    def _thumb(self, hwnd):
        m = self._monitor(hwnd)
        raw = self._sct.grab(m)
        a = np.frombuffer(raw.bgra, np.uint8).reshape(raw.height, raw.width, 4)
        return a[::12, ::12, 1].astype(np.int16)

    def _fine(self):
        m = self._monitor(win.foreground())
        raw = self._sct.grab(m)
        return np.frombuffer(raw.bgra, np.uint8).reshape(raw.height, raw.width, 4)[::4, ::4, 1].astype(np.int16)

    def glance(self):
        """A rough picture, only for noticing whether anything changes. It never leaves this PC."""
        try:
            return self._shot_pool.submit(self._fine).result(2)
        except Exception as e:
            print("screen:", repr(e)[:200])
            return None

    def changed(self, before, apart_from: tuple[int, int] | None = None) -> bool:
        """True when more than a blinking cursor is different. Our own bar and pointer are not in the picture."""
        now = self.glance()
        if before is None or now is None or before.shape != now.shape:
            return True
        diff = np.abs(now - before) > 12
        if apart_from:  # a button lights up when the mouse is on it
            hwnd = win.foreground()
            m = self._shot_pool.submit(self._monitor, hwnd).result(2)
            x, y = (apart_from[0] - m["left"]) // 4, (apart_from[1] - m["top"]) // 4
            diff[max(0, y - 12):max(0, y + 12), max(0, x - 36):max(0, x + 36)] = False
        return int(diff.sum()) > 40

    def settle(self, limit=1.2, cancelled=lambda: False) -> None:
        """Wait until the screen stops changing, so the next look isn't of a half-drawn page."""
        end = time.monotonic() + limit
        time.sleep(0.06)
        last = None
        while time.monotonic() < end and not cancelled():
            cur = self._shot_pool.submit(self._thumb, win.foreground()).result(5)
            if last is not None and last.shape == cur.shape and (np.abs(cur - last) > 12).mean() < 0.002:
                return
            last = cur
            time.sleep(0.07)
