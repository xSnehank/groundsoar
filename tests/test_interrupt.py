"""Speaking over an answer, or closing it half-written, must not mix up the replies that follow. No AI is used."""
import json, os, queue, re, sys, threading, time, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from groundsoar import agent as A, brain as B, config
from pretend import Desk, FakeScreen, Hands

class Session:
    """Acts like the claude process: answers each message in order, a few words at a time, until interrupted."""
    made = []
    def __init__(s, model, auto=False):
        s.model, s.out, s.turns, s.busy, s.primed, s.used, s.ok = model, queue.Queue(), 0, False, True, time.monotonic(), True
        s.todo, s.halt = queue.Queue(), threading.Event(); Session.made.append(s); threading.Thread(target=s.run, daemon=True).start()
    def send(s, o):
        if o["type"] == "user": s.todo.put(o["message"]["content"][-1]["text"])
        elif o["request"]["subtype"] == "interrupt": s.halt.set()
    def run(s):
        put = lambda o: s.out.put(json.dumps(o))
        while True:
            q = re.findall('said: "(.+?)"', s.todo.get())[-1]; s.halt.clear()
            for part in ['{"a":"answer","text":"about '] + [w + " " for w in q.split()] + ["word "] * 30 + ['end"}']:
                if s.halt.wait(0.02): break
                put({"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": part}}})
            put({"type": "result"})
    def alive(s): return s.ok
    def close(s): s.ok = False
    def why(s): return "closed"

class Interrupt(unittest.TestCase):
    def setUp(self):
        self.real, B._Session = B._Session, Session
        self.ev, d = [], Desk("mail"); h = Hands(d); FakeScreen.settle = lambda *a, **k: None
        self.agent = A.Agent(dict(config.DEFAULTS), lambda e, **k: self.ev.append((e, k)), FakeScreen(d, h), None, h)
    def tearDown(self): B._Session = self.real
    def until(self, f, s=8):
        end = time.monotonic() + s
        while not f(): self.assertLess(time.monotonic(), end, self.ev[-6:]); time.sleep(0.005)
    def shown(self): return [k["text"] for e, k in self.ev if e == "answer"]
    def writing(self): self.until(lambda: self.shown() and "word word" in self.shown()[-1])
    def free(self): self.until(lambda: not self.agent.busy)

    def test_each_request_gets_its_own_answer(self):
        for _ in range(5):
            self.ev.clear(); self.agent.hear("how do vaccines work"); self.writing()
            self.agent.hear("tell me about trains"); self.until(lambda: "trains" in self.shown()[-1] and "end" in self.shown()[-1]); self.free()
            self.ev.clear(); self.agent.hear("what is cheese"); self.until(self.shown); self.free()
            self.assertTrue(all(t in "about what is cheese" or t.startswith("about what is cheese") for t in self.shown()), self.shown()[:3])

    def test_go_away_stops_it_for_good(self):
        self.agent.hear("how do vaccines work"); self.writing(); self.agent.hear("go away"); n = len(self.shown())
        self.free(); time.sleep(0.8); self.assertLessEqual(len(self.shown()), n + 1); self.assertFalse(self.agent.showing)
        self.assertEqual([k.get("text") for e, k in self.ev if e == "idle"], [""])

    def test_go_away_just_after_a_follow_up(self):
        self.agent.hear("how do vaccines work"); self.writing(); self.agent.hear("tell me about trains"); self.agent.hear("go away")
        self.free(); time.sleep(0.8); self.assertFalse(self.agent.showing); self.assertFalse(any("trains" in t for t in self.shown()))

    def test_a_request_straight_after_go_away_is_kept(self):
        self.agent.hear("how do vaccines work"); self.writing(); self.agent.hear("go away"); self.agent.hear("what is cheese")
        self.until(lambda: self.shown() and "cheese" in self.shown()[-1] and "end" in self.shown()[-1]); self.assertTrue(self.agent.showing)

    def test_closing_an_old_answer_leaves_the_new_request_alone(self):
        self.agent.hear("what is cheese"); self.until(self.shown); self.free(); self.agent.hear("what is bread"); self.agent.hear("okay")
        self.until(lambda: "bread" in self.shown()[-1] and "end" in self.shown()[-1]); self.assertTrue(self.agent.showing)

if __name__ == "__main__": unittest.main()
