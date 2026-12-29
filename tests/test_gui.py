import math, os, random, threading, time, unittest
from unittest import mock
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import gui, keys, paths
from peregrine.gui import BACK, EDGE, NEAR, Overlay, Pill, Subtitles, dodge, Window, on_desktop, region_name, scale_for
from tests.test_agent import AgentTest, until

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
COLORS = dict.fromkeys("off listening hearing thinking acting say confirm error idle recording".split(), "#888888")
ALL = {**COLORS, **dict.fromkeys(("silent", "resting", "stopped"), "#888888")}


def gap(at, size, pointer):
    (x, y), (w, h), (px, py) = at, size, pointer
    return math.hypot(max(x - px, 0, px - x - w), max(y - py, 0, py - y - h))


class DodgeTest(unittest.TestCase):
    AREA, SIZE, HOME = (0, 0, 2560, 1440), (400, 42), (1080, 10)

    def test_it_stays_until_the_pointer_comes_near(self):
        for pointer in (None, (1280, 700), (1280, 52 + NEAR), (1080 - NEAR, 30), (1480 + NEAR, 30), (3000, 30)):
            self.assertEqual(dodge(self.AREA, self.SIZE, self.HOME, self.HOME, pointer), self.HOME, pointer)

    def test_from_any_direction(self):
        for pointer, side in (((1060, 30), 1), ((1500, 30), -1), ((1200, 80), 1), ((1400, 80), -1), ((1200, 0), 1), ((1400, 0), -1),
                              ((1060, 70), 1), ((1500, 70), -1)):
            x, y = dodge(self.AREA, self.SIZE, self.HOME, self.HOME, pointer)
            self.assertEqual((y, (x > 1080) - (x < 1080)), (10, side), pointer)          # aside on its row, away from the pointer
            self.assertGreaterEqual(gap((x, y), self.SIZE, pointer), NEAR)

    def test_followed_to_the_edge_it_gets_past_and_comes_home(self):
        size, home = (1000, 42), (780, 10)
        at, seen = home, []
        for px in range(1800, 0, -5):
            at = dodge(self.AREA, size, home, at, (px, 30))
            seen.append(at)
            self.assertGreaterEqual(gap(at, size, (px, 30)), NEAR)
        self.assertEqual(min(x for x, _ in seen), EDGE)
        self.assertGreater(max(x for x, _ in seen), 1000)   # there was no more room on that side
        self.assertEqual((seen[-1], {y for _, y in seen}), (home, {10}))

    def test_it_does_not_tremble_at_the_border(self):
        away = dodge(self.AREA, self.SIZE, self.HOME, self.HOME, (1280, 52 + NEAR - 1))
        self.assertNotEqual(away, self.HOME)
        self.assertEqual(dodge(self.AREA, self.SIZE, self.HOME, away, (1280, 52 + NEAR + 1)), away)
        self.assertEqual(dodge(self.AREA, self.SIZE, self.HOME, away, (1280, 52 + NEAR + BACK)), self.HOME)

    def test_wherever_the_pointer_goes_it_is_clear_of_it_and_on_the_screen(self):
        chance = random.Random(7)
        for area in ((0, 0, 2560, 1440), (2560, 200, 1920, 1080), (-1366, 0, 1366, 768)):
            for w in (90, 400, 1300, area[2] - 2 * EDGE):
                size, home = (w, 42), (area[0] + (area[2] - w) // 2, area[1] + EDGE)
                at, px, py = home, area[0] + 5.0, area[1] + 5.0
                for _ in range(3000):
                    px = min(max(px + chance.uniform(-90, 90), area[0]), area[0] + area[2] - 1)
                    py = min(max(py + chance.uniform(-40, 38), area[1]), area[1] + area[3] - 1)
                    at = dodge(area, size, home, at, (px, py))
                    self.assertGreaterEqual(gap(at, size, (px, py)), NEAR, (area, w, px, py))
                    self.assertTrue(area[0] + EDGE <= at[0] <= area[0] + area[2] - EDGE - w and
                                    area[1] + EDGE <= at[1] <= area[1] + area[3] - EDGE - 42, (area, w, at))


class PillTest(unittest.TestCase):
    def setUp(self):
        self.asked = []
        self.pill = Pill(app, ALL, self.asked.append)
        self.addCleanup(self.pill.hide)
        self.area = app.primaryScreen().geometry()
        self.pill.change("listening", "Listening")
        self.home = self.pill.x(), self.pill.y()

    def goes(self, x, y, wide=0):
        """Tell it as the desktop does, from another thread, and let it slide."""
        until(lambda: self.asked and self.asked[-1])
        t = threading.Thread(target=self.asked[-1], args=(x, y, wide))
        t.start()
        t.join()
        app.processEvents()
        path = [(self.pill.x(), self.pill.y())]
        end = time.monotonic() + 3
        while self.pill.slide.isActive() and time.monotonic() < end:
            app.processEvents()
            path.append((self.pill.x(), self.pill.y()))
            self.assertTrue(self.area.contains(self.pill.geometry()))
        return list(dict.fromkeys(path))

    def test_it_slides_aside_and_back(self):
        x, y = self.pill.x() + self.pill.width() + 5, 30
        path = self.goes(x, y)
        self.assertGreater(len(path), 4)                    # it slides, and does not jump
        self.assertLessEqual(self.pill.x() + self.pill.width(), x - NEAR + 1)
        before = self.pill.x()
        self.goes(x - 30, y)
        self.assertEqual(self.pill.x(), before - 30)        # and goes on as the pointer follows
        self.pill.change("thinking", "Thinking")            # new words do not bring it back under the pointer
        app.processEvents()
        self.goes(x - 31, y)
        self.assertGreaterEqual(gap((self.pill.x(), self.pill.y()), (self.pill.width(), 42), (x - 31, y)), NEAR - 1)
        self.goes(x, 600)
        self.assertEqual((self.pill.x(), self.pill.y()), (self.area.x() + (self.area.width() - self.pill.width()) // 2, self.home[1]))

    def test_units_of_a_scaled_desktop(self):
        """Qt has twice as many pixels as the desktop has units."""
        self.goes((self.pill.x() + self.pill.width() + 5) / 2, 15, self.area.width() / 2)
        self.assertLess(self.pill.x(), self.home[0])

    def test_long_words_stay_on_the_screen(self):
        self.pill.change("say", "many words " * 300)
        self.assertTrue(self.area.contains(self.pill.geometry()))
        self.goes(self.area.center().x(), 30)
        self.assertGreaterEqual(self.pill.y(), 30 + NEAR)   # too long for either side

    def test_the_pointer_is_followed_only_while_it_shows(self):
        until(lambda: len(self.asked) == 1)
        self.pill.hide()
        until(lambda: self.asked[1:] == [None])
        self.pill.avoid(self.home[0], 30, 0)
        self.pill.change("listening", "Listening")
        until(lambda: len(self.asked) == 3)
        self.assertEqual((self.pill.x(), self.pill.y()), self.home)

    def test_a_desktop_that_cannot_tell(self):
        def fails(_):
            raise RuntimeError("no KWin")
        pill = Pill(app, ALL, fails)
        self.addCleanup(pill.hide)
        pill.change("listening", "Listening")
        until(lambda: not pill.turn.locked())
        self.assertEqual((pill.x(), pill.y()), self.home)


class ChatTest(unittest.TestCase):
    def setUp(self):
        nothing = lambda *_: None
        self.w = Window(COLORS, nothing, nothing, nothing, nothing, dict(keys.DEFAULTS), nothing)
        self.w.show()
        self.bar = self.w.chat.verticalScrollBar()
        self.settle()

    def test_the_title_has_the_version(self):
        self.assertEqual(self.w.windowTitle(), f"Peregrine {paths.version()}")
        self.assertRegex(self.w.windowTitle(), r"^Peregrine \d+\.\d+\.\d+$")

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


class ResizeTest(unittest.TestCase):
    """In 0.17.2 a long conversation made the window lag behind the mouse: every step measured every message anew."""
    WORDS = "the window follows the mouse while a long conversation with many wrapped lines is open in it ".split()

    def window(self, wide, high=700):
        nothing = lambda *_: None
        w = Window(COLORS, nothing, nothing, nothing, nothing, dict(keys.DEFAULTS), nothing)
        w.resize(wide, high)
        for i in range(80):
            text = f"{i} " + " ".join(self.WORDS * (1 + i % 4) if i % 3 else self.WORDS[:3])
            w.chat.message("you" if i % 5 == 0 else "peregrine", text) if i % 2 else w.chat.note(text)
        w.chat.BATCH = 60                   # all at once: this is not what is tested
        w.show()
        self.addCleanup(w.hide)
        self.rest(w)
        del w.chat.BATCH
        return w

    def rest(self, w):
        spin(lambda: not w.chat.late.isActive() and not app.processEvents(), 60)
        for _ in range(3):
            app.processEvents()             # the layout comes after the last of them was measured

    def test_a_step_measures_only_the_messages_in_view(self):
        w = self.window(800)
        chat = w.chat
        self.assertFalse(any(label.hasHeightForWidth() for label in chat.items))    # or the layout would measure each itself
        for step, up in ((1, False), (2, False), (3, True), (4, True)):
            if up:
                chat.verticalScrollBar().setValue(chat.verticalScrollBar().maximum() // 2)
            measured = []
            with mock.patch.object(type(chat), "_catch_up", lambda self: None), \
                    mock.patch.object(chat, "_fit", lambda label: (measured.append(label), type(chat)._fit(chat, label))):
                w.resize(800 - 20 * step, 700 + step)
                app.processEvents()
            limit = round(chat.viewport().width() * 0.8)
            seen = [label for label in chat.items if not label.visibleRegion().isEmpty()]
            self.assertTrue(seen)
            self.assertEqual({label.limit for label in seen}, {limit})
            self.assertLess(len({*measured}), 40)
            self.assertLess(sum(label.limit == limit for label in chat.items), 40)

    def test_all_are_right_once_it_rests(self):
        w = self.window(900)
        for wide in (860, 700, 520, 640):
            w.resize(wide, 700)
            app.processEvents()
        self.assertEqual(w.chat.widget().width(), w.chat.viewport().width())    # messages still too wide do not widen it
        self.rest(w)
        self.assertEqual([label.size() for label in w.chat.items], [label.size() for label in self.window(640).chat.items])
        bar = w.chat.verticalScrollBar()
        self.assertEqual(bar.value(), bar.maximum())

    def test_what_the_user_reads_stays_in_place(self):
        w = self.window(900)
        chat, bar = w.chat, w.chat.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        top = next(label for label in chat.items if not label.visibleRegion().isEmpty())
        at = top.y() - bar.value()
        for wide in (800, 650, 520):
            w.resize(wide, 700)
            app.processEvents()
        self.assertEqual(top.y() - bar.value(), at)
        self.rest(w)
        self.assertEqual(top.y() - bar.value(), at)
        chat.message("peregrine", "New")                # still brings the view down
        self.rest(w)
        self.assertEqual(bar.value(), bar.maximum())

    def test_nor_does_it_move_when_the_view_begins_between_two_messages(self):
        w = self.window(900)
        chat, bar = w.chat, w.chat.verticalScrollBar()
        above, top = next((a, b) for a, b in zip(chat.items[30:], chat.items[31:]) if a.height() > 3 * chat.items[0].height())
        bar.setValue(above.y() + above.height())        # the last of a long one, which grows, is just out of view
        at = top.y() - bar.value()
        self.assertGreater(at, 0)
        for wide in (800, 650, 520):
            w.resize(wide, 700)
            app.processEvents()
        self.rest(w)
        self.assertEqual(top.y() - bar.value(), at)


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


class SpeedSettingTest(unittest.TestCase):
    def test_the_speed_can_be_changed_in_the_window(self):
        nothing, changed = (lambda *_: None), []
        w = Window(COLORS, nothing, nothing, nothing, changed.append, dict(keys.DEFAULTS, voice_speed=1.4), nothing)
        self.assertEqual((w.speed.value(), w.speed.minimum(), w.speed.maximum()), (1.4, 0.5, 2))
        w.speed.stepUp()
        w.speed.stepUp()
        w.set_option("voice_speed", 1.4)            # news of an earlier change does not undo the clicks
        self.assertEqual((w.speed.value(), changed), (1.5, []))
        QtTest.QTest.qWait(500)
        self.assertEqual(changed, ["voice_speed=1.5"])      # one change, not two
        w.set_option("voice_speed", 0.9)            # by voice: shown, not saved again
        QtTest.QTest.qWait(500)
        self.assertEqual((w.speed.value(), changed), (0.9, ["voice_speed=1.5"]))

    def test_subtitles_stay_as_long_as_the_voice(self):
        s = Subtitles(app)
        self.addCleanup(s.hide)
        s.change("A long sentence, spoken slowly.", 48.0)
        self.assertGreater(s.timer.interval(), 48000)
        s.change("A short one.", 1.5)
        self.assertEqual(s.timer.interval(), 30000)
        s.change("Only to be read.", 0)
        self.assertEqual(s.timer.interval(), 2000 + 350 * 4)


class OwnVoiceTest(unittest.TestCase):
    def make(self, enrolled, **conf):
        self.changed, nothing = [], lambda *_: None
        with mock.patch("peregrine.whose.enrolled", lambda: enrolled):
            return Window(COLORS, nothing, nothing, nothing, self.changed.append, {**keys.DEFAULTS, **conf}, nothing)

    def test_the_switch_waits_for_a_voice(self):
        w = self.make(False, only_me=True)
        box = w.options["only_me"]
        self.assertEqual((box.isEnabled(), box.isChecked(), w.teach.text()), (False, False, "Teach it my voice…"))
        w.teach.click()
        w.lesson("Read this aloud", True)
        self.assertEqual((w.sentence.text(), w.sentence.isHidden(), w.teach.text()), ("Read this aloud", False, "Stop"))
        w.teach.click()
        w.lesson("Peregrine knows your voice now", False)
        w.set_option("enrolled", True)
        w.set_option("only_me", True)
        self.assertEqual((box.isEnabled(), box.isChecked(), w.teach.text()), (True, True, "Teach it my voice again…"))
        self.assertEqual(self.changed, ["enrol=on", "enrol=off"])

    def test_switch_and_match(self):
        w = self.make(True, only_me=True, voice_match="strict")
        self.assertEqual((w.options["only_me"].isChecked(), w.match.currentData()), (True, "strict"))
        w.options["only_me"].click()
        w.match.activated.emit(w.match.findData("relaxed"))
        self.assertEqual(self.changed, ["only_me=off", "voice_match=relaxed"])


LIVE = [{"spec": "claude:opus", "name": "Opus 5.6", "model": "claude-opus-5-6"},
        {"spec": "claude:fable", "name": "Fable 5.2", "model": "claude-fable-5-2"},
        {"spec": "claude:sonnet", "name": "Sonnet 5.6", "model": "claude-sonnet-5-6"},
        {"spec": "claude:claude-opus-5-5", "name": "Opus 5.5", "model": "claude-opus-5-5"},
        {"spec": "ollama:qwen3:14b", "name": "ollama:qwen3:14b", "model": "qwen3:14b"}]


def spin(check, seconds=3):
    """Until check(), with Qt's events delivered: the list arrives from a thread as a signal."""
    import time
    end = time.monotonic() + seconds
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        app.processEvents()
        time.sleep(0.01)


class ModelListTest(unittest.TestCase):
    def make(self, current, fetch):
        used, asked = [], []
        w = Window(COLORS, *(lambda *_: None,) * 2, used.append, lambda *_: None, dict(keys.DEFAULTS, model=current),
                   lambda *_: None, models=lambda: asked.append(1) or fetch())
        spin(lambda: w.model.count() > 0 or not w.model.busy)
        app.processEvents()
        return w, used, asked

    def test_the_list_is_what_the_accounts_offer(self):
        w, used, asked = self.make("claude:sonnet", lambda: (LIVE, []))
        spin(lambda: w.model.count() == len(LIVE))
        self.assertEqual([w.model.itemData(i) for i in range(w.model.count())], [m["spec"] for m in LIVE])
        self.assertEqual(w.model.itemText(0), "Opus 5.6 — claude:opus (default)")      # the newest Opus
        self.assertEqual(w.model.itemText(4), "ollama:qwen3:14b")
        self.assertEqual(w.model.itemData(w.model.currentIndex()), "claude:sonnet")     # the user's own stays chosen
        w.model.textActivated.emit(w.model.itemText(1))
        w.model.textActivated.emit("openai:gpt-5")                                     # typed
        self.assertEqual(used, ["claude:fable", "openai:gpt-5"])

    def test_it_is_fetched_again_each_time_the_list_opens(self):
        w, used, asked = self.make("claude:opus", lambda: (LIVE, []))
        spin(lambda: not w.model.busy)
        w.show()
        w.pages.setCurrentIndex(1)
        w.model.showPopup()
        spin(lambda: len(asked) == 2 and not w.model.busy)
        w.model.hidePopup()
        self.assertEqual(len(asked), 2)

    def test_the_open_list_stays_open_when_the_models_arrive(self):
        for now in (LIVE, LIVE + [{"spec": "ollama:new", "name": "ollama:new"}]):        # the same ones, and one more
            offered = [LIVE]
            w, used, asked = self.make("claude:sonnet", lambda: (offered[0], []))
            spin(lambda: w.model.count() == len(LIVE))
            w.show()
            w.pages.setCurrentIndex(1)
            offered[0] = now
            with mock.patch.object(w.model, "hidePopup", wraps=w.model.hidePopup) as hidden:   # macOS fades a list out once it is told to hide
                w.model.showPopup()
                spin(lambda: len(asked) == 2 and not w.model.busy)
                app.processEvents()
                hidden.assert_not_called()
            self.assertTrue(w.model.view().isVisible())
            self.assertEqual(w.model.count(), len(now))
            self.assertEqual(w.model.itemData(w.model.currentIndex()), "claude:sonnet")
            w.model.hidePopup()
            w.hide()

    def test_a_list_that_cannot_be_fetched_keeps_the_model(self):
        w, used, asked = self.make("claude:opus", lambda: ([], ["claude: not signed in"]))
        spin(lambda: not w.model.busy)
        app.processEvents()
        self.assertEqual(w.model.currentText(), "claude:opus")
        self.assertIn("not signed in", w.model.toolTip())


class OverlayTest(unittest.TestCase):
    TWO = [(0, 0, 2560, 1440), (2560, 0, 2560, 1440)]

    def setUp(self):
        g = app.primaryScreen().geometry()
        self.PLACE = {"origin": (g.x(), g.y()), "size": (g.width(), g.height()), "frame": (g.width() * 3 // 5, g.height() * 3 // 5)}

    def test_the_drawing_space_is_what_the_screenshots_show(self):
        self.assertEqual(scale_for(self.TWO, (2560, 0), (2560, 1440)), 1)           # the right monitor alone
        self.assertEqual(scale_for(self.TWO, (0, 0), (5120, 1440)), 1)              # both: the whole workspace
        self.assertEqual(scale_for([(0, 0, 3840, 2160), (3840, 0, 3840, 2160)], (2560, 0), (2560, 1440)), 1.5)
        self.assertIsNone(scale_for(self.TWO, (9999, 0), (2560, 1440)))

    def test_marks_across_both_monitors_land_where_asked(self):
        # The bug in 0.2.0: both monitors shared (5120x1440, so 1536x432 screenshots), drawn as if on the left one alone.
        both = {"origin": (0, 0), "size": (5120, 1440), "frame": (1536, 432)}
        x, y, r = on_desktop({"kind": "circle", "numbers": [384, 208, 122], **both}, 1)
        self.assertEqual((round(x), round(y), round(r)), (1280, 693, 407))
        x, y, _ = on_desktop({"kind": "circle", "numbers": [1152, 216, 10], **both}, 1)
        self.assertEqual((round(x), round(y)), (3840, 720))                         # the middle of the right monitor
        right = {"origin": (2560, 0), "size": (2560, 1440), "frame": (1536, 864)}
        self.assertEqual(on_desktop({"kind": "label", "numbers": [0, 0], **right}, 1), [2560, 0])
        self.assertEqual(on_desktop({"kind": "number", "numbers": [768, 432, 3], **right}, 1), [3840, 720, 3])

    def test_the_sign_names_the_monitors(self):
        named = [("DP-2", QtCore.QRect(0, 0, 2560, 1440)), ("DP-3", QtCore.QRect(2560, 0, 2560, 1440))]
        self.assertEqual(region_name(named, QtCore.QRectF(0, 0, 5120, 1440)), "both monitors")
        self.assertEqual(region_name(named, QtCore.QRectF(2560, 0, 2560, 1440)), "the right monitor")
        self.assertEqual(region_name(named, QtCore.QRectF(0, 0, 2560, 1440)), "the left monitor")

    def test_marks_show_fade_and_clear(self):
        o = Overlay(app)
        self.addCleanup(o.close)
        o.LIFE, o.FADE = 0.6, 0.2
        fw, fh = self.PLACE["frame"]
        o.apply({"kind": "circle", "numbers": [fw // 2, fh // 2, 30], "label": "Save", **self.PLACE})
        o.apply({"kind": "arrow", "numbers": [0, 0, fw // 2, fh // 2], "label": "", **self.PLACE})
        o.apply({"kind": "highlight", "numbers": [10, 10, 100, 50], "label": "Menu", **self.PLACE})
        o.apply({"kind": "label", "numbers": [fw, fh], "label": "corner", **self.PLACE})
        for kind, numbers in (("rect", [5, 5, 50, 50]), ("spotlight", [100, 100, 200, 100]), ("line", [0, 300, 400, 300]),
                              ("path", [10, 10, 60, 90, 120, 20, 200, 80]), ("cross", [300, 300, 20]), ("check", [400, 300, 20]),
                              ("number", [200, 200, 12]), ("ping", [250, 250])):
            for brush in ("solid", "dashed", "dotted", "marker", "glow"):
                o.apply({"kind": kind, "numbers": numbers, "label": brush, "style": {"ink": "red", "brush": brush, "width": "thick"},
                         **self.PLACE})
        self.assertTrue(o.isVisible())
        pane = o.panes[0]
        self.assertTrue(pane.windowFlags() & QtCore.Qt.WindowTransparentForInput)
        self.assertEqual(pane.geometry(), app.primaryScreen().geometry())
        self.assertTrue(o.badge.isVisible())
        self.assertIn("Peregrine draws on", o.badge.text)
        circle = o.marks[0]["shape"]
        self.assertAlmostEqual(circle[0], pane.geometry().center().x(), delta=3)     # the screenshot's middle is the screen's
        self.assertFalse(pane.grab().isNull())                                       # every kind paints, label included
        until_qt(lambda: not o.isVisible(), 3)                                       # faded away by itself
        self.assertEqual(o.marks, [])
        self.assertFalse(o.badge.isVisible())
        o.LIFE = 60
        o.apply({"kind": "circle", "numbers": [10, 10, 5], "label": "", **self.PLACE})
        o.apply({"kind": "clear"})
        until_qt(lambda: not o.isVisible(), 2)


class SleepSettingTest(unittest.TestCase):
    def test_the_checkbox(self):
        nothing, changed = (lambda *_: None), []
        w = Window(COLORS, nothing, nothing, nothing, changed.append, dict(keys.DEFAULTS), nothing)
        self.assertTrue(w.options["sleep"].isChecked())
        w.options["sleep"].click()
        self.assertEqual(changed, ["sleep=off"])
        w.set_option("sleep", True)
        self.assertTrue(w.options["sleep"].isChecked())


class StartingTest(unittest.TestCase):
    def window(self, changed=None):
        nothing = lambda *_: None
        return Window(COLORS, nothing, nothing, nothing, (changed if changed is not None else []).append, dict(keys.DEFAULTS), nothing)

    def test_the_checkbox(self):
        changed = []
        w = self.window(changed)
        self.assertTrue(w.options["listen_at_start"].isChecked())
        w.options["listen_at_start"].click()
        self.assertEqual(changed, ["listen_at_start=off"])

    def test_the_effort(self):
        changed = []
        w = self.window(changed)
        self.assertEqual((w.effort.currentData(), w.effort.currentText(), w.effort.count()), ("low", "Low (default)", 5))
        w.effort.setCurrentIndex(2)
        w.effort.activated.emit(2)
        self.assertEqual(changed, ["effort=high"])
        w.set_option("effort", "max")                               # changed elsewhere: shown, not saved again
        self.assertEqual((w.effort.currentData(), changed), ("max", ["effort=high"]))

    def test_where_it_works(self):
        changed = []
        w = self.window(changed)
        self.assertEqual((w.where.currentData(), w.where.count()), ("", 1))     # one monitor here: no other choice
        w.set_option("desktop", "DP-3")
        self.assertEqual((w.where.currentData(), w.where.count(), changed), ("DP-3", 2, []))
        w.where.activated.emit(0)
        self.assertEqual(changed, ["desktop="])
        w.set_option("desktop", "")
        self.assertEqual(w.where.currentData(), "")

    def test_a_monitor_can_be_picked_when_there_are_two(self):
        class Screen:
            def __init__(self, name):
                self.name, self.manufacturer, self.model = lambda: name, lambda: "Acer", lambda: "XB27" if name == "DP-3" else ""
                self.geometry = lambda: QtCore.QRect(2560 if name == "DP-3" else 0, 0, 2560, 1440)
        with mock.patch.object(QtWidgets.QApplication, "screens", lambda *_: [Screen("DP-3"), Screen("DP-2")]):
            w = self.window()
        self.assertEqual([w.where.itemText(i) for i in (1, 2)], ["A desktop of its own, on the left monitor",
                                                                 "A desktop of its own, on the right monitor (Acer XB27)"])
        self.assertEqual([w.where.itemData(i) for i in range(w.where.count())], ["", "DP-2", "DP-3"])


class SplashTest(unittest.TestCase):
    def setUp(self):
        self.s, self.closed = gui.Splash(app), []
        self.s.closed.connect(lambda: self.closed.append(1))
        self.addCleanup(self.s.close)

    def test_it_stays_until_peregrine_can_hear_and_speak(self):
        self.assertTrue(self.s.isVisible())                         # from the first moment
        self.s.got("voice")                                         # before it is known what to wait for
        self.assertTrue(self.s.isVisible())
        self.s.wait_for("ears", "voice")
        self.s.change("listening", "Loading speech recognition…")
        self.assertTrue(self.s.isVisible())
        self.s.got("ears")
        self.assertEqual((self.s.isVisible(), self.closed), (False, [1]))
        self.s.got("ears")                                          # the microphone was opened again: it stays away
        self.assertEqual((self.s.isVisible(), self.closed), (False, [1]))

    def test_it_goes_when_there_is_nothing_to_wait_for(self):
        for state in ("error", "off", "resting", "stopped"):
            s = gui.Splash(app)
            s.wait_for("ears")
            s.change(state, "Peregrine may not use the microphone yet")
            self.assertFalse(s.isVisible(), state)


class SilentSettingTest(unittest.TestCase):
    def test_the_checkbox_and_the_button(self):
        nothing, changed = (lambda *_: None), []
        w = Window(dict(COLORS, silent="#888888"), nothing, nothing, nothing, changed.append, dict(keys.DEFAULTS), nothing)
        self.assertFalse(w.options["silent"].isChecked())       # never on after a restart
        w.options["silent"].click()
        self.assertEqual(changed, ["silent=on"])
        w.change("silent", "Silent")
        self.assertEqual(w.ears["listen"].text(), "End silent mode")
        w.set_option("silent", False)
        w.change("listening", "Listening")
        self.assertEqual((w.options["silent"].isChecked(), w.ears["listen"].text()), (False, "Listen"))


class EarsTest(unittest.TestCase):
    """Listen, Pause and Off: in the window and in the menu of the icon."""
    STATES = (("listening", ["listen"]), ("resting", ["pause"]), ("stopped", ["off"]), ("off", []), ("silent", []))

    def setUp(self):
        nothing, self.clicked = (lambda *_: None), []
        self.w = Window(ALL, nothing, self.clicked.append, nothing, nothing, dict(keys.DEFAULTS), nothing)
        self.tray = gui.Tray(self.w, self.clicked.append, nothing, ALL)
        self.addCleanup(self.tray.hide)

    def on(self):
        return [[how for how, x in part.ears.items() if x.isChecked()] for part in (self.w, self.tray)]

    def change(self, *status):
        self.w.change(*status)
        self.tray.change(*status)

    def test_one_of_them_shows_the_state(self):
        for state, on in self.STATES:
            self.change(state, "")
            self.assertEqual(self.on(), [on, on], state)
            self.change("thinking", "")                     # what it does meanwhile changes nothing
            self.assertEqual(self.on(), [on, on], state)

    def test_a_click_asks_and_the_answer_shows(self):
        self.change("listening", "")
        for part in (self.w.ears, self.tray.ears):
            for how in ("off", "pause", "listen"):
                part[how].click() if part is self.w.ears else part[how].trigger()
                self.assertEqual(self.on(), [["listen"], ["listen"]])       # not yet
        self.assertEqual(self.clicked, ["off", "pause", "listen"] * 2)

    def open_menu(self, how):
        """What Qt says when the icon is clicked. On a Mac the menu opens with both buttons, and the left one opens the window too."""
        reason = QtWidgets.QSystemTrayIcon.ActivationReason
        self.tray.activated.emit({"left": reason.Trigger, "right": reason.Context}[how])

    def test_the_other_items_work_however_the_menu_was_opened(self):
        said = []
        tray = self.tray = gui.Tray(self.w, self.clicked.append, lambda: None, ALL, said.append)
        self.addCleanup(tray.hide)
        for how in ("left", "right"):
            self.clicked.clear(), said.clear(), self.w.hide()
            for item in tray.menu.actions():
                if item.text() and item.text() != "Quit":
                    self.open_menu(how)
                    item.trigger()
            self.assertEqual((self.clicked, said), (["listen", "pause", "off"], [f"silent={'on' if how == 'left' else 'off'}"]), how)
            self.assertTrue(self.w.isVisible())             # "Open Peregrine"

    def test_after_a_typed_request_it_says_again_that_it_is_deaf(self):
        self.change("stopped", "Off. Click Listen")
        self.change("say", "Done.")
        self.assertIn("Done.", self.w.status.text())
        self.change("finished", "")
        self.assertIn("Click Listen", self.w.status.text())
        self.assertEqual(self.tray.state, "stopped")
        self.change("listening", "Listening")
        self.change("say", "Done.")
        self.change("finished", "")
        self.assertIn("Done.", self.w.status.text())


class VoiceSettingTest(unittest.TestCase):
    def window(self, **conf):
        nothing, self.changed, self.heard = (lambda *_: None), [], []
        return Window(COLORS, nothing, nothing, nothing, self.changed.append, {**keys.DEFAULTS, **conf}, nothing, preview=self.heard.append)

    def chosen(self, w):
        return [name for name, (radio, _) in w.voices.rows.items() if radio.isChecked()]

    def test_the_list_of_voices(self):
        w = self.window()
        self.assertEqual((len(w.voices.rows), self.chosen(w)), (28, ["bm_george"]))
        self.assertEqual(w.voices.rows["bf_emma"][0].text(), "Emma")
        texts = [label.text() for label in w.voices.findChildren(QtWidgets.QLabel)]
        self.assertEqual([t for t in texts if "male" not in t], ["<b>British</b>", "<b>American</b>"])
        self.assertEqual((texts.count("British, male"), texts.count("American, female")), (4, 11))

    def test_choosing_one(self):
        w = self.window()
        w.voices.rows["bf_emma"][0].click()
        self.assertEqual((self.changed, self.heard, self.chosen(w)), (["voice_name=bf_emma"], [], ["bf_emma"]))

    def test_a_preview_changes_nothing(self):
        w = self.window()
        w.voices.rows["af_heart"][1].click()
        self.assertEqual((self.changed, self.heard, self.chosen(w)), ([], ["af_heart"], ["bm_george"]))

    def test_one_set_elsewhere(self):
        w = self.window()
        w.set_option("voice_name", "am_puck")
        self.assertEqual((self.chosen(w), self.changed), (["am_puck"], []))
        w.set_option("voice_name", "ff_siwis")                  # not in the list: shown as it is
        self.assertEqual((self.chosen(w), w.voices.rows["ff_siwis"][0].text()), (["ff_siwis"], "ff_siwis"))
        self.assertEqual(self.chosen(self.window(voice_name="ff_siwis")), ["ff_siwis"])


class SettingsPageTest(unittest.TestCase):
    def setUp(self):
        nothing = lambda *_: None
        self.w = Window(COLORS, nothing, nothing, nothing, nothing, dict(keys.DEFAULTS), nothing)
        self.addCleanup(self.w.hide)
        self.w.show()
        app.processEvents()

    def seen(self, kind):
        return [x for x in self.w.findChildren(kind) if x.isVisible()]

    def test_recognition_survives_chat_and_settings(self):
        panel = self.w.recognition
        self.assertFalse(panel.isVisible())
        cpu = dict(device="cpu", model="small.en", precision="int8", can_retry=True)
        panel.update_device(dict(cpu, state="ready"))
        self.w.change("thinking", "A new task")
        self.assertTrue(panel.retry.isVisible())
        self.assertEqual(panel.badge.text(), "CPU")
        self.assertIn("small.en", panel.toolTip())
        panel.retry.click()
        self.assertFalse(panel.retry.isEnabled())
        self.w.gear.click()
        panel.update_device(dict(cpu, state="failed", reason="Only 300 MiB free."))
        self.assertTrue(panel.isVisible() and panel.retry.isEnabled())
        self.assertIn("300 MiB", panel.description.text())
        panel.update_device(dict(cpu, state="trying"))
        self.assertFalse(panel.retry.isEnabled())
        panel.update_device(dict(cpu, device="cuda", can_retry=False, state="restored"))
        self.assertEqual(panel.badge.text(), "GPU")
        self.assertIn("switched to GPU", panel.description.text())
        self.assertFalse(panel.retry.isVisible())
        panel.update_device(dict(cpu, state="ready", can_retry=False))
        self.assertFalse(panel.retry.isVisible())
        panel.update_device(dict(state="unavailable"))
        self.assertTrue(panel.badge.isHidden())
        self.assertIn("unavailable", panel.description.text())

    def test_the_main_window_has_only_the_conversation(self):
        self.assertEqual({b.accessibleName() or b.text() for b in self.seen(QtWidgets.QAbstractButton)}, {"Listen", "Pause", "Off", "Settings", "Task list"})
        self.assertEqual((self.seen(QtWidgets.QComboBox), self.seen(QtWidgets.QSpinBox)), ([], []))
        self.assertTrue(self.w.chat.isVisible() and self.w.box.isVisible() and self.w.status.isVisible())

    def test_there_and_back(self):
        for back in (self.w.back.click, lambda: app.sendEvent(self.w, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier))):
            self.w.gear.click()
            app.processEvents()
            self.assertFalse(self.w.chat.isVisible())
            self.assertTrue(all(o.isVisible() for o in self.w.options.values()) and self.w.model.isVisible() and self.w.forget.isVisible())
            back()
            app.processEvents()
            self.assertTrue(self.w.chat.isVisible())
        self.w.gear.click()
        self.w.close()
        self.w.bring_up()                                       # opened again: the conversation
        self.assertTrue(self.w.chat.isVisible())

    def test_what_it_watches_and_has_scheduled(self):
        self.w.gear.click()
        app.processEvents()
        self.assertFalse(self.w.busy.isVisible())
        self.w.watching(["Claude"])
        self.assertTrue(self.w.busy.isVisible())
        self.w.watching([])
        self.w.scheduled([("1", "Every day: tidy up")])
        self.assertTrue(self.w.busy.isVisible())
        self.w.scheduled([])
        self.assertFalse(self.w.busy.isVisible())


class BadgeTest(unittest.TestCase):
    def test_the_sign_can_be_dragged_and_stays_there(self):
        from PySide6 import QtGui

        def send(kind, x, y, buttons):
            local = QtCore.QPointF(x, y)
            app.sendEvent(b, QtGui.QMouseEvent(kind, local, local + QtCore.QPointF(b.pos()), QtCore.Qt.LeftButton, buttons,
                                               QtCore.Qt.NoModifier))
        o = Overlay(app)
        self.addCleanup(o.close)
        g = app.primaryScreen().geometry()
        place = {"origin": (g.x(), g.y()), "size": (g.width(), g.height()), "frame": (g.width(), g.height())}
        o.apply({"kind": "ping", "numbers": [50, 50], "label": "", **place})
        b = o.badge
        self.assertEqual((b.x() - g.x(), b.y() - g.y()), (12, 48))                  # top-left, by default
        send(QtCore.QEvent.MouseButtonPress, 5, 5, QtCore.Qt.LeftButton)
        send(QtCore.QEvent.MouseMove, 105, 65, QtCore.Qt.LeftButton)
        send(QtCore.QEvent.MouseButtonRelease, 5, 5, QtCore.Qt.NoButton)
        self.assertEqual(o.badge_at, (112, 108))
        o.apply({"kind": "ping", "numbers": [60, 60], "label": "", **place})
        self.assertEqual((b.x() - g.x(), b.y() - g.y()), (112, 108))                # where the user put it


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
