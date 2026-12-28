"""Exercise the low-latency paths without requesting a real desktop, model or microphone."""
import os, unittest
from unittest import mock
os.environ.setdefault("PEREGRINE_BACKEND", "fake")
from peregrine import agent, planner, sight
from peregrine.recollect import Recollection
from tests.test_agent import FakeDesktop, FakePlanner, until


class FastPaths(unittest.TestCase):
    def setup_agent(self, *lines):
        self.desktop = FakeDesktop()
        self.planner = FakePlanner(*lines)
        self.events = []
        self.a = agent.Agent(self.desktop, self.planner, lambda *event: self.events.append(event))
        self.planner.brief_spec = "fake:small"
        self.planner.short_answer = mock.Mock(return_value="Paris")
        self.planner.limits = sight.HIGH

    def run_request(self, text):
        self.a.final(text)
        until(lambda: self.a.job is None)

    def test_repeated_shortcuts_are_local(self):
        self.setup_agent()
        self.run_request("Zoom in twice.")
        self.assertEqual(self.desktop.ran, [("press", "meta+=")] * 2)
        self.assertFalse(self.planner.asked)
        for text, command in [("go to the previous tab", "press meta+shift+tab"),
                              ("scroll down a little more", "wheel 6"), ("select everything", "press meta+a"),
                              ("switch back to Firefox", 'open "firefox"'), ("reopen closed tab", "press meta+shift+t"),
                              ("press control shift T", "press ctrl+shift+t"), ("make the text bigger", "press meta+=")]:
            self.assertEqual(self.a._simple(text), [command])
        for text in ["zoom in then delete", "select everything and send it", "page down twice and submit"]:
            self.assertFalse(self.a._simple(text))

    def test_cancel_second_press(self):
        self.setup_agent()
        job = agent.Job("page down twice", True)
        self.desktop.run = mock.Mock(side_effect=lambda *x: job.cancel())
        self.a._work(job)
        self.assertEqual(self.desktop.run.call_count, 1)

    def test_early_answer_stays_private_until_commit(self):
        self.setup_agent()
        self.a.maybe("What is the capital of France?")
        until(lambda: self.planner.short_answer.called)
        self.assertFalse(self.desktop.connected)
        self.assertIsNone(self.planner.short_answer.call_args.args[1])
        self.a.resume()
        until(lambda: self.a.job is None)
        self.assertNotIn(("say", "Paris"), self.events)

    def test_question_without_screen(self):
        self.setup_agent()
        self.run_request("What is the capital of France?")
        self.assertIn(("say", "Paris"), self.events)
        self.assertFalse(self.desktop.connected)

    def test_fast_route_never_dispatches(self):
        p = planner.Planner("simple", "test")
        p.brief_spec = "fake:small"
        p.brief = FakePlanner(["press enter"], ['say "hello"', "click 1 2"], ['say "yes"'])
        p.brief.model = "test"
        self.assertEqual([p.short_answer("test", None, lambda: False) for _ in range(3)], [None, None, "yes"])

    def test_full_route_for_context_and_defer(self):
        for text, called in [("Define that.", False), ("Define cat and open mail.", False),
                             ("How do you spell elephant?", True)]:
            self.setup_agent(['say "Full answer"'])
            self.planner.short_answer.return_value = None
            self.run_request(text)
            self.assertEqual(self.planner.short_answer.called, called)
            self.assertIn(("say", "Full answer"), self.events)
            self.assertEqual(self.planner.pics, [b"x"])

    def test_overview_rechecks_focus_and_restores_full_size(self):
        self.setup_agent(['say "New window"'])
        self.desktop.changed = ("most",)
        self.run_request("What app is open?")
        sizes = [size for _, size in self.desktop.views]
        self.assertLess(sizes[0][0], sizes[1][0])
        self.assertNotIn(("say", "Paris"), self.events)

    def test_same_capture_still_checked(self):
        self.setup_agent(["press a"], ["press b"], ["done"])
        self.planner.messages = ["previous"]
        self.desktop.picture = mock.Mock(wraps=self.desktop.picture)
        self.run_request("follow the instructions")
        self.assertEqual(self.desktop.picture.call_count, 3)
        self.assertEqual(self.planner.pics, [b"x", None, None])
        self.assertIn("identical", self.planner.asked[1])

    def test_identical_failure_stops(self):
        self.setup_agent(*([["press inventedkey"]] * 5))
        self.run_request("try the shortcut")
        self.assertEqual(len(self.planner.asked), 3)
        self.assertTrue(any(state == "error" for state, _ in self.events))

    def test_board_ack(self):
        self.setup_agent()
        self.a.board = {"glass": False, "aside": False}
        self.a.draw = lambda mark: mark["hidden"].set()
        self.assertTrue(self.a._aside_for("press"))

    def test_retrieval_budget(self):
        r = Recollection(mock.Mock(on=True))
        r.finds = [(i, str(i // 2) * 320) for i in range(12)]
        r.take()
        self.assertEqual(r.offered, [0, 2, 4, 6])

    def test_model_choice(self):
        with mock.patch.object(planner.Planner, "warm"), mock.patch.dict(os.environ):
            os.environ.pop("PEREGRINE_FAST_MODEL", None)
            self.assertEqual(planner.make("claude:opus").brief_spec, "claude:sonnet")
            self.assertEqual(planner.make("claude:sonnet", effort="medium").brief_spec, "claude:haiku")
            self.assertIsNone(planner.make("claude:opus", effort="high").brief_spec)
            os.environ["PEREGRINE_FAST_MODEL"] = "other:vendor"
            self.assertIsNone(planner.make("claude:opus").brief_spec)
