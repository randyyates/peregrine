"""How fast Peregrine speaks: what the user says to change it, and that all that is timed by its speech keeps step."""
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock
from peregrine import actions, app, keys, voice
from peregrine.voice import Voice, pace
from tests.test_silence import RUN, SETUP


class WordsTest(unittest.TestCase):
    def test_what_changes_it(self):
        for how, texts in {
                "faster": ("Speak faster.", "Hey Peregrine, can you talk faster please?", "Could you please speak more quickly?", "You're speaking too slowly.",
                           "speed up your speech", "Talk faster from now on."),
                "slower": ("Speak slower", "talk more slowly, please", "You talk too fast!", "slow down when you're talking", "Please speak slowly."),
                "a bit faster": ("Speak a bit faster", "talk just a little bit faster", "You're talking slightly too slow"),
                "much slower": ("Speak a lot slower.", "you speak way too fast"),
                "fastest": ("Talk as fast as you can.",), "slowest": ("speak as slowly as possible",),
                "normal": ("Speak at your normal speed again.", "talk at the usual pace")}.items():
            for text in texts:
                self.assertEqual(pace(text), how, text)

    def test_what_does_not(self):
        for text in ("", "\n", "faster", "Slow down.", "speed up", "speak", "speak up", "Make the video play faster", "Tell Dana to speak faster",
                     "Did he speak too fast?", "don't speak faster", "speak faster than him", "now " * 60 + "then"):
            self.assertIsNone(pace(text), text)

    def test_a_word_is_enough_while_it_speaks(self):
        for text, how in (("Faster!", "faster"), ("slow down", "slower"), ("A bit slower, please", "a bit slower"), ("the next one", None)):
            self.assertEqual(pace(text, True), how, text)

    def test_every_way_to_say_it_is_a_setting(self):
        with mock.patch.object(keys, "settings", lambda: {**keys.DEFAULTS, "voice_speed": 1.8}):
            self.assertEqual([app.parse_setting(f"voice_speed={p}")[1] for p in actions.PACES], [1.9, 2, 2, 2, 1.7, 1.55, 1.3, 0.5, 1.25])
            for bad in ("quick", "", "nan", "0.4", "2.1"):
                with self.assertRaisesRegex(ValueError, "between 0.5 and 2, or one of: a bit faster"):
                    app.parse_setting(f"voice_speed={bad}")


class StepTest(unittest.TestCase):
    """What the user has heard when they cut in, by the times that the voice gives for that speed."""
    TEXT = "The first is ready. The second one fails at noon."

    def heard(self, speed, share, marks=True):
        now, second = [100.0], "The second one fails at noon."
        with mock.patch.object(voice, "time", mock.Mock(monotonic=lambda: now[0])):
            v = Voice(lambda e: None)
            v._start = lambda: None
            v._send = lambda o: None
            v.say(self.TEXT, "bm_george", speed)
            for text, long in (("The first is ready.", 2), (second, 3)):
                times = [[i / 2 / speed, m.start()] for i, m in enumerate(voice.re.finditer(r"\S+", text))]
                v._event({"ev": "start", "text": text, "secs": long / speed, "marks": times if marks else []})
                now[0] += long / speed if text != second else 3 * share / speed + voice.LAG
            recent = v.recent(now[0] - 0.01)
            v.stop(hold=True)
            return v.cut[0], v.rest(), recent

    def test_at_every_speed_the_same_words_were_heard(self):
        for marks in (True, False):
            for speed in (0.5, 1, 1.25, 2):
                with self.subTest(speed=speed, marks=marks):
                    heard, rest, recent = self.heard(speed, 0.6, marks)
                    self.assertEqual((heard, rest), ("The first is ready. The second one", "fails at noon."))
                    self.assertIn("one", recent)            # so that its echo is known


PLAY = r"""
def play():
    until(lambda: "hear" in box and "on" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    from PySide6 import QtCore
    out, change, w = {}, box["on"]["Set"], box["window"]
    ev = lambda **e: box["voice"]._event(e)
    said = lambda n: [[o["say"], o["speed"]] if "say" in o else "stop" for o in spoken[n:] if "wake" not in o]
    def after(f, *a):
        n = len(spoken)
        f(*a)
        time.sleep(0.4)
        return said(n)
    if keys.settings()["voice_speed"] != 1.25:              # the second start
        out["again"] = [w.speed.value(), after(box["on"]["Ask"], "what is typed")]
        return done(out)
    subtitles = []
    gui.Subtitles.change = lambda self, *a: subtitles.append(a)
    box["d"].shortcut()
    until(lambda: ("listening", "Listening") in statuses or box.get("open"))
    box["hear"]({"ev": "ready"})
    out["set"] = after(change, "voice_speed=1.5")
    ev(ev="done")
    out["shown"] = w.speed.value()
    out["bad"] = after(change, "voice_speed=9")
    out["by voice"] = after(say, "Speak a bit slower.")
    ev(ev="done", n=box["voice"].n)
    time.sleep(1)
    out["asked"] = after(say, "What is the date today?")
    LONG = "The ninth of March."
    ev(ev="start", text=LONG, secs=60, marks=[[0, 0], [0.1, 4], [50, 10], [55, 13]])
    time.sleep(0.5)
    out["window, while it speaks"] = after(lambda: QtCore.QMetaObject.invokeMethod(w.speed, "stepUp", QtCore.Qt.QueuedConnection) or time.sleep(0.4))
    ev(ev="start", text="ninth of March.", secs=40, marks=[[0, 0], [0.1, 6], [30, 9]])
    time.sleep(0.5)
    out["cut in"] = after(say, "Faster!")
    ev(ev="start", text="of March.", secs=35, marks=[[0, 0], [30, 3]])
    out["hold"] = box["voice"].hold
    out["at most"] = after(say, "Speak as fast as you can.")
    ev(ev="done", n=box["voice"].n)
    time.sleep(1)
    out["no more"] = after(say, "Speak faster.")
    ev(ev="done", n=box["voice"].n)
    time.sleep(1)
    n = len(statuses)
    out["nothing old comes back"] = after(say, "Speak at your normal speed.")
    ev(ev="done", n=box["voice"].n)
    time.sleep(1)
    out["muted"] = after(change, "voice=off") + after(change, "voice_speed=0.75")
    out["asked the model"], out["subtitles"] = len(model.asked), [s for s in subtitles if s[0]]
    change("voice=on")
    time.sleep(0.3)
    done(out)


def done(out):
    out["saved"] = keys.settings()["voice_speed"]
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)


model.replies[:] = [['say "The ninth of March."']]

"""


class PaceTest(unittest.TestCase):
    def run_it(self, home):
        env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
        env.pop("PEREGRINE_VAULT", None)
        run = subprocess.run([sys.executable, "-c", SETUP + PLAY + RUN], env=env, capture_output=True, text=True, timeout=100, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        return json.loads(line.split("RESULT ", 1)[1])

    def test_the_whole_app(self):
        with tempfile.TemporaryDirectory() as home:
            out, again = self.run_it(home), self.run_it(home)
        self.assertEqual((out["set"], out["shown"], out["bad"]), ([["Hello. This is how I sound.", 1.5]], 1.5, []))
        self.assertEqual(out["by voice"], [["I'll speak more slowly from now on.", 1.4]])
        self.assertEqual(out["asked"], [["The ninth of March.", 1.4]])
        self.assertEqual(out["window, while it speaks"], ["stop", ["ninth of March.", 1.45]])       # at once, and nothing is lost
        self.assertEqual(out["cut in"], ["stop", ["of March.", 1.7]])
        self.assertFalse(out["hold"])
        self.assertEqual(out["at most"][-1][1], 2)
        self.assertIn("March.", out["at most"][-1][0])
        self.assertEqual(out["no more"], [["This is as fast as I can speak.", 2]])
        self.assertEqual(out["nothing old comes back"], [["This is my normal speed.", 1.25]])
        self.assertEqual(out["muted"], [])
        self.assertEqual(out["asked the model"], 1)                 # the rest was decided here
        self.assertEqual([s[1] for s in out["subtitles"]], [60, 40, 35])
        self.assertEqual(out["saved"], 0.75)
        self.assertEqual(again["again"], [0.75, [["The ninth of March.", 0.75]]])


if __name__ == "__main__":
    unittest.main()
