"""The speech worker, with a stand-in for the voice model. It needs numpy, which the workers' Python has."""
import base64, os, sys, threading, types, unittest
from unittest import mock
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

    def create_timed(self, text, voice, speed=1, **_):
        self.made.append((text, voice))
        return np.full(round(2400 / speed) * len(text), 0.5), 24000, \
            [types.SimpleNamespace(phoneme=c, start=i / 10 / speed) for i, c in enumerate(text)]


@unittest.skipUnless(np, "this Python has no numpy; the workers' own Python does")
class PickUpTest(unittest.TestCase):
    def test_the_rest_of_a_sentence_in_another_voice_is_made_anew(self):
        k = Kokoro()
        self.addCleanup(w.SPOKEN.clear)
        w.SPOKEN.append(("one two three", "bm_george", 1, *w.make(k, "one two three", "bm_george", 1)))
        w.make(k, "two three", "bm_george", 1)
        self.assertEqual(k.made, [("one two three", "bm_george")])              # the same sound goes on
        w.make(k, "two three", "bf_emma", 1)
        self.assertEqual(k.made[1:], [("two three", "bf_emma")])

    def test_the_rest_of_a_sentence_at_another_speed_is_made_anew(self):
        k = Kokoro()
        self.addCleanup(w.SPOKEN.clear)
        w.SPOKEN.append(("one two three", "bm_george", 1, *w.make(k, "one two three", "bm_george", 1)))
        slow, _ = w.make(k, "two three", "bm_george", 1)
        fast, marks = w.make(k, "two three", "bm_george", 2)
        self.assertEqual(k.made[1:], [("two three", "bm_george")])
        self.assertAlmostEqual(len(slow) / len(fast), 2, 1)
        self.assertEqual(marks, [[0, 0], [0.2, 4]])                             # when its words are heard, at that speed


@unittest.skipUnless(np, "this Python has no numpy; the workers' own Python does")
class ForThePhoneTest(unittest.TestCase):
    def make(self, text, i="a"):
        got = []
        with mock.patch.object(w, "emit", lambda ev, **kw: got.append((ev, kw))):
            w.send_sounds(Kokoro(), {"make": text, "voice": "bf_emma", "speed": 1.25, "id": i})
        return got

    def test_each_sentence_comes_by_itself_and_nothing_is_played(self):
        with mock.patch.object(w, "play", side_effect=AssertionError):
            got = self.make("One is done. Two is not.")
        self.assertEqual([(ev, kw["id"], kw["last"]) for ev, kw in got], [("sound", "a", False), ("sound", "a", True)])
        self.assertTrue(base64.b64decode(got[0][1]["data"]).startswith(b"packed"))

    def test_what_is_dropped_or_fails(self):
        w.dropped.append("b")
        self.assertEqual(self.make("One is done.", "b"), [])
        self.assertEqual(self.make("…"), [("sound", {"id": "a", "data": None, "last": True})])
        with mock.patch.object(w.audio, "packed", side_effect=OSError):
            self.assertEqual(self.make("One."), [("sound", {"id": "a", "data": None, "last": True})])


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

    def test_medium_sentence_and_long_clause(self):
        text = "The settings are open, and the volume is at fifty percent."
        self.assertEqual(w.pieces(text, True)[0], "The settings are open,")
        text = "I can see the calendar on your screen which shows all your appointments for the upcoming week."
        self.assertEqual(w.pieces(text, True)[0], "I can see the calendar on your screen")
        self.assertEqual(w.pieces(text[:-1] + "?", True), [text[:-1] + "?"])

    def test_only_when_asked(self):
        self.assertEqual(w.pieces(self.LONG, False), [self.LONG])


@unittest.skipUnless(np, "this Python has no numpy; the workers' own Python does")
class SpeakTest(unittest.TestCase):
    def setUp(self):
        self.said, self.kokoro = [], Kokoro()
        player = types.SimpleNamespace(stdin=types.SimpleNamespace(write=lambda b: None, flush=lambda: None, close=lambda: None),
                                       wait=lambda: None, kill=lambda: None)
        for name, to in (("play", lambda: player), ("wake", lambda end=None: None), ("emit", lambda ev, **kw: self.said.append(kw.get("text")))):
            self.addCleanup(setattr, w, name, getattr(w, name))
            setattr(w, name, to)
        self.addCleanup(w.SPOKEN.clear)

    def test_stop_kills_active_player_and_discards_pending_audio(self):
        player = mock.Mock()
        with mock.patch.multiple(w, turn=1, jobs=w.queue.Queue(), player=player), mock.patch.object(w, "emit") as emit:
            w.jobs.put((1, {"say": "Queued.", "n": 2}))
            w.stop()
            player.kill.assert_called_once_with()
            self.assertTrue(w.jobs.empty())
            emit.assert_called_once_with("done", n=2)
            w.speak(self.kokoro, 1, {"say": "Cancelled."})
            w.speak(self.kokoro, w.turn, {"say": "New."})
            self.assertEqual([call.kwargs["text"] for call in emit.call_args_list[1:]], ["New."])

    def test_stop_during_write_drops_the_next_synthesized_sentence(self):
        player = mock.Mock()
        buffered = threading.Event()
        make = self.kokoro.create_timed

        def synthesize(text, *args, **kwargs):
            result = make(text, *args, **kwargs)
            if text == "Two.":
                buffered.set()
            return result

        def write(pcm):
            self.assertTrue(buffered.wait(2))
            w.stop()
            raise BrokenPipeError

        player.stdin.write.side_effect = write
        self.kokoro.create_timed = synthesize
        with mock.patch.multiple(w, turn=1, player=None, play=lambda: player):
            w.speak(self.kokoro, w.turn, {"say": "One. Two.", "n": 1})
            player.kill.assert_called_once_with()
            player.stdin.write.assert_called_once()
            self.assertEqual(self.said, ["One."])

    def test_all_replies_are_made_in_one_thread(self):
        """The voice model takes most of a second longer for the first sentence in a new one."""
        threads, make = set(), self.kokoro.create_timed
        def create_timed(*a, **kw):
            threads.add(threading.current_thread())     # not its number, which the next one may get
            return make(*a, **kw)
        self.kokoro.create_timed = create_timed
        for text in ("One. Two.", "Three."):
            w.speak(self.kokoro, w.turn, {"say": text})
        self.assertEqual((self.said, len(threads)), (["One.", "Two.", "Three."], 1))
        self.assertNotIn(threading.current_thread(), threads)        # the next sentence is made while one plays

    def test_it_tells_how_long_a_sentence_takes_at_its_speed(self):
        told = []
        w.emit = lambda ev, **kw: told.append((kw["secs"], kw["marks"]))
        for speed in (0.5, 1, 2):
            w.speak(self.kokoro, w.turn, {"say": "One two.", "speed": speed})
        self.assertEqual(told, [(1.6, [[0, 0], [0.8, 4]]), (0.8, [[0, 0], [0.4, 4]]), (0.4, [[0, 0], [0.2, 4]])])

    def test_a_voice_that_fails_is_told(self):
        def create_timed(*a, **kw):
            raise RuntimeError("no such voice")
        self.kokoro.create_timed = create_timed
        with self.assertRaisesRegex(RuntimeError, "no such voice"):
            w.speak(self.kokoro, w.turn, {"say": "One."})


if __name__ == "__main__":
    unittest.main()
