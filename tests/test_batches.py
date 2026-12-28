"""A scripted planner and an isolated canvas. No live mouse or model."""
import json, os, tempfile, unittest
from unittest.mock import Mock
os.environ.setdefault("PEREGRINE_BACKEND", "fake")
from peregrine import actions, agent, drawing, planner
from tests.test_agent import FakeDesktop, FakePlanner, until
from tests.test_still import Frame, Screen

PARTS = {"frame": [[100, 100, 200, 100, 200, 200]], "roof": [[100, 100, 150, 50, 200, 100]]}
PLAN = "paint " + json.dumps({"canvas": [40, 40, 260, 260], "parts": PARTS})


class Batches(unittest.TestCase):
    def setup(self, *replies):
        self.d, self.p, self.events = FakeDesktop(), FakePlanner(*replies), []
        self.a = agent.Agent(self.d, self.p, lambda *e: self.events.append(e))

    def run_it(self, text="Draw a house in GIMP"):
        self.a.final(text)
        until(lambda: ("finished", "") in self.events)

    def test_review_and_all_fixes(self):
        self.setup([PLAN], ['fix {"door":[[120,120,120,140],[130,120,130,140]]}'])
        run = self.d.run
        def draw(*args):
            run(*args)
            self.d.jpeg = b"updated"
        self.d.run = draw
        self.run_it()
        self.assertEqual(self.p.pics, [b"x", b"updated"])
        self.assertEqual([v for v, *rest in self.d.ran], ["drag"] * 4)
        self.assertIn(("idle", "Drawing corrected"), self.events)
        self.assertEqual(self.p.asked[-1], drawing.REVIEW)

    def test_no_correction(self):
        self.setup([PLAN], ["done"])
        self.run_it()
        self.assertEqual(len(self.d.ran), 2)
        self.assertEqual(len(self.p.asked), 2)
        self.assertIn(("idle", "Drawing checked"), self.events)

    def test_invalid_stroke_never_starts(self):
        for bad in ("[80,80,90]", "[0,100,100,100]", "[90,true,120,90]", '"press return"'):
            self.setup([PLAN.replace("[100, 100, 150, 50, 200, 100]", bad)])
            self.run_it()
            self.assertFalse(self.d.ran)
            self.assertTrue(any(e[0] == "error" for e in self.events))

    def test_one_review_cannot_dispatch_commands(self):
        for reply in (["click 123 123"], ["done", "press enter"], ['fix {"door":[[101,102,108,300]]}']):
            self.setup([PLAN], reply)
            self.run_it()
            self.assertEqual(len(self.p.asked), 2)
            self.assertEqual(len(self.d.ran), 2)
            self.assertTrue(any(e[0] == "error" for e in self.events))

    def test_takeover_stops_between_strokes(self):
        self.setup([PLAN])
        run = self.d.run
        self.d.run = lambda *args: (run(*args), self.a.stop("Stop"))
        self.run_it()
        self.assertEqual(len(self.d.ran), 1)
        self.assertEqual(len(self.p.asked), 1)

    def test_uncommitted_plan_cannot_draw(self):
        self.setup([PLAN])
        self.a.maybe("Draw a house in GIMP")
        until(lambda: self.p.asked)
        self.a.resume()
        until(lambda: ("finished", "") in self.events)
        self.assertFalse(self.d.ran)

    def test_grid_and_duplicate_parts(self):
        bounds, strokes = drawing.plan(PLAN[6:], (2000, 500), True)
        self.assertEqual(bounds, (80, 20, 520, 130))
        self.assertEqual(strokes[1][1], [200, 50, 300, 25, 400, 50])
        with self.assertRaises(ValueError):
            drawing.plan(PLAN[6:].replace("roof", "frame"), (800, 400))

    def test_expected_stroke_does_not_hide_a_dialog(self):
        s = Screen()
        seen = s.watcher.seen(), s.look()
        ink = [(100, 194, 100, 12, 255)]
        drawn = [[(100, 200), (200, 200)]]
        next_path = [(200, 200), (200, 310)]
        s.frame = Frame(ink)
        self.assertFalse(s.watcher.matches(seen, (200, 200)))
        self.assertTrue(s.watcher.stroke_safe(seen, next_path, drawn))
        s.frame = Frame(ink + [(185, 245, 35, 20, 255)])
        self.assertFalse(s.watcher.stroke_safe(seen, next_path, drawn))
        s.frame = Frame(ink)
        s.window = dict(s.window, id="other")
        self.assertFalse(s.watcher.stroke_safe(seen, next_path, drawn))

    def test_only_navigation_is_composed(self):
        self.setup()
        self.run_it("Page up and then zoom in three times")
        self.assertEqual(self.d.ran, [("press", "pageup")] + [("press", "meta+=")] * 3)
        self.assertFalse(self.p.asked)
        for bad in ("next tab then paste", "zoom in and enter", "page down then delete", "zoom in five times and zoom out five times and next tab"):
            self.assertIsNone(self.a._simple(bad))

    def test_named_sequence_is_reusable_and_revalidated(self):
        with tempfile.TemporaryDirectory() as folder:
            file = os.path.join(folder, "sequences.json")
            for request, expected in [("Save sequence reading as page down then zoom in twice", 0),
                                      ("Run sequence reading", 3), ("Run sequence reading", 3),
                                      ("Save sequence reading as delete", 0)]:
                self.setup()
                self.a.sequences = lambda: file
                self.a.maybe(request)
                self.assertFalse(self.a.job)
                self.run_it(request)
                self.assertEqual(len(self.d.ran), expected)
                self.assertFalse(self.p.asked)
            with open(file, "w") as saved:
                json.dump({"reading": "page up then press enter"}, saved)
            self.setup()
            self.a.sequences = lambda: file
            self.run_it("Run sequence reading")
            self.assertIn(("say", "That sequence has invalid steps."), self.events)
            self.assertFalse(self.d.ran)
            actions.sequence(actions.SEQUENCE.fullmatch("forget sequence reading"), {}, file)
            with open(file) as saved:
                self.assertEqual(json.load(saved), {})

    def test_visual_route_falls_back_on_uncertainty(self):
        for point in [(10, 20), None, (9000, 9000)]:
            self.setup(["done"])
            self.p.brief_spec, self.p.locate = "fake:small", Mock(return_value=point)
            self.run_it("Move the pointer to the search field.")
            self.p.locate.assert_called_once()
            self.assertEqual(self.d.ran, [("move", 10, 20)] if point == (10, 20) else [])
            self.assertEqual(len(self.p.asked), 0 if self.d.ran else 1)

    def test_locator_only_accepts_one_move(self):
        p = planner.Planner("small", "test")
        p.brief_spec = "fake:small"
        p.locator = FakePlanner(["click 20 30"], ["move 20 30", "press return"], ["move 20 30"])
        self.assertEqual([p.locate("where", b"x", lambda: False) for _ in range(3)], [None, None, (20, 30)])
