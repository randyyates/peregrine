"""The speech recognition worker, with stand-ins for the model and the sound. It needs numpy, which the workers' Python has."""
import contextlib, io, json, os, sys, time, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:
    import numpy as np
except ImportError:
    np = None
else:
    sys.path.insert(0, os.path.join(ROOT, "peregrine"))     # it runs as a script in there
    import stt_worker


class Audio:
    """The backend's audio part. broken: the models that do not load."""
    def __init__(self, *broken, heard=()):
        self.broken, self.heard, self.loaded = broken, heard, []
        self.records = []                   # what record() does each time: raise, or return

    def microphone(self):
        return "mic", 1

    def record(self, *args):
        does = self.records.pop(0)
        if isinstance(does, Exception):
            raise does
        return does

    def stt_models(self):
        return [("big", "gpu", "float16"), ("small", "cpu", "int8")]

    def stt_load(self, *choice):
        self.loaded.append(choice)
        if choice[0] in self.broken:
            raise OSError(f"no {choice[0]}")
        return lambda sound: self.heard


@unittest.skipUnless(np, "this Python has no numpy; the workers' own Python does")
class LoadTest(unittest.TestCase):
    def load(self, audio, how=None):
        self.addCleanup(setattr, stt_worker, "audio", stt_worker.audio)
        stt_worker.audio = audio
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                return (how or stt_worker.load_model)()
            finally:
                self.events = [json.loads(line) for line in out.getvalue().splitlines()]

    def test_the_first_model_is_used(self):
        audio = Audio()
        self.load(audio)
        self.assertEqual((audio.loaded, self.events), ([("big", "gpu", "float16")], []))

    def test_the_next_one_if_it_fails(self):
        audio = Audio("big")
        self.load(audio)
        self.assertEqual([c[0] for c in audio.loaded], ["big", "small"])
        self.assertEqual([e["ev"] for e in self.events], ["error"])
        self.assertIn("no big", self.events[0]["text"])

    def test_no_model_at_all(self):
        with self.assertRaisesRegex(OSError, "no small"):
            self.load(Audio("big", "small"))

    def test_a_model_that_cannot_be_fetched_is_told_in_words(self):
        self.addCleanup(setattr, stt_worker, "AGAIN", stt_worker.AGAIN)
        stt_worker.AGAIN = 0.05
        start = time.monotonic()
        with self.assertRaises(OSError):
            self.load(Audio("big", "small"), stt_worker.load_or_tell)
        self.assertGreaterEqual(time.monotonic() - start, 0.05)      # the app starts it again when it ends: not at once
        self.assertRegex(self.events[-1]["text"], "needs a network connection")

    def test_what_is_probably_no_speech_is_left_out(self):
        transcribe = self.load(Audio(heard=[(" Open Safari.", 0.1), (" you", 0.6), ("Then stop. ", 0.59)]))
        self.assertEqual(transcribe(np.zeros(10, np.float32)), "Open Safari. Then stop.")


@unittest.skipUnless(np, "this Python has no numpy; the workers' own Python does")
class BeginTest(unittest.TestCase):
    """Starting to record."""
    def test_a_microphone_that_may_not_be_used_is_told_once(self):
        audio, rec = Audio(), object()
        audio.records = [RuntimeError("not allowed"), RuntimeError("not allowed"), rec, RuntimeError("not allowed")]
        for name in ("audio", "rec", "mic", "trouble"):
            self.addCleanup(setattr, stt_worker, name, getattr(stt_worker, name))
        stt_worker.audio, out = audio, io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual([stt_worker.begin() for _ in range(4)], [False, False, True, False])
        self.assertEqual([json.loads(line) for line in out.getvalue().splitlines()],
                         [{"ev": "error", "text": "not allowed"}, {"ev": "open"}, {"ev": "error", "text": "not allowed"}])
