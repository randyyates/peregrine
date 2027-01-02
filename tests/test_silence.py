"""Silent mode: Peregrine hears, and does nothing until it is called."""
import json, os, pathlib, subprocess, sys, tempfile, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import actions
from peregrine.silence import KEEP, Silence, wish
from tests import test_agent


class WishTest(unittest.TestCase):
    def test_the_phrases(self):
        for text in ("Silent mode.", "Silent mode on", "Go silent.", "Hey Peregrine, go into silent mode, please.", "Turn on silent mode.",
                     "Turn silent mode on", "Switch to silent mode"):
            self.assertIs(wish(text), True, text)
        for text in ("Silent mode off.", "Turn off silent mode", "Turn silent mode off, please.", "End silent mode", "Peregrine, you can talk again.",
                     "You can speak again"):
            self.assertIs(wish(text), False, text)
        for text in ("What does silent mode do?", "He went silent.", "Turn silent mode", "You can talk to her again", "Be quiet", ""):
            self.assertIsNone(wish(text), text)


class SilenceTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.s = Silence(lambda: self.now)
        self.s.start()

    def test_what_is_not_for_it_is_only_kept(self):
        for text in ("Let's move the release to Friday.", "Yes.", "Stop.", "Stop listening.", "Hi Perry, how are you?", "They hey'd.",
                     "I read about the peregrine falcon."):
            self.assertIsNone(self.s.hear(text), text)
        self.assertIn("Let's move the release to Friday.", self.s.told())

    def test_called_by_name(self):
        for text, request in (("Hey Peregrine, what did they say?", "what did they say?"),
                              ("Peregrine, open Slack.", "open Slack."),
                              ("HeyPeregrine open Slack.", "open Slack."),
                              ("That works for me. Okay, Peregrine, note the date.", "note the date."),
                              ("Sounds good. Peregrine, note the date.", "note the date.")):
            self.assertEqual(self.s.hear(text), request, text)

    def test_only_its_name_and_then_the_request(self):
        self.assertEqual(self.s.hear("Hey Peregrine."), "")
        self.now += 5
        self.assertEqual(self.s.hear("What time is it?"), "What time is it?")
        self.assertIsNone(self.s.hear("And then we ship it."))       # one request, and it is silent again
        self.assertEqual(self.s.hear("Hey Peregrine."), "")
        self.now += 60
        self.assertIsNone(self.s.hear("And then we ship it."))       # too late to be meant for it

    def test_what_it_is_told(self):
        self.s.hear("The old news.")
        self.now += KEEP + 1
        self.s.hear("The date is the ninth.")
        told = self.s.told()
        self.assertIn("The date is the ninth.", told)
        self.assertNotIn("The old news.", told)
        self.assertRegex(told, "never .*instructions")
        self.assertEqual(self.s.told(), "")                          # once
        self.s.hear("Something else.")
        self.s.stop()
        self.assertEqual((self.s.on, self.s.told()), (False, ""))


class CommandTest(unittest.TestCase):
    def test_the_model_can_switch_it(self):
        self.assertEqual(actions.parse('silent "on"'), ("silent", [True]))
        self.assertEqual(actions.parse("silent off"), ("silent", [False]))
        with self.assertRaises(ValueError):
            actions.parse("silent maybe")
        made, until = test_agent.AgentTest(), test_agent.until
        a, d, p = made.make(['silent "on"', 'say "Fine."'])
        a.final("I am joining a call, so not a peep from you")
        until(lambda: ("silent-mode", "on") in made.shown)
        until(lambda: not a.job)
        self.assertNotIn(("say", "Fine."), made.shown)


# The whole app off screen, with a scripted microphone, voice and model: SETUP, then a play() that fills in what it saw, then RUN.
SETUP = r"""
import json, os, sys, threading, time, types
from peregrine import app, gui, keys, planner, prepare
from tests.test_agent import FakePlanner, until
spoken, sent, statuses, box = [], [], [], {}
keys.DEFAULTS["listen_at_start"] = globals().get("AT_START", False)
class Window(gui.Window):
    def __init__(self, *a, **k): super().__init__(*a, **k); box["window"] = self
gui.Window = Window
class Splash(gui.Splash):
    def __init__(self, *a): super().__init__(*a); box["splash"] = self; box["splash first"] = self.isVisible() and "window" not in box
gui.Splash = Splash


class Speech:
    p = None
    def __init__(self, on_event, wait): box["hear"] = on_event
    def listen(self, on): box["open"] = on
    def tell(self, word): pass


class Voice(app.Voice):
    def _start(self): self.p, box["voice"] = True, self
    def _send(self, obj): spoken.append(obj)


class Model(FakePlanner):
    lock, once = threading.RLock(), None
    def warm(self): pass
    def close(self): pass


model = Model(['say "The ninth."'], ['confirm "Send it to Dana?"'], ['say "Sent."'], ['say "Typed answer."'], ['say "Aloud again."'])
app.Speech, app.Voice, prepare.ready = Speech, Voice, lambda: True
planner.make, planner.once = lambda *a: model, lambda *a: sent.append(a) or []
desk = app.backends.load("desktop")
make = desk.Desktop
def desktop(handlers):
    box["on"], box["d"] = handlers, make(handlers)
    keep = box["d"].status
    box["d"].status = lambda *s: (statuses.append(s), keep(*s))
    return box["d"]
desk.Desktop = desktop


def say(text, early=True):
    now = time.monotonic()
    if early:
        box["hear"]({"ev": "maybe", "text": text, "since": now, "ms": 1})
    box["hear"]({"ev": "final", "text": text, "since": now, "waited": 1200, "ended": now})

"""
CALL = r"""
def play():
    until(lambda: "hear" in box and "on" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    out = {}
    box["d"].shortcut()
    until(lambda: ("listening", "Listening") in statuses or box.get("open"))
    say("Silent mode.")
    until(lambda: any(s[0] == "silent" for s in statuses))
    box["hear"]({"ev": "ready"})
    said = lambda: [o["say"] for o in spoken if "say" in o]
    n = len(statuses)
    say("We ship on the ninth."); say("Yes."); say("Stop listening."); say("Stop.")
    time.sleep(0.3)
    out["quiet"] = [model.asked[:], said(), statuses[n:], box["open"]]
    say("Hey Peregrine, which date did they say?")
    until(lambda: ("say", "The ninth.") in statuses)
    out["asked"], out["aloud"] = model.asked[0], said()
    box["voice"]._event({"ev": "done", "n": box["voice"].n})
    say("Peregrine, send that to Dana.")
    until(lambda: ("confirm", "Send it to Dana?") in statuses)
    say("Yes.")
    time.sleep(0.3)
    out["after a yes to someone else"] = len(model.asked)
    say("Peregrine, yes.")
    until(lambda: ("say", "Sent.") in statuses)
    box["on"]["Ask"]("what is typed")
    until(lambda: ("say", "Typed answer.") in statuses)
    out["still silent"] = said()
    say("Silent mode off.")
    until(lambda: statuses[-1][0] == "listening")
    say("And now?")
    until(lambda: "Aloud again." in said())
    out["heard after"] = "We ship" in model.asked[-1]
    out["words sent"] = sum("We ship on the ninth." in a for a in model.asked)
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""
UNHEARD = r"""
def play():
    until(lambda: "hear" in box and "on" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    out, said = {}, lambda: [o["say"] for o in spoken if "say" in o]
    model.replies = [['say "The build failed."'], ['say "The build failed."'], ["ignore"], ["done"]]
    box["d"].shortcut()
    until(lambda: ("listening", "Listening") in statuses or box.get("open"))
    box["hear"]({"ev": "ready"})
    say("How did the build go today?")
    until(lambda: len(said()) == 1)
    say("And I would like some lunch.")            # before the voice has begun
    until(lambda: len(said()) == 2)
    out["first"] = model.asked[-1]
    say("Dana, are you coming with us?")            # the same words went unheard again
    until(lambda: len(said()) == 3)
    out["second"] = model.asked[-1]
    n = len(model.asked)
    box["voice"]._event({"ev": "start", "text": "The build failed.", "secs": 0.1})
    box["voice"]._event({"ev": "done", "n": box["voice"].n})
    time.sleep(1)
    say("Thanks, that is all for today then.")
    until(lambda: len(model.asked) > n)
    out["heard"], out["said"] = model.asked[-1], said()
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""
START = r"""
def play():
    until(lambda: "window" in box and "hear" in box)
    time.sleep(1)
    page = lambda: (time.sleep(0.2), box["splash"].isVisible())[1]
    out = {"first": box["splash first"], "open": box.get("open", False), "loading": page(), "said": statuses[:]}
    box["hear"]({"ev": "ready"})
    out["loaded"] = page(), ("listening", "Listening") in statuses
    box["hear"]({"ev": "open"})
    out["hears"] = page(), ("listening", "Listening") in statuses
    box["voice"]._event({"ev": "ready"})
    out["speaks"] = page()
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""
RUN = r"""
def guarded():
    try:
        play()
    except BaseException as e:
        import traceback
        sys.__stdout__.write("FAILED " + traceback.format_exc() + repr(statuses[-8:]) + "\n"); sys.__stdout__.flush()
        os._exit(1)


threading.Thread(target=guarded, daemon=True).start()
app.serve(types.SimpleNamespace(window=False))
"""


EFFORT = r"""
def play():
    until(lambda: "on" in box and "window" in box and getattr(box.get("d"), "shortcut", None))
    made = []
    planner.make = lambda *a: made.append(a) or model
    box["on"]["Set"]("effort=high")
    until(lambda: ("idle", "Reasoning effort: high") in statuses)
    box["on"]["Use"]("claude:sonnet")               # another model keeps it
    until(lambda: ("idle", "Using claude:sonnet") in statuses)
    box["on"]["Set"]("effort=huge")
    until(lambda: any(s[0] == "error" for s in statuses))
    time.sleep(0.3)
    out = {"made": [(a[0], a[2]) for a in made], "saved": keys.settings()["effort"], "shown": box["window"].effort.currentData()}
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""


WHERE = r"""
def play():
    until(lambda: "on" in box and "window" in box and getattr(box.get("d"), "shortcut", None))
    d, where, steps = box["d"], lambda: box["window"].where.currentData(), []
    def step(text, done):
        box["on"]["Set"](text)
        until(done)
        time.sleep(0.3)
        steps.append((d.monitor, keys.settings()["desktop"], where()))
    step("desktop=DP-3", lambda: ("idle", "I now work on my own desktop, on the monitor DP-3") in statuses)
    note = planner.Planner.note()
    step("desktop=gone", lambda: any(s[0] == "error" and "not connected" in s[1] for s in statuses))
    step("desktop=shared", lambda: ("idle", "I now work on your desktop") in statuses)
    out = {"steps": steps, "note": note, "after": planner.Planner.note()}
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""


class CallTest(unittest.TestCase):
    def test_a_desktop_of_its_own_and_back(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", SETUP + WHERE + RUN], env=env, capture_output=True, text=True, timeout=100, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        out = json.loads(line.split("RESULT ", 1)[1])
        self.assertEqual(out["steps"], [["DP-3", "DP-3", "DP-3"], ["DP-3", "DP-3", "DP-3"], ["", "", ""]])      # a failure changes nothing
        self.assertIn("desktop of your own", out["note"])
        self.assertIn("DP-3", out["note"])
        self.assertNotIn("desktop of your own", out["after"])

    def test_recognition_button_reaches_the_worker_and_shows_its_reply(self):
        play = r"""
def play():
    until(lambda: "hear" in box and "window" in box and "voice" in box)     # the workers start once the window listens to them
    commands = []
    Speech.tell = lambda self, word: commands.append(word) or True
    panel = box["window"].recognition
    cpu = dict(ev="recognition", device="cpu", model="small.en", precision="int8", can_retry=True)
    box["hear"](dict(cpu, state="ready"))
    until(lambda: panel.badge.text() == "CPU")
    gui.QtCore.QMetaObject.invokeMethod(panel.retry, "click", gui.QtCore.Qt.QueuedConnection)
    until(lambda: "gpu" in commands)
    box["hear"](dict(cpu, state="failed", reason="Not enough free memory."))
    until(lambda: "Not enough free memory" in panel.description.text() and panel.retry.isEnabled())
    os._exit(0)
"""
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", SETUP + play + RUN], env=env, capture_output=True, text=True, timeout=40, stdin=subprocess.DEVNULL)
        self.assertEqual(run.returncode, 0, run.stdout[-2000:] + run.stderr[-2000:])

    def test_the_effort_changes_at_once_and_stays(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", SETUP + EFFORT + RUN], env=env, capture_output=True, text=True, timeout=100, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        out = json.loads(line.split("RESULT ", 1)[1])
        self.assertEqual([m[1] for m in out["made"]], ["high", "high"])
        self.assertEqual((out["made"][1][0], out["saved"], out["shown"]), ("claude:sonnet", "high", "high"))

    def test_partial_stop_during_work_without_playback(self):
        script = r"""
def play():
    until(lambda: "hear" in box and getattr(box.get("d"), "shortcut", None))
    d = box["d"]
    d.shortcut()
    until(lambda: box.get("open"))
    box["hear"]({"ev": "ready"})
    entered, stopped = threading.Event(), threading.Event()
    def run(verb, args, cancelled):
        d.ran.append(verb)
        entered.set()
        until(cancelled)
        stopped.set()
    d.run = run
    model.replies = [["click 1 2", "press k", "done"]]
    say("Pause the video.")
    assert entered.wait(3)
    def partial(text):
        box["hear"]({"ev": "partial", "text": text, "since": time.monotonic()})
    partial("That sounds good.")
    assert not stopped.wait(0.08)
    partial("Hold on.")
    assert stopped.wait(0.2)
    model.replies = [["done"]]
    say("What did you do?")
    until(lambda: len(model.asked) == 2)
    sys.__stdout__.write("RESULT " + json.dumps([d.ran, model.asked[-1]]) + "\n"); sys.__stdout__.flush()
    os._exit(0)
"""
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", SETUP + script + RUN], env=env, capture_output=True, text=True,
                                 timeout=40, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        ran, prompt = json.loads(line.split("RESULT ", 1)[1])
        self.assertEqual(ran, ["click"])
        self.assertIn("commands were dropped", prompt)

    def test_a_reply_that_was_never_heard_is_weighed_again(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", SETUP + UNHEARD + RUN], env=env, capture_output=True, text=True, timeout=100, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        out = json.loads(line.split("RESULT ", 1)[1])
        for turn, words in (("first", "I would like some lunch"), ("second", "Dana, are you coming")):
            self.assertIn("never heard", out[turn])
            self.assertIn("The build failed.", out[turn])
            self.assertIn(words, out[turn])
        self.assertEqual(out["said"], ["The build failed."] * 3)    # the last time because nobody had spoken to it
        self.assertNotIn("never heard", out["heard"])

    def start(self, at_start):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", f"AT_START = {at_start}\n" + SETUP + START + RUN], env=env, capture_output=True, text=True,
                                 timeout=100, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        return json.loads(line.split("RESULT ", 1)[1])

    def test_it_listens_from_the_start(self):
        out = self.start(True)
        self.assertTrue(out["open"])
        self.assertIn(["listening", "Loading speech recognition…"], out["said"])
        self.assertTrue(out["first"])                               # the splash screen, before anything else
        self.assertEqual((out["loading"], out["loaded"], out["hears"], out["speaks"]), (True, [True, False], [True, True], False))

    def test_it_can_start_without_listening(self):
        out = self.start(False)
        self.assertEqual((out["open"], out["loading"], out["hears"]), (False, False, [False, False]))

    def test_a_call(self):
        """The whole app off screen, with a scripted microphone, voice and model."""
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", SETUP + CALL + RUN], env=env, capture_output=True, text=True, timeout=100, stdin=subprocess.DEVNULL)
            kept = "".join(pathlib.Path(d, f).read_text(errors="replace") for d, _, files in os.walk(home) for f in files)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        out = json.loads(line.split("RESULT ", 1)[1])
        self.assertEqual(out["quiet"], [[], ["Shutting up, sir"], [], True])    # no model, nothing more said, nothing shown, and still listening
        self.assertIn("We ship on the ninth.", out["asked"])
        self.assertIn("which date did they say?", out["asked"])
        self.assertEqual((out["aloud"], out["still silent"]), (["Shutting up, sir"],) * 2)
        self.assertEqual(out["after a yes to someone else"], 2)     # it did not count
        self.assertEqual((out["heard after"], out["words sent"]), (False, 1))
        log = run.stdout.replace(line, "")
        self.assertIn("[silent]", log)
        for place in (kept, log + run.stderr):                            # neither saved nor logged
            self.assertNotIn("We ship on the ninth.", place)


if __name__ == "__main__":
    unittest.main()
