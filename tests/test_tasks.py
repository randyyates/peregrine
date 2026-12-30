"""The user's list of tasks: written down as they are heard, worked through one by one, and kept."""
import json, os, stat, subprocess, sys, tempfile, time, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from peregrine import actions
from peregrine.agent import Agent
from peregrine.tasks import KEPT, MOST, TOLD, Tasks
from peregrine.watcher import EVERY, LIFE, Claude
from tests import test_watcher
from tests.test_agent import FakeDesktop, FakePlanner, until
from tests.test_silence import RUN, SETUP

states = lambda t: [(r["n"], r["state"]) for r in t.rows()]


class ParseTest(unittest.TestCase):
    def test_the_commands(self):
        for line, args in (('task "Book the dentist"', ["", "", ["Book the dentist"]]),
                           ('task "Book the dentist" "Tuesday, for two"', ["", "", ["Book the dentist", "Tuesday, for two"]]),
                           ('task "Book it" ["Tuesday, for two"]', ["", "", ["Book it", "Tuesday, for two"]]),
                           ('task "12 eggs"', ["", "", ["12 eggs"]]), ('task "done"', ["", "", ["done"]]),
                           ('task 3 done', [3, "done", []]), ('task "3" now', [3, "now", []]), ("task done", ["", "done", []]),
                           ('task needs "a day"', ["", "needs", ["a day"]]), ('task 3 "Call the dentist"', [3, "", ["Call the dentist"]]),
                           ("task all gone", ["all", "gone", []])):
            self.assertEqual(actions.parse(line), ("task", args), line)
        self.assertEqual(actions.parse('tasks "show"'), ("tasks", ["show"]))
        for line in ("task", "task 3", 'task ""', "task all now", 'task all "x"', "task 3 later", 'task 3 needs "a" "b"', "tasks", "tasks later"):
            with self.assertRaises(ValueError, msg=line):
                actions.parse(line)

    def test_showing_it_by_voice(self):
        for said, shows in (("Show me the task list.", True), ("Peregrine, open your task list", True), ("Hide the task list, please.", False)):
            self.assertEqual(bool(actions.LIST.fullmatch(actions.plain(said))[1]), shows, said)
        for said in ("Put milk on the task list", "Show me the tasks in Nova", "Open the list"):
            self.assertIsNone(actions.LIST.fullmatch(actions.plain(said)), said)


class TasksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path, self.now = self.tmp.name + "/task-list.json", 1000.0
        self.t = self.open()
        self.t.go()

    def open(self):
        return Tasks(file=lambda: self.path, clock=lambda: self.now)

    def test_it_outlives_a_restart(self):
        for n in "abcd":
            self.t.add(n, f"details of {n}")
        self.t.set(1, "done"); self.t.set(2, "now"); self.t.set(3, "needs", "a colour")
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        t = self.open()
        self.assertEqual(states(t), [(2, "waiting"), (3, "needs"), (4, "waiting"), (1, "done")])    # nobody is at it any more
        self.assertIsNone(t.next())                         # only shown, until the user has said something
        self.assertIn("when you next say", t.held())
        t.spoken()
        self.assertEqual((t.next()["n"], t.next()["details"], t.held()), (2, "details of b", ""))
        for text in ("", "[]", '{"tasks": [{"n": 1}, 3]}', '{"tasks": 5}'):
            with open(self.path, "w") as f:
                f.write(text)
            self.assertEqual(self.open().rows(), [])

    def test_nothing_is_saved_without_history(self):
        t = Tasks()
        t.add("a")
        self.assertEqual(os.listdir(self.tmp.name), ["task-list.json"])

    def test_the_same_task_is_on_it_once(self):
        self.assertTrue(self.t.add("Book the dentist")[1])
        self.assertFalse(self.t.add("book the dentist.", "on Tuesday")[1])
        self.assertEqual((len(self.t.rows()), self.t.get(1)["details"]), (1, "on Tuesday"))
        self.t.set(1, "done")
        self.assertTrue(self.t.add("Book the dentist")[1])  # again, another time

    def test_the_sheet_for_the_phone(self):
        for name in ("One", "Two", "Three"):
            self.t.add(name, "private details", "his words")
        self.t.set(2, "needs", "Which day?")
        self.t.set(1, "done")
        self.assertEqual(self.t.sheet()["list"], [{"n": 2, "name": "Two", "state": "needs", "note": "Which day?"},
                                                  {"n": 3, "name": "Three", "state": "waiting", "note": ""},
                                                  {"n": 1, "name": "One", "state": "done", "note": ""}])
        self.t.pause("you said stop")
        self.assertEqual(self.t.sheet()["held"], "Paused: you said stop")

    def test_order_and_removal(self):
        for n in "abcd":
            self.t.add(n)
        self.t.set(2, "done")
        self.t.move(4, -1)
        self.assertEqual([r["n"] for r in self.t.rows()], [1, 4, 3, 2])
        self.t.move(1, 1); self.t.move(3, 1)
        self.assertEqual([r["n"] for r in self.t.rows()], [4, 1, 3, 2])
        self.t.move(3)
        self.assertEqual([r["n"] for r in self.t.rows()], [3, 4, 1, 2])
        self.t.remove(4); self.t.remove("done")
        self.assertEqual([r["n"] for r in self.t.rows()], [3, 1])
        self.t.remove("all")
        self.assertEqual((self.t.rows(), self.t.note()), ([], "[The user's task list is empty.]\n"))
        for wrong in (lambda: self.t.remove(9), lambda: self.t.set(9, "done"), lambda: self.t.move(9, 1)):
            with self.assertRaisesRegex(ValueError, "no task has number 9"):
                wrong()

    def test_what_the_model_is_told_stays_short(self):
        for n in range(MOST):
            self.t.add(f"task {n} " + "long " * 40)
        with self.assertRaisesRegex(ValueError, "open tasks"):
            self.t.add("one more")
        self.assertIn(f"and {MOST - TOLD} more", self.t.note())
        self.assertLess(len(self.t.note()), TOLD * 120 + 200)
        self.t.set("all", "done")
        self.assertEqual(len(self.t.rows()), KEPT)
        self.now += 25 * 3600
        self.t.add("fresh")
        self.assertEqual(len(self.t.rows()), 1)

    def test_a_stop_holds_until_told_to_go_on(self):
        self.t.pause("you said stop")
        self.assertEqual(self.t.held(), "")                 # nothing waits
        self.t.add("a"); self.t.add("b"); self.t.set(1, "now")
        self.t.pause("you said stop")
        self.t.spoken()
        self.assertEqual((self.t.next(), states(self.t)[0], self.t.held()), (None, (1, "waiting"), "Paused: you said stop"))
        self.assertIn("paused (the user said stop)", self.t.note())
        self.assertEqual(self.open().held(), "Paused: you said stop")
        self.t.go()
        self.assertEqual(self.t.next()["n"], 1)


class HandedTest(test_watcher.Base):
    session, says = test_watcher.ClaudeTest.session, test_watcher.ClaudeTest.says

    def watcher(self, **sources):
        w = super().watcher(**sources)
        self.t = Tasks()
        w.happened, w.forgotten = self.t.heard, self.t.unwatched
        return w

    def hand(self):
        self.session("busy")
        w = self.watcher(claude=Claude(self.home))
        self.t.add("Fix the gate")
        self.t.follow(1, w.add("claude", "garden"), w.tie("Claude in garden"))
        self.assertEqual(self.t.rows()[0]["says"], "With Claude in garden")
        return w

    def test_it_is_done_when_the_session_is(self):
        w = self.hand()
        self.session("waiting")
        self.look(w)
        self.assertEqual(self.t.rows()[0]["says"], "Needs you: Claude in garden needs an answer from you.")
        self.session("busy")
        self.look(w)
        self.assertEqual(states(self.t), [(1, "handed")])
        self.session("idle", last=[self.says({"type": "text", "text": "Shall I commit it?"})])
        self.look(w)
        self.assertEqual((states(self.t), w.labels()), ([(1, "needs")], ["Claude in garden"]))      # its answer is waited for
        self.session("busy", last=[self.says({"type": "text", "text": "All done."})])
        self.look(w)
        self.assertEqual(states(self.t), [(1, "handed")])
        self.session("idle", last=[self.says({"type": "text", "text": "All done."})])
        self.look(w)
        self.assertEqual((states(self.t), w.labels()), ([(1, "done")], []))
        self.assertFalse(w.still({"kind": "claude", "id": self.t.list[0]["watch"][1], "state": "waiting", "label": "Claude in garden"}, 9))
        self.session("busy")                                # at work again before that was told
        w.still({"kind": "claude", "id": self.t.list[0]["watch"][1], "state": "idle", "label": "Claude in garden"}, 9)
        self.assertEqual(states(self.t), [(1, "handed")])

    def test_closed_forgotten_or_never_answered(self):
        w = self.hand()
        os.unlink(f"{self.home}/sessions/{os.getpid()}-garden.json")
        self.look(w)
        self.assertEqual(self.t.rows()[0]["says"], "Needs you: Claude in garden has been closed.")
        w = self.hand()
        w.forget("garden")
        self.assertEqual((states(self.t), self.t.list[0]["watch"]), ([(1, "handed")], None))
        w = self.hand()
        self.session("idle", last=[self.says({"type": "text", "text": "Shall I?"})])
        self.look(w)
        self.assertEqual(self.look(w, 1, LIFE + 1), [])     # said once, and on the list since
        self.assertEqual((states(self.t), w.labels()), ([(1, "needs")], []))

    def test_across_a_restart(self):
        w = self.hand()
        path = self.home + "/task-list.json"
        self.t.file = lambda: path
        self.t.save()
        self.session("idle", last=[self.says({"type": "text", "text": "All done."})])
        w = super().watcher(claude=Claude(self.home))
        t = Tasks(file=lambda: path)
        w.happened = t.heard
        t.check(w.list)
        self.assertEqual(states(t), [(1, "handed")])
        self.look(w)
        self.assertEqual(states(t), [(1, "done")])
        t.follow(1, "Claude in garden", ("claude", "gone"))
        t.check([])
        self.assertIn("lost sight of Claude in garden", t.rows()[0]["says"])


class FakeWatcher:
    def add(self, kind, name, keep=False): return "Claude in garden"
    def tie(self, label): return "claude", "7"


class AgentTasksTest(unittest.TestCase):
    def make(self, *replies):
        self.shown = []
        d, self.p = FakeDesktop(), FakePlanner(*replies)
        a = Agent(d, self.p, lambda *s: self.shown.append(s))
        a.tasks, a.watcher = Tasks(), FakeWatcher()
        return a, d

    def finish(self, a, most=9):
        """As the app does it. Returns how many tasks it began by itself."""
        n = 0
        while True:
            until(lambda: not a.job and not a.acting and a.jobs.empty())
            if not a.go_on():
                return n
            n += 1
            self.assertLess(n, most, "it goes round and round")

    def test_several_in_one_breath_are_done_one_by_one(self):
        a, d = self.make(['task "Do a"', 'task "Do b" "with care"', 'task "Do c"', "press a", "done"], ["press b", "done"], ["press c"], ["done"])
        a.final("do a, then b with care, and c")
        self.assertEqual(self.finish(a), 2)
        self.assertEqual([k for _, k in d.ran], ["a", "b", "c"])
        self.assertEqual([s for _, s in states(a.tasks)], ["done"] * 3)
        self.assertEqual(len(self.p.asked), 4)              # not one reply more than the work takes
        self.assertNotIn("task list", self.p.asked[0])      # empty: it costs nothing
        self.assertIn("Task 2: Do b. with care", self.p.asked[1])
        self.assertIn("3 waiting: Do c", self.p.asked[1])
        self.assertIn("do a, then b with care, and c", self.p.asked[1])

    def test_questions_and_chat_leave_it_alone(self):
        a, d = self.make(['say "Four."', "done"])
        a.final("what is two and two")
        self.assertEqual((self.finish(a), a.tasks.rows()), (0, []))

    def test_an_early_plan_writes_nothing_down(self):
        a, d = self.make(['task "Do a"', "press a", "done"], ['task "Do a"', "press a", "done"])
        a.maybe("do a")
        until(lambda: self.p.asked)
        time.sleep(0.05)
        self.assertEqual(a.tasks.rows(), [])
        a.resume()
        a.final("do a now")
        self.finish(a)
        self.assertEqual((states(a.tasks), [k for _, k in d.ran]), ([(1, "done")], ["a"]))

    def test_talking_on_while_it_writes_loses_no_task_and_doubles_none(self):
        a, d = self.make(['task "Do a"', "SLOW", 'task "Do b"', "press a", "done"], ['task "do a"', 'task "Do c"', 'say "On the list."', "done"],
                         ["press a", "done"], ["press b", "done"], ["press c", "done"])
        a.final("do a and b")
        until(lambda: a.tasks.rows())
        a.maybe("and also c")
        a.final("and also c")
        self.finish(a)
        self.assertEqual([r["name"] for r in reversed(a.tasks.rows())], ["Do a", "Do b", "Do c"])
        self.assertIn("nothing else of that reply", self.p.asked[1])
        self.assertEqual([k for _, k in d.ran][-2:], ["b", "c"])

    def test_the_first_half_is_not_lost_with_a_false_start_of_the_second(self):
        a, d = self.make(["SLOW", "press a", "done"], ["SLOW", "press a", "done"], ["press b", "done"])
        a.final("do a")
        until(lambda: self.p.asked)
        a.maybe("and")                                      # joined to it, and then taken back
        a.resume()
        a.final("and then b")
        until(lambda: d.ran)
        self.assertIn("The user said: do a and then b", self.p.asked[-1])

    def test_the_user_comes_first_and_the_task_goes_on_after(self):
        a, d = self.make(["press a", "SLOW", "SLOW", "press x", "done"], ['say "Noon."', "done"], ["press b", "done"])
        a.tasks.go()
        a.tasks.add("Do a")
        self.assertTrue(a.go_on())
        until(lambda: d.ran)
        self.assertFalse(a.go_on())
        a.final("what time is it")
        until(lambda: ("say", "Noon.") in self.shown and not a.job)
        self.assertEqual(states(a.tasks), [(1, "now")])     # not finished by the answer to something else
        self.assertIn("at task 1", self.p.asked[1])
        self.assertIn("Task 1 comes back to you by itself", self.p.asked[1])
        self.assertEqual(self.finish(a), 1)
        self.assertIn("You were at it before", self.p.asked[2])
        self.assertEqual((states(a.tasks), [k for _, k in d.ran]), ([(1, "done")], ["a", "b"]))

    def test_its_words_are_not_joined_to_the_users(self):
        a, d = self.make(["SLOW", "press a"], ["done"])
        a.tasks.go(); a.tasks.add("Do a"); a.go_on()
        until(lambda: self.p.asked)
        a.maybe("what now"); a.final("what now")
        until(lambda: len(self.p.asked) == 2)
        self.assertIn("The user said: what now", self.p.asked[1])

    def test_nothing_is_tried_again_and_again(self):
        for reply, says in ((['say "Which day?"'], "Which day?"), (['task needs "a day"', 'say "Which day?"', "done"], "a day"), (["task waiting", "done"], "put it off"),
                            (["ignore"], "could not finish"), ([], None)):
            a, d = self.make(reply, reply)
            if says is None:
                self.p.ask = lambda *x: 1 / 0
            a.tasks.go(); a.tasks.add("Do a"); a.tasks.add("Do b")
            n = self.finish(a)
            self.assertEqual(n, 2 if says else 1, reply)    # after a failure of its own it waits
            self.assertEqual(a.tasks.get(1)["state"], "needs", reply)
            self.assertIn(says or "It failed", a.tasks.get(1)["note"])
        self.assertEqual(a.tasks.held(), "Paused: something went wrong")

    def test_only_spoken_so_far(self):
        a, d = self.make(['say "I have looked."'], ["done"], ['say "Hm."'], ['say "Hm."'])
        a.tasks.go(); a.tasks.add("Do a"); a.tasks.add("Do b")
        self.finish(a)
        self.assertIn("Task 1 is still in progress", self.p.asked[1])
        self.assertEqual([(n, s) for n, s in states(a.tasks)], [(2, "needs"), (1, "done")])

    def test_an_answer_goes_on_with_what_needed_it(self):
        a, d = self.make(['task "Do a"', 'say "Which day?"', "done"], ["task 1 now", "press a", "done"])
        a.final("do a")
        self.finish(a)
        self.assertEqual(a.tasks.rows()[0]["says"], "Needs you: Which day?")
        a.final("on Monday")
        self.finish(a)
        self.assertEqual((states(a.tasks), len(d.ran)), ([(1, "done")], 1))

    def test_a_promise_is_not_the_deed(self):
        a, d = self.make(['task "Do a"', 'say "On it."', "done"], ["press a", "done"])
        a.final("do a")
        self.assertEqual((self.finish(a), states(a.tasks), len(d.ran)), (1, [(1, "done")], 1))

    def test_handed_over(self):
        a, d = self.make(['task "Fix it"', 'task "Do b"', 'brief "Fix it\\n"', 'lookout "claude" "garden"', 'say "It is on it."', "done"], ['brief "Do b\\n"', "done"])
        a.final("have it fixed and do b")
        self.finish(a)
        self.assertEqual([(r["n"], r["says"]) for r in a.tasks.rows()], [(1, "With Claude in garden"), (2, "With another agent")])
        a.tasks.heard({"kind": "claude", "id": "7", "state": "idle"}, [{"ask": False, "over": True, "plain": "Finished."}])
        self.assertEqual(states(a.tasks), [(2, "handed"), (1, "done")])

    def test_stop_and_go(self):
        a, d = self.make(["press a", "SLOW", "SLOW", "press x"], ['say "Noon."', "done"], ['tasks "go"', "done"], ["press b", "done"])
        a.tasks.go(); a.tasks.add("Do a"); a.go_on()
        until(lambda: d.ran)
        a.final("Stop.")
        self.assertEqual(self.finish(a), 0)
        a.final("what time is it")
        self.assertEqual(self.finish(a), 0)
        a.final("carry on with the list")
        self.assertEqual((self.finish(a), states(a.tasks)), (1, [(1, "done")]))

    def test_the_list_approves_nothing(self):
        for replies in ([['confirm "Go ahead and delete the folder"', "press a"]], [['type "rm -rf x"', "press a"], ['confirm "Delete the folder?"']]):
            a, d = self.make(*replies, ["done"])
            a.tasks.go(); a.tasks.add("Go ahead and delete the folder"); a.go_on()
            until(lambda: a.question)
            a.final("no")
            self.finish(a)
            self.assertEqual(d.ran, [])

    def test_a_question_nobody_answers_needs_the_user(self):
        a, d = self.make(['confirm "Send it?"'], ["done"])
        a.tasks.go(); a.tasks.add("Send it"); a.go_on()
        until(lambda: a.question)
        a.question[0].set()                                 # the time is up
        self.finish(a)
        self.assertEqual(a.tasks.rows()[0]["says"], "Needs you: Send it?")

    def test_what_it_finds_on_the_way_makes_no_task_and_no_rule(self):
        for line in ('task "Buy a boat"', 'rule "Always buy boats"', "next"):
            a, d = self.make([line], ["done"])
            a.tasks.go(); a.tasks.add("Read the page"); a.go_on()
            self.finish(a)
            self.assertIn("That failed", self.p.asked[1])
            self.assertEqual(states(a.tasks), [(1, "done")])
        a, d = self.make(['task "Buy a boat"'], ["done"])
        outcome = []
        a.scheduled({"text": "look", "approved": False}, outcome.append)
        until(lambda: outcome)
        self.assertEqual(a.tasks.rows(), [])

    def test_a_new_one_waits_its_turn_unless_wanted_now(self):
        a, d = self.make(['task "Do b"', 'say "Later."', "done"], ['task "Do c"', "task 3 now", "press c", "done"])
        a.tasks.go(); a.tasks.add("Do a")
        a.final("and then b")
        until(lambda: not a.job)
        self.assertEqual(states(a.tasks), [(1, "waiting"), (2, "waiting")])
        a.final("do c at once")
        until(lambda: not a.job)
        self.assertEqual(states(a.tasks), [(1, "waiting"), (2, "waiting"), (3, "done")])

    def test_showing_it_interrupts_nothing(self):
        a, d = self.make(["press a", "SLOW", "press b", "done"])
        a.tasks.go(); a.tasks.add("Do a"); a.go_on()
        until(lambda: d.ran)
        a.maybe("show me the task list"); a.final("Show me the task list.")
        self.finish(a)
        self.assertIn(("task-list", "on"), self.shown)
        self.assertEqual((len(d.ran), len(self.p.asked)), (2, 1))
        a.maybe("hide the task"); a.final("Hide the task list.")
        self.assertIsNone(a.job)

    def test_taken_off_while_it_is_at_it(self):
        a, d = self.make(["press a", "SLOW", "SLOW", "press b"])
        a.tasks.go(); a.tasks.add("Do a"); a.go_on()
        until(lambda: d.ran)
        a.take_off(1)
        self.assertEqual((self.finish(a), len(d.ran), a.tasks.rows()), (0, 1, []))


class WindowTest(unittest.TestCase):
    def test_the_list_in_the_window(self):
        from tests.test_gui import COLORS, QtWidgets, Window, app, keys
        done, saved, no = [], [], lambda *_: None
        w = Window(COLORS, no, no, no, saved.append, dict(keys.DEFAULTS), no, tasks=lambda *a: done.append(a))
        w.show()
        t = Tasks(w.tasks.show_tasks)
        self.assertEqual((w.tasks.why.text(), w.tasks.scroll.isVisible()), (w.tasks.EMPTY, False))
        for n in ("a", "b", "c", "d " + "long words " * 9):
            t.add(n)
        t.set(1, "done")
        for _ in range(5):
            app.processEvents()
        buttons = {b.accessibleName(): b for b in w.tasks.findChildren(QtWidgets.QToolButton) if b.isVisible()}
        self.assertEqual({n for n in buttons if ": a" in n or ": b" in n}, {"Remove: a", "Move up: b", "Move down: b", "Remove: b"})
        self.assertFalse(buttons["Move up: b"].isEnabled())
        for name in ("Move down: b", "Move up: c", "Remove: a"):
            buttons[name].click()
        w.tasks.go.click()
        self.assertEqual(done, [("down", 2), ("up", 3), ("remove", 1), ("go", 0)])
        self.assertTrue(w.list_button.text().endswith(" 3"))
        for label in w.tasks.findChildren(QtWidgets.QLabel):
            if label.isVisible() and label.wordWrap() and label is not w.tasks.why:
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), label.text())      # nothing is cut off
        w.list_button.click()
        self.assertEqual((saved, w.tasks.isVisible()), (["task_list=off"], False))
        w.set_option("task_list", True)
        self.assertTrue(w.tasks.isVisible() and w.list_button.isChecked())
        self.assertFalse(Window(COLORS, no, no, no, no, dict(keys.DEFAULTS, task_list=False), no).tasks.isVisibleTo(w))
        w.hide()


APP = r"""
def play():
    until(lambda: "hear" in box and "on" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    out, names = {}, lambda: [r["name"] + " " + r["state"] for r in app.box_tasks.rows()]
    if RUNS == 1:
        model.replies = [['task "Do a"', 'task "Do b"', 'task "Do c"', "press a", 'say "A is done."', "done"], ["press b", "done"], ['say "Which day for c?"']]
        box["d"].shortcut()
        until(lambda: ("listening", "Listening") in statuses or box.get("open"))
        box["hear"]({"ev": "ready"})
        say("Do a and b and c for me.")
        until(lambda: len([o for o in spoken if "say" in o]) == 1 and "Do a done" in names())
        out["while it speaks"] = names()
        time.sleep(1)
        out["and still"] = names()
        box["voice"]._event({"ev": "start", "text": "A is done.", "secs": 0.1})
        box["voice"]._event({"ev": "done", "n": box["voice"].n})
        end = time.monotonic() + 9
        while "Do c needs" not in names() and time.monotonic() < end:
            time.sleep(0.05)
        say("Hide the task list.", early=False)
        until(lambda: not keys.settings()["task_list"])
        model.replies = [['task "Do d"', 'say "Later."']]
        box["on"]["Ask"]("one more")
        until(lambda: "Do d now" in names())
        app.box_tasks.rest()
    else:
        out["hidden"] = not box["window"].tasks.isVisibleTo(box["window"])
        time.sleep(3)
        out["not by itself"] = names(), len(model.asked)
        model.replies = [['say "Good morning."'], ["press d", "done"]]
        box["on"]["Ask"]("good morning")
        until(lambda: any(o.get("say") == "Good morning." for o in spoken))     # the voice has it, not only the pill
        box["voice"]._event({"ev": "start", "text": "Good morning.", "secs": 0.1})
        box["voice"]._event({"ev": "done", "n": box["voice"].n})
        end = time.monotonic() + 9
        while "Do d done" not in names() and time.monotonic() < end:
            time.sleep(0.05)
    out.update(names=names(), ran=[k for _, k in box["d"].ran], asked=model.asked)
    if RUNS == 2:
        box["on"]["ClearHistory"]()
        until(lambda: ("idle", "History cleared") in statuses)
        out["cleared"] = names()
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""
KEEP = r"""
class Kept(app.Tasks):
    def __init__(self, *a): super().__init__(*a); app.box_tasks = self
app.Tasks = Kept
"""


class AppTest(unittest.TestCase):
    def test_the_whole_app_works_through_the_list_and_keeps_it(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_VAULT": home + "/vault", "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            out = []
            for n in (1, 2):
                run = subprocess.run([sys.executable, "-c", f"RUNS = {n}\n" + SETUP + KEEP + APP + RUN], env=env, capture_output=True, text=True, timeout=50,
                                     stdin=subprocess.DEVNULL)
                line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
                self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
                out.append(json.loads(line.split("RESULT ", 1)[1]))
            self.assertFalse(os.path.exists(home + "/vault/.peregrine/task-list.json"))
        one, two = out
        self.assertEqual(one["while it speaks"], ["Do b waiting", "Do c waiting", "Do a done"])
        self.assertEqual(one["and still"], one["while it speaks"])                  # it waits until it has been heard
        self.assertEqual((one["ran"], one["names"][:2]), (["a", "b"], ["Do c needs", "Do d waiting"]))
        self.assertTrue(two["hidden"])
        self.assertEqual(two["not by itself"], [one["names"], 0])
        self.assertIn("4 waiting: Do d", two["asked"][0])                           # a new conversation knows of it
        self.assertEqual((two["ran"], two["names"][:2], two["cleared"]), (["d"], ["Do c needs", "Do d done"], []))


if __name__ == "__main__":
    unittest.main()
