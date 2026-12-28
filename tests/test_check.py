"""After a task it looks whether it worked, and tries again if not. No AI is used: the replies are scripted."""
import os, sys, threading, time, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from groundsoar import agent as A, brain as B, config
from pretend import Desk, FakeScreen, Hands

CLICK, OTHER, DONE = {"a": "click", "id": 1}, {"a": "click", "id": 2}, {"a": "done", "text": "Dark mode is on"}


class FakeBrain(B.Brain):
    def __init__(s, script): s.script, s.asked, s.models = script, [], []; super().__init__("auto")
    def _warm(s): pass
    def fresh_needed(s): return False
    def ask(s, text, jpeg, cancelled=None, stats=None):
        s.asked.append(text); s.models.append(s.want); yield from s.script(len(s.asked), "Dark mode is ON" if s.desk.dark else "")


class Check(unittest.TestCase):
    say_yes = True

    def run_it(self, say, script, scene="settings", flaky=0, then=None):
        self.ev, done, d = [], threading.Event(), Desk(scene, flaky); h = Hands(d); b = FakeBrain(script); b.desk = d
        def emit(e, **k):
            self.ev.append((e, k))
            if e == "confirm": self.agent.answer(self.say_yes)
            if e in ("idle", "error"): done.set()
        self.agent = A.Agent({**config.DEFAULTS, "max_steps": 20}, emit, FakeScreen(d, h), b, h); t = time.perf_counter()
        self.agent.hear(say)
        if then: then(d)
        self.assertTrue(done.wait(20)); self.took = time.perf_counter() - t
        return b, d, self.ev[-1][0], self.ev[-1][1].get("text")

    def clicks(self, d): return [x[1] for x in d.log if x[0] == "click"]

    def test_a_task_is_looked_at_once_more(self):
        b, d, end, text = self.run_it("turn on dark mode", lambda n, on: [CLICK, DONE] if n == 1 else [DONE])
        self.assertEqual((len(b.asked), len(self.clicks(d)), end, text), (2, 1, "idle", "Dark mode is on"))
        self.assertIn("Check that the request really happened: \"turn on dark mode\"", b.asked[1])
        self.assertIn("checking", [e for e, _ in self.ev]); self.assertLess(self.took, 1.5)

    def test_tries_again_when_it_did_not_work(self):
        script = lambda n, on: [CLICK, DONE] if n == 1 else [DONE] if on else [OTHER, DONE]
        b, d, end, text = self.run_it("turn on dark mode", script, flaky=1)
        self.assertTrue(d.dark); self.assertEqual((self.clicks(d), end), (["Dark mode switch", "Dark mode shortcut"], "idle"))

    def test_owns_up_when_nothing_works(self):
        b, d, end, text = self.run_it("turn on dark mode", lambda n, on: [CLICK, DONE], flaky=99)
        self.assertEqual((end, len(self.clicks(d))), ("error", 1 + A.TRIES)); self.assertIn("isn't done", text); self.assertNotEqual(b.models[0], b.models[-1])

    def test_says_what_is_in_the_way(self):
        b, d, end, text = self.run_it("turn on dark mode", lambda n, on: [CLICK, DONE] if n == 1 else [{"a": "stuck", "text": "The switch is locked"}], flaky=99)
        self.assertEqual((end, text, len(b.asked)), ("error", "The switch is locked", 3))     # asked once more before giving up

    def test_a_no_is_never_worked_around(self):
        send = {"a": "click", "id": 1, "risk": "This sends it"}
        self.say_yes = False
        b, d, end, text = self.run_it("send it", lambda n, on: [send] if n == 1 else [{"a": "stuck", "text": "You said no"}])
        self.assertEqual((self.clicks(d), len(b.asked), text), ([], 2, "You said no"))

    def test_seen_already_needs_no_second_look(self):
        b, d, end, _ = self.run_it("turn on dark mode", lambda n, on: [CLICK] if n == 1 else [DONE])
        self.assertEqual((len(b.asked), end), (2, "idle"))
        b, d, end, _ = self.run_it("hover over back", lambda n, on: [{"a": "hover", "id": 3}, {"a": "done"}])
        self.assertEqual(len(b.asked), 1)

    def test_a_simple_command_that_works_needs_no_ai(self):
        for say, scene in (("open my downloads folder", "mail"), ("scroll down", "web"), ("new tab", "web"), ("copy that", "web"), ("volume up", "web")):
            b, d, end, _ = self.run_it(say, None, scene); self.assertEqual((len(b.asked), end, len(d.log)), (0, "idle", 1), say); self.assertLess(self.took, 0.5, say)

    def test_a_simple_command_that_fails_goes_to_claude(self):
        b, d, end, text = self.run_it("new tab", lambda n, on: [{"a": "key", "keys": "ctrl+t"}] * (n == 1) + [{"a": "done", "text": "Opened a tab"}], "web", flaky=1)
        self.assertIn("This was already tried for them: Pressing ctrl+t", b.asked[0]); self.assertEqual((end, text), ("idle", "Opened a tab"))
        b, d, end, text = self.run_it("copy that", None, "web", flaky=1)
        self.assertEqual((d.log, len(b.asked)), ([("key", "ctrl+c")] * 2, 0))     # copying twice is harmless, so it does that itself

    def test_a_slow_app_is_waited_for(self):
        late = lambda d: threading.Timer(2.0, lambda: d.windows.insert(0, 8)).start()
        b, d, end, _ = self.run_it("open my downloads folder", None, "mail", flaky=1, then=late)
        self.assertEqual((len(b.asked), end, len(d.log)), (0, "idle", 1)); self.assertIn("Waiting for my downloads folder to open", [k.get("text") for e, k in self.ev if e == "checking"])

    def test_the_next_request_does_not_wait_for_the_check(self):
        def then(d): time.sleep(0.4); self.agent.hear("copy that")
        b, d, end, _ = self.run_it("open my downloads folder", None, "mail", flaky=1, then=then)
        self.assertEqual([x[0] for x in d.log], ["open", "key"]); self.assertLess(self.took, 1.5)


if __name__ == "__main__":
    unittest.main()
