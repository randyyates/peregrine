"""Pasting on Linux: the text goes in through the clipboard, and what the user had there comes back afterwards."""
import threading, time, unittest
from peregrine.backends.linux.clipboard import Paster
from peregrine.backends.linux.still import Watcher
try:
    from peregrine.backends.linux import desktop
except (ImportError, ValueError):           # not Linux, or without its libraries
    desktop = None


class Board:
    """A clipboard, and an app that handles ctrl+v only after delay seconds."""
    def __init__(self, delay=0.0):
        self.text, self.delay, self.pasted, self.apps = "the user's own", delay, [], []

    def get(self):
        return self.text

    def set(self, text):
        self.text = text

    def press(self):
        app = threading.Timer(self.delay, lambda: self.pasted.append(self.text))
        app.start()
        self.apps.append(app)

    def settle(self):
        for app in self.apps:
            app.join()


class PasterTest(unittest.TestCase):
    def make(self, delay=0.0, after=0.3):
        board = Board(delay)
        paster = Paster(board.get, board.set, after)
        self.addCleanup(paster.finish)
        return board, paster

    def until(self, what):
        end = time.monotonic() + 3
        while time.monotonic() < end and not what():
            time.sleep(0.01)
        self.assertTrue(what())

    def test_a_slow_app_gets_the_text_not_the_old_clipboard(self):
        board, paster = self.make(delay=0.2, after=0.6)
        paster.paste("wörld ✓", board.press)
        board.settle()
        self.assertEqual(board.pasted, ["wörld ✓"])

    def test_the_old_clipboard_comes_back(self):
        board, paster = self.make()
        paster.paste("wörld", board.press)
        self.assertEqual(board.text, "wörld")
        self.until(lambda: board.text == "the user's own")

    def test_something_newly_copied_is_kept(self):
        board, paster = self.make()
        paster.paste("wörld", board.press)
        board.text = "copied just now"
        time.sleep(0.5)
        self.assertEqual(board.text, "copied just now")

    def test_a_second_paste_keeps_what_the_user_had(self):
        board, paster = self.make()
        paster.paste("één", board.press)
        paster.paste("twëe", board.press)
        self.assertEqual(board.text, "twëe")
        self.until(lambda: board.text == "the user's own")

    def test_a_copy_between_two_pastes_is_what_comes_back(self):
        board, paster = self.make()
        paster.paste("één", board.press)
        board.text = "copied in between"
        paster.paste("twëe", board.press)
        self.until(lambda: board.text == "copied in between")

    def test_a_timer_that_went_off_during_the_next_paste_does_nothing(self):
        board, paster = self.make(after=0.1)
        paster.paste("één", board.press)
        with paster.lock:
            time.sleep(0.3)                 # the first paste's timer goes off now, and waits for its turn
            paster.after = 60
            paster.paste("twëe", board.press)
        time.sleep(0.2)
        self.assertEqual(board.text, "twëe")

    def test_finish_puts_it_back_at_once(self):
        """Before the user's own paste, and when Peregrine quits."""
        board, paster = self.make(after=60)
        paster.paste("wörld", board.press)
        paster.finish()
        self.assertEqual(board.text, "the user's own")
        board.text = "later"
        paster.finish()
        self.assertEqual(board.text, "later")

    def test_it_comes_back_even_if_the_keys_failed(self):
        board, paster = self.make()
        def fail():
            raise RuntimeError("no keyboard")
        with self.assertRaises(RuntimeError):
            paster.paste("wörld", fail)
        self.until(lambda: board.text == "the user's own")

    def test_a_clipboard_that_fails_later_is_no_crash(self):
        board, paster = self.make(after=60)
        paster.paste("wörld", board.press)
        def gone():
            raise OSError("klipper is gone")
        paster.get = gone
        paster.finish()                     # says so in the log


@unittest.skipUnless(desktop, "needs PyGObject and GStreamer")
class DesktopTest(unittest.TestCase):
    """The real Desktop's typing and pressing, with a stand-in for Klipper and the keyboard."""
    def setUp(self):
        self.board = board = Board()
        self.chords = []
        self.desk = desk = desktop.Desktop.__new__(desktop.Desktop)
        desk.paster = Paster(board.get, board.set, 60)
        desk.sink = desk.session = None
        desk.still = Watcher(lambda: None, lambda: None, lambda: ((0, 0), (0, 0)))         # no screen
        desk._chord = lambda codes: self.chords.append((codes, board.text))
        self.addCleanup(desk.paster.finish)

    def test_typing_an_accent_pastes_it(self):
        self.desk.run("type", ["wörld ✓"], lambda: False)
        self.assertEqual(self.chords, [([29, 47], "wörld ✓")])

    def test_the_users_paste_gets_their_own_text(self):
        for spec, codes in (("ctrl+v", [29, 47]), ("ctrl+shift+v", [29, 42, 47]), ("shift+insert", [42, 110])):
            self.chords.clear()
            self.desk.run("type", ["wörld"], lambda: False)
            self.desk.run("press", [spec], lambda: False)
            self.assertEqual(self.chords[-1], (codes, "the user's own"))

    def test_other_keys_leave_it_waiting(self):
        self.desk.run("type", ["wörld"], lambda: False)
        self.desk.run("press", ["return"], lambda: False)
        self.assertEqual(self.board.text, "wörld")

    def test_closing_puts_it_back(self):
        self.desk.run("type", ["wörld"], lambda: False)
        self.desk.close()
        self.assertEqual(self.board.text, "the user's own")


if __name__ == "__main__":
    unittest.main()
