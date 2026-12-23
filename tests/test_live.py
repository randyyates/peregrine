"""This system's own backend, on the real desktop. It shares the screen, types into a window of its own, opens an
app and shows a notification, so it runs only when asked:

    PEREGRINE_LIVE=1 python3 -m unittest tests.test_live

Quit Peregrine first: only one may run. PEREGRINE_LIVE_APP names the app it opens (otherwise that test is skipped)."""
import os, subprocess, sys, time, unittest
from concurrent.futures import ThreadPoolExecutor
from peregrine import backends, sight
from peregrine.backends import contract
from tests.test_contract import LinkChecks


@unittest.skipUnless(os.environ.get("PEREGRINE_LIVE"), "uses the real desktop: set PEREGRINE_LIVE=1, with Peregrine not running")
class LiveTest(LinkChecks, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.desk = backends.load("desktop", backends.detect())
        cls.app = cls.desk.application()
        cls.desk.start()
        cls.heard = []
        make = lambda name: lambda *args: cls.heard.append((name, *args))
        cls.desktop = cls.desk.Desktop({m: make(m) for m in (*contract.LINK_METHODS, "takeover")})
        cls.desktop.connect()

    @classmethod
    def tearDownClass(cls):
        cls.desktop.close()

    def spin(self, seconds, until=lambda: False):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not until():
            self.app.processEvents()
            time.sleep(0.01)
        return until()

    def drive(self, verb, *args):
        """Input from another thread, as the agent sends it, while our own window keeps responding: some text is
        pasted, and the clipboard is put back soon after."""
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.desktop.run, verb, list(args), lambda: False)
            self.assertTrue(self.spin(5, job.done))
            job.result()                    # raises what run() raised

    def test_a_picture_of_the_size_it_says(self):
        from PySide6 import QtGui
        image = QtGui.QImage.fromData(self.desktop.jpeg)
        self.assertEqual((image.width(), image.height()), tuple(self.desktop.frame_size))
        self.assertLessEqual(max(self.desktop.frame_size), 1536)
        place = self.desktop.place()
        self.assertEqual((sorted(place), tuple(place["frame"])), (["frame", "origin", "size", "stream"], tuple(self.desktop.frame_size)))

    def test_a_view_of_part_of_the_screen_at_full_size(self):
        from PySide6 import QtGui
        (x, y), (w, h) = self.desktop.place()["stream"]
        part = (x, y, min(w, 1200), min(h, 600))
        try:
            self.desktop.view(part, part[2:])
        except ValueError as e:
            self.skipTest(str(e))           # a system that shows only all of it
        self.addCleanup(self.desktop.view, None, sight.fit(w, h, sight.OTHER[0]))
        image = QtGui.QImage.fromData(self.desktop.jpeg)
        self.assertEqual((image.width(), image.height()), part[2:])
        self.assertEqual(self.desktop.place()["origin"], (x, y))
        self.assertIsNotNone(self.desktop.glimpse((0, 0, 100, 100)))

    def test_it_is_connected_until_closed(self):
        self.assertTrue(self.desktop.connected)

    def test_settling_never_takes_long(self):
        start = time.monotonic()
        self.desktop.settle(lambda: False)
        self.assertLess(time.monotonic() - start, 1.5)

    def test_a_short_recording(self):
        clip = self.desktop.watch(1, None, lambda: False)
        self.assertEqual(len(clip), len(sight.times(1)))
        self.assertTrue(clip[0][1])

    def test_typing_into_a_window_of_our_own(self):
        from PySide6 import QtWidgets
        field = QtWidgets.QLineEdit()
        field.setWindowTitle("Peregrine live test")
        field.show()
        field.raise_()
        field.activateWindow()
        self.addCleanup(field.close)
        if not self.spin(3, field.isActiveWindow):
            self.skipTest("the test's own window did not get the focus")
        for text in ("Peregrine types", "wörld ✓"):
            field.clear()
            self.drive("type", text)
            self.spin(2, lambda: field.text() == text)
            self.assertEqual(field.text(), text)
        self.drive("press", "ctrl+a" if backends.detect() != "mac" else "meta+a")
        self.drive("press", "backspace")
        self.assertTrue(self.spin(2, lambda: field.text() == ""))

    def test_a_slow_window_gets_the_text_and_the_clipboard_comes_back(self):
        """Where accents are pasted: a window that is busy when ctrl+v comes must not get the old clipboard."""
        paster = getattr(self.desktop, "paster", None)
        if not paster:
            self.skipTest("this system types accents without the clipboard")
        from PySide6 import QtWidgets
        field = QtWidgets.QLineEdit()
        field.setWindowTitle("Peregrine live test")
        field.show()
        field.raise_()
        field.activateWindow()
        self.addCleanup(field.close)
        if not self.spin(3, field.isActiveWindow):
            self.skipTest("the test's own window did not get the focus")
        before = paster.get()
        self.desktop.run("type", ["wörld ✓"], lambda: False)    # on the window's own thread: it is busy meanwhile
        time.sleep(0.3)
        self.spin(1, lambda: field.text() == "wörld ✓")
        self.assertEqual(field.text(), "wörld ✓")
        self.assertTrue(self.spin(4, lambda: paster.get() == before), "the clipboard did not come back")

    def test_opening_an_app_and_finding_its_window(self):
        name = os.environ.get("PEREGRINE_LIVE_APP")
        if not name:
            self.skipTest("set PEREGRINE_LIVE_APP to an app's name")
        self.assertTrue(self.desktop.find_app(name))
        self.assertIsNone(self.desktop.find_app("no such app at all"))
        self.desktop.open(name)
        found = self.spin(15, lambda: self.desktop.window(name))
        self.assertTrue(found)
        title, x, y, w, h = found
        self.assertTrue(isinstance(title, str) and w > 0 and h > 0)

    def test_a_notification(self):
        self.desktop.notify("Peregrine's live test: this is a notification.")

    def test_holding_off_sleep_and_letting_go(self):
        self.desktop.hold("sleep", "the live test")
        self.desktop.hold("sleep", "")

    def test_the_screen_is_not_locked(self):
        self.assertFalse(self.desktop.locked())

    def wait(self, until):
        self.spin(3, until)

    def test_a_second_one_is_refused(self):
        """Another Peregrine is another program: started as one, it must give up, saying why."""
        code = f"from peregrine import backends; backends.load('desktop', {backends.detect()!r}).Desktop({{}})"
        second = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.assertNotEqual(second.returncode, 0)
        self.assertEqual(second.stderr.strip().splitlines()[-1], "RuntimeError: Peregrine is already running")


if __name__ == "__main__":
    unittest.main()
