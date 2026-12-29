"""Which words count as the wake phrase. No microphone or speech engine needed."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from groundsoar.wake import after, is_bye, nearly, someone_else, _split

P = "hey stella"


class Phrase(unittest.TestCase):
    def test_what_follows(self):
        for text, rest in (("Hey Stella", ""), ("Hey, Stella. Open Spotify", "Open Spotify"), ("Here Stella", ""),
                           ("Hi Stella, what is this?", "what is this?"), ("hey Estella open it", "open it"), ("Hey Stela stop", "stop")):
            self.assertEqual(after(P, text), rest, text)

    def test_lookalikes(self):
        for text in ("Hey", "", "Hey Stephen, are you coming", "Hey still a long way to go", "Hey Ella", "Hey Bella", "hey fella",
                     "Stella called me yesterday", "Hey sweetheart, the stellar performance", "His sweetheart dusteller", "Hey Ste", "A stellar performance by the whole team"):
            self.assertIsNone(after(P, text, 3), text)

    def test_words_before_it(self):
        self.assertIsNone(after(P, "and then hey Stella open it"))
        self.assertEqual(after(P, "and then hey Stella open it", 3), "open it")

    def test_written_down_wrong(self):
        for text, rest in (("Hastilla, open Spotify", "open Spotify"), ("Hesilla open it", "open it"), ("Estella.", ""), ("Here still", ""), ("He still", "")):
            self.assertEqual(nearly(P, text), rest, text)
        for text in ("Hey still a long way to go before we finish", "Hay still awake", "Hey, still awake?", "Hey Stephen, are you coming", "Hey Steven", "Here Stephen, are you",
                     "Hey sweetheart", "A stellar performance", "Say goodbye to Stella for me", "Open Spotify", "What time is it", "Yes", ""):
            self.assertIsNone(nearly(P, text), text)

    def test_another_name(self):
        for text in ("Hey Stephen, are you coming", "Hey there, how are you", "Okay Google, play some music", "Hey sweetheart"): self.assertTrue(someone_else(P, text), text)
        for text in ("Hey Stella", "Hey", "", "Here still", "Hey Estella open it", "His dinner open my downloads"): self.assertFalse(someone_else(P, text), text)

    def test_pieces(self):
        self.assertEqual(_split("go on", {"\u2581": -9, "\u2581G": -5, "\u2581GO": -3, "G": -4, "O": -2, "N": -2, "\u2581ON": -3, "\u2581O": -4}), ["\u2581GO", "\u2581ON"])
        self.assertRaises(ValueError, _split, "caf\u00e9", {"\u2581": -1, "C": -1, "A": -1, "F": -1})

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
