"""On a Mac, Peregrine is in the menu bar and never in the Dock, and its window still comes to the front and takes the keyboard."""
import json, os, plistlib, subprocess, sys, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCK, MENU_BAR, NOTHING = 0, 1, 2           # NSApplicationActivationPolicy

START = r'''
import json, os, sys
import AppKit
from PySide6 import QtCore, QtWidgets
from peregrine import gui, keys
from peregrine.app import COLORS
from peregrine.backends.mac import desktop, windows
if "dock" in sys.argv:                      # as an app whose Info.plist says nothing, such as the one of 0.27, is started
    AppKit.NSApplication.sharedApplication().setActivationPolicy_(0)
seen, policy = [], lambda: seen.append(AppKit.NSApp.activationPolicy())
class Made(QtWidgets.QApplication):
    def __init__(self, *a):
        super().__init__(*a)
        policy()
with_qt, QtWidgets.QApplication = QtWidgets.QApplication, Made
app = desktop.application()
QtWidgets.QApplication = with_qt
policy()
real = gui.backends.load
gui.backends.load = lambda part, *a: desktop if part == "desktop" else real(part, *a)
nothing = lambda *_: None
w = gui.Window(COLORS, nothing, nothing, nothing, nothing, dict(keys.DEFAULTS), nothing)
w.setWindowOpacity(0)
def wait(ms):
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(ms, loop.quit)
    loop.exec()
'''
POLICY = START + r'''
wait(100)
policy()
if "dock" in sys.argv:
    AppKit.NSApp.setActivationPolicy_(0)    # whatever may have put it there
w.bring_up()
wait(100)
policy()
print(json.dumps([seen, "QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM" in os.environ]))
'''
FRONT = START + r'''
def key(letter):                            # to this program only, as macOS hands it a key
    make = AppKit.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_
    for kind in (AppKit.NSEventTypeKeyDown, AppKit.NSEventTypeKeyUp):
        window = AppKit.NSApp.keyWindow()
        AppKit.NSApp.postEvent_atStart_(make(kind, (0, 0), 0, 0, window.windowNumber() if window else 0, None, letter, letter, False, 0), False)
    wait(100)
out = []
for letter in "ab":                         # opened, and opened again while it is open behind another app
    w.bring_up()
    wait(500)
    key(letter)
    out.append([AppKit.NSApp.isActive(), AppKit.NSApp.keyWindow() is not None, w.box.text(), AppKit.NSApp.activationPolicy()])
    AppKit.NSApp.hide_(None)
    wait(400)
    out.append(AppKit.NSApp.isActive())
print(json.dumps(out))
'''


def run(code, *args):
    p = subprocess.run([sys.executable, "-c", code, *args], cwd=ROOT, env={**os.environ, "QT_QPA_PLATFORM": "cocoa"},
                       capture_output=True, text=True, timeout=60)
    if p.returncode:
        raise AssertionError(p.stderr)
    return json.loads(p.stdout.splitlines()[-1])


class InfoTest(unittest.TestCase):
    def test_the_app_says_so_itself(self):  # macOS reads it before any of our code runs
        with open(f"{ROOT}/packaging/mac/Info.plist", "rb") as f:
            self.assertIs(plistlib.load(f)["LSUIElement"], True)


@unittest.skipUnless(sys.platform == "darwin", "the Dock")
class DockTest(unittest.TestCase):
    def test_started_as_a_command_it_is_never_there(self):
        self.assertEqual(run(POLICY), [[NOTHING, MENU_BAR, MENU_BAR, MENU_BAR], False])

    def test_started_by_an_app_that_is_there_it_leaves(self):
        self.assertEqual(run(POLICY, "dock"), [[DOCK, MENU_BAR, MENU_BAR, MENU_BAR], False])

    @unittest.skipUnless(os.environ.get("PEREGRINE_FOCUS_TESTS"), "it takes the keyboard away for two seconds: set PEREGRINE_FOCUS_TESTS=1")
    def test_the_window_comes_to_the_front_and_takes_keys(self):
        self.assertEqual(run(FRONT), [[True, True, "a", MENU_BAR], False, [True, True, "ab", MENU_BAR], False])


if __name__ == "__main__":
    unittest.main()
