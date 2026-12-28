"""Groundsoar's own cursor: a drop of the bar's glass that flies out, hovers over things, and flies home.

It is separate from the mouse. Its tip marks the exact spot. It magnifies what is under it, carries the bar's three
streaks inside, and trails them behind it in flight. None of its windows can be clicked, focused or captured.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QBrush, QFont, QFontMetricsF, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QRadialGradient, QTransform)
from PySide6.QtWidgets import QWidget

from . import ui

AMBER, INK, JADE, MIST, PEARL, tint = ui.AMBER, ui.INK, ui.JADE, ui.MIST, ui.PEARL, ui.tint


def drop() -> QPainterPath:
    """The glass, with its tip at 0,0 and its belly down and to the right, so it never covers what it marks."""
    p = QPainterPath(QPointF(0, 0))
    p.cubicTo(QPointF(7, 1.5), QPointF(16, 1.5), QPointF(22, 7))
    p.cubicTo(QPointF(28.5, 13.5), QPointF(28.5, 22), QPointF(25, 25))
    p.cubicTo(QPointF(22, 28.5), QPointF(13.5, 28.5), QPointF(7, 22))
    p.cubicTo(QPointF(1.5, 16), QPointF(1.5, 7), QPointF(0, 0))
    return p


BELLY = QPointF(15.5, 15.5)


class Label(ui.Glass):
    """What it has to say about the thing it is hovering over."""

    def __init__(self):
        super().__init__(320, 140)
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput)
        self.state, self.down = "answer", True
        self.lines: list[str] = []

    def say(self, text: str, tip: QPointF, area) -> None:
        fm = QFontMetricsF(ui.font(13, QFont.Weight.DemiBold))
        self.lines = ui.wrap(text, fm, 260)[:5]
        w = math.ceil(max(fm.horizontalAdvance(x) for x in self.lines)) + 28
        h = 18 * len(self.lines) + 16
        self.want = (float(w), float(h))
        self.resize(w + 2 * self.PAD, h + 2 * self.PAD)
        x = tip.x() + 38
        if x + w > area.right() - 8:           # no room on the right
            x = max(area.left() + 8.0, tip.x() - 14 - w)
        y = min(max(area.top() + 8.0, tip.y() + 15.5 - h / 2), area.bottom() - 8.0 - h)
        self.mid = self.width() / 2
        self.move(round(x) - self.PAD, round(y) - self.PAD)
        self._jump()
        self.show()
        self._look(time.monotonic())
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        b, r, shape = self._pane(p)
        self._light(p, shape, b, r)
        p.setFont(ui.font(13, QFont.Weight.DemiBold))
        p.setPen(PEARL)
        for i, ln in enumerate(self.lines):
            p.drawText(QRectF(b.left() + 14, b.top() + 8 + i * 18, b.width(), 18), Qt.AlignmentFlag.AlignVCenter, ln)


class Halo(QWidget):
    """A thin outline round the thing being hovered over."""

    def __init__(self):
        super().__init__()
        ui._float(self, click_through=True)
        self.colour = JADE

    def around(self, box: QRectF, colour) -> None:
        self.colour = colour
        self.setGeometry(box.adjusted(-8, -8, 8, 8).toAlignedRect())
        self.show()
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        b = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        r = min(10.0, b.height() / 2)
        p.setBrush(tint(self.colour, 0.10))
        for w, c in ((3.6, tint(INK, 0.45)), (1.6, self.colour)):  # the dark edge keeps it visible on any app
            p.setPen(QPen(c, w))
            p.drawRoundedRect(b, r, r)
            p.setBrush(Qt.BrushStyle.NoBrush)


class Cursor(QWidget):
    HALF = 100                                 # the window reaches this far from the tip: room for the trail

    def __init__(self, bar: ui.Capsule):
        super().__init__()
        ui._float(self, click_through=True)
        self.resize(2 * self.HALF, 2 * self.HALF)
        self.bar = bar
        self.label, self.halo = Label(), Halo()
        self.shape = drop()
        self.pos_, self.vel, self.to = QPointF(), QPointF(), QPointF()
        self.kind, self.text, self.box = "act", "", None
        self.until = 0.0
        self.out = self.homing = self.there = self.press = False
        self.pressed_at = -9.0
        self.size_now = 0.0                    # grows out of the bar, shrinks back into it
        self.behind: QImage | None = None
        self._looked = 0.0
        self.still = not ui.motion_allowed()
        self._last = time.monotonic()
        self.timer = QTimer(self, interval=12, timerType=Qt.TimerType.PreciseTimer, timeout=self._tick)
        for w in (self, self.halo):
            ui.hide_from_capture(w)
        self.label.see_through()
        self.label.hands_off = bar.hands_off
        self.backdrop = ui.Backdrop() if bar.backdrop else None

    # ------------------------------------------------------------ orders

    @staticmethod
    def local(x: float, y: float) -> QPointF:
        """Real pixels to Qt's units."""
        for s in QGuiApplication.screens():
            g, k = s.geometry(), s.devicePixelRatio()
            if 0 <= (x - g.x()) / k < g.width() and 0 <= (y - g.y()) / k < g.height():
                return QPointF(g.x() + (x - g.x()) / k, g.y() + (y - g.y()) / k)
        return QPointF(x, y)

    def mark(self, at, text="", kind="act", seconds=20.0, rect=None, press=False) -> None:
        """Fly to a spot, given in real pixels, and hover there. rect: the thing there, to outline."""
        to = self.local(*at)
        moved = not self.out or self.homing or (to - self.to).manhattanLength() > 2
        self.to, self.text, self.kind, self.press = to, text, kind, press
        self.box = None
        if rect:
            a, b = self.local(rect[0], rect[1]), self.local(rect[2] - 1, rect[3] - 1)
            box = QRectF(a, b).normalized()
            if 6 < box.width() < 700 and 6 < box.height() < 260:   # not a whole pane
                self.box = box
        self.until = time.monotonic() + seconds
        self.homing = False
        if not self.out:
            self.out, self.pos_, self.vel, self.size_now = True, self._home(), QPointF(), 0.2
            self._last = time.monotonic()
        if moved:
            self.there = False
            self.label.hide()
            self.halo.hide()
        if self.still:
            self.pos_, self.vel, self.size_now = QPointF(to), QPointF(), 1.0
        if self.there:
            self._arrive()
        self._place()
        self.show()
        self.raise_()
        self.timer.start(12)

    def clear(self) -> None:
        """Fly home."""
        self.label.hide()
        self.halo.hide()
        if not self.out:
            return
        if self.still:
            return self._vanish()
        self.homing, self.there, self.press = True, False, False
        self.timer.start(12)

    def rest(self) -> None:
        """The task is over. Something being shown stays a while; otherwise go home shortly."""
        if self.out and self.kind == "act":
            self.until = min(self.until, time.monotonic() + 0.7)

    def _home(self) -> QPointF:
        b = self.bar.body()
        return QPointF(self.bar.x() + b.left() + 12, self.bar.y() + b.center().y() - 10)

    def _vanish(self) -> None:
        self.out = self.homing = self.there = False
        self.timer.stop()
        self.hide()

    # ------------------------------------------------------------ flight

    def _tick(self) -> None:
        now = time.monotonic()
        dt, self._last = min(0.05, now - self._last), now
        if not self.homing and now > self.until:
            return self.clear()
        goal = self._home() if self.homing else self.to
        for _ in range(4):                     # a firm spring: quick to leave, soft to land, no overshoot
            self.vel += ((goal - self.pos_) * 520 - self.vel * 44) * (dt / 4)
            self.pos_ += self.vel * (dt / 4)
        far = math.hypot(goal.x() - self.pos_.x(), goal.y() - self.pos_.y())
        size = min(1.0, 0.25 + far / 90) if self.homing else 1.0
        self.size_now += (size - self.size_now) * min(1.0, dt * 14)
        if self.homing and far < 5:
            return self._vanish()
        if not self.homing and not self.there and far < 3:
            self.there = True
            self._arrive()
        moving = far > 0.4 or now - self.pressed_at < 0.5
        self._place()
        if now - self._looked > (0.03 if moving else 0.12):
            self._look(now)
        self.update()
        self.timer.setInterval(12 if moving else 33 if not self.still else 120)

    def _arrive(self) -> None:
        if self.press:
            self.press, self.pressed_at = False, time.monotonic()
        colour = JADE if self.kind in ("act", "hover") else AMBER
        if self.box and self.kind != "act":
            self.halo.around(self.box, colour)
        if self.text:
            screen = QGuiApplication.screenAt(self.to.toPoint()) or QGuiApplication.primaryScreen()
            self.label.say(self.text, self.to, screen.availableGeometry())
        self.raise_()

    def _place(self) -> None:
        self.move(math.floor(self.pos_.x()) - self.HALF, math.floor(self.pos_.y()) - self.HALF)

    def _look(self, now: float) -> None:
        self._looked = now
        if not self.backdrop or self.bar._game:
            self.behind = None
            return
        k = self.devicePixelRatioF()
        at = ctypes.wintypes.RECT()
        ui.user32.GetWindowRect(ctypes.c_void_p(int(self.winId())), ctypes.byref(at))
        n = round(32 * k)
        a = self.backdrop.grab(at.left + round(self.HALF * k), at.top + round(self.HALF * k), n, n)
        if a is None:
            self.behind = None
            return
        px = np.full((n, n, 4), 255, np.uint8)
        px[..., :3] = a
        self.behind = QImage(px.data, n, n, n * 4, QImage.Format.Format_RGB32).copy()

    # ------------------------------------------------------------ paint

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        now = time.monotonic()
        colour = JADE if self.kind in ("act", "hover") else AMBER
        tip = QPointF(self.HALF + self.pos_.x() - math.floor(self.pos_.x()), self.HALF + self.pos_.y() - math.floor(self.pos_.y()))
        speed = math.hypot(self.vel.x(), self.vel.y())
        if self.there and not self.still:      # floating
            tip += QPointF(1, 1) * (1.1 + 1.1 * math.sin(now * 2.6))
        since = now - self.pressed_at
        if since < 0.5 and not self.still:     # a click: one ring from the tip
            t = since / 0.5
            for w, c in ((3.6, tint(INK, 0.4 * (1 - t))), (1.8, tint(colour, 1 - t))):
                p.setPen(QPen(c, w))
                r = 5 + 21 * (1 - (1 - t) ** 3)
                p.drawEllipse(tip, r, r)
        self._trail(p, tip, speed, colour)
        s = self.size_now * (1 - 0.16 * max(0.0, 1 - since / 0.16) if since < 0.16 else 1)
        p.translate(tip)
        p.scale(s, s)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(4):
            p.setBrush(tint(ui.QColor(0, 0, 0), 0.07))
            p.save()
            p.translate(-0.6 * i, 1.6 - 0.5 * i)
            p.scale(1 + 0.05 * i, 1 + 0.05 * i)
            p.drawPath(self.shape)
            p.restore()
        if self.behind is not None:            # a drop magnifies what is under it
            k, zoom = self.devicePixelRatioF(), 1.45
            b = QBrush(self.behind)
            t = QTransform()
            t.translate(BELLY.x(), BELLY.y())
            t.scale(zoom / k, zoom / k)
            t.translate(-BELLY.x() * k, -BELLY.y() * k)
            b.setTransform(t)
            p.fillPath(self.shape, b)
            p.fillPath(self.shape, tint(INK, 0.5))
        else:
            p.fillPath(self.shape, tint(INK, 0.85))
        glow = QRadialGradient(QPointF(20, 21), 19)
        glow.setColorAt(0, tint(colour, 0.55))
        glow.setColorAt(1, tint(colour, 0.0))
        p.fillPath(self.shape, glow)
        for i, (x, n) in enumerate(((11.5, 7.5), (10.5, 11), (12.5, 5.5))):   # the bar's streaks
            y = 11.6 + i * 4.3
            wob = 0 if self.still else 0.9 * math.sin(now * (3.1 + i * 0.7) + i * 1.9)
            p.setPen(QPen(PEARL, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(x, y), QPointF(x + n + wob, y))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(tint(INK, 0.55), 2.4))
        p.drawPath(self.shape)
        rim = QLinearGradient(QPointF(0, 0), QPointF(27, 27))
        for at, a in ((0, 1.0), (0.45, 0.45), (1, 0.85)):
            rim.setColorAt(at, tint(PEARL, a))
        p.setPen(QPen(QBrush(rim), 1.2))
        p.drawPath(self.shape)

    def _trail(self, p: QPainter, tip: QPointF, speed: float, colour) -> None:
        """The streaks, left hanging in the air behind it."""
        if speed < 60 or self.still:
            return
        back = QPointF(-self.vel.x() / speed, -self.vel.y() / speed)
        side = QPointF(-back.y(), back.x())
        start = tip + BELLY * self.size_now
        for i, reach in enumerate((0.7, 1.0, 0.5)):
            n = min(74.0, speed * 0.035) * reach
            a = start + side * ((i - 1) * 6.5 * self.size_now) + back * 8
            b = a + back * n
            g = QLinearGradient(a, b)
            g.setColorAt(0, tint(colour, 0.85))
            g.setColorAt(1, tint(colour, 0.0))
            p.setPen(QPen(QBrush(g), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(a, b)
