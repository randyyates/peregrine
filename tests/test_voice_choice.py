"""Choosing another voice while Peregrine runs: the whole app off screen."""
import json, os, subprocess, sys, tempfile, unittest, zipfile
from peregrine import paths
from peregrine.voice import VOICES
from tests.test_silence import RUN, SETUP

PLAY = r"""
def play():
    until(lambda: "hear" in box and "on" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    out, change = {}, box["on"]["Set"]
    def after(*settings):
        n = len(spoken)
        for s in settings:
            change(s)
            time.sleep(0.3)
        return [[o["say"], o["voice"]] if "say" in o else "stop" if "stop" in o else "wake" for o in spoken[n:]]
    out["chosen"] = after("voice_name=bf_emma")
    out["another, during the sample"] = after("voice_name=am_puck")
    ev = lambda **e: voices[0]._event(e)
    ev(ev="done")
    out["same setting, other name"] = after("wait=1200")
    box["on"]["Ask"]("what is typed")
    until(lambda: ("say", "The ninth of March.") in statuses)
    until(lambda: any(o.get("say") == "The ninth of March." for o in spoken))
    out["answer"] = [o["voice"] for o in spoken if o.get("say") == "The ninth of March."]
    ev(ev="start", text="The ninth of March.", secs=60, marks=[[0, 0], [0.1, 4], [50, 10], [55, 13]])
    time.sleep(0.5)
    out["during an answer"] = after("voice_name=bm_lewis")
    ev(ev="done")
    out["speech off"] = after("voice=off", "voice_name=af_sky")
    out["silent"] = after("voice=on", "silent=on", "voice_name=af_nova")
    out["shown"] = [s for s in statuses if "how I sound" in s[1]]
    from peregrine import keys
    out["saved"] = keys.settings()["voice_name"]
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)


voices, plain = [], Voice
class Voice(plain):
    def __init__(self, on_event): super().__init__(on_event); voices.append(self)
app.Voice = Voice
model.replies[:] = [['say "The ninth of March."']]

"""


class ChoiceTest(unittest.TestCase):
    def test_the_whole_app(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", SETUP + PLAY + RUN], env=env, capture_output=True, text=True, timeout=40,
                                 stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        out, sample = json.loads(line.split("RESULT ", 1)[1]), "Hello. This is how I sound."
        self.assertEqual(out["chosen"], [[sample, "bf_emma"]])
        self.assertEqual(out["another, during the sample"], ["stop", [sample, "am_puck"]])      # at once, not after it
        self.assertEqual(out["same setting, other name"], [])
        self.assertEqual(out["answer"], ["am_puck"])
        self.assertEqual(out["during an answer"], ["stop", ["ninth of March.", "bm_lewis"]])    # nothing of it is lost
        self.assertEqual((out["speech off"], out["silent"]), ([], []))
        self.assertEqual(out["shown"], [])                      # a sample is no part of the conversation
        self.assertEqual(out["saved"], "af_nova")


class NamesTest(unittest.TestCase):
    def test_the_installed_voices_have_them_all(self):
        path = os.path.join(paths.VOICES, "voices-v1.0.bin")
        if not os.path.exists(path):
            self.skipTest("the voice is not installed")
        with zipfile.ZipFile(path) as z:
            names = {n.removesuffix(".npy") for n in z.namelist()}
        self.assertEqual(set(VOICES), {n for n in names if n[0] in "ab"})


if __name__ == "__main__":
    unittest.main()
