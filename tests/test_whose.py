"""Acting only on the user's own voice: what counts, the lesson, and the whole app off screen."""
import contextlib, io, json, os, subprocess, sys, tempfile, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import whose
from peregrine.app import parse_setting
from tests.test_silence import RUN, SETUP

ON = {"only_me": True, "voice_match": "normal"}


def heard(like, text="open the calendar", ev="final", secs=3.0):
    return {"ev": ev, "text": text, "like": like, "secs": secs}


class GateTest(unittest.TestCase):
    def mine(self, e, conf=ON, own=""):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            answer = whose.Gate().mine(e, conf, own)
        self.assertNotIn(e["text"], out.getvalue())         # what others say is not written down
        return answer

    def test_interrupt_requires_positive_identity_even_for_stop(self):
        for score in (None, -1, 0.1, 0.29):
            self.assertFalse(whose.interrupt(heard(score, "Stop."), ON))
        self.assertFalse(whose.interrupt(heard(0.4), {**ON, "voice_match": "strict"}))
        self.assertFalse(whose.interrupt(heard(0.9), {**ON, "only_me": False}))
        self.assertTrue(whose.interrupt(heard(0.6), ON))

    def test_playback_does_not_inherit_an_earlier_speaker_match(self):
        gate = whose.Gate()
        for score in (None, 0.05, 0.28):
            self.assertTrue(gate.mine(heard(0.8, ev="maybe"), ON))
            self.assertFalse(gate.mine(heard(score, "Stop.", "partial"), ON, interrupting=True))
            self.assertFalse(gate.passed)

    def test_the_likeness_decides(self):
        self.assertTrue(self.mine(heard(0.5)))
        self.assertFalse(self.mine(heard(0.1)))

    def test_off_or_not_known_means_everybody(self):
        self.assertTrue(self.mine(heard(0.0), {**ON, "only_me": False}))
        self.assertTrue(self.mine(heard(None)))
        self.assertTrue(self.mine({"ev": "final", "text": "open the calendar"}))     # no profile yet, or no model

    def test_a_noise_has_no_voice(self):
        for text in ("Thank you.", "Bye.", "Yeah.", "Stop."):
            for own in ("", "It comes on Wednesday, sir."):
                self.assertFalse(self.mine(heard(-1.0, text, secs=0.2), own=own), text)
        self.assertTrue(self.mine(heard(0.24, "Yeah.", secs=0.4)))
        self.assertTrue(self.mine(heard(-1.0, "Yeah.", secs=0.2), {**ON, "only_me": False}))

    def test_the_sensitivity(self):
        for like, passes in ((0.30, ["relaxed"]), (0.36, ["relaxed", "normal"]), (0.45, ["relaxed", "normal", "strict"])):
            self.assertEqual([m for m in whose.LIMITS if self.mine(heard(like), {**ON, "voice_match": m})], passes, like)

    def test_short_speech_needs_less(self):
        self.assertTrue(self.mine(heard(0.25, "yes", secs=0.6)))
        self.assertFalse(self.mine(heard(0.25)))

    def test_a_borderline_match_counts_when_peregrine_is_called(self):
        self.assertTrue(self.mine(heard(0.27, "Hey Peregrine, open the calendar")))
        self.assertTrue(self.mine(heard(0.27, "Stop.")))
        self.assertFalse(self.mine(heard(0.1, "Hey Peregrine, open the calendar")))      # but it is no password
        self.assertFalse(self.mine(heard(0.25, "I am Peregrine"), own="Hello, I am Peregrine"))     # its own words do not call it

    def test_what_began_as_the_users_stays_theirs(self):
        gate = whose.Gate()
        self.assertTrue(gate.mine(heard(0.6, ev="maybe"), ON))
        self.assertTrue(gate.mine(heard(0.1), ON))           # a video went on in the same breath
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(gate.mine(heard(0.1), ON))      # the next one is only the video


class LessonTest(unittest.TestCase):
    def setUp(self):
        self.told, self.shown, self.ended = [], [], []
        self.lesson = whose.Lesson(self.told.append, lambda *s: self.shown.append(s), self.ended.append)

    def read(self, text):
        return self.lesson.hear({"ev": "final", "text": text, "like": None})

    def test_reading_aloud(self):
        self.assertFalse(self.read("Open the calendar"))     # no lesson: a request
        self.lesson.start()
        self.assertIn(whose.SENTENCES[0], self.shown[-1][0])
        self.assertTrue(self.read("What a lovely day at the beach"))
        self.assertEqual(self.told, ["enrol"])               # something else is not kept
        for sentence in whose.SENTENCES:
            self.assertIn(sentence, self.shown[-1][0])
            self.assertTrue(self.read(sentence.lower().rstrip(".")))
        self.assertEqual(self.told, ["enrol"] + ["keep"] * len(whose.SENTENCES) + ["profile"])
        self.lesson.hear({"ev": "profile", "ok": True})
        self.assertEqual((self.ended, self.shown[-1][1]), ([True], False))
        self.assertFalse(self.read("Open the calendar"))

    def test_a_failure_and_a_stop(self):
        self.lesson.start()
        self.lesson.hear({"ev": "profile", "ok": False})
        self.assertEqual(self.ended, [False])
        self.lesson.start()
        self.lesson.stop()
        self.assertEqual((self.told[-1], self.lesson.on, self.ended), ("leave", False, [False, False]))

    def test_it_ends_when_the_user_has_gone(self):
        self.lesson.start()
        self.lesson.asked -= whose.PATIENCE + 1
        self.assertFalse(self.read("Open the calendar"))
        self.assertFalse(self.lesson.on)


class SettingTest(unittest.TestCase):
    def test_the_settings(self):
        self.assertEqual(parse_setting("only_me=on"), ("only_me", True))
        self.assertEqual(parse_setting("voice_match=strict"), ("voice_match", "strict"))
        with self.assertRaisesRegex(ValueError, "relaxed, normal, strict"):
            parse_setting("voice_match=huge")


APP = r"""
from peregrine import paths, whose
told = []
Speech.tell = lambda self, word: told.append(word)
prepare.speaker_ready = lambda *a: True
def hear(text, like, ev="final"):
    now = time.monotonic()
    box["hear"]({"ev": ev, "text": text, "since": now, "ms": 1, "waited": 1200, "ended": now, "like": like, "secs": 3.0})
def play():
    until(lambda: "hear" in box and "window" in box and "on" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    out, w = {}, box["window"]
    model.replies = [['say "The ninth."'], ['say "Fine."'], ['say "It says hello."'], ["done"]]
    box["on"]["Set"]("only_me=on")
    until(lambda: any(s[0] == "error" for s in statuses))
    out["too early"] = keys.settings()["only_me"]
    box["on"]["Set"]("enrol=on")
    until(lambda: "enrol" in told)
    box["hear"]({"ev": "ready"}); box["hear"]({"ev": "open"})
    for sentence in whose.SENTENCES:
        hear(sentence, None, "maybe"); hear(sentence, None)
    until(lambda: "profile" in told)
    os.makedirs(os.path.dirname(paths.PROFILE), exist_ok=True)
    open(paths.PROFILE, "w").write("{}")
    box["hear"]({"ev": "profile", "ok": True})
    until(lambda: told[-1] == "voice" and w.options["only_me"].isChecked())
    until(lambda: box["open"] is False)                  # as before the lesson
    out["asked in the lesson"], out["on"] = model.asked[:], keys.settings()["only_me"]
    box["d"].shortcut()
    until(lambda: box["open"] is True)
    hear("Buy one, get one free.", 0.05, "maybe"); hear("Buy one, get one free.", 0.05)
    time.sleep(0.3)
    out["another voice"] = model.asked[:]
    hear("Which date is it?", 0.6)
    until(lambda: ("say", "The ninth.") in statuses)
    out["the user"] = len(model.asked)
    voice = box["voice"]
    voice._event({"ev": "start", "text": "The ninth.", "secs": 30})
    for _ in range(3):
        hear("Buy one get one free today", 0.05, "partial")
    for score in (0.05, None, 0.2):
        box["hear"]({"ev": "match", "like": score, "at": time.monotonic()})
        hear("Stop.", score, "maybe")
    box["hear"]({"ev": "match", "like": 0.9, "at": time.monotonic() - 1})
    out["cut in by another"] = bool(voice.hold)
    for _ in range(3):
        hear("wait what about tomorrow", 0.6, "partial")
    out["cut in by the user"] = bool(voice.hold)
    n = len(spoken)
    hear("Buy one, get one free.", 0.05)                 # the same breath: still the user's
    time.sleep(0.3)
    out["same breath"] = len(model.asked)
    until(lambda: voice.speaking)
    box["hear"]({"ev": "match", "like": 0.7, "at": time.monotonic()})
    assert voice.hold and spoken[-1] == {"stop": True}
    hear("", 0.7)
    box["on"]["Set"]("only_me=off")
    until(lambda: told[-1] == "novoice")
    n = len(model.asked)
    hear("What does this video say?", 0.05)
    until(lambda: len(model.asked) > n)
    out["off"] = True
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""


class AppTest(unittest.TestCase):
    def test_the_whole_app(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", SETUP + APP + RUN], env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        self.assertEqual(json.loads(line.split("RESULT ", 1)[1]), {
            "too early": False, "asked in the lesson": [], "on": True, "another voice": [], "the user": 1, "cut in by another": False,
            "cut in by the user": True, "same breath": 2, "off": True})
