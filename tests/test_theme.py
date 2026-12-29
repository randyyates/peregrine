"""The window's light and dark theme: that all of it can be read in both, that it follows the system, and what changes it."""
import json, os, subprocess, sys, tempfile, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import app as program, gui, keys
from peregrine.voice import theme
from tests.test_silence import RUN, SETUP

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
ROWS = [{"n": n, "name": f"The {state} task", "state": state, "says": f"what it says when {state}"} for n, state in enumerate(gui.TaskList.COLORS, 1)]


def fill(w):
    """A window with something of everything in it."""
    w.said("What the user said")
    for state, text in (("say", "An answer"), ("confirm", "Shall I send it?"), ("acting", "Opening Safari"), ("listening", "Listening")):
        w.change(state, text)
    w.chat.divide("Monday 28 December")
    w.tasks.setVisible(True)
    w.tasks.show_tasks(ROWS, "Paused")
    w.scheduled([("a", "Every day at 8: the news")])
    w.set_option("model", "chatgpt:x")
    w.account({"plan": "user@example.com"})             # with a link
    w.recognition.update_device({"state": "ready", "device": "cpu", "model": "small", "precision": "int8", "can_retry": True})
    w.lesson("Read this aloud", False)


def window():
    nothing = lambda *_: None
    return gui.Window(program.COLORS, nothing, nothing, nothing, nothing, dict(keys.DEFAULTS), nothing)


def seen(widget, within):
    """The contrast between a widget's background and what stands out most from it, as it is drawn."""
    at = widget.mapTo(within, QtCore.QPoint(0, 0))
    picture = within.grab(QtCore.QRect(at, widget.size())).toImage()
    colors = {}
    for x in range(picture.width()):
        for y in range(picture.height()):
            c = picture.pixel(x, y)
            colors[c] = colors.get(c, 0) + 1
    back = QtGui.QColor(max(colors, key=colors.get))
    return max(gui.contrast(QtGui.QColor(c), back) for c in colors)


wait = QtTest.QTest.qWait


def unreadable(theme):
    """[theme, text, contrast] of all in the window that is hard to read. It is made in one theme and turned into the other and
    back while it shows: nothing may stay behind."""
    theme.choose("dark")
    w, out = window(), []
    fill(w)
    w.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
    w.resize(560, 2600)
    w.show()
    kinds = QtWidgets.QLabel, QtWidgets.QAbstractButton, QtWidgets.QComboBox, QtWidgets.QAbstractSpinBox, QtWidgets.QLineEdit
    for name in ("light", "dark", "system"):
        theme.choose(name)
        count = 0
        for page in (0, 1):
            w.pages.setCurrentIndex(page)
            wait(100)
            for widget in w.findChildren(QtWidgets.QWidget):
                if not isinstance(widget, kinds) or not widget.isVisible() or not widget.isEnabled() or widget.visibleRegion().boundingRect() != widget.rect():
                    continue
                text = getattr(widget, "text", widget.accessibleName)() or getattr(widget, "placeholderText", str)()
                if not text or isinstance(widget, QtWidgets.QAbstractButton) and not text.isascii() and len(text) < 2:
                    continue                            # the logo; and the arrows, too thin to measure: their colour is that of the buttons
                drawn = app.platformName() == "cocoa" and type(widget) is QtWidgets.QPushButton and not widget.styleSheet()     # by macOS: 4.3
                if (found := seen(widget, w)) < (3 if text in ("●", "✓") else 4 if drawn else 4.5):
                    out.append([name, text, round(found, 1)])
                count += 1
        if count < 40:
            out.append([name, "too little was looked at", count])
    w.close()
    return out


class ThemeTest(unittest.TestCase):
    def setUp(self):
        self.theme = gui.Theme(app)
        self.addCleanup(app.setPalette, QtGui.QPalette())
        self.addCleanup(self.theme.choose, "system")

    def test_everything_can_be_read_in_both(self):
        self.assertEqual(unreadable(self.theme), [])

    @unittest.skipUnless(sys.platform == "darwin", "needs a Mac")
    def test_everything_can_be_read_in_both_as_macos_draws_it(self):
        self.assertEqual(self.on_macos("out = t.unreadable(theme)"), [])

    def on_macos(self, code):
        """What the code leaves in `out`, run in a program of its own that macOS draws. Nothing is seen on the screen."""
        code = "import json\nfrom tests import test_theme as t\nt.app.setQuitOnLastWindowClosed(False)\ntheme = t.gui.Theme(t.app)\n" + code
        run = subprocess.run([sys.executable, "-c", code + "\nprint('RESULT', json.dumps(out), flush=True)"], capture_output=True, text=True, timeout=90,
                             env={**os.environ, "QT_QPA_PLATFORM": "cocoa", "PEREGRINE_BACKEND": "fake"})
        line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT ")), None)
        if line is None and "could not connect to display" in run.stderr:
            self.skipTest("nobody is logged in at the screen")
        self.assertTrue(line, run.stderr[-3000:])
        return json.loads(line[7:])

    def test_the_colours_of_both(self):
        P = QtGui.QPalette
        for name in ("light", "dark"):
            self.theme.choose(name)
            p = app.palette()
            self.assertEqual(gui.dark(), name == "dark")
            for on in (P.Window, P.Base, P.Button):
                for ink in (*map(p.color, (P.WindowText, P.Text, P.ButtonText, P.Link)), QtGui.QColor(gui.faint())):
                    self.assertGreaterEqual(gui.contrast(ink, p.color(on)), 4.5, (name, ink.name(), on))
            for color in program.COLORS.values():       # the dots
                self.assertGreaterEqual(gui.contrast(QtGui.QColor(gui.clear(color, p.color(P.Window))), p.color(P.Window)), 3)
        for on in ("#ececec", "#323232", "#ffffff", "#171717"):         # the backgrounds of macOS
            for color in {*program.COLORS.values(), *gui.TaskList.COLORS.values()}:
                self.assertGreaterEqual(gui.contrast(QtGui.QColor(gui.clear(color, QtGui.QColor(on))), QtGui.QColor(on)), 3.5, (color, on))
        self.theme.choose("system")
        self.assertFalse(gui.dark())
        self.theme.choose("nonsense")                   # from a settings file edited by hand
        self.assertFalse(gui.dark())

    def test_subtitles_look_the_same_in_both(self):
        """They lie over any window: light words on a dark strip."""
        looks = []
        for name in ("light", "dark"):
            self.theme.choose(name)
            s = gui.Subtitles(app)
            s.change("The ninth of March.", 1.0)
            self.assertGreaterEqual(seen(s, s), 7)
            looks.append(s.grab().toImage())
            s.hide()
        self.assertEqual(*looks)

    def test_the_choice_in_the_window(self):
        changed, nothing = [], lambda *_: None
        w = gui.Window(program.COLORS, nothing, nothing, nothing, changed.append, {**keys.DEFAULTS, "theme": "light"}, nothing)
        self.assertEqual((keys.DEFAULTS["theme"], w.theme.currentData()), ("system", "light"))
        self.assertEqual([w.theme.itemData(i) for i in range(w.theme.count())], ["system", "light", "dark"])
        w.theme.activated.emit(2)
        self.assertEqual(changed, ["theme=dark"])
        w.set_option("theme", "system")
        self.assertEqual((w.theme.currentData(), changed), ("system", ["theme=dark"]))

    @unittest.skipUnless(sys.platform == "darwin", "needs a Mac")
    def test_it_changes_with_macos(self):
        """In a program of its own whose appearance changes, as it does when the user switches: their Mac stays as it is."""
        light, dark, again, chosen = self.on_macos(r"""
import AppKit
w, out = t.window(), []
t.fill(w)
w.setAttribute(t.QtCore.Qt.WA_DontShowOnScreen)
w.show()
def look():
    t.wait(200)
    image = w.grab().toImage()
    dot = w.tasks.dots[0].palette().color(t.QtGui.QPalette.WindowText).name()
    out.append(['dark' if t.gui.dark() else 'light', image.pixelColor(image.width() // 2, 4).lightness() < 128, dot, w.status.text()[:27],
                w.tasks.why.palette().color(t.QtGui.QPalette.WindowText).name()])
def macos(name):
    AppKit.NSApp.setAppearance_(AppKit.NSAppearance.appearanceNamed_(name))
    look()
macos("NSAppearanceNameAqua"); macos("NSAppearanceNameDarkAqua"); macos("NSAppearanceNameAqua")
theme.choose("dark"); look()
""")
        self.assertEqual((light[:2], dark[:2], chosen[:2]), (["light", False], ["dark", True], ["dark", True]))
        self.assertEqual((again, chosen), (light, dark))
        self.assertTrue(all(a != b for a, b in zip(light, dark)), (light, dark))        # the dots and the grey words too


class WordsTest(unittest.TestCase):
    def test_what_changes_it(self):
        for to, texts in {
                "dark": ("Switch your theme to dark.", "Hey Peregrine, make your window dark, please", "use your dark theme", "Can you turn on your dark mode?",
                         "set your window to the dark theme"),
                "light": ("Make your window light again.", "Go back to your light theme", "change your appearance to light"),
                "system": ("Make your window follow the system.", "let your theme match my Mac", "set your theme to follow the system's appearance")}.items():
            for text in texts:
                self.assertEqual(theme(text), to, text)

    def test_what_does_not(self):
        """What may be about the computer or an app is left to the model."""
        for text in ("", "Turn on dark mode", "Switch to the dark theme", "Make the window dark", "Is your window dark?", "turn on the light",
                     "make your window smaller", "don't make your window dark"):
            self.assertIsNone(theme(text), text)

    def test_the_setting(self):
        self.assertEqual(program.parse_setting("theme=dark"), ("theme", "dark"))
        with self.assertRaisesRegex(ValueError, "one of: system, light, dark"):
            program.parse_setting("theme=blue")


PLAY = r"""
def play():
    until(lambda: "hear" in box and "on" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    from PySide6 import QtWidgets
    w = box["window"]
    look = lambda: (time.sleep(0.4), ['dark' if gui.dark() else 'light', w.theme.currentData(), keys.settings()["theme"]])[1]
    said = lambda: [o["say"] for o in spoken if "say" in o]
    out = {"first": look()}
    if out["first"][2] == "system":
        box["on"]["Set"]("theme=dark")
        out["set"] = look()
        box["d"].shortcut()
        until(lambda: ("listening", "Listening") in statuses or box.get("open"))
        box["hear"]({"ev": "ready"})
        say("What is the date today?")
        until(said)
        box["voice"]._event(dict(ev="start", text="The ninth of March.", secs=60, marks=[[0, 0], [0.1, 4], [50, 10], [55, 13]]))
        time.sleep(0.5)
        say("Make your window light.")
        out["by voice"], out["said"] = look(), said()
        box["voice"]._event({"ev": "done", "n": box["voice"].n})
        time.sleep(1)
        say("Make your window follow the system.")
        out["followed"] = look()
        box["on"]["Set"]("theme=dark")
        look()
        out["asked the model"] = len(model.asked)
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)


model.replies[:] = [['say "The ninth of March."']]

"""


class AppTest(unittest.TestCase):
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
        self.assertEqual((out["first"], out["set"]), (["light", "system", "system"], ["dark"] * 3))
        self.assertEqual(out["by voice"], ["light"] * 3)
        self.assertEqual(out["said"], ["The ninth of March.", "My window is light now.", "ninth of March."])     # nothing of the answer is lost
        self.assertEqual(out["followed"], ["light", "system", "system"])
        self.assertEqual(out["asked the model"], 1)
        self.assertEqual(again["first"], ["dark"] * 3)                  # after a restart


if __name__ == "__main__":
    unittest.main()
