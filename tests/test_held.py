"""Speech that waits while the user watches a video, and the button that they click to hear it."""
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from PySide6 import QtCore, QtGui, QtWidgets
from peregrine import backends, gui
from peregrine.held import Held
from tests.test_silence import RUN, SETUP
try:
    from peregrine.backends.linux import desktop as linux
except (ImportError, ValueError):
    linux = None

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class HeldTest(unittest.TestCase):
    def setUp(self):
        self.now, self.counts = 100.0, []
        self.h = Held(self.counts.append, lambda: self.now)

    def test_it_is_said_once_and_in_order(self):
        self.h.add("One.")
        self.h.add("Two.")
        self.assertIn('["One.", "Two."]', self.h.note())
        self.assertEqual([i.text for i in self.h.take()], ["One.", "Two."])
        self.assertEqual((self.h.take(), self.h.note(), self.counts), ([], "", [1, 2, 0]))

    def test_dropped(self):
        self.h.add("One.")
        self.h.add("Two?", "confirm", question="q")
        self.assertEqual(self.h.drop(lambda i: i.question == "q"), ["Two?"])
        self.assertEqual((self.h.drop(), self.h.drop(), self.counts), (["One."], [], [1, 2, 1, 0]))

    def test_the_rest_of_an_answer_waits_too(self):
        a, b = object(), object()
        self.h.add("One.", job=a)
        self.assertEqual([self.h.follows(j) for j in (a, b, None)], [True, False, False])
        self.h.take()
        self.assertFalse(self.h.follows(a))

    def test_a_question_waits_until_it_is_heard(self):
        q = [1]
        self.assertEqual(self.h.patience(q, (30, 180)), (30, 180))
        self.h.add("Shall I?", "confirm", question=q)
        self.assertTrue(self.h.holds(q))
        self.assertFalse(self.h.holds([1]))         # another that looks the same
        self.assertEqual(self.h.patience(q, (30, 180)), (float("inf"), float("inf")))
        self.now += 3600
        self.h.take()
        self.assertFalse(self.h.holds(q))
        self.assertEqual(self.h.patience(q, (30, 180)), (30, 3780))
        self.assertEqual(self.h.patience([1], (30, 180)), (30, 180))

    def test_the_microphone_opens_after_it(self):
        self.assertFalse(self.h.reply("Which one?"))
        self.h.add("Which one?")
        self.assertFalse(self.h.reply("Something else"))
        self.assertTrue(self.h.reply("Which one?"))
        self.assertTrue(self.h.take()[0].reply)


class ButtonTest(unittest.TestCase):
    def setUp(self):
        self.b = gui.HeldButton(app, lambda: app.primaryScreen().name())
        self.addCleanup(self.b.deleteLater)
        self.addCleanup(self.b.hide)

    def test_it_shows_only_while_something_waits(self):
        self.assertFalse(self.b.isVisible())
        self.b.change(2)
        self.assertTrue(self.b.isVisible() and self.b.timer.isActive())
        area = app.primaryScreen().geometry()
        self.assertEqual(self.b.x(), area.x())
        self.assertAlmostEqual(self.b.geometry().center().y(), area.center().y(), delta=2)
        self.b.change(0)
        self.assertFalse(self.b.isVisible() or self.b.timer.isActive())

    def test_it_blinks_gently(self):
        self.b.change(1)
        lights = [self.b.light(self.b.began + i * 0.05) for i in range(97)]
        self.assertEqual((round(max(lights), 2), round(min(lights), 2)), (1.0, self.b.FAINT))
        self.assertLess(max(abs(x - y) for x, y in zip(lights, lights[1:])), 0.05)      # no flash

    def test_a_click_anywhere_on_it(self):
        clicks = []
        self.b.clicked.connect(lambda: clicks.append(1))
        self.b.change(1)
        def click(at, button=QtCore.Qt.LeftButton):
            at = QtCore.QPointF(at)
            for kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease):
                app.sendEvent(self.b, QtGui.QMouseEvent(kind, at, self.b.mapToGlobal(at), button, button, QtCore.Qt.NoModifier))
        for at in (QtCore.QPoint(0, 0), self.b.rect().center(), self.b.rect().bottomRight()):
            click(at)
        click(self.b.rect().center(), QtCore.Qt.RightButton)
        click(QtCore.QPoint(400, 10))              # let go beside it
        self.assertEqual(len(clicks), 3)

    def test_it_is_on_peregrines_own_monitor(self):
        def screen(name, x):
            return mock.Mock(**{"name.return_value": name, "geometry.return_value": QtCore.QRect(x, 0, 2560, 1440)})
        left, right = screen("DP-2", 0), screen("DP-3", 2560)
        self.b.app = mock.Mock(**{"screens.return_value": [left, right], "primaryScreen.return_value": left})
        for where, x in (("DP-3", 2560), ("DP-2", 0)):
            self.b.where = lambda: where
            self.b.change(1)
            self.assertTrue(self.b.isVisible())
            self.assertEqual((self.b.x(), self.b.y()), (x, (1440 - self.b.height()) // 2), where)
        for where in (None, "DP-9"):
            self.b.where = lambda: where
            self.b.change(1)
            self.assertFalse(self.b.isVisible())


@unittest.skipIf(linux is None, "needs the Linux backend")
class VideoTest(unittest.TestCase):
    def video(self, own=None, **players):
        """players: name -> (status, album, menu entry or None if it does not say)."""
        d = linux.Desktop.__new__(linux.Desktop)
        d.bus, d.far = "user", "own" if own else None

        def call(dest, path, iface, method, args=None, timeout=5000, bus=None):
            here = own if bus == "own" else players
            if method == "ListNames":
                return ([":1.2", "org.kde.KWin", *(linux.MPRIS + n for n in here)],)
            status, album, entry = here[dest.removeprefix(linux.MPRIS)]
            what = args.unpack()[1]
            if status is None or what == "DesktopEntry" and entry is None:
                raise linux.GLib.Error("no answer")
            return ({"PlaybackStatus": status, "Metadata": {"xesam:title": "x", "xesam:album": album}, "DesktopEntry": entry}[what],)
        d._call = call
        kinds = {"elisa.desktop": {"Audio", "AudioVideo"}, "mpv.desktop": {"Audio", "Video", "AudioVideo"}}
        with mock.patch.object(linux, "categories", lambda entry: kinds.get(entry, set())):
            return d.video()

    def test_what_counts(self):
        self.assertFalse(self.video())
        self.assertTrue(self.video(chromium=("Playing", "", None)))
        self.assertTrue(self.video(mpv=("Playing", "", "mpv")))
        self.assertTrue(self.video(gone=(None, "", None), vlc=("Paused", "", "vlc"), firefox=("Playing", "", "firefox")))
        self.assertTrue(self.video(own={"chromium": ("Playing", "", None)}))

    def test_what_does_not(self):
        self.assertFalse(self.video(chromium=("Paused", "", None), vlc=("Stopped", "", "vlc")))
        self.assertFalse(self.video(spotify=("Playing", "An album", "spotify")))
        self.assertFalse(self.video(elisa=("Playing", "", "elisa")))
        self.assertFalse(self.video(**{"kdeconnect.mpris_1": ("Playing", "", None)}))
        self.assertFalse(self.video(gone=(None, "", None)))


# The whole app off screen, as in test_silence.
WHOLE = r"""
def play():
    until(lambda: "hear" in box and "on" in box and "window" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    out, d, voice = {}, box["d"], box["voice"]
    said = lambda: [o["say"] for o in spoken if "say" in o]
    over = lambda: voice._event({"ev": "done", "n": voice.n})
    def ask(text, *lines):
        model.replies = [list(lines), ["done"]]
        box["on"]["Ask"](text)
    shown = lambda s: until(lambda: s in statuses)
    d.shortcut()
    until(lambda: ("listening", "Listening") in statuses or box.get("open"))
    box["hear"]({"ev": "ready"})

    d.shared = (0, 0, 5120, 1440)
    d.monitors = lambda: [("DP-2", 0, 0, 2560, 1440), ("DP-3", 2560, 0, 2560, 1440)]
    d.watching_video = True
    ask("two things please", 'say "First held."', 'say "Second held."', "done")
    shown(("say", "Second held."))
    time.sleep(0.7)
    out["waiting"] = said()
    button = box["button"]
    assert not button.isVisible()
    d.window_in_use = ("Video player", 2800, 100, 800, 500)
    ask("look at the current screen", "done")
    until(button.isVisible)
    assert button.where() == "DP-3" and button.n == 2
    d.window_in_use = None
    ask("look at the entire desktop", "done")
    until(lambda: not button.isVisible())
    box["on"]["Set"]("desktop=DP-3")
    until(button.isVisible)
    assert button.where() == "DP-3"
    box["on"]["Set"]("desktop=")
    until(lambda: not button.isVisible())
    assert not said()
    d.watching_video = False
    until(lambda: len(said()) == 2)
    over()
    d.recording_audio = True
    ask("a third thing please", 'say "Third held."', "done")
    shown(("say", "Third held."))
    time.sleep(0.7)
    out["recording"] = said()
    d.recording_audio = False
    until(lambda: len(said()) == 3)
    over()
    d.watching_video = True
    ask("one more thing please", 'say "Fourth held."', "done")
    shown(("say", "Fourth held."))
    time.sleep(0.7)
    say("What time is it?")
    until(lambda: len(said()) == 4)
    d.watching_video = False
    time.sleep(1)
    out["delivered"] = said()
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)
"""


PLAY = r"""
def play():
    until(lambda: "hear" in box and "on" in box and "window" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    out, d, voice = {}, box["d"], box["voice"]
    said = lambda: [o["say"] for o in spoken if "say" in o]
    button = lambda: (time.sleep(0.2), box["button"].isVisible(), box["button"].n)[1:]
    click = lambda: gui.QtCore.QMetaObject.invokeMethod(box["button"], "clicked", gui.QtCore.Qt.QueuedConnection)
    over = lambda: voice._event({"ev": "done", "n": voice.n})
    def ask(text, *lines):
        model.replies = [list(lines), ["done"]]
        box["on"]["Ask"](text)
    shown = lambda s: until(lambda: s in statuses)
    d.shortcut()
    until(lambda: ("listening", "Listening") in statuses or box.get("open"))
    box["hear"]({"ev": "ready"})

    box["on"]["Set"]("desktop=DP-3")
    until(lambda: d.monitor == "DP-3")
    ask("the first thing", 'say "Plain."')
    shown(("say", "Plain."))
    out["no video"] = said(), button()
    over()
    d.watching_video = True
    ask("the second thing", 'say "First held."')
    shown(("say", "First held."))
    ask("the third thing", 'say "Second held."')
    shown(("say", "Second held."))
    out["during"], out["told"] = (said(), button()), model.asked[-1]
    d.watching_video = False
    out["paused"] = said(), button()                # the user has paused, and not clicked yet
    ask("a thing asked now", 'say "Answered."')
    shown(("say", "Answered."))
    out["asked while paused"] = said(), button()
    over()
    click(); click()
    until(lambda: "Second held." in said())
    out["clicked"] = said(), button()
    over()

    d.watching_video = True
    ask("what to send", 'confirm "Send it to Dana?"')
    shown(("confirm", "Send it to Dana?"))
    out["question"] = said()[4:], button()
    n = len(statuses)
    model.replies = [["done"]]
    say("Yes.")                                     # to somebody else: they have not heard the question
    until(lambda: any("Yes." in a for a in model.asked)); out["asked yes"] = model.asked[-1]
    out["yes unheard"] = said()[4:], button()
    ask("what to send to Dana", 'confirm "Really send it?"')
    shown(("confirm", "Really send it?"))
    click()
    until(lambda: "Really send it?" in said())
    model.replies = [['say "Sent."'], ["done"]]
    voice._event({"ev": "start", "text": "Really send it?", "secs": 0.1})
    over()
    time.sleep(1)
    d.watching_video = False
    say("Yes.")
    shown(("say", "Sent."))
    out["yes heard"] = said()[4:], button()
    until(lambda: said()[-1] == "Sent.")
    over()

    d.watching_video = True
    out["dropped"] = []
    for how in (lambda: say("Stop."), lambda: say("Be quiet."), lambda: box["on"]["Stop"](), lambda: box["on"]["Set"]("silent=on")):
        text = f"Dropped {len(out['dropped'])}."
        ask("one more thing", f'say "{text}"')
        shown(("say", text))
        before = button()
        how()
        until(lambda: not button()[0])
        click()
        time.sleep(0.2)
        out["dropped"].append((before, button(), [s for s in said() if s.startswith(("Dropped", "Shutting"))]))
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""
OWN = r"""
make_reporter = app.Reporter
def reporter(quiet, ask, deliver, *a, **k):
    box["report"] = deliver
    return make_reporter(quiet, ask, deliver, *a, **k)
app.Reporter = reporter


def play():
    until(lambda: "hear" in box and "on" in box and "window" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    out, d, voice, go = {}, box["d"], box["voice"], threading.Event()
    said = lambda: [o["say"] for o in spoken if "say" in o]
    click = lambda: gui.QtCore.QMetaObject.invokeMethod(box["button"], "clicked", gui.QtCore.Qt.QueuedConnection)
    over = lambda: voice._event({"ev": "done", "n": voice.n})
    took = lambda: (box["on"]["takeover"](), time.sleep(0.3), sum("You took over" in s[1] for s in statuses))[2]
    box["on"]["Set"]("desktop=DP-3")
    until(lambda: d.monitor == "DP-3")
    d.watching_video = True                         # a report with a question, while it does not listen
    box["report"]("Claude asks which one you want.", True)
    time.sleep(1.2)
    out["report held"] = said(), bool(box.get("open"))
    click()
    until(lambda: said())
    time.sleep(0.7)
    out["report heard"] = said(), bool(box.get("open"))
    over()
    until(lambda: box.get("open"))                  # for the answer

    box["on"]["Set"]("desktop=DP-3")
    until(lambda: ("idle", "I now work on my own desktop, on the monitor DP-3") in statuses)
    time.sleep(5)                                   # the click is long ago
    d.run = lambda verb, args, cancelled: go.wait(10)
    model.replies = [['say "Checking."', "press ctrl+t"], ["done"]]
    box["on"]["Ask"]("check something")
    until(lambda: ("acting", "press ctrl+t") in statuses)
    out["on the way to the button"] = took()
    click()
    until(lambda: "Checking." in said())
    out["on the way back"] = took()
    over()
    time.sleep(5)
    out["later"] = took()
    go.set()
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""
KEEP = r"""
class Button(gui.HeldButton):
    def __init__(self, *a):
        super().__init__(*a)
        box["button"] = self
        # Give the offscreen Qt display the same names as the simulated monitors.
        display = self.app.primaryScreen()
        self.app = types.SimpleNamespace(screens=lambda: [
            types.SimpleNamespace(name=lambda n=n: n, geometry=display.geometry) for n in ("DP-3", "DP-2", "")])
gui.HeldButton = Button
"""


class AppTest(unittest.TestCase):
    def play(self, script):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", SETUP + KEEP + script + RUN], env=env, capture_output=True, text=True, timeout=100, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        return json.loads(line.split("RESULT ", 1)[1])

    def test_delivery_on_pause_and_address(self):
        out = self.play(WHOLE)
        self.assertEqual(out["waiting"], [])
        self.assertEqual(out["recording"], ["First held.", "Second held."])
        self.assertEqual(out["delivered"], ["First held.", "Second held.", "Third held.", "Fourth held."])


    def test_a_report_that_asks_and_a_mouse_on_its_way(self):
        out = self.play(OWN)
        self.assertEqual((out["report held"], out["report heard"]), ([[], False], [["Claude asks which one you want."], False]))
        self.assertEqual([out[k] for k in ("on the way to the button", "on the way back", "later")], [0, 0, 1])       # its work goes on meanwhile

    def test_from_the_video_to_the_click(self):
        out = self.play(PLAY)
        self.assertEqual(out["no video"], [["Plain."], [False, 0]])
        self.assertEqual(out["during"], [["Plain."], [True, 2]])
        self.assertIn('["First held."]', out["told"])               # the model knows what they have not heard
        self.assertEqual(out["paused"], [["Plain."], [True, 2]])
        self.assertEqual(out["asked while paused"], [["Plain.", "Answered."], [True, 2]])
        self.assertEqual(out["clicked"], [["Plain.", "Answered.", "First held.", "Second held."], [False, 0]])      # two clicks, said once
        self.assertEqual(out["question"], [[], [True, 1]])
        self.assertIn("before your question could be heard", out["asked yes"])
        self.assertEqual(out["yes unheard"], [[], [False, 0]])
        self.assertEqual(out["yes heard"], [["Really send it?", "Sent."], [False, 0]])
        for before, after, said in out["dropped"]:
            self.assertEqual((before, after, said), ([True, 1], [False, 0], []))


if __name__ == "__main__":
    unittest.main()
