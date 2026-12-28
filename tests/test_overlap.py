"""Early work can never commit an action."""
import os, unittest
from unittest.mock import Mock
os.environ.setdefault("PEREGRINE_BACKEND", "fake")
from peregrine import agent
from tests.test_agent import FakeDesktop, FakePlanner, until


class PreviewTest(unittest.TestCase):
    question = "What is the capital of France?"
    point = "Move the pointer to the search field."

    def setUp(self):
        self.d, self.p, self.events = FakeDesktop(), FakePlanner(["done"]), []
        self.d.connect()
        self.d.prefetch = Mock()
        self.p.brief_spec, self.p.short_answer = "fake:quick", Mock(return_value="Paris")
        self.p.locate = Mock(return_value=(120, 90))
        self.a = agent.Agent(self.d, self.p, lambda *e: self.events.append(e))

    def test_wait_for_confirmation_and_use_once(self):
        self.assertTrue(self.a.preview(self.question))
        until(lambda: self.p.short_answer.called)
        self.a.maybe(self.question)
        self.assertNotIn(("say", "Paris"), self.events)
        self.a.final(self.question)
        until(lambda: ("say", "Paris") in self.events)
        self.p.short_answer.assert_called_once()
        self.assertFalse(self.p.asked)

    def test_changed_words_supersede_pointer(self):
        self.assertTrue(self.a.preview(self.point))
        until(lambda: self.p.locate.called)
        self.assertFalse(self.d.ran)
        self.a.maybe(self.question)
        self.a.final(self.question)
        until(lambda: ("say", "Paris") in self.events)
        self.assertEqual(self.d.ran, [])

    def test_preview_rechecks_target(self):
        self.assertTrue(self.a.preview(self.point))
        until(lambda: self.p.locate.called)
        self.d.matches = lambda *args: False
        self.a.maybe(self.point)
        self.a.final(self.point)
        until(lambda: ("finished", "") in self.events)
        self.assertFalse(self.d.ran)
        self.assertEqual(len(self.p.asked), 1)

    def test_discarded_or_resumed_never_speaks(self):
        self.a.preview(self.question)
        until(lambda: self.p.short_answer.called)
        self.a.discard_preview()
        until(lambda: ("finished", "") in self.events)
        self.assertNotIn(("say", "Paris"), self.events)
        self.assertFalse(self.a.job)
        self.assertFalse(self.p.asked)

    def test_no_sharing_or_arbitrary_planning(self):
        self.d.connected = False
        self.assertFalse(self.a.preview(self.point))
        self.assertFalse(self.d.connected)
        self.assertFalse(self.a.preview("Send the latest file"))
        self.assertFalse(self.a.preview("Explain my previous request"))
        self.assertFalse(self.a.preview("What is the capital of the"))
        self.assertFalse(self.a.preview("What is the capital of the?"))
        self.assertFalse(self.p.asked)
        self.assertFalse(self.a.job)

    def test_old_expiry_leaves_replacement_alone(self):
        self.a.preview(self.question)
        first = self.a.job
        self.a.resume()
        self.assertTrue(self.a.preview(self.point))
        self.a.discard_preview(job=first)
        self.assertTrue(self.a.job.preview)
        self.a.maybe(self.point)
        self.a.final(self.point)
        until(lambda: self.d.ran)
        self.assertEqual(self.d.ran, [("move", 120, 90)])

    def test_preview_cannot_interrupt_an_existing_request(self):
        self.a.maybe("Please review this page")
        job = self.a.job
        self.assertFalse(self.a.preview(self.question))
        self.assertIs(job, self.a.job)
        self.assertFalse(job.cancelled.is_set())
        self.a.resume()

    def test_overlapping_observation_and_conversation_boundary(self):
        self.p.retains_image = lambda: True
        self.p.replies = [["click 10 20"], ["done"], ["done"]]
        self.a.final("Click the link")
        until(lambda: ("finished", "") in self.events)
        self.assertTrue(self.d.prefetch.called)
        self.assertEqual(self.p.pics, [b"x", None])
        self.a.final("Describe the result")
        until(lambda: len(self.p.asked) == 3)
        self.assertEqual(self.p.pics[-1], b"x")
