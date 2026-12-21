import os, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtWidgets
from peregrine import keys
from peregrine.gui import Overlay, Window, screen_for
from tests.test_agent import AgentTest, until

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
COLORS = dict.fromkeys("off listening hearing thinking acting say confirm error idle recording".split(), "#888888")


class ChatTest(unittest.TestCase):
    def setUp(self):
        nothing = lambda *_: None
        self.w = Window(COLORS, nothing, nothing, nothing, nothing, dict(keys.DEFAULTS), nothing)
        self.w.show()
        self.bar = self.w.chat.verticalScrollBar()
        self.settle()

    def tearDown(self):
        self.w.hide()

    def settle(self):
        for _ in range(5):
            app.processEvents()

    def fill(self):
        for i in range(15):
            self.w.said(f"request {i} " + "with many words " * 12)
            self.w.change("say", f"answer {i} " + "with many words " * 12)
            self.settle()
            self.assertEqual(self.bar.value(), self.bar.maximum())
        self.assertGreater(self.bar.maximum(), 500)

    def test_sides_and_names(self):
        self.w.said("What time is it?")
        self.w.change("thinking", "What time is it?")
        self.w.change("say", "Nine.")
        self.settle()
        self.assertEqual([i.text() for i in self.w.chat.items], ["You", "What time is it?", "Peregrine", "Nine."])
        _, mine, _, its = self.w.chat.items
        middle = self.w.chat.viewport().width() / 2
        self.assertGreater(mine.geometry().center().x(), middle)
        self.assertLess(its.geometry().center().x(), middle)

    def test_instant_result_does_not_repeat_the_request(self):
        self.w.said("Scroll down.")
        self.w.change("idle", "Scroll down.  ·  12 ms")
        self.assertEqual(self.w.chat.items[-1].text(), "Done  ·  12 ms")

    def test_follows_new_messages_and_resizing(self):
        self.fill()
        for size in ((700, 400), (400, 700), (460, 520)):
            self.w.resize(*size)
            self.settle()
            self.assertEqual(self.bar.value(), self.bar.maximum())

    def test_messages_while_minimized_or_hidden(self):
        for away in (self.w.showMinimized, self.w.hide):
            self.fill()
            away()
            self.w.change("say", "words " * 200)
            self.w.showNormal()
            self.settle()
            self.assertEqual(self.bar.value(), self.bar.maximum())

    def test_reading_further_up(self):
        self.fill()
        self.bar.setValue(50)
        self.w.change("acting", "click 1 2")
        self.settle()
        self.assertEqual(self.bar.value(), 50)
        self.w.change("say", "Finished.")
        self.settle()
        self.assertEqual(self.bar.value(), self.bar.maximum())

    def test_earlier_conversation_is_restored_and_cleared(self):
        self.w.restore([(1e9, "said", "hello"), (1e9, "say", "Good evening."), (1.1e9, "said", "thanks")])
        self.w.said("new")
        texts = [i.text() for i in self.w.chat.items]
        self.assertEqual([t for t in texts if t in ("hello", "Good evening.", "thanks", "new")], ["hello", "Good evening.", "thanks", "new"])
        self.assertEqual(texts[-3:], ["Peregrine restarted", "You", "new"])
        self.w.chat.clear()
        self.w.said("again")
        self.assertEqual([i.text() for i in self.w.chat.items], ["You", "again"])

    def test_what_it_keeps_an_eye_on(self):
        stopped, self.w.stop_watching = [], lambda name: stopped.append(name)
        for labels in (["Claude in garden", "Nova Control"], ["Nova Control"]):
            self.w.watching(labels)
            self.settle()
            self.assertEqual(self.w.watches.count(), len(labels))
        self.w.watches.itemAt(0).widget().findChild(QtWidgets.QPushButton).click()
        self.assertEqual(stopped, ["Nova Control"])
        self.w.watching([])
        self.assertEqual(self.w.watches.count(), 0)

    def test_old_messages_are_dropped(self):
        for i in range(400):
            self.w.said(str(i))
            self.w.change("say", str(i))
        self.assertEqual(len(self.w.chat.items), self.w.chat.KEEP)


class SaidTest(unittest.TestCase):
    def test_the_user_is_shown_once_and_first(self):
        made = AgentTest()
        a, _, _ = made.make(['say "Hello"', "done"])
        a.maybe("say hello to me please")
        until(lambda: a.job)
        a.final("say hello to me please")
        until(lambda: ("say", "Hello") in made.shown)
        self.assertEqual([s for s in made.shown if s[0] in ("said", "say")],
                         [("said", "say hello to me please"), ("say", "Hello")])


class ScheduleRowsTest(unittest.TestCase):
    def test_tasks_can_be_cancelled_from_the_window(self):
        nothing, cancelled = (lambda *_: None), []
        w = Window(COLORS, nothing, nothing, nothing, nothing, dict(keys.DEFAULTS), nothing, nothing, cancelled.append)
        w.scheduled([("a1", "At 18:30: check the oven"), ("b2", "Running now: back up the photos")])
        rows = [w.schedules.itemAt(i).widget() for i in range(w.schedules.count())]
        self.assertEqual([r.findChild(QtWidgets.QLabel).text() for r in rows], ["At 18:30: check the oven", "Running now: back up the photos"])
        self.assertIsNone(rows[1].findChild(QtWidgets.QPushButton))      # a run cannot be cancelled from here
        rows[0].findChild(QtWidgets.QPushButton).click()
        self.assertEqual(cancelled, ["a1"])
        w.scheduled([])
        self.assertEqual(w.schedules.count(), 0)
        self.assertTrue(w.options["lock"].isChecked())


class WaitSettingTest(unittest.TestCase):
    def test_the_wait_can_be_changed_in_the_window(self):
        nothing, changed = (lambda *_: None), []
        w = Window(COLORS, nothing, nothing, nothing, changed.append, dict(keys.DEFAULTS, wait=1500), nothing)
        self.assertEqual((w.wait.value(), w.wait.suffix()), (1500, " ms"))
        w.wait.setValue(700)
        self.assertEqual(changed, ["wait=700"])
        w.set_option("wait", 900)                   # changed with peregrine --set: shown, not saved again
        self.assertEqual((w.wait.value(), changed), (900, ["wait=700"]))
        self.assertEqual((w.wait.minimum(), w.wait.maximum()), (300, 3000))


class OverlayTest(unittest.TestCase):
    PLACE = {"origin": (0, 0), "size": (2560, 1440), "frame": (1536, 864)}

    def test_the_marks_go_on_the_monitor_the_screenshots_come_from(self):
        two = [(0, 0, 2560, 1440), (2560, 0, 2560, 1440)]
        self.assertEqual(screen_for(two, (2560, 0), (2560, 1440)), 1)
        self.assertEqual(screen_for(two, (0, 0), (2560, 1440)), 0)
        self.assertEqual(screen_for([(0, 0, 3840, 2160), (3840, 0, 3840, 2160)], (2560, 0), (2560, 1440)), 1)   # scaled 1.5
        self.assertIsNone(screen_for(two, (9999, 0), (2560, 1440)))

    def test_marks_show_fade_and_clear(self):
        o = Overlay(app)
        o.LIFE, o.FADE = 0.6, 0.2
        o.apply({"kind": "circle", "numbers": [768, 432, 30], "label": "Save", **self.PLACE})
        o.apply({"kind": "arrow", "numbers": [0, 0, 768, 432], "label": "", **self.PLACE})
        o.apply({"kind": "highlight", "numbers": [10, 10, 100, 50], "label": "Menu", **self.PLACE})
        o.apply({"kind": "label", "numbers": [1536, 864], "label": "corner", **self.PLACE})
        for kind, numbers in (("rect", [5, 5, 50, 50]), ("spotlight", [100, 100, 200, 100]), ("line", [0, 800, 400, 800]),
                              ("path", [10, 10, 60, 90, 120, 20, 200, 80]), ("cross", [300, 300, 20]), ("check", [400, 300, 20]),
                              ("number", [500, 300, 12]), ("ping", [600, 300])):
            for brush in ("solid", "dashed", "dotted", "marker", "glow"):
                o.apply({"kind": kind, "numbers": numbers, "label": brush, "style": {"ink": "red", "brush": brush, "width": "thick"},
                         **self.PLACE})
        self.assertTrue(o.isVisible())
        self.assertTrue(o.testAttribute(QtCore.Qt.WA_TransparentForMouseEvents) or
                        o.windowFlags() & QtCore.Qt.WindowTransparentForInput)
        circle = o.marks[0]["shape"]
        self.assertAlmostEqual(circle[0], o.width() / 2, delta=2)        # the screenshot's middle is the screen's
        picture = o.grab()                                               # every kind paints, label included
        self.assertFalse(picture.isNull())
        until_qt(lambda: not o.isVisible(), 3)                            # faded away by itself
        self.assertEqual(o.marks, [])
        o.LIFE = 60
        o.apply({"kind": "circle", "numbers": [10, 10, 5], "label": "", **self.PLACE})
        o.apply({"kind": "clear"})
        until_qt(lambda: not o.isVisible(), 2)


def until_qt(check, seconds):
    import time
    end = time.monotonic() + seconds
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        app.processEvents()
        time.sleep(0.01)


if __name__ == "__main__":
    unittest.main()
