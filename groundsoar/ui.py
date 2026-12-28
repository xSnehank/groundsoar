"""The floating bar and the answer window. Neither ever takes keyboard focus. The cursor is in cursor.py."""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import math
import re
import time

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QBrush, QColor, QFont, QFontMetricsF, QGuiApplication, QIcon, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QRadialGradient, QTextBlockFormat, QTextCharFormat, QTextCursor,
                           QTextDocument)
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from . import win
from .glass import Backdrop, glass

INK = QColor("#141615")       # smoked glass, and marks on bright buttons
PEARL = QColor("#F6F8F6")     # main text
MIST = QColor("#D3D9D5")      # secondary text, and the microphone being off
JADE = QColor("#93E6BF")      # the microphone is on
AMBER = QColor("#FFC861")     # needs your attention

user32 = ctypes.windll.user32


def font(px: int, weight=QFont.Weight.Normal) -> QFont:
    f = QFont(["Segoe UI Variable Text", "Segoe UI"])
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


def motion_allowed() -> bool:
    v = ctypes.c_int(1)
    user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(v), 0)
    return bool(v.value)


def _float(w: QWidget, click_through=False) -> None:
    flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool \
        | Qt.WindowType.WindowDoesNotAcceptFocus
    if click_through:
        flags |= Qt.WindowType.WindowTransparentForInput
    w.setWindowFlags(flags)
    w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    w.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)


def hide_from_capture(w: QWidget) -> None:
    """Keep our own windows out of the screenshots Claude sees."""
    user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(w.winId())), 0x11)


MODELS = {"auto": ("Auto", "Picks the right one for each request"),
          "haiku": ("Haiku", "Quickest"), "sonnet": ("Sonnet", "More careful"),
          "opus": ("Opus", "Most capable, and uses your plan fastest")}


def tint(c: QColor, alpha: float) -> QColor:
    c = QColor(c)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


class Glass(QWidget):
    """A see-through window with one piece of liquid glass in it. The glass springs to new sizes; the window doesn't move."""
    dropped = Signal()

    R, PAD = 20, 14               # corner; room for the shadow

    def __init__(self, w: int, h: int):
        super().__init__()
        _float(self)
        self.setMouseTracking(True)
        self.setWindowTitle("Groundsoar")
        self.state = ""
        self.live = False                      # the microphone is really on
        self.level = self._shown = self.phase = 0.0
        self.still = not motion_allowed()
        self.want = (108.0, 40.0)
        self.size_ = [108.0, 40.0]
        self.speed = [0.0, 0.0]
        self.mid = w / 2                       # where the glass is centred, across the window
        self.down = False                      # grows downwards (near the top of the screen) or upwards
        self.glass = self.backdrop = self._behind = None
        self._busy_until = 0.0                 # keep looking often while something moves behind the glass
        self._next_look = self._next_check = 0.0
        self._game = False
        self._last = time.monotonic()
        self.hover = self._pressed = self._drag = None
        self._moved = False
        self.timer = QTimer(self, interval=25, timerType=Qt.TimerType.PreciseTimer, timeout=self._tick)
        self.resize(w, h)

    hands_off: tuple = ()                      # programs to leave alone, lower case
    TIPS: dict = {}

    def _buttons(self) -> dict[str, QRectF]:
        return {}

    def _press(self, kind: str) -> None:
        pass

    def drag_by(self, d) -> None:
        pass

    def _jump(self) -> None:
        """Skip the spring."""
        self.size_, self.speed = list(self.want), [0.0, 0.0]

    # ------------------------------------------------------------ motion

    def _wake(self) -> None:
        if self.isVisible():
            self.timer.start(25)

    def showEvent(self, _):
        self._next_look = 0.0
        self._wake()

    def hideEvent(self, _):
        self.timer.stop()

    def _tick(self) -> None:
        now = time.monotonic()
        gone, self._last = min(0.3, now - self._last), now
        dt = min(0.05, gone)                   # the spring needs small steps
        working = self.state in ("starting", "thinking", "acting")
        self.phase += gone
        self._shown += (self.level - self._shown) * 0.35
        resizing = False
        for i in (0, 1):                       # a spring with a little give
            for _ in range(3):
                self.speed[i] += ((self.want[i] - self.size_[i]) * 260 - self.speed[i] * 25) * dt / 3
                self.size_[i] += self.speed[i] * dt / 3
            if abs(self.want[i] - self.size_[i]) < 0.3 and abs(self.speed[i]) < 4:
                self.size_[i], self.speed[i] = self.want[i], 0.0
            else:
                resizing = True
        fresh = False
        if resizing or now >= self._next_look:
            fresh = self._look(now)
        lively = not self.still and (working or self.live or self._sweep() is not None)
        if fresh or resizing or lively:
            self.update()
        self._next_look = now + (0.06 if now < self._busy_until else 0.25)
        self.timer.setInterval(25 if resizing or lively else 60 if now < self._busy_until else 125)

    def _look(self, now: float) -> bool:
        """Copy what is behind the glass. True if it changed."""
        if now >= self._next_check:            # leave games alone: plain smoked glass there
            from . import win
            fg = win.foreground()
            self._game = win.game_in_front() or bool(fg and win.exe_of(fg).lower() in self.hands_off)
            self._next_check = now + 1
        behind = None
        if not self._game and self.backdrop:
            k = self.devicePixelRatioF()
            r = self._pixels(k)
            at = ctypes.wintypes.RECT()
            user32.GetWindowRect(ctypes.c_void_p(int(self.winId())), ctypes.byref(at))
            behind = self.backdrop.grab(at.left + r[0], at.top + r[1], r[2], r[3])
        old, self._behind = self._behind, behind
        if behind is None:
            self.glass = None
            return old is not None
        if old is not None and old.shape == behind.shape and np.array_equal(old, behind):
            return False
        if old is not None:
            self._busy_until = now + 0.6
        self.glass = glass(behind, self.R * k, k)
        return True

    def see_through(self) -> None:
        """Start refracting the screen. Only valid once this window is hidden from capture, or it would see itself."""
        if user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(self.winId())), 0x11):
            self.backdrop = Backdrop()

    def _sweep(self) -> float | None:
        """Where the band of light is along the glass, 0 to 1; None between passes."""
        if self.still or self.state in ("confirm", "error"):
            return None
        every, takes = (2.4, 1.9) if self.state in ("starting", "thinking", "acting") else (9.0, 2.6)
        t = (self.phase % every) / takes
        return t * t * (3 - 2 * t) if t < 1 else None

    # ------------------------------------------------------------ shape

    def _pixels(self, k: float) -> tuple[int, int, int, int]:
        """The glass inside the window, in whole real pixels so its edge stays crisp."""
        w = round(min(self.size_[0], self.width() - 2 * self.PAD) * k)
        h = round(min(self.size_[1], self.height() - 2 * self.PAD) * k)
        x = min(max(self.mid * k - w / 2, self.PAD * k), (self.width() - self.PAD) * k - w)
        return round(x), round(self.PAD * k) if self.down else round((self.height() - self.PAD) * k) - h, w, h

    def body(self) -> QRectF:
        k = self.devicePixelRatioF()
        return QRectF(*(v / k for v in self._pixels(k)))

    # ------------------------------------------------------------ mouse

    def _hit(self, e):
        return next((k for k, r in self._buttons().items() if r.contains(e.position())), None)

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.MouseButton.LeftButton:
            d = e.globalPosition().toPoint() - self._drag
            if self._moved or d.manhattanLength() > 6:
                self._moved = True
                self._drag = e.globalPosition().toPoint()
                self.drag_by(d)
            return
        h = self._hit(e)
        if h != self.hover:
            self.hover = h
            self.setToolTip(self.TIPS.get(h, ""))
            self.update()

    def leaveEvent(self, _):
        self.hover = None
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag, self._moved = e.globalPosition().toPoint(), False
            self._pressed = self._hit(e)

    def mouseReleaseEvent(self, e):
        moved, was, self._drag, self._moved = self._moved, self._pressed, None, False
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if moved:
            return self.dropped.emit()
        hit = self._hit(e)
        if hit == was:                         # otherwise the glass changed under the finger
            self._press(hit)

    # ------------------------------------------------------------ paint

    def _pane(self, p: QPainter) -> tuple[QRectF, float, QPainterPath]:
        """Shadow and glass. Returns its box, corner and outline."""
        b = self.body()
        r = min(self.R, b.height() / 2)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(6):                     # a soft shadow lifts it off pale windows
            g = 1.5 + i * 1.7
            p.setBrush(QColor(0, 0, 0, 9))
            p.drawRoundedRect(b.adjusted(-g, -g + 2, g, g + 2), r + g, r + g)
        if self.glass is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(b, self.glass)
        else:
            p.setBrush(tint(INK, 0.88))
            p.drawRoundedRect(b, r, r)
        shape = QPainterPath()
        shape.addRoundedRect(b, r, r)
        return b, r, shape

    def _light(self, p: QPainter, shape: QPainterPath, b: QRectF, r: float) -> None:
        """The lit rim, and a slow band of light that slides through the glass."""
        rim = QLinearGradient(b.topLeft(), b.bottomLeft())
        for at, a in ((0, 0.62), (0.3, 0.14), (0.7, 0.10), (1, 0.38)):
            rim.setColorAt(at, tint(PEARL, a))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 60), 1))    # a crisp edge against white pages
        p.drawRoundedRect(b.adjusted(-0.5, -0.5, 0.5, 0.5), r + 0.5, r + 0.5)
        line = b.adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QBrush(rim), 1))
        p.drawRoundedRect(line, r - 0.5, r - 0.5)
        at = self._sweep()
        if at is None:
            return
        wide = 46.0
        x = b.left() - wide * 1.5 + at * (b.width() + wide * 3)
        band = QLinearGradient(QPointF(x - wide, b.top()), QPointF(x + wide, b.top() + wide * 0.9))
        for strength, brush in ((0.13, "fill"), (0.8, "rim")):
            for q, a in ((0, 0), (0.5, strength), (1, 0)):
                band.setColorAt(q, tint(PEARL, a))
            if brush == "fill":
                p.fillPath(shape, band)
            else:
                p.setPen(QPen(QBrush(band), 1.2))
                p.drawRoundedRect(line, r - 0.5, r - 0.5)


class Capsule(Glass):
    """A drop of glass that is only as big as what it has to say. The window is a fixed, see-through area around it."""
    mic = Signal()
    dictate = Signal()
    stop = Signal()
    answered = Signal(bool)
    model = Signal(str)
    moved = Signal()              # or changed height: whatever is attached should follow

    H, TEXT = 40, 300             # height of one line, widest text
    W, TALL = 480, 150            # the window
    MARK, KEY = 38, 28            # width of the streaks, size of a button

    def __init__(self):
        super().__init__(self.W, self.TALL)
        self.state, self.main, self.sub = "starting", "Getting ready", ""
        self.question = ""
        self.brain, self.used = "haiku", None
        self.lines: list[tuple[str, bool]] = []
        self.spot = (0.0, 0.0)     # middle of the bar, and its fixed edge (bottom, or top when it grows down)
        self.fold = QTimer(self, singleShot=True, timeout=self._fold)
        self.unpick = QTimer(self, singleShot=True, timeout=lambda: self._pick(False))
        self._lay_out()
        self._jump()

    # ------------------------------------------------------------ state

    def set(self, state: str, main: str, sub: str = "", question: str = "") -> None:
        same = state == self.state and bool(question) == bool(self.question) and not sub and not self.sub
        self.state, self.main, self.sub, self.question = state, main, sub, question
        self.folded = self.picking = False
        self.fold.stop()
        if state == "muted" and sub:   # the resting state: say it, then get out of the way
            self.fold.start(4000)
        self._lay_out(keep_width=same and state in ("listening", "dictating"))
        self._wake()
        self.update()

    folded = picking = False

    def _fold(self) -> None:
        self.folded = True
        self._lay_out()
        self._wake()

    def _lay_out(self, keep_width=False) -> None:
        """Choose the words, then the size that fits them."""
        s, main, sub = self.state, self.main, self.sub
        if self.question:
            main, sub = self.question, ""
        elif s == "acting" and sub:
            main, sub = sub, ""                # what it is doing now matters more than what you asked
        elif s in ("thinking", "starting") or (s, main) in (("listening", "Listening"), ("dictating", "Dictating")):
            sub = ""
        if self.folded or self.picking:
            main = sub = ""
        big, small = QFontMetricsF(font(13, QFont.Weight.DemiBold)), QFontMetricsF(font(12))
        lines = wrap(main, big, self.TEXT) if main else []
        most = 4 if self.question else 2 if s in ("listening", "dictating") and not sub else 3 if not sub else 2
        if len(lines) > most:
            # Speech shows its newest words, everything else its first.
            lines = ["…" + lines[-most], *lines[len(lines) - most + 1:]] if s in ("listening", "dictating") else \
                [*lines[:most - 1], " ".join(lines[most - 1:])]
        self.lines = [(big.elidedText(x, Qt.TextElideMode.ElideRight, self.TEXT + 8), True) for x in lines]
        for x in wrap(sub, small, self.TEXT)[:2] if sub else []:
            self.lines.append((small.elidedText(x, Qt.TextElideMode.ElideRight, self.TEXT + 8), False))
        text = max(((big if b else small).horizontalAdvance(x) for x, b in self.lines), default=0.0)
        w = self.MARK + (math.ceil(text) + 10 if text else 0) + sum(self._key_width(k) + 4 for k in self._keys()) + 4
        if keep_width:
            w = max(w, self.want[0])           # don't twitch as each word lands
        self.want = (float(w), float(max(self.H, 18 * len(self.lines) + (18 if len(self.lines) > 1 else 0))))
        if self.still:
            self._jump()
        self.moved.emit()

    # ------------------------------------------------------------ layout

    def place(self, saved=None) -> None:
        """Where it was left, if that is still on a screen; otherwise bottom centre."""
        try:
            x, y, self.down = float(saved[0]), float(saved[1]), bool(saved[2])
            here = QPoint(round(x), round(y + (self.H / 2 if self.down else -self.H / 2)))
            if not any(q.geometry().contains(here) for q in QGuiApplication.screens()):
                raise ValueError
        except (TypeError, ValueError, IndexError):
            a = QGuiApplication.primaryScreen().availableGeometry()
            x, y, self.down = a.center().x() + 0.5, a.bottom() - 12.0, False
        self.spot = (x, y)
        a = self.area()                        # the taskbar or resolution may have changed since
        lo, hi = (a.top() + 6, a.bottom() - 6 - self.H) if self.down else (a.top() + 6 + self.H, a.bottom() - 6)
        self.spot = (x, min(max(y, lo), hi))
        self._put()

    def saved_place(self) -> list:
        return [round(self.spot[0]), round(self.spot[1]), self.down]

    def area(self):
        """The usable part of the monitor the bar is on."""
        x, y = self.spot
        q = QGuiApplication.screenAt(QPoint(round(x), round(y + (self.H / 2 if self.down else -self.H / 2))))
        return (q or self.screen() or QGuiApplication.primaryScreen()).availableGeometry()

    def _put(self) -> None:
        a, (x, y) = self.area(), self.spot
        left = min(max(x - self.W / 2, a.left() + 6 - self.PAD), a.right() - 6 + self.PAD - self.W)
        self.mid = x - left
        self.move(round(left), round(y - self.PAD if self.down else y - self.TALL + self.PAD))
        self.moved.emit()

    def drag_by(self, d) -> None:
        self.spot = (self.spot[0] + d.x(), self.spot[1] + d.y())
        self._put()
        self._busy_until = time.monotonic() + 0.6
        self._next_look = 0.0
        self._wake()

    def _settle(self) -> None:
        """After a move: keep it on the screen, and make it grow towards the middle of it."""
        a, (x, y), h = self.area(), self.spot, self.size_[1]
        top = y if self.down else y - h
        down = top + h / 2 < a.top() + a.height() * 0.35
        top = min(max(top, a.top() + 6), a.bottom() - 6 - h)
        half = self.size_[0] / 2 + 6
        self.down = down
        self.spot = (min(max(x, a.left() + half), a.right() - half), top if down else top + h)
        self._put()
        self.update()

    def _keys(self) -> list[str]:
        """Buttons from left to right. Only what is useful now."""
        if self.question:
            return ["no", "yes"]
        if self.picking:
            return list(MODELS)
        if self.state in ("thinking", "acting"):
            return ["stop"]
        if self.state == "starting":
            return []
        if self.state == "dictating":
            return ["dictate"]
        chip = ["model"] if self.sub or self.folded else []   # not while your words are on show
        return chip + (["mic"] if self.live else ["dictate", "mic"])

    def _model_name(self, kind: str) -> str:
        if kind != "model":
            return MODELS[kind][0]
        name = MODELS[self.brain][0]
        roomy = self.state in ("listening", "muted")   # messages about trouble need the space
        return f"{name}: {MODELS[self.used][0]}" if self.brain == "auto" and self.used and roomy else name

    def _key_width(self, kind: str) -> int:
        if kind == "model" or kind in MODELS:
            name = self._model_name(kind)
            return math.ceil(QFontMetricsF(font(12, QFont.Weight.DemiBold)).horizontalAdvance(name)) + (24 if kind == "model" else 22)
        return {"yes": 54, "no": 54}.get(kind, self.KEY)

    def _buttons(self) -> dict[str, QRectF]:
        b, x, out = self.body(), self.body().right() - 6, {}
        for k in reversed(self._keys()):
            w = self._key_width(k)
            out[k] = QRectF(x - w, b.center().y() - self.KEY / 2, w, self.KEY)
            x -= w + 4
        return out

    TIPS = {"mic": "Microphone (Ctrl+Alt+Space)", "stop": "Stop (Esc twice)", "dictate": "Dictate at the cursor (Right Ctrl)",
            "yes": 'Or say "yes"', "no": 'Or say "no"', "model": "Choose which Claude model answers",
            **{k: v[1] for k, v in MODELS.items()}}

    def _press(self, kind) -> None:
        if kind in ("yes", "no"):
            self.answered.emit(kind == "yes")
        elif kind == "model":
            self._pick(True)
        elif kind in MODELS:
            self._pick(False)
            self.model.emit(kind)
        elif kind:
            getattr(self, kind).emit()
        elif self.picking:
            self._pick(False)

    def _pick(self, on: bool) -> None:
        """Swap the bar's contents for the list of models, and back."""
        self.picking = on
        self.unpick.start(8000) if on else self.unpick.stop()
        if not on and self.state == "muted" and self.sub:
            self.folded = True
        self._lay_out()
        self._wake()
        self.update()

    def set_brain(self, key: str) -> None:
        self.brain, self.used = key if key in MODELS else "haiku", None
        self._lay_out()
        self._wake()
        self.update()

    # ------------------------------------------------------------ paint

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        b, r, shape = self._pane(p)
        colour = AMBER if self.state in ("confirm", "error") else JADE if self.live else MIST
        if self.live or self.state in ("confirm", "error"):
            glow = QRadialGradient(QPointF(b.left() + 18, b.center().y()), 64)
            glow.setColorAt(0, tint(colour, 0.13 + 0.3 * min(1.0, self._shown * 1.4)))
            glow.setColorAt(1, tint(colour, 0))
            p.fillPath(shape, glow)
        self._light(p, shape, b, r)
        self._streaks(p, QRectF(b.left() + 14, b.center().y() - 7, 17, 14), colour)
        self._words(p, b)
        for k, box in self._buttons().items():
            self._button(p, k, box)

    def _streaks(self, p: QPainter, box: QRectF, colour: QColor) -> None:
        """Three streaks of moving air. Length is the voice; drift is work in progress."""
        for i, reach in enumerate((0.7, 1.0, 0.5)):
            y = box.top() + 2 + i * (box.height() - 4) / 2
            wob = 0.5 + 0.5 * math.sin(self.phase * (5 + i) + i * 1.9)
            x0, n, alpha = 0.0, 0.28 + 0.3 * reach, 1.0
            if self.state in ("thinking", "acting", "starting"):
                n = 0.3 + 0.3 * reach
                t = 0.4 if self.still else (self.phase * (1.3 if self.state == "acting" else 0.8) + i * 0.37) % 1.0
                x0, alpha = t * (1 - n), math.sin(math.pi * t)
            elif self.live:
                n = min(1.0, 0.24 + reach * min(1.0, self._shown * 1.5) * (0.6 + 0.4 * wob))
            p.setPen(QPen(tint(colour, alpha), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            left = box.left() + x0 * box.width()
            p.drawLine(QPointF(left, y), QPointF(left + n * box.width(), y))

    def _words(self, p: QPainter, b: QRectF) -> None:
        if not self.lines:
            return
        right = min((k.left() for k in self._buttons().values()), default=b.right() - 4) - 4
        p.save()
        p.setClipRect(QRectF(b.left(), b.top(), right - b.left(), b.height()))  # while the glass is still growing
        y = b.center().y() - 9 * len(self.lines)
        for text, strong in self.lines:
            p.setFont(font(13, QFont.Weight.DemiBold) if strong else font(12))
            box = QRectF(b.left() + self.MARK, y, self.TEXT + 20, 18)
            p.setPen(QColor(0, 0, 0, 70))
            p.drawText(box.translated(0, 0.8), Qt.AlignmentFlag.AlignVCenter, text)
            p.setPen(PEARL if strong else MIST)
            p.drawText(box, Qt.AlignmentFlag.AlignVCenter, text)
            y += 18
        p.restore()

    def _button(self, p: QPainter, kind: str, r: QRectF) -> None:
        hot = self.hover == kind
        p.setPen(Qt.PenStyle.NoPen)
        if kind in ("yes", "no"):
            p.setBrush((AMBER.lighter(108) if hot else AMBER) if kind == "yes" else tint(PEARL, 0.26 if hot else 0.14))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            p.setPen(INK if kind == "yes" else PEARL)
            p.setFont(font(12, QFont.Weight.DemiBold))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Allow" if kind == "yes" else "Don't")
            return
        if kind == "model" or kind in MODELS:
            chosen = kind == self.brain
            p.setBrush(tint(PEARL, 0.92 if chosen else 0.24 if hot else 0.12 if kind == "model" else 0.0))
            p.drawRoundedRect(r.adjusted(0, 2, 0, -2), 12, 12)
            p.setPen(INK if chosen else PEARL)
            p.setFont(font(12, QFont.Weight.DemiBold))
            p.drawText(r.adjusted(0, 0, -7, 0) if kind == "model" else r, Qt.AlignmentFlag.AlignCenter,
                       self._model_name(kind))
            if kind == "model":                # a small arrow: there is a choice here
                x, y = r.right() - 10, r.center().y()
                p.setPen(QPen(MIST, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawPolyline([QPointF(x - 2.6, y - 1), QPointF(x, y + 1.6), QPointF(x + 2.6, y - 1)])
            return
        on = (kind == "mic" and self.live) or (kind == "dictate" and self.state == "dictating")
        if on or hot:
            p.setBrush((JADE.lighter(106) if hot else JADE) if on else tint(PEARL, 0.2))
            p.drawEllipse(r)
        ink = INK if on else PEARL
        c = r.center()
        p.setPen(QPen(ink, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if kind == "mic":
            p.drawRoundedRect(QRectF(c.x() - 2.5, c.y() - 7, 5, 9), 2.5, 2.5)
            p.drawArc(QRectF(c.x() - 5, c.y() - 5, 10, 9.5), 180 * 16, 180 * 16)
            p.drawLine(QPointF(c.x(), c.y() + 4.7), QPointF(c.x(), c.y() + 7.2))
            if not on:
                p.drawLine(QPointF(c.x() - 6, c.y() - 6.5), QPointF(c.x() + 6, c.y() + 6.5))
        elif kind == "stop":
            p.setBrush(ink)
            p.drawRoundedRect(QRectF(c.x() - 4, c.y() - 4, 8, 8), 1.2, 1.2)
        else:  # a text cursor between two words
            p.drawLine(QPointF(c.x(), c.y() - 6.5), QPointF(c.x(), c.y() + 6.5))
            for s in (-1, 1):
                p.drawLine(QPointF(c.x(), c.y() - 6.5), QPointF(c.x() + 2.2 * s, c.y() - 6.5))
                p.drawLine(QPointF(c.x(), c.y() + 6.5), QPointF(c.x() + 2.2 * s, c.y() + 6.5))
                p.drawLine(QPointF(c.x() + 4.5 * s, c.y() + 1.5), QPointF(c.x() + 7.5 * s, c.y() + 1.5))


class _Page(QTextDocument):
    def loadResource(self, *_):
        return None                            # never fetch a picture or file an answer mentions


class Answer(Glass):
    """The reading window: the bar's glass, attached to the bar. Stays until it is dismissed."""
    closed = Signal()
    dragged = Signal(QPoint)

    TEXT, SIDE, GAP = 440, 20, 10

    def __init__(self):
        super().__init__(self.TEXT + 2 * self.SIDE + 2 * self.PAD, 400)
        self.asked = ""
        self.page = _Page()
        self.page.setDocumentMargin(0)
        self.page.setIndentWidth(16)
        self.page.setDefaultFont(font(14))
        self.scroll = 0.0

    def show_answer(self, asked: str, text: str, partial: bool) -> None:
        new = not self.isVisible() or self.state != "thinking"
        self.state = "thinking" if partial else "answer"
        if new:
            self.scroll = 0.0
        fm = QFontMetricsF(font(12))
        lines = wrap(asked, fm, self.TEXT - 40)
        self.asked = fm.elidedText(" ".join(lines[:1]) + ("…" if len(lines) > 1 else ""), Qt.TextElideMode.ElideRight, self.TEXT - 36)
        text = re.sub(r"(?m)^#+\s*(.+?)\s*#*$", r"**\1**", text)   # headings are too big for a small window
        self.page.setMarkdown(text, QTextDocument.MarkdownFeature.MarkdownDialectGitHub | QTextDocument.MarkdownFeature.MarkdownNoHTML)
        c = QTextCursor(self.page)
        c.select(QTextCursor.SelectionType.Document)
        ink, gap = QTextCharFormat(), QTextBlockFormat()
        ink.setForeground(PEARL)
        ink.setFontUnderline(False)
        c.mergeCharFormat(ink)
        gap.setLineHeight(118, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        gap.setTopMargin(0)
        gap.setBottomMargin(7)
        c.mergeBlockFormat(gap)
        self.page.setTextWidth(self.TEXT)
        wide = max(200.0, min(self.TEXT, self.page.idealWidth()), min(self.TEXT, fm.horizontalAdvance(self.asked) + 36))
        w = math.ceil(wide) + 2 * self.SIDE
        self.want = (float(w if new else max(w, self.want[0])), self.HEAD + self.page.size().height() + 12)
        if not self.isVisible():
            self.size_, self.speed = [min(w, 160.0), 40.0], [0.0, 0.0]   # it pours out of the bar
        if self.still:
            self._jump()
        self.scroll = min(self.scroll, self._hidden())
        self.show()
        self._wake()
        self.update()

    HEAD = 40

    def _room(self) -> float:
        return self.body().height() - self.HEAD - 12

    def _hidden(self) -> float:
        """How much text doesn't fit."""
        tall = min(self.want[1], self.height() - 2 * self.PAD) - self.HEAD - 12
        return max(0.0, self.page.size().height() - tall)

    def attach(self, bar: Capsule) -> None:
        """Sit against the bar, on whichever side has the space."""
        a, (x, y), self.down = bar.area(), bar.spot, bar.down
        far = y + (bar.want[1] if bar.down else -bar.want[1])
        edge = far + (self.GAP if bar.down else -self.GAP)
        room = (a.bottom() - 8 - edge) if bar.down else (edge - a.top() - 8)
        h = int(max(140, min(640, room))) + 2 * self.PAD
        w = self.width()
        left = min(max(x - w / 2, a.left() + 6 - self.PAD), a.right() - 6 + self.PAD - w)
        self.mid = x - left
        self.setGeometry(round(left), round(edge - self.PAD if bar.down else edge - h + self.PAD), w, h)
        self.scroll = min(self.scroll, self._hidden())
        self._next_look = 0.0
        self._wake()

    def let_through(self, on: bool) -> None:
        """While Groundsoar works, its clicks (and yours) go to what is underneath."""
        h = ctypes.c_void_p(int(self.winId()))
        style = user32.GetWindowLongW(h, -20)
        user32.SetWindowLongW(h, -20, style | 0x20 if on else style & ~0x20)

    def drag_by(self, d) -> None:
        self.dragged.emit(d)

    def wheelEvent(self, e):
        self.scroll = min(self._hidden(), max(0.0, self.scroll - e.angleDelta().y() * 0.5))
        self.update()

    TIPS = {"close": 'Close, or say "okay"'}

    def _buttons(self) -> dict[str, QRectF]:
        b = self.body()
        return {"close": QRectF(b.right() - 36, b.top() + 7, 28, 28)}

    def _press(self, kind) -> None:
        if kind == "close":
            self.closed.emit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        b, r, shape = self._pane(p)
        self._light(p, shape, b, r)
        p.setFont(font(12))
        p.setPen(MIST)
        p.save()
        p.setClipRect(b.adjusted(self.SIDE - 2, 0, -38, 0))
        p.drawText(QRectF(b.left() + self.SIDE, b.top() + 12, self.TEXT, 18), Qt.AlignmentFlag.AlignVCenter, self.asked)
        p.restore()
        box = self._buttons()["close"]
        if self.hover == "close":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tint(PEARL, 0.2))
            p.drawEllipse(box)
        c = box.center()
        p.setPen(QPen(PEARL, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for s in (-1, 1):
            p.drawLine(QPointF(c.x() - 4, c.y() - 4 * s), QPointF(c.x() + 4, c.y() + 4 * s))
        room = self._room()
        if room <= 0:
            return
        p.save()
        p.setClipRect(QRectF(b.left() + 8, b.top() + self.HEAD, b.width() - 16, room + 5))
        p.translate(b.left() + self.SIDE, b.top() + self.HEAD - self.scroll)
        self.page.drawContents(p, QRectF(0, self.scroll, self.TEXT + 4, room + 5))
        p.restore()
        hidden = self._hidden()
        if hidden > 1:                         # a thin thumb, only when there is more to read
            tall = self.page.size().height()
            n = max(24.0, room * room / tall)
            p.setPen(QPen(tint(PEARL, 0.45), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            y = b.top() + self.HEAD + (room - n) * self.scroll / hidden
            p.drawLine(QPointF(b.right() - 8, y), QPointF(b.right() - 8, y + n))


def wrap(text: str, fm: QFontMetricsF, width: float) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        if cur and fm.horizontalAdvance(cur + " " + w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    return lines + [cur] if cur or not lines else lines


def icon(live: bool) -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(INK)
    p.drawEllipse(QRectF(2, 2, 60, 60))
    p.setPen(QPen(JADE if live else MIST, 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for y, x0, x1 in ((21, 22, 50), (32, 13, 44), (43, 25, 39)):
        p.drawLine(x0, y, x1, y)
    p.end()
    return QIcon(pm)


class Tray(QSystemTrayIcon):
    def __init__(self, app):
        super().__init__(icon(False))
        self.menu = m = QMenu()
        self.mic = QAction("Turn microphone on", m, triggered=app.toggle_mic)
        self.show_bar = QAction("Show the bar", m, triggered=app.show_bar)
        m.addActions([self.mic, self.show_bar])
        phrase = (app.cfg["wake_phrase"] or "").title()
        self.wake = QAction(f'Listen for "{phrase}"', m, checkable=True, triggered=app.set_wake)
        self.startup = QAction("Start with Windows", m, checkable=True, triggered=self._start_with_windows)
        m.addActions([self.wake, self.startup, QAction(f'Sleep until "{phrase}"', m, triggered=app.sleep)])
        m.aboutToShow.connect(lambda: self.startup.setChecked(win.starts_with_windows()))
        m.addSeparator()
        self.mics = m.addMenu("Microphone")
        self.mics.aboutToShow.connect(lambda: self._list_mics(app))
        m.addSection("Claude model")
        self.models = {}
        for key, name in ((k, f"{n}: {why[0].lower()}{why[1:]}") for k, (n, why) in MODELS.items()):
            a = QAction(name, m, checkable=True, triggered=lambda _=False, k=key: app.set_model(k))
            self.models[key] = a
            m.addAction(a)
        m.addSeparator()
        m.addAction(QAction("Find my microphone", m, triggered=lambda: app.find_mic()))
        m.addAction(QAction("Quit Groundsoar", m, triggered=app.quit))
        self.setContextMenu(m)
        self.setToolTip("Groundsoar")
        self.activated.connect(lambda why: app.show_bar() if why == self.ActivationReason.Trigger else None)

    def _start_with_windows(self, on: bool) -> None:
        try:
            win.start_with_windows(on)
        except Exception as e:
            print("start with Windows:", repr(e)[:300], flush=True)
            self.showMessage("Groundsoar", "Windows didn't let me change that")

    def _list_mics(self, app) -> None:
        from .speech import microphones
        self.mics.clear()
        for _, name in microphones():
            a = self.mics.addAction(name)
            a.setCheckable(True)
            a.setChecked(name == app.cfg["microphone"])
            a.triggered.connect(lambda _=False, n=name: app.use_mic(n))
