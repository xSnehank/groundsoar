"""Which model Auto picks, and what happens when the pick was wrong. No AI is used."""
import os, sys, threading, time, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from groundsoar import agent as A, brain as B, config, router
from pretend import Desk, FakeScreen, Hands

PICKS = {
    "haiku": ["click reply", "open the settings menu", "can you open the second email", "please close this window", "double click on the folder called holiday",
              "hover over the mute button", "where is the mute button", "show me where the search box is", "type why is the sky blue", "search for cheap flights to Goa",
              "type hello and press enter", "open notepad and type hello", "turn on dark mode", "go to youtube", "put your cursor on archive but don't press it",
              "drag this file to the desktop", "select all the text and copy it", "make this window full screen", "could you please click on send", "right click compare", "dont click that", "wheres the save button"],
    "sonnet": ["why is the sky blue", "how many ounces in a pound", "what does this page say about how otters sleep", "what's the capital of Peru", "tell me about black holes",
               "summarise this page", "can you read this email and tell me who it's from", "reply to Sarah saying yes one works for me and send it", "translate this to Hindi",
               "is this email a scam", "write a birthday message for my sister", "open Chrome, go to Gmail and open the first email", "Whats this error", "how do i take a screenshot"],
    "opus": ["compare these two laptops", "what are the pros and cons of buying a house", "work out how much I spent on food in this spreadsheet", "why is my code not working",
             "write a python script that renames my photos", "explain in detail how a transformer works", "plan a three day trip to Tokyo", "should I take this job", "debug this",
             "open my downloads, find the invoice, rename it, attach it to an email and send it to Raj"]}

class Picks(unittest.TestCase):
    def test_requests(self):
        wrong = [(t, want, router.pick(t)) for want, all_ in PICKS.items() for t in all_ if router.pick(t) != want]
        self.assertEqual(wrong, [])

    def test_follow_ups_stay_with_the_same_model(self):
        self.assertEqual(router.pick("and the second one", "opus"), "opus")
        self.assertEqual(router.pick("why is that", "opus"), "opus")
        self.assertEqual(router.pick("click reply", "opus"), "haiku")
        self.assertEqual(router.pick("and compare it with the other one", "haiku"), "opus")

    def test_costs_no_time(self):
        t = time.perf_counter()
        for _ in range(200): router.pick("can you open the downloads folder and then tell me what the newest file in there is about")
        self.assertLess((time.perf_counter() - t) / 200, 0.001)

class FakeBrain(B.Brain):
    """The real choosing, with scripted replies: script(model, turn) gives the actions, or raises."""
    def __init__(s, script, model="auto"): s.script, s.asked = script, []; super().__init__(model)
    def _warm(s): pass
    def fresh_needed(s): return False
    def new_conversation(s): pass
    def ask(s, text, jpeg, cancelled=None, stats=None):
        s.asked.append((s.want, bool(jpeg))); r = s.script(s.want, len(s.asked))
        if isinstance(r, Exception): raise r
        yield from r

class Wrong(unittest.TestCase):
    def run_it(self, say, script, model="auto"):
        ev, done = [], threading.Event(); d = Desk("mail"); h = Hands(d); b = FakeBrain(script, model)
        def emit(e, **k):
            ev.append((e, k))
            if e in ("idle", "error"): done.set()
        A.Agent({**config.DEFAULTS, "max_steps": 12}, emit, FakeScreen(d, h), b, h).hear(say)
        self.assertTrue(done.wait(20)); return b, ev, d

    def test_hands_over_once_it_is_hard(self):
        b, ev, _ = self.run_it("click the right one", lambda m, n: [{"a": "harder"}] if m == "haiku" else [{"a": "answer", "text": "ok"}])
        self.assertEqual(b.asked, [("haiku", True), ("sonnet", False)])     # the picture is not sent twice
        self.assertEqual([k["key"] for e, k in ev if e == "model"], ["haiku", "sonnet"])

    def test_handing_over_for_ever_still_ends(self):
        b, ev, _ = self.run_it("click it", lambda m, n: [{"a": "harder"}])
        self.assertEqual([m for m, _ in b.asked][:3], ["haiku", "sonnet", "opus"]); self.assertEqual(len(b.asked), 12)

    def test_moves_up_when_it_goes_badly(self):
        b, _, _ = self.run_it("click it", lambda m, n: [{"a": "click", "id": 99}] if m == "haiku" else [{"a": "done"}])
        self.assertEqual([m for m, _ in b.asked], ["haiku", "haiku", "sonnet"])

    def test_carries_on_when_a_model_is_unavailable(self):
        def script(m, n): return B.BrainError("limit reached") if m == "opus" else [{"a": "answer", "text": "ok"}]
        b, ev, _ = self.run_it("compare these two laptops", script)
        self.assertEqual([m for m, _ in b.asked], ["opus", "sonnet"]); self.assertNotIn("error", [e for e, _ in ev])
        self.assertEqual(b.use("opus"), "sonnet")                           # not tried again straight away
        b.best_until = 0; self.assertEqual(b.use("opus"), "opus")

    def test_all_unavailable_is_reported(self):
        b, ev, _ = self.run_it("debug this", lambda m, n: B.BrainError("limit reached"))
        self.assertEqual([m for m, _ in b.asked], ["opus", "sonnet", "haiku"]); self.assertIn("error", [e for e, _ in ev])

    def test_a_chosen_model_is_never_changed(self):
        b, ev, _ = self.run_it("compare these two laptops", lambda m, n: [{"a": "done"}], "haiku")
        self.assertEqual([m for m, _ in b.asked], ["haiku"]); self.assertNotIn("model", [e for e, _ in ev])

if __name__ == "__main__": unittest.main()
