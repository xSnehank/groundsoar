"""Draws every state of the bar over a made-up desktop, without showing a window. Usage: render_ui.py OUT.png"""
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"; os.environ["QT_QPA_FONTDIR"] = r"C:\Windows\Fonts"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter
from PySide6.QtWidgets import QApplication, QWidget
from groundsoar import ui
from groundsoar.glass import glass
q = QApplication([]); K = 2
states = [("starting", "Getting ready", "Loading the speech engine", ""), ("muted", "", "", ""), ("muted", "Microphone off", "Ctrl+Alt+Space to talk", ""),
 ("listening", "Listening", "Say what you want done", ""), ("listening", "Search for the cheapest flight from London to Tokyo in March, then open the first result and tell me", "", ""),
 ("thinking", "Reply to Sarah saying one works", "Looking at your screen", ""), ("acting", "Reply to Sarah", "Typing Yes, one o'clock works for me.", ""),
 ("confirm", "Reply to Sarah", "", 'Click "Send"?'), ("confirm", "x", "", 'Type "Thanks, the invoice is approved for payment" and press Enter in the chat with Accounts?'),
 ("dictating", "Thanks for the notes on the draft", "", ""), ("error", "I hear sound, but no words", "Speak closer, or right-click the tray icon: Find my microphone", "")]
W, ROW = 480, 92
im = QImage(W * 3 * K, (ROW * len(states) + 420) * K, QImage.Format.Format_RGB32); im.setDevicePixelRatio(K)
p = QPainter(im); H = im.height() // K
p.fillRect(0, 0, W, H, QColor("#FFFFFF")); p.fillRect(W, 0, W, H, QColor("#1E1F22"))
g = QLinearGradient(2 * W, 0, 3 * W, H)
for at, c in ((0, "#F7B267"), (0.35, "#D1495B"), (0.7, "#3D5A80"), (1, "#81B29A")): g.setColorAt(at, QColor(c))
p.fillRect(2 * W, 0, W, H, g); p.setFont(QFont("Segoe UI", 11))
for y in range(0, H, 21):
    for col, ink in ((0, "#222222"), (1, "#C9CCD3")):
        p.setPen(QColor(ink)); p.drawText(QPointF(col * W + 10, y + 14), "The quarterly plan covers hiring, budget and the launch in the spring, with notes")
p.setPen(QColor("white"))
for i in range(9): p.drawEllipse(QRectF(2 * W + 40 * i, 120 * i, 150, 150))
p.end()
base = im.copy(); p = QPainter(im)
for i, (s, m, sub, ques) in enumerate(states):
    for col in range(3):
        c = ui.Capsule(); c.set_brain("auto"); c.used = (None, "sonnet", "opus")[col]; c.live = s in ("listening", "dictating", "thinking", "confirm"); c.still = True
        c.set(s, m, sub, ques); c.still = False; c.level = c._shown = 0.5; c.phase = 0.9 + 0.12 * col
        ox, oy = col * W, (i + 1) * ROW - c.TALL + 6
        b = c.body(); x, y, w, h = (round(v * K) for v in ((ox + b.x()), (oy + b.y()), b.width(), b.height()))
        a = np.frombuffer(base.constBits(), np.uint8).reshape(base.height(), -1, 4)[y:y + h, x:x + w, :3]
        c.glass = glass(a.copy(), c.R * K, K)
        c.render(p, QPoint(ox, oy), renderFlags=QWidget.RenderFlag(0))
ans = '''Lima is the capital of Peru, and its largest city by far.

- **People:** about 10 million, roughly a third of the country
- **Founded:** 1535, by Francisco Pizarro
- **Setting:** a desert coast on the Pacific, often under low cloud from June to October

It is also where most international flights arrive, so trips to Cusco and Machu Picchu usually start there.'''
p.end(); base = im.copy(); p = QPainter(im)
for col in range(3):
    a = ui.Answer(); a.still = True; a.resize(a.width(), 270)
    a.show_answer("What's the capital of Peru?" if col < 2 else "How big is Lima?", ans if col < 2 else "About **10 million** people.", False); a._jump(); a.still = False; a.phase = .8 + col * .4
    b = a.body(); ox, oy = col * W - 14, ROW * len(states) + 90
    x, y, w, h = (round(v * K) for v in (ox + b.x(), oy + b.y(), b.width(), b.height()))
    px = np.frombuffer(base.constBits(), np.uint8).reshape(base.height(), -1, 4)[y:y + h, max(x, 0):x + w, :3]
    a.glass = glass(px.copy(), a.R * K, K); a.render(p, QPoint(ox, oy), renderFlags=QWidget.RenderFlag(0)); a.hide()
    c = ui.Capsule(); c.set_brain("auto"); c.used = "sonnet"; c.live = col == 1; c.still = True; c.set("listening" if col == 1 else "muted", "Listening" if col == 1 else "Microphone off", "x")
    if col != 1: c._fold()
    if col == 2: c._pick(True)
    b = c.body(); ox, oy = col * W, ROW * len(states) + 250
    x, y, w, h = (round(v * K) for v in (ox + b.x(), oy + b.y(), b.width(), b.height()))
    px = np.frombuffer(base.constBits(), np.uint8).reshape(base.height(), -1, 4)[y:y + h, x:x + w, :3]
    c.glass = glass(px.copy(), c.R * K, K); c.render(p, QPoint(ox, oy), renderFlags=QWidget.RenderFlag(0))
for n, live in enumerate((False, True)): p.drawPixmap(W + 30 + 50 * n, ROW * len(states) + 24, 32, 32, ui.icon(live).pixmap(64, 64))
p.end(); im.save(sys.argv[1]); print("saved", im.width(), im.height())
