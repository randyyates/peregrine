"""What the model is shown of the screen: sizes within its limits, the times of a recording, monitors by name."""
import os, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from peregrine import sight

SCREENS = [("DP-2", 0, 0, 2560, 1440), ("DP-3", 2560, 0, 2560, 1440)]


class SightTest(unittest.TestCase):
    def test_sizes_are_the_ones_claude_takes_as_they_are(self):
        """The examples of Anthropic's vision guide, and this desktop."""
        self.assertEqual(sight.fit(1920, 1080, *sight.STANDARD), (1456, 818))          # 1456x819, made even
        self.assertEqual(sight.fit(1075, 1520, *sight.STANDARD), (924, 1306))
        self.assertEqual(sight.fit(1920, 1080, *sight.HIGH), (1920, 1080))
        self.assertEqual(sight.fit(2560, 1440, *sight.HIGH), (2560, 1440))              # one monitor at its real size
        self.assertEqual(sight.fit(5120, 1440, *sight.HIGH), (2576, 724))               # both: half their size
        self.assertEqual(sight.fit(2560, 1440, *sight.OTHER), (1536, 864))              # as always for other models
        for w, h in ((2560, 1440), (5120, 1440), (777, 3333)):
            a, b = sight.fit(w, h, *sight.HIGH)
            self.assertLessEqual(sight.tokens(a, b), sight.HIGH[1])

    def test_a_small_area_is_enlarged_but_a_monitor_never(self):
        self.assertEqual(sight.frame((0, 0, 300, 100), sight.HIGH, area=True), (600, 200))
        self.assertEqual(sight.frame((0, 0, 300, 100), sight.HIGH), (300, 100))
        self.assertEqual(sight.frame((0, 0, 2000, 400), sight.HIGH, area=True), (2000, 400))

    def test_which_models_take_large_pictures(self):
        for model in ("claude:sonnet", "claude:opus", "claude:claude-opus-4-7", "claude:claude-sonnet-5-5", "anthropic:claude-fable-5-2"):
            self.assertEqual(sight.limits(model), sight.HIGH, model)
        for model in ("claude:claude-haiku-4-5", "claude:claude-3-5-sonnet-20241022", "anthropic:claude-sonnet-4-6"):
            self.assertEqual(sight.limits(model), sight.STANDARD, model)
        self.assertEqual(sight.limits("openai:gpt-5"), sight.OTHER)

    def test_recordings_are_ten_pictures_a_second_and_thirty_at_most(self):
        one = sight.times(1)
        self.assertEqual(len(one), 12)                  # ten, and two straight after the middle one, for flicker
        self.assertEqual(one[:5], [0.0, 0.1, 0.2, 0.3, 0.4])
        self.assertEqual(len(sight.times(3)), 30)
        long = sight.times(10)
        self.assertEqual((len(long), long, sorted(long)), (30, long, long))
        self.assertLess(long[-1], 10)

    def test_monitors_by_words(self):
        self.assertEqual(sight.pick("left", SCREENS)[0], "DP-2")
        self.assertEqual(sight.pick("the right monitor", SCREENS)[0], "DP-3")
        self.assertEqual(sight.pick("dp-3", SCREENS)[0], "DP-3")
        self.assertEqual(sight.pick("2", SCREENS)[0], "DP-3")
        self.assertIsNone(sight.pick("middle", SCREENS))
        self.assertEqual(sight.monitor_of((2700, 100, 1200, 800), SCREENS)[0], "DP-3")
        self.assertEqual(sight.monitor_of((2400, 0, 1000, 100), SCREENS)[0], "DP-3")     # most of it
        self.assertIsNone(sight.monitor_of((9000, 0, 10, 10), SCREENS))

    def test_the_view_in_words(self):
        self.assertEqual(sight.describe((0, 0, 2560, 1440), SCREENS), "the left monitor DP-2")
        self.assertEqual(sight.describe(None, SCREENS), "the whole desktop")
        self.assertEqual(sight.describe((10, 20, 300, 100), SCREENS), "part of the desktop, 300x100 at 10 20")

    def test_a_change_is_more_than_a_blinking_cursor(self):
        from PySide6 import QtCore, QtGui

        def picture(paint=None):
            image = QtGui.QImage(160, 90, QtGui.QImage.Format_RGB32)
            image.fill(QtGui.QColor("white"))
            if paint:
                p = QtGui.QPainter(image)
                p.fillRect(*paint, QtGui.QColor("black"))
                p.end()
            out = QtCore.QBuffer()
            out.open(QtCore.QIODevice.WriteOnly)
            image.save(out, "PNG")
            return out.data().data()
        blank = picture()
        self.assertFalse(sight.changed(blank, picture()))
        self.assertFalse(sight.changed(blank, picture((10, 10, 1, 2))))           # a cursor
        self.assertTrue(sight.changed(blank, picture((10, 10, 40, 20))))          # a dialog
        self.assertTrue(sight.changed(None, blank))


if __name__ == "__main__":
    unittest.main()
