"""The speech worker, with a stand-in for the voice model. It needs numpy, which the workers' Python has."""
import os, sys, types, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
try:
    import numpy as np
except ImportError:
    np = None
else:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "peregrine"))
    import tts_worker as w
    sys.path.pop(0)


class Kokoro:
    """Each letter is one sound, a tenth of a second long."""
    tokenizer = types.SimpleNamespace(phonemize=lambda text, lang: text)

    def __init__(self):
        self.made = []

    def create_timed(self, text, voice, **_):
        self.made.append((text, voice))
        return np.full(2400 * len(text), 0.5), 24000, [types.SimpleNamespace(phoneme=c, start=i / 10) for i, c in enumerate(text)]


@unittest.skipUnless(np, "this Python has no numpy; the workers' own Python does")
class PickUpTest(unittest.TestCase):
    def test_the_rest_of_a_sentence_in_another_voice_is_made_anew(self):
        k = Kokoro()
        self.addCleanup(w.SPOKEN.clear)
        w.SPOKEN.append(("one two three", "bm_george", *w.make(k, "one two three", "bm_george", 1)))
        w.make(k, "two three", "bm_george", 1)
        self.assertEqual(k.made, [("one two three", "bm_george")])              # the same sound goes on
        w.make(k, "two three", "bf_emma", 1)
        self.assertEqual(k.made[1:], [("two three", "bf_emma")])


@unittest.skipUnless(np, "this Python has no numpy; the workers' own Python does")
class PhraseTest(unittest.TestCase):
    LONG = "That's the session closed, and it can be resumed if you ever want it back, with everything it knew."

    def test_a_long_first_sentence_begins_with_its_first_phrase(self):
        self.assertEqual(w.pieces(self.LONG + " Anything else, or shall I go on with the rest of the list now?", True),
                         ["That's the session closed,", "and it can be resumed if you ever want it back, with everything it knew.",
                          "Anything else, or shall I go on with the rest of the list now?"])

    def test_what_is_short_or_has_no_phrase_stays_whole(self):
        for text in ("Close, it's usually said the other way.", "Well, " + "word " * 20 + "end.", "word " * 25 + "end.",
                     "It costs about 12,500 dollars " + "or so " * 12 + "today."):
            self.assertEqual(w.pieces(text, True), [text])

    def test_only_when_asked(self):
        self.assertEqual(w.pieces(self.LONG, False), [self.LONG])


if __name__ == "__main__":
    unittest.main()
