import os, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets
from peregrine import keys
from peregrine.gui import Window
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


if __name__ == "__main__":
    unittest.main()
