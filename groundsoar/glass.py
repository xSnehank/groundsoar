"""Liquid glass: bends and frosts the pixels behind a rounded shape.

The look follows the "Apple Tahoe Liquid Glass" web component by @jahed on 21st.dev: a circular bend that is
strongest at the lip, a slight colour split there, frost and a tone curve inside. Browsers do that with SVG filters;
here it is a lookup table over a small copy of the screen, which stays in memory and is overwritten each time.
"""
from __future__ import annotations

import ctypes
from functools import lru_cache

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

SRCCOPY = 0x00CC0020  # without CAPTUREBLT, which makes the mouse cursor flicker


class _Header(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("w", ctypes.c_int32), ("h", ctypes.c_int32), ("planes", ctypes.c_uint16),
                ("bits", ctypes.c_uint16), ("compression", ctypes.c_uint32), ("bytes", ctypes.c_uint32),
                ("xppm", ctypes.c_int32), ("yppm", ctypes.c_int32), ("used", ctypes.c_uint32), ("important", ctypes.c_uint32)]


class Backdrop:
    """Copies one rectangle of the screen, in real pixels. Our own windows are excluded from capture, so are not in it."""

    def __init__(self):
        self.user, self.gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        P, I = ctypes.c_void_p, ctypes.c_int
        for f, res, args in ((self.user.GetDC, P, [P]), (self.user.ReleaseDC, I, [P, P]),
                             (self.gdi.CreateCompatibleDC, P, [P]), (self.gdi.SelectObject, P, [P, P]),
                             (self.gdi.CreateDIBSection, P, [P, P, ctypes.c_uint, P, P, ctypes.c_uint32]),
                             (self.gdi.DeleteObject, I, [P]),
                             (self.gdi.BitBlt, I, [P, I, I, I, I, P, I, I, ctypes.c_uint32])):
            f.restype, f.argtypes = res, args
        self.dc = self.gdi.CreateCompatibleDC(None)
        self.bitmap = self.view = None

    def grab(self, x: int, y: int, w: int, h: int) -> np.ndarray | None:
        if self.view is None or self.view.shape[0] < h or self.view.shape[1] < w:
            hh, ww = max(h, 160), max(w, 700)
            bits = ctypes.c_void_p()
            head = _Header(40, ww, -hh, 1, 32, 0, 0, 0, 0, 0, 0)
            new = self.gdi.CreateDIBSection(self.dc, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
            if not new:
                return None
            self.gdi.SelectObject(self.dc, new)
            if self.bitmap:
                self.gdi.DeleteObject(self.bitmap)
            self.bitmap = new
            self.view = np.ctypeslib.as_array((ctypes.c_uint8 * (ww * hh * 4)).from_address(bits.value)).reshape(hh, ww, 4)
        screen = self.user.GetDC(None)
        try:
            ok = self.gdi.BitBlt(self.dc, 0, 0, w, h, screen, x, y, SRCCOPY)
            self.gdi.GdiFlush()
        finally:
            self.user.ReleaseDC(None, screen)
        return self.view[:h, :w, :3].copy() if ok else None


@lru_cache(maxsize=24)
def _lens(w: int, h: int, radius: float, k: float):
    """The lip, as flat pixel numbers with where each should look (one per colour) and how strongly; and the edge cover.
    Only the corners are worked out. The middle of each side is the same all along, so it is repeated."""
    m = int(np.ceil(max(radius, 13 * k))) + 2
    cw, ch = min(w, 2 * m + 1), min(h, 2 * m + 1)
    y, x = np.mgrid[0:ch, 0:cw].astype(np.float32) + 0.5
    px, py = x - cw / 2, y - ch / 2
    r = min(radius, cw / 2, ch / 2)
    qx, qy = np.abs(px) - (cw / 2 - r), np.abs(py) - (ch / 2 - r)
    ox, oy = np.maximum(qx, 0), np.maximum(qy, 0)
    out = np.hypot(ox, oy)
    d = out + np.minimum(np.maximum(qx, qy), 0) - r  # signed distance: negative inside
    n = np.maximum(out, 1e-3)
    nx = np.where(out > 0, ox / n, (qx > qy) * 1.0) * np.sign(px)
    ny = np.where(out > 0, oy / n, (qx <= qy) * 1.0) * np.sign(py)
    depth = np.clip(-d / (13 * k), 0, 1)
    edge = 1 - np.sqrt((2 - depth) * depth)

    def spread(size, small):
        i = np.arange(size)
        return i if size == small else np.where(i < m, i, np.where(i >= size - m, small - (size - i), m))
    grid = np.ix_(spread(h, ch), spread(w, cw))
    cover = (np.clip(0.5 - d, 0, 1) * 255).astype(np.uint8)[grid]
    lip = np.clip(edge * 1.5, 0, 1).astype(np.float32)[grid]
    where = np.flatnonzero(lip > 0.01)
    yy, xx = np.divmod(where, w)
    dx, dy = (nx * edge)[grid].ravel()[where], (ny * edge)[grid].ravel()[where]
    picks = []
    for pull in (15.5, 14, 12.5):  # blue, green, red: a slight split at the lip
        sx = np.clip(xx + 0.5 - dx * pull * k, 0, w - 2).astype(np.int64)
        sy = np.clip(yy + 0.5 - dy * pull * k, 0, h - 2).astype(np.int64)
        picks.append(sy * w + sx)
    return where, picks, lip.ravel()[where], cover


def glass(behind: np.ndarray, radius: float, k: float) -> QImage:
    """behind: BGR pixels exactly under the shape. k: real pixels per unit. White text stays readable on any backdrop."""
    h, w = behind.shape[:2]
    where, picks, lip, cover = _lens(w, h, radius, k)
    # Frost: average into blocks, soften, tone, then stretch back smoothly.
    step = max(2, round(6 * k))
    hh, ww = max(2, -(-h // step)), max(2, -(-w // step))
    b = np.pad(behind, ((0, max(0, hh * step - h)), (0, max(0, ww * step - w)), (0, 0)), mode="edge")
    b = np.add.reduceat(np.add.reduceat(b.astype(np.uint16), np.arange(0, b.shape[0], step), 0, dtype=np.uint32),
                        np.arange(0, b.shape[1], step), 1)[:hh, :ww].astype(np.float32) / (step * step)
    b = np.pad(b, ((1, 1), (1, 1), (0, 0)), mode="edge")
    b = (b[:-2] + 2 * b[1:-1] + b[2:]) / 4
    b = (b[:, :-2] + 2 * b[:, 1:-1] + b[:, 2:]) / 4
    grey = b.mean(-1, keepdims=True)
    b = 18 + 0.27 * (grey + (b - grey) * 1.45)            # white behind becomes a mid grey; frosting greys colours, so put some back
    small = np.full((hh, ww, 4), 255, np.uint8)
    small[..., :3] = np.clip(b, 0, 255)
    im = QImage(small.data, ww, hh, ww * 4, QImage.Format.Format_RGB32).scaled(
        w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    # Copied: the pixels belong to the QImage, which is gone once this returns.
    out = np.frombuffer(im.constBits(), np.uint8).reshape(h, im.bytesPerLine() // 4, 4)[:, :w].copy()
    flat, src = out.reshape(-1, 4), behind.reshape(-1, 3)
    for c in range(3):
        at = picks[c]
        near = (src[at, c].astype(np.float32) + src[at + 1, c] + src[at + w, c] + src[at + w + 1, c]) / 4
        inside = flat[where, c].astype(np.float32)
        flat[where, c] = np.clip(inside + (24 + 0.44 * near - inside) * lip, 0, 255)
    out[..., 3] = cover
    return QImage(out.data, w, h, w * 4, QImage.Format.Format_ARGB32).copy()
