import math, os, tempfile, time, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import actions, board
from peregrine.lessons import Lessons, title
from tests import test_agent
from tests.test_agent import until

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
TWO = [("DP-2", 0, 0, 2560, 1440), ("DP-3", 2560, 0, 2560, 1440)]
BOTH = {"origin": (0, 0), "size": (5120, 1440), "frame": (1536, 432)}
RIGHT = {"origin": (2560, 0), "size": (2560, 1440), "frame": (1536, 864)}


class AreaTest(unittest.TestCase):
    def test_monitors_by_name_side_and_number(self):
        self.assertEqual(board.area("both monitors", TWO, BOTH), ([0, 0, 1536, 432], "both monitors"))
        self.assertEqual(board.area("the right monitor", TWO, BOTH), ([768, 0, 768, 432], "the right monitor"))
        self.assertEqual(board.area("left screen", TWO, BOTH), ([0, 0, 768, 432], "the left monitor"))
        self.assertEqual(board.area("DP-3", TWO, BOTH), ([768, 0, 768, 432], "the right monitor"))
        self.assertEqual(board.area("the second monitor", TWO, BOTH)[1], "the right monitor")
        self.assertEqual(board.area("my main screen", TWO, BOTH)[1], "the left monitor")
        with self.assertRaises(ValueError):
            board.area("the kitchen", TWO, BOTH)

    def test_only_what_is_shared(self):
        self.assertEqual(board.area("the right monitor", TWO, RIGHT), ([0, 0, 1536, 864], "the right monitor"))
        self.assertEqual(board.area("both", TWO, RIGHT)[0], [0, 0, 1536, 864])      # all that can be seen
        with self.assertRaisesRegex(ValueError, "not in what you share"):
            board.area("the left monitor", TWO, RIGHT)

    def test_a_window(self):
        rect, name = board.area("Firefox", TWO, BOTH, ("Firefox", 2560 + 100, 50, 1000, 700))
        self.assertEqual((rect, name), ([798, 15, 300, 210], "the Firefox window"))
        with self.assertRaises(ValueError):
            board.area("Firefox", TWO, RIGHT, ("Firefox", 100, 50, 1000, 700))      # on the monitor not shared


class CurveTest(unittest.TestCase):
    def test_formulas(self):
        self.assertEqual(board.curve("x^2 - 3x + 1")(2), -1)
        self.assertAlmostEqual(board.curve("y = 2sin(x)")(math.pi / 2), 2)
        self.assertEqual(board.curve("(x+1)(x-1)")(3), 8)
        self.assertIsNone(board.curve("1/x")(0))            # a gap, not an error
        self.assertIsNone(board.curve("sqrt(x)")(-1))
        self.assertIsNone(board.curve("9^9^9^x")(9))        # overflows at once instead of running forever

    def test_nothing_else_runs(self):
        for bad in ("__import__('os').system('true')", "x.real", "open('f')", "[x for x in ()]", "lambda: 1", "x if x else 1",
                    "sin(x, 2)", "True", "y"):
            with self.assertRaises(ValueError, msg=bad):
                board.curve(bad)

    def test_samples_ignore_asymptotes(self):
        points, (low, high) = board.samples(board.curve("tan(x)"), -3, 3)
        self.assertLess(high - low, 200)
        self.assertEqual(len(points), 400)


class LessonsTest(unittest.TestCase):
    def test_a_guide_is_written_once_then_read_from_the_vault(self):
        asked = []
        with tempfile.TemporaryDirectory() as tmp:
            write = lambda prompt, text: asked.append(text) or ["# Organic chemistry", "", "## How to teach it", "x" * 300]
            lessons = Lessons(write, where=tmp)
            name, text, new = lessons.guide("organic chemistry")
            self.assertEqual((name, new), ("Organic chemistry", True))
            self.assertTrue(os.path.exists(os.path.join(tmp, "Organic chemistry.md")))
            self.assertIn("## How to teach it", text)
            self.assertNotIn("tags:", text)             # the front matter is for Obsidian only
            with open(os.path.join(tmp, "Organic chemistry.md"), "a") as f:
                f.write("\nAlways start with carbon.\n")       # the user's own edit
            name, text, new = lessons.guide("Organic Chemistry")
            self.assertFalse(new)
            self.assertIn("Always start with carbon.", text)
            self.assertEqual(len(asked), 1)
            self.assertIn("Organic chemistry", lessons.note())

    def test_names(self):
        self.assertEqual(title("the  guitar / chords"), "The guitar chords")


class BoardAgentTest(unittest.TestCase):
    def make(self, *replies):
        made = test_agent.AgentTest()
        a, d, p = made.make(*replies)
        self.shown, self.drawn = made.shown, made.drawn
        d.place = lambda: BOTH
        d.window = lambda name: ("Firefox", 2660, 50, 1000, 700) if name.lower() == "firefox" else None
        a.screens = lambda: TWO
        return a, d, p

    def test_the_board_opens_where_asked_and_the_model_is_told(self):
        a, d, p = self.make(['board "the right monitor"', "write 1 1 \"never\""], ['write 800 20 "Fractions" title', 'say "Here."'])
        a.final("teach me fractions on the right screen")
        until(lambda: ("say", "Here.") in self.shown)
        self.assertIn("at 768 0 768 432 (X Y W H)", p.asked[1])
        self.assertEqual([m["kind"] for m in self.drawn], ["board", "write"])
        self.assertEqual(self.drawn[0]["rect"], [768, 0, 768, 432])

    def test_marks_stay_on_the_board_and_it_goes_aside_for_the_apps(self):
        a, d, p = self.make(['board "both monitors"'], ['box 1 1 50 50 "A"', "done"],
                            ["click 5 5"], ['board "back"', "done"])
        a.final("use both monitors as a board")
        until(lambda: a.job is None and len(p.asked) == 2)
        a.final("now show it in the calculator")
        until(lambda: a.job is None and len(p.asked) == 4)
        kinds = [m["kind"] for m in self.drawn]
        self.assertEqual(kinds, ["board", "box", "board-aside", "board-back"])     # no clear between the requests
        self.assertIn('board "back"', p.asked[3])
        self.assertEqual(d.ran, [("click", 5, 5)])

    def test_a_window_board_and_closing_by_voice(self):
        a, d, p = self.make(['board "Firefox"', "done"])
        a.final("use the firefox window as the board")
        until(lambda: a.job is None and len(p.asked) == 2)
        self.assertEqual(self.drawn[0]["name"], "the Firefox window")
        a.final("Close the board.")
        until(lambda: len(self.drawn) == 2)
        self.assertEqual(self.drawn[1], {"kind": "board-off"})
        self.assertIsNone(a.board)
        self.assertEqual(len(p.asked), 2)               # without the model

    def test_no_such_window(self):
        a, d, p = self.make(['board "Blender"'], ['say "Which one?"'])
        a.final("use blender as the board")
        until(lambda: ("say", "Which one?") in self.shown)
        self.assertIn("No board: I can't find a window", p.asked[1])

    def test_teach_pulls_in_the_guide(self):
        class FakeLessons:
            def guide(self, subject, say):
                return "Chess", f"Guide for {subject}: start with the knight.", False
        a, d, p = self.make(['teach "chess"'], ['say "Let us begin."'])
        a.lessons = FakeLessons()
        a.final("teach me chess")
        until(lambda: ("say", "Let us begin.") in self.shown)
        self.assertIn("start with the knight", p.asked[1])
        self.assertIn(("acting", "Using the teaching guide for Chess"), self.shown)


class BoardParseTest(unittest.TestCase):
    def test_commands(self):
        self.assertEqual(actions.parse('board "the right monitor"'), ("board", ["the right monitor", False]))
        self.assertEqual(actions.parse('board "Firefox" see-through'), ("board", ["Firefox", True]))
        self.assertEqual(actions.parse('board "Off"'), ("board", ["off", False]))
        self.assertEqual(actions.parse('teach "chess"'), ("teach", ["chess"]))
        self.assertEqual(actions.parse('write 1 2 "a\\nb" title white')[1], [1, 2, "a\nb", {"ink": "white", "brush": "solid", "width": "", "size": "title"}])
        self.assertEqual(actions.parse('plot 1 2 3 4 "x^2" -2 2')[1][5]["range"], [-2.0, 2.0])
        for bad in ("board", 'plot 1 2 3 4 "os.system(1)"', 'plot 1 2 3 4 "x" 3', "teach"):
            with self.assertRaises(ValueError, msg=bad):
                actions.parse(bad)
        no = lambda n: False
        self.assertEqual(actions.instant("put the board aside", no), ['board "aside"'])
        self.assertEqual(actions.instant("bring the board back", no), ['board "back"'])
        self.assertEqual(actions.instant("close the whiteboard", no), ['board "off"'])


class BoardOverlayTest(unittest.TestCase):
    def test_board_slate_marks_stay_and_aside(self):
        from peregrine.gui import Overlay
        o = Overlay(app)
        self.addCleanup(o.close)
        g = app.primaryScreen().geometry()
        place = {"origin": (g.x(), g.y()), "size": (g.width(), g.height()), "frame": (g.width(), g.height())}
        o.LIFE, o.FADE = 0.3, 0.1
        o.apply({"kind": "board", "rect": [0, 0, g.width() // 2, g.height()], "name": "the left half", "glass": False, **place})
        self.assertTrue(o.slates[0].isVisible())
        from PySide6 import QtCore
        self.assertFalse(o.slates[0].windowFlags() & QtCore.Qt.WindowTransparentForInput)     # it takes the clicks
        for kind, numbers, text, style in (("write", [20, 20], "Title\nline two", {"size": "title"}), ("box", [20, 120, 200, 80], "A box", {}),
                                           ("plot", [20, 240, 300, 200], "x^2 - 2", {"range": [-3.0, 3.0]}),
                                           ("plot", [340, 240, 300, 200], "1/x", {"range": [-3.0, 3.0]})):
            o.apply({"kind": kind, "numbers": numbers, "label": text, "style": style, **place})
        self.assertFalse(o.panes[0].grab().isNull())
        end = time.monotonic() + 0.8
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        self.assertEqual(len(o.marks), 4)               # on the board, nothing fades
        self.assertIn("board", o.badge.text)
        o.apply({"kind": "board-aside"})
        self.assertFalse(o.slates[0].isVisible() or o.isVisible())
        o.apply({"kind": "board-back"})
        self.assertTrue(o.slates[0].isVisible() and o.isVisible())
        o.apply({"kind": "board-off"})
        self.assertFalse(o.slates[0].isVisible() or o.isVisible())
        self.assertEqual(o.marks, [])


if __name__ == "__main__":
    unittest.main()
