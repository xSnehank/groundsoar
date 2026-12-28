"""Safety rules, local commands and parsing. Run: python -m unittest discover tests"""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from groundsoar import brain, commands, safety, win
from groundsoar.speech import UNFINISHED


def verdict(act, exe="chrome.exe", window="Page", **kw):
    return safety.check(act, exe=exe, window=window, **kw).kind


class Safety(unittest.TestCase):
    def test_consequential_clicks_ask(self):
        for t in ["Send", "Send ‪(Ctrl-Enter)‬", "Delete", "Pay now", "Buy now", "Place your order", "Submit", "Post",
                  "Uninstall", "Don't save", "Don’t Save", "Allow", "Sign out", "I agree", "icon / Send"]:
            self.assertEqual(verdict({"a": "click", "id": 1}, target=t), "ask", t)

    def test_ordinary_clicks_run(self):
        for t in ["Save", "Search", "Inbox", "File", "Next", "Settings", "Order history", "Sort order", "Postcode",
                  "Compose", "Blocks", "Password manager help"]:
            self.assertEqual(verdict({"a": "click", "id": 1}, target=t), "allow", t)

    def test_model_flag_only_adds_caution(self):
        self.assertEqual(verdict({"a": "click", "id": 1, "risk": "Emails Sam"}, target="Go"), "ask")
        self.assertEqual(verdict({"a": "click", "id": 1, "risk": False}, target="Send"), "ask")

    def test_secrets_refused(self):
        for f in [("Password", True, "field"), ("Card number", False, "field"), ("CVV", False, "field"),
                  ("Enter verification code", False, "field"), ("", True, "field")]:
            self.assertEqual(verdict({"a": "type", "text": "x"}, focus=f), "refuse", f)

    def test_enter(self):
        f = lambda n: (n, False, "field")
        k = {"a": "key", "keys": "enter"}
        self.assertEqual(verdict(k, focus=f("Address and search bar")), "allow")
        self.assertEqual(verdict(k, focus=f("Type a message")), "ask")
        self.assertEqual(verdict(k, focus=f("x"), exe="WhatsApp.exe"), "ask")
        self.assertEqual(verdict(k, focus=f("x"), exe="WindowsTerminal.exe"), "ask")
        self.assertEqual(verdict(k, focus=f("Open:"), exe="explorer.exe", window="Run"), "ask")
        self.assertEqual(verdict(k, focus=f("Send")), "ask")
        self.assertEqual(verdict(k, focus=None), "ask")
        self.assertEqual(verdict({"a": "key", "keys": "Return"}, focus=f("Reply")), "ask")
        for c in ("Control + Enter", "enter+ctrl", "shift+delete", "Delete"):
            self.assertEqual(verdict({"a": "key", "keys": c}, focus=f("x")), "ask", c)

    def test_unidentified_targets_ask(self):
        self.assertEqual(verdict({"a": "click", "x": 1, "y": 1}, unknown=True), "ask")
        self.assertEqual(verdict({"a": "type", "text": "hi"}, focus=None), "ask")
        self.assertEqual(verdict({"a": "type", "text": "hi"}, focus=("Search", False, "field")), "allow")

    def test_terminal_and_security(self):
        self.assertEqual(verdict({"a": "type", "text": "dir\n"}, exe="cmd.exe", focus=("x", False, "")), "ask")
        self.assertEqual(verdict({"a": "click", "x": 1, "y": 1}, exe="consent.exe"), "refuse")
        self.assertEqual(verdict({"a": "click", "x": 1, "y": 1}, own_window=True), "refuse")


class Commands(unittest.TestCase):
    find = staticmethod(lambda n: n in ("notepad", "my downloads folder"))

    def test_local(self):
        p = lambda t: commands.parse(t, self.find)
        self.assertEqual(p("Open Notepad."), {"a": "open", "target": "notepad"})
        self.assertEqual(p("Open my downloads folder"), {"a": "open", "target": "my downloads folder"})
        self.assertEqual(p("scroll down a lot")["amount"], 15)
        self.assertEqual(p("Undo that")["keys"], "ctrl+z")
        for t in ("open notepad and type hello", "open the report", "scroll down and click save", "stop the music", "copy the title"):
            self.assertIsNone(p(t), t)

    def test_stop_yes_no(self):
        self.assertTrue(all(map(commands.is_stop, ["Stop.", "stop it", "Cancel", "Never mind", "Please stop"])))
        self.assertFalse(any(map(commands.is_stop, ["stop the video", "cancel my order", "don't stop"])))
        self.assertTrue(commands.is_yes("Yes, please.") or commands.is_yes("yes please"))
        self.assertFalse(commands.is_yes("yes but change the title"))
        self.assertTrue(commands.is_no("Don’t."))


class Parsing(unittest.TestCase):
    def test_lines(self):
        self.assertEqual(brain.parse_line('{"a":"click","id":1}{"a":"done"}'), [{"a": "click", "id": 1}, {"a": "done"}])
        for bad in ("```json", "", "hello", '{"a":', '{"b":1}', '{"a":5}', "[1]"):
            self.assertEqual(brain.parse_line(bad), [], bad)

    def test_keys_and_urls(self):
        self.assertEqual(win.parse_keys("ctrl+shift+t"), [0x11, 0x10, ord("T")])
        self.assertEqual(win.parse_keys("ctrl++"), [0x11, 0xBB])
        self.assertRaises(ValueError, win.parse_keys, "hyper+q")
        self.assertEqual(win.is_url("example.com/a"), "https://example.com/a")
        for bad in (r"C:\Windows\system32\cmd.exe", "file:///c:/x.exe", "javascript:alert(1)", "notepad", "search-ms:q", "a b.com"):
            self.assertIsNone(win.is_url(bad), bad)

    def test_unfinished(self):
        self.assertTrue(UNFINISHED.search("send an email to"))
        self.assertFalse(UNFINISHED.search("open the first result"))


if __name__ == "__main__":
    unittest.main()
