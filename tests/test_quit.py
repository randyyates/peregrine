"""Quit in the menu of the icon, and the window's own close button."""
import json, os, subprocess, sys, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtWidgets
from peregrine import gui, keys
from peregrine.app import COLORS

nothing = lambda *_: None
TRIES = 3


def window():
    w = gui.Window(COLORS, nothing, nothing, nothing, nothing, dict(keys.DEFAULTS), nothing)
    w.setWindowOpacity(0)                   # where this runs on a real screen, nobody has to see it
    return w


def quits(click, pill):
    """How often Quit had to be chosen, each time from a menu opened with that button of the mouse, and whether the window was open."""
    app, w, open_ = QtWidgets.QApplication.instance(), window(), []
    tray = gui.Tray(w, nothing, app.quit, COLORS)
    other = QtWidgets.QWidget(None, QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint)     # such as the pill
    other.setWindowOpacity(0)
    other.setVisible(pill)
    reason = QtWidgets.QSystemTrayIcon.ActivationReason

    def choose():
        if len(open_) == TRIES:
            return app.exit(1)
        tray.activated.emit(reason.Trigger if click == "left" else reason.Context)      # on a Mac, the menu opens with both
        open_.append(w.isVisible())
        next(x for x in tray.menu.actions() if x.text() == "Quit").trigger()
    timer = QtCore.QTimer()
    timer.timeout.connect(choose)
    timer.start(100)
    code = app.exec()
    timer.stop()
    for part in (tray, other, w):
        part.hide()
    return [code, open_]


def close_button():
    """Whether the window is still there after a click on its close button, and after it was opened again."""
    import objc
    w, there = window(), []
    for _ in range(2):
        w.bring_up()
        QtWidgets.QApplication.processEvents()
        there.append(w.isVisible())
        objc.objc_object(c_void_p=int(w.winId())).window().performClose_(None)
        QtWidgets.QApplication.processEvents()
        there.append(w.isVisible())
    return there


def every():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    out = {f"{click} {pill}": quits(click, pill) for click in ("left", "right") for pill in (False, True)}
    if app.platformName() == "cocoa":
        out["button"] = close_button()
    return out


class QuitTest(unittest.TestCase):
    def check(self, platform):
        p = subprocess.run([sys.executable, "-m", "tests.test_quit"], env={**os.environ, "QT_QPA_PLATFORM": platform},
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        found = json.loads(p.stdout.splitlines()[-1])
        button = found.pop("button", None)
        for pill in (False, True):          # with another window of ours open, one that refuses to close stopped Qt from quitting
            self.assertEqual(found.pop(f"left {pill}"), [0, [True]], pill)
            self.assertEqual(found.pop(f"right {pill}"), [0, [False]], pill)
        self.assertEqual(found, {})
        return button

    def test_the_first_time_however_the_menu_was_opened(self):
        self.check("offscreen")

    @unittest.skipUnless(sys.platform == "darwin", "macOS's own windows")
    def test_the_first_time_on_a_mac(self):
        self.assertEqual(self.check("cocoa"), [True, False, True, False])       # its close button only hides the window


if __name__ == "__main__":
    print(json.dumps(every()))
