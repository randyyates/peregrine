import math, os, tempfile, time, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets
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
        import threading
        hidden = threading.Event()
        o.apply({"kind": "board-aside", "hidden": hidden})
        until(lambda: app.processEvents() or hidden.is_set())
        self.assertTrue(hidden.is_set())
        self.assertFalse(o.slates[0].isVisible() or o.isVisible())
        o.apply({"kind": "board-back"})
        self.assertTrue(o.slates[0].isVisible() and o.isVisible())
        o.apply({"kind": "board-off"})
        self.assertFalse(o.slates[0].isVisible() or o.isVisible())
        self.assertEqual(o.marks, [])


class Screen:
    def __init__(self, name, *rect):
        self.rect, self.name = rect, lambda: name

    def geometry(self):
        return QtCore.QRect(*self.rect)


class Two:
    """An app on two monitors side by side, or one over the other."""
    def __init__(self, screens):
        self.all = [Screen(*s) for s in screens]

    def screens(self):
        return self.all

    def primaryScreen(self):
        return self.all[0]


class InsideTest(unittest.TestCase):
    """What is drawn, looked at pixel by pixel: in 0.17.0 the right monitor's place was added to every width."""
    SIZED = {"rect": "", "highlight": "", "spotlight": "", "box": "Now, 8 cores", "plot": "x^2 - 2"}
    LAYOUTS = {"left": (TWO, (0, 0)), "right": (TWO, (2560, 0)), "below": ([("A", 0, 0, 2560, 1440), ("B", 0, 1440, 2560, 1440)], (0, 1440))}
    BACK = QtGui.QColor("white")

    def make(self, side, frame=(2560, 1440), whole=False, small=False):
        """small: on monitors of half the size, which are looked at faster."""
        from peregrine.gui import Overlay
        screens, origin = self.LAYOUTS[side]
        size = (1280, 720) if small else (2560, 1440)
        if small:
            screens, origin = [(n, *(v // 2 for v in r)) for n, *r in screens], tuple(v // 2 for v in origin)
            frame = tuple(v // 2 for v in frame)
        o = Overlay(Two(screens))
        self.addCleanup(o.close)
        everything = (max(s[1] + s[3] for s in screens), max(s[2] + s[4] for s in screens))
        self.place = {"origin": (0, 0) if whole else origin, "size": everything if whole else size,
                      "frame": frame, "stream": ((0, 0), everything)}
        return o, QtCore.QRect(*origin, *size), everything

    def draw(self, o, kind, numbers, text="", **style):
        if kind in ("plot", "box", "write"):
            style.setdefault("range", [-3.0, 3.0])
        o.apply({"kind": kind, "numbers": numbers, "label": text, "style": style, **self.place})
        o.marks[-1]["at"] -= 5              # it has settled
        return o.marks[-1]

    def painted(self, o, everything):
        """The rectangle of all that was painted, and the picture."""
        image = QtGui.QImage(*everything, QtGui.QImage.Format_RGB32)
        image.fill(self.BACK)
        p = QtGui.QPainter(image)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        o.paint(p)
        p.end()
        return self.changed(image), image

    def changed(self, image):
        w, h, data = image.width() * 4, image.height(), bytes(image.constBits())
        first, last = w * h - len(data.lstrip(b"\xff")), len(data.rstrip(b"\xff"))      # the background is white: nothing but ff
        if not last:
            return QtCore.QRect()
        rows = [data[y:y + w] for y in range(first // w * w, last, w)]
        left, right = min(w - len(r.lstrip(b"\xff")) for r in rows), max(len(r.rstrip(b"\xff")) for r in rows)
        return QtCore.QRect(QtCore.QPoint(left // 4, first // w), QtCore.QPoint((right - 1) // 4, (last - 1) // w))

    def test_a_size_is_not_a_place(self):
        from peregrine.gui import on_desktop
        for side, (_, (ox, oy)) in self.LAYOUTS.items():
            for kind in self.SIZED:
                mark = {"kind": kind, "numbers": [200, 380, 688, 180], "origin": (ox, oy), "size": (2560, 1440), "frame": (2560, 1440)}
                self.assertEqual(on_desktop(mark, 1), [ox + 200, oy + 380, 688, 180], (side, kind))
        self.assertEqual(actions.from_grid("box", [100, 100, 500, 500, "", {}], (1000, 500))[:4], [100, 50, 500, 250])

    def test_the_box_of_the_report(self):
        for side in self.LAYOUTS:
            o, monitor, everything = self.make(side)
            o.apply({"kind": "board", "rect": [0, 0, 2560, 1386], "name": "the Google Chrome window", "glass": False, **self.place})
            self.draw(o, "box", [200, 380, 688, 180], "Now")
            o.board["aside"] = False
            _, image = self.painted(o, everything)
            wanted = QtCore.QRect(200, 380, 688, 180).translated(monitor.topLeft())
            amber = QtGui.QColor(o.INKS["amber"]).rgb()
            for x, y in ((wanted.left() - 1, wanted.center().y()), (wanted.right() + 2, wanted.center().y()),
                         (wanted.center().x(), wanted.top() - 1), (wanted.center().x(), wanted.bottom() + 2)):
                self.assertEqual(image.pixel(x, y), amber, (side, x, y))
            self.assertEqual(image.pixel(wanted.right() + 40, wanted.center().y()), self.BACK.rgb())

    def test_the_frame_of_the_board_has_four_edges(self):
        for side in self.LAYOUTS:
            for frame in ((2560, 1440), (1536, 864)):
                k = frame[0] / 2560
                for rect in ((0, 0, 2560, 1440), (0, 0, 2560, 1386), (1660, 200, 900, 700)):
                    o, monitor, everything = self.make(side, frame)
                    o.apply({"kind": "board", "rect": [round(n * k) for n in rect], "name": "b", "glass": False, **self.place})
                    seen, image = self.painted(o, everything)
                    self.assertTrue(monitor.contains(seen), (side, frame, rect, seen))
                    want = QtCore.QRect(*rect).translated(monitor.topLeft())
                    for a, b in zip(seen.getCoords(), want.getCoords()):
                        self.assertLessEqual(abs(a - b), 2, (side, frame, rect, seen))
                    self.assertEqual([monitor.contains(s.geometry()) for s in o.slates if s.isVisible()], [True])

    def test_every_shape_stays_inside(self):
        places = ([100, 190, 344, 90], [0, 0, 1280, 720], [1150, 650, 300, 200], [0, 0, 90, 60])
        for side in ("left", "right"):
            for board_ in (None, [0, 0, 1280, 720], [250, 150, 700, 400]):
                for kind, text in self.SIZED.items():
                    for x, y, w, h in places:
                        o, monitor, everything = self.make(side, small=True)
                        limit = monitor
                        if board_:
                            o.apply({"kind": "board", "rect": board_, "name": "b", "glass": True, **self.place})
                            limit = QtCore.QRect(*board_).translated(monitor.topLeft())
                            x, y = min(x, board_[2] - 80) + board_[0], min(y, board_[3] - 60) + board_[1]
                            o.board["aside"] = True             # only the shape is painted now
                        mark = {"kind": kind, "numbers": [x, y, w, h], "label": text, "style": {"range": [-3.0, 3.0]}, **self.place}
                        o.apply(mark)
                        o.marks[0]["at"] -= 5
                        if board_:
                            o.board["aside"] = True
                        seen, _ = self.painted(o, everything)
                        self.assertTrue(limit.contains(seen) and not seen.isEmpty(), (side, board_, kind, (x, y, w, h), seen))
                        o.style, o.limit = o.marks[0]["style"], o.marks[0]["limit"]
                        edge = o._area(o.marks[0]["shape"], 0)
                        self.assertTrue(limit.contains(edge.adjusted(-2, -2, 2, 2).toRect()), (side, board_, kind, edge))
                        o.close()

    def test_other_marks_and_both_monitors(self):
        for side in ("left", "right"):
            for whole, x in ((False, 0), (True, 1280 if side == "right" else 0)):
                for kind, numbers in (("circle", [x + 5, 350, 60]), ("circle", [x + 1275, 350, 60]), ("ping", [x + 3, 9]),
                                      ("cross", [x + 1276, 20, 40]), ("highlight", [x, 0, 300, 100]), ("rect", [x + 1020, 580, 260, 140]),
                                      ("line", [x + 10, 5, x + 1270, 5])):
                    o, monitor, everything = self.make(side, (5120, 1440) if whole else (2560, 1440), whole, True)
                    self.draw(o, kind, numbers, "a label")
                    seen, _ = self.painted(o, everything)
                    self.assertTrue(monitor.contains(seen) and not seen.isEmpty(), (side, whole, kind, numbers, seen))
        o, _, everything = self.make("left", (5120, 1440), True, True)
        self.draw(o, "arrow", [500, 350, 2000, 350])
        seen, _ = self.painted(o, everything)
        self.assertTrue(seen.left() < 510 and seen.right() > 1950, seen)           # from one monitor to the other, as asked


if __name__ == "__main__":
    unittest.main()
