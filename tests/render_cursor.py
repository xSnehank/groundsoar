"""Draws the cursor close up: hovering, flying, clicking, pointing. Usage: render_cursor.py OUT.png"""
import os, sys, time
os.environ["QT_QPA_PLATFORM"]="offscreen"; os.environ["QT_QPA_FONTDIR"]=r"C:\Windows\Fonts"; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QFont
from PySide6.QtWidgets import QApplication, QWidget
from groundsoar import ui, cursor
from groundsoar.glass import glass
q=QApplication([]); K=4; W,H=620,190
im=QImage(W*K,H*K,QImage.Format.Format_RGB32); im.setDevicePixelRatio(K); p=QPainter(im)
p.fillRect(0,0,310,H,QColor("#fff")); p.fillRect(310,0,310,H,QColor("#1E1F22")); p.setFont(QFont("Segoe UI",10))
for y in range(0,H,19):
    for c,i in ((0,"#333"),(310,"#C9CCD3")): p.setPen(QColor(i)); p.drawText(QPointF(c+6,y+13),"The quarterly plan covers hiring and budget")
p.end(); base=im.copy(); p=QPainter(im); bar=ui.Capsule()
def shot(w,x,y): w.render(p,QPoint(x,y),renderFlags=QWidget.RenderFlag(0))
for c in (0,310):
    for kind,x,y,vel,press in (("hover",40,40,(0,0),0),("act",150,40,(-1500,-500),0),("act",230,45,(0,0),1),("point",50,120,(0,0),0)):
        u=cursor.Cursor(bar); u.pos_=QPointF(c+x,y); u.vel=QPointF(*vel); u.size_now=1; u.kind=kind; u.there=not vel[0]
        if press: u.pressed_at=time.monotonic()-.12
        a=np.frombuffer(base.constBits(),np.uint8).reshape(H*K,-1,4)[y*K:(y+32)*K,(c+x)*K:(c+x+32)*K].copy(); u.behind=QImage(a.data,32*K,32*K,128*K,QImage.Format.Format_RGB32).copy(); u.devicePixelRatioF=lambda:K
        if kind in("hover","point"):
            h=u.halo; h.around(QRectF(c+x-26,y-12,60,24),ui.JADE if kind=="hover" else ui.AMBER); shot(h,h.x(),h.y())
        shot(u,c+x-100,y-100)
        if kind=="point":
            l=u.label; l.still=True; from PySide6.QtCore import QRect
            l.say("Mute is here, at the top right",QPointF(c+x,y),QRect(0,0,W,H)); shot(l,l.x(),l.y())
        for z in (u,u.halo,u.label): z.hide()
p.end(); im.save(sys.argv[1]); print("saved")
