"""The bar comes back where it was left, however many times it restarts, and never off the screen."""
import os, sys, unittest
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication
from groundsoar import ui
q = QApplication.instance() or QApplication([])

class Place(unittest.TestCase):
    def test_restarts(self):
        for d in ((-3000, -3000), (3000, 3000), (-150, -200), (3000, -3000), (0, -350)):
            b = ui.Capsule(); b.place(); b.set("muted", "Microphone off", "x"); b._fold(); b._jump()
            b.drag_by(QPoint(*d)); b._settle(); first = saved = b.saved_place()
            for _ in range(5):                 # start-up is always the narrow "Getting ready" bar
                c = ui.Capsule(); c.place(saved); saved = c.saved_place()
                self.assertTrue(abs(saved[0] - first[0]) <= 1 and abs(saved[1] - first[1]) <= 1 and saved[2] == first[2], (d, first, saved))

    def test_bad_or_missing(self):
        want = ui.Capsule(); want.place()
        for bad in (None, [], ["a", 1, 0], [99999, 5, True], 7):
            c = ui.Capsule(); c.place(bad); self.assertEqual(c.saved_place(), want.saved_place())
unittest.main()
