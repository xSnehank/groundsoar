"""Which words count as the wake phrase. No microphone or speech engine needed."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from groundsoar.wake import after, is_bye, only_name

P = "hey stella"


class Phrase(unittest.TestCase):
    def test_what_follows(self):
        for text, rest in (("Hey Stella", ""), ("Hey, Stella. Open Spotify", "Open Spotify"), ("Here Stella", ""),
                           ("Hi Stella, what is this?", "what is this?"), ("hey Estella open it", "open it"), ("Hey Stela stop", "stop")):
            self.assertEqual(after(P, text), rest, text)

    def test_lookalikes(self):
        for text in ("Hey", "", "Hey Stephen, are you coming", "Hey still a long way to go", "Hey Ella", "Hey Bella", "hey fella",
                     "Stella called me yesterday", "Hey sweetheart, the stellar performance", "His sweetheart dusteller", "Hey Ste"):
            self.assertIsNone(after(P, text, 3), text)

    def test_words_before_it(self):
        self.assertIsNone(after(P, "and then hey Stella open it"))
        self.assertEqual(after(P, "and then hey Stella open it", 3), "open it")

    def test_soft_hey(self):
        self.assertTrue(only_name(P, "Estella."))
        self.assertFalse(only_name(P, "Stella called me yesterday"))
        self.assertFalse(only_name(P, "Facella"))

    def test_goodbye(self):
        for text in ("Goodbye Stella", "Goodbye, Stella.", "Okay, goodbye Stella", "Good bye Stella", "By Stella", "Thank you, bye Estella", "Bye bye Stella",
                     "Goodbye Stella, thanks"):
            self.assertTrue(is_bye("goodbye stella", text), text)
        for text in ("Goodbye Stephen", "Say goodbye to Stella for me", "Tell her goodbye Stella", "Goodbye", "Goodbye everyone", "Hey Stella", "Stella", "",
                     "Goodbye Stella is a song"):
            self.assertFalse(is_bye("goodbye stella", text), text)
        self.assertFalse(is_bye("", "Goodbye"))
        self.assertIsNone(after(P, "Goodbye Stella", 3))

    def test_other_phrases(self):
        self.assertEqual(after("computer", "Computer, scroll down"), "scroll down")
        self.assertIsNone(after("computer", "company meeting"))


if __name__ == "__main__":
    unittest.main()
