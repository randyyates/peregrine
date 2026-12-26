"""One agent talks, and others work: one for each job, at the same time."""
import json, os, threading, time, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")
from unittest import mock
from peregrine import actions, duo, planner, turns
from peregrine.duo import Talker, Worker, parse
from tests.test_agent import FakeDesktop, FakePlanner, until


class Gate(FakePlanner):
    """A model that waits at a line WAIT until the test lets it go on."""
    def __init__(self, *replies):
        super().__init__(*replies)
        self.go, self.at = threading.Event(), threading.Event()

    def ask(self, text, jpeg, on_line, cancelled):
        def line(l):
            if l == "WAIT":
                self.at.set()
                self.go.wait(3)
                self.go.clear()
                return True
            return on_line(l)
        return super().ask(text, jpeg, line, cancelled)


class Windows(type(FakeDesktop())):
    """A desktop with a window for each app: what is done lands in the one in front."""
    def __init__(self):
        super().__init__({})
        self.log, self.now, self.gone, self.looks, self.doing = [], "Desk", set(), {}, 0

    def front(self): return (self.now, self.now, 0, 0, 2560, 1440)
    def active(self): return self.front()[1:]
    def glimpse(self, area): return f"{self.now} {self.looks.get(self.now, 0)}".encode()

    def raise_window(self, window):
        if window in self.gone:
            return False
        self.now = window
        return True

    def run(self, verb, args, cancelled):
        self.doing += 1
        assert self.doing == 1, "two at once"
        time.sleep(0.01)
        if verb == "open":
            self.now = args[0]
        self.log.append((self.now, verb, *args))
        super().run(verb, args, cancelled)
        self.doing -= 1


class DuoTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(turns.sight, "changed", lambda a, b: a != b)
        patch.start()
        self.addCleanup(patch.stop)

    def make(self, talk, work=(), side=None, crew=None, most=5, desktop=None):
        """work: the turns of the first work agent; crew: those of each, in the order of the jobs."""
        self.shown = []
        show = lambda *s: self.shown.append(s)
        self.d, self.talk = desktop or FakeDesktop(), Gate(*talk)
        self.minds = [Gate(*turns_) for turns_ in (crew if crew is not None else [work])]
        self.work, left = self.minds[0] if self.minds else Gate(), list(self.minds)
        self.t = Talker(self.d, lambda screen: Worker(screen, left.pop(0) if left else Gate(), show), self.talk, show,
                        side=side or (lambda text, cancelled: {"text": "nothing"}), most=lambda: most)
        self.w = self.t.crew[0]
        return self.t

    def job(self, n):
        return next(w for w in self.t.works if w.n == n)

    def said(self):
        return [t for s, t in self.shown if s == "say"]

    def rest(self):
        until(lambda: not self.t.busy() and not self.t.working() and self.t.jobs.empty())

    def test_the_whole_way(self):
        t = self.make([['work "Find the flight and read out its gate"', 'say "On it."'], ['say "Gate B12, sir."']],
                      [["click 1 2"], ['say "The gate is B12."', "done"]])
        t.final("which gate is my flight")
        until(lambda: len(self.said()) == 2)
        self.rest()
        self.assertEqual((self.said(), self.d.ran), (["On it.", "Gate B12, sir."], [("click", 1, 2)]))
        self.assertEqual(self.talk.pics, [None, None])                  # it never sees the screen
        self.assertTrue(self.work.asked[0].split("The user said: ")[1].startswith("which gate is my flight\n"))      # the exact words
        self.assertIn("Find the flight and read out its gate", self.work.asked[0])
        self.assertIn("The gate is B12.", self.talk.asked[1])
        self.assertIn("1. Find the flight", self.talk.asked[1])

    def test_talking_goes_on_while_it_works(self):
        t = self.make([['work "a long job"'], ['say "Quite well."', "done"], ['say "Done, sir."']],
                      [["click 1 2", "WAIT", "click 3 4", 'say "All done."', "done"]])
        t.final("do the long job for me")
        until(self.work.at.is_set)
        t.final("how are you today")
        until(lambda: self.said() == ["Quite well."])
        self.assertIn("running for", self.talk.asked[1])
        self.assertEqual(self.d.ran, [("click", 1, 2)])
        self.work.go.set()
        until(lambda: len(self.said()) == 2)
        self.assertEqual(self.d.ran, [("click", 1, 2), ("click", 3, 4)])        # and was not disturbed

    def test_a_correction_goes_into_the_running_job(self):
        t = self.make([['work "book the table for six"'], ['add 1 "seven, not six"'], ['say "Booked."']],
                      [["click 1 2", "WAIT", "click 3 4"], ["click 5 6", 'say "Booked for seven."', "done"]])
        t.final("book a table for six")
        until(self.work.at.is_set)
        t.final("make that seven")
        until(lambda: self.w.job and self.w.job.notes)
        self.work.go.set()
        until(lambda: self.said())
        self.assertEqual(self.d.ran, [("click", 1, 2), ("click", 5, 6)])        # what was planned before it is dropped
        self.assertIn("seven, not six (the user's exact words: make that seven)", self.work.asked[1])

    def test_a_correction_in_the_last_moment_is_not_lost(self):
        t = self.make([['work "book it"'], ['add 1 "for seven"']], [["click 1 2", "WAIT", "done"], ["click 3 4", "done"]])
        t.final("book a table there")
        until(self.work.at.is_set)
        t.final("make that seven")
        until(lambda: self.w.job and self.w.job.notes)
        self.work.go.set()
        until(lambda: len(self.d.ran) == 2)
        self.assertIn("for seven", self.work.asked[1])

    def test_two_jobs_overlap(self):
        t = self.make([['work "file search" "search the computer"'], ['work "music" "play guitar music"', "done"], ['say "The music is on."'],
                       ['say "Found it."']],
                      crew=[[["WAIT", 'say "Found it."', "done"]], [["click 3 4", 'say "It plays."', "done"]]])
        t.final("search the whole computer for that folder")
        until(self.minds[0].at.is_set)
        t.final("switch the music to guitar")
        until(lambda: self.said() == ["The music is on."])              # it did not wait for the search
        self.assertEqual([(w.n, w.subject, w.state) for w in t.works], [(1, "file search", "running"), (2, "music", "done")])
        self.assertIn("1. file search", self.talk.asked[1])
        self.assertIn("[News of job 2, music: It plays.]", self.talk.asked[2])
        self.assertIn("name its subject", self.talk.asked[2])
        self.assertIn("by other work agents: 1. file search", self.minds[1].asked[0])
        self.minds[0].go.set()
        until(lambda: len(self.said()) == 2)
        self.assertNotIn("name its subject", self.talk.asked[3])         # nothing else is in hand
        self.rest()

    def test_an_addition_reaches_its_own_job(self):
        t = self.make([['work "table" "book a table"', 'work "music" "play music"'], ['add 1 "for seven"', 'add 2 "louder"']],
                      crew=[[["WAIT", "click 9 9"], ["click 5 6", "done"]], [["WAIT", "click 9 9"], ["done"]]])
        t.final("book a table, and play some music")
        until(lambda: all(m.at.is_set() for m in self.minds))
        t.final("make it seven, and louder")
        until(lambda: all(w.job.notes for w in t.works))
        for m in self.minds:
            m.go.set()
        self.rest()
        self.assertIn("for seven", self.minds[0].asked[1])
        self.assertIn("louder", self.minds[1].asked[1])
        self.assertNotIn("louder (the", self.minds[0].asked[1])
        self.assertNotIn(("click", 9, 9), self.d.ran)

    def test_an_approval_reaches_its_own_job(self):
        t = self.make([['work "letter" "send the letter"', 'work "old files" "delete the old files"']],
                      crew=[[["WAIT", 'confirm "Send it to Dana?"'], ["press f5", "done"]], [["WAIT", 'confirm "Delete three files?"'], ["done"]]])
        t.final("send the letter and delete the old files")
        until(lambda: all(m.at.is_set() for m in self.minds))
        self.minds[0].go.set()
        until(lambda: t.question)
        self.minds[1].go.set()
        time.sleep(0.2)
        asked = lambda: [x for s, x in self.shown if s == "confirm"]
        self.assertEqual(asked(), ["About letter: Send it to Dana?"])   # one question at a time, and it says for what
        self.assertEqual(t.asking, asked()[0])
        t.final("Yes.")
        until(lambda: len(asked()) == 2)
        until(lambda: self.job(1).state == "done")
        t.final("No.")
        self.rest()
        self.assertEqual(self.d.ran, [("press", "f5")])
        self.assertIn("The user said yes", self.minds[0].asked[1])
        self.assertIn("did not agree", self.minds[1].asked[1])

    def test_an_answer_that_is_a_wish_of_its_own_gets_its_own_job(self):
        t = self.make([['work "letter" "send the letter"'], ['work "music" "play music"', "done"]],
                      crew=[[['confirm "Send it to Dana?"'], ["other"], ["done"]], [["click 3 4", "done"]]])
        t.final("send that letter")
        until(lambda: t.question)
        t.final("put on some music first")
        until(lambda: self.d.ran)
        self.rest()
        self.assertIn("when job 1, letter, asked them", self.talk.asked[1])
        self.assertIn("put on some music first", self.minds[0].asked[2])

    def test_stopping_one_job_while_another_goes_on(self):
        t = self.make([['work "file search" "search"', 'work "music" "play"'], ["drop 1", 'say "Stopped the search."']],
                      crew=[[["WAIT", "click 9 9"]], [["WAIT", "click 5 6", "done"]]])
        t.final("search for it and play music")
        until(lambda: all(m.at.is_set() for m in self.minds))
        t.final("never mind the search for now")
        until(lambda: self.job(1).state == "stopped")
        self.assertEqual(self.job(2).state, "running")
        for m in self.minds:
            m.go.set()
        self.rest()
        self.assertEqual((self.job(2).state, sorted(self.d.ran)), ("done", [("click", 5, 6)]))

    def test_more_jobs_than_may_run_wait(self):
        t = self.make([['work "a" "one"', 'work "b" "two"', 'work "c" "three"']], most=2,
                      crew=[[["WAIT", "click 1 1", "done"]], [["WAIT", "click 2 2", "done"]], [["click 3 3", "done"]]])
        t.final("do these three things")
        until(lambda: all(m.at.is_set() for m in self.minds[:2]))
        time.sleep(0.05)
        self.assertEqual([w.state for w in t.works], ["running", "running", "waiting"])
        self.minds[1].go.set()
        until(lambda: self.job(3).state == "done")
        self.assertEqual(self.job(1).state, "running")
        self.minds[0].go.set()
        self.rest()

    def test_more_for_a_job_that_is_over(self):
        t = self.make([['work "pull requests" "which are ready"'], ['say "Two are ready."'], ['add 1 "merge both"']],
                      crew=[[['say "188 and 201 are ready."', "done"], ["click 1 2", "done"]]])
        t.final("which pull requests are ready")
        until(self.said)
        self.rest()
        t.final("merge them then")
        until(lambda: self.d.ran)
        self.rest()
        self.assertEqual(len(t.works), 1)
        self.assertIn("goes on", self.minds[0].asked[1])                # the same agent, which knows what it found
        self.assertTrue(self.minds[0].asked[1].split("The user said: ")[1].startswith("merge them then"))

    def test_only_a_few_agents_are_kept(self):
        t = self.make([[f'work "j{i}" "x"' for i in range(8)]], most=10)
        t.final("do these eight things")
        until(lambda: len(t.works) == 8 or t.count == 8)
        self.rest()
        until(lambda: len(t.crew) == duo.TALKS + 1)                    # and the one that is ready for the next job
        self.assertEqual(len(self.d.ran), 0)

    # ---- the screen ----
    def test_two_agents_take_turns(self):
        """Each does what belongs together in its own window, whoever is in front."""
        n = 6
        turn = lambda app, i: [f"click {i} 1", f'type "{app}{i}"', "press f5"]
        t = self.make([['work "a" "a"', 'work "b" "b"']], desktop=Windows(), crew=[
            [['open "Kate"', "SLOW"], *[turn("Kate", i) for i in range(n)], ["done"]],
            [['open "Firefox"', "SLOW"], *[turn("Firefox", i) for i in range(n)], ["done"]]])
        t.final("do both of these things")
        self.rest()
        self.assertEqual([w.state for w in t.works], ["done", "done"])
        for app in ("Kate", "Firefox"):
            typed = [x[2] for x in self.d.log if x[1] == "type" and x[2].startswith(app)]
            self.assertEqual({x[0] for x in self.d.log if x[1] == "type" and x[2].startswith(app)}, {app})
            self.assertEqual(typed, [f"{app}{i}" for i in range(n)])     # each once: nothing was in the other's way
        rows = [x for x in self.d.log if x[1] != "open"]
        for i in range(0, len(rows), 3):
            self.assertEqual([x[1] for x in rows[i:i + 3]], ["click", "type", "press"])     # never mixed
            self.assertEqual(len({x[0] for x in rows[i:i + 3]}), 1)

    def two(self, second, first=(["press f1", "done"],), **kw):
        """The first has seen Kate and thinks; the second does its turns; then the first writes its commands."""
        t = self.make([['work "a" "a"', 'work "b" "b"']], desktop=Windows(),
                      crew=[[['open "Kate"'], ["WAIT", *first[0]], *first[1:]], [["WAIT", *second[0]], *second[1:]]], **kw)
        t.final("do both of these things")
        until(lambda: all(m.at.is_set() for m in self.minds))
        self.minds[1].go.set()
        until(lambda: self.job(2).state == "done")
        return t

    def test_its_window_is_brought_back(self):
        self.two([['open "Firefox"', "press f9", "done"]])
        self.assertEqual(self.d.now, "Firefox")
        self.minds[0].go.set()
        self.rest()
        self.assertEqual(self.d.log[-1], ("Kate", "press", "f1"))

    def test_commands_for_a_window_that_another_used_are_not_done(self):
        for second in ([['open "Kate"', "press f9", "done"]], None):
            if second:
                self.two(second, (["press f1"], ["press f2", "done"]))
            else:                                                       # or that looks different now, as when its menu has closed
                self.two([['open "Firefox"', "press f9", "done"]], (["press f1"], ["press f2", "done"]))
                self.d.looks["Kate"] = 1
            self.minds[0].go.set()
            self.rest()
            self.assertNotIn(("Kate", "press", "f1"), self.d.log)
            self.assertEqual(self.d.log[-1], ("Kate", "press", "f2"))
            self.assertIn("go by the new screenshot", self.minds[0].asked[2])

    def test_a_window_that_is_gone(self):
        self.two([['open "Firefox"', "press f9", "done"]], (["press f1"], ['open "Kate"', "press f2", "done"]))
        self.d.gone.add("Kate")
        self.minds[0].go.set()
        self.rest()
        self.assertEqual(self.d.log[-2:], [("Kate", "open", "Kate"), ("Kate", "press", "f2")])

    def test_what_was_approved_is_done_for_the_right_picture(self):
        """The other job used the window during the question: exactly the approved line is done, once, and nobody is asked again."""
        push = 'type "git push\\n"'
        t = self.make([['work "a" "push it"', 'work "b" "b"']], desktop=Windows(),
                      crew=[[['open "Konsole"'], [push], ['confirm "I will push it."'], [push, push], ['confirm "And again?"'], ["done"]],
                            [["WAIT", 'open "Konsole"', "press f9", "done"]]])
        t.final("push that and do the other")
        until(lambda: t.question and self.minds[1].at.is_set())
        self.minds[1].go.set()
        until(lambda: self.job(2).state == "done")
        first = t.question
        t.final("Yes.")
        until(lambda: t.question and t.question is not first)           # the second push needs its own yes
        self.assertEqual([x for x in self.d.log if x[1] == "type"], [("Konsole", "type", "git push\n")])
        t.final("No.")
        self.rest()

    def test_it_lets_go_while_it_thinks_waits_and_watches(self):
        for wait in ("WAIT", "wait 3000", 'live 5 "a change"'):
            t = self.make([['work "a" "a"', 'work "b" "b"']], desktop=Windows(),
                          crew=[[['open "Kate"', "press f1"], [wait, "done"]], [["WAIT", 'open "Firefox"', "press f9", "done"]]])
            t.final("do both of these things")
            until(lambda: len(self.minds[0].asked) == 2 and self.minds[1].at.is_set())
            time.sleep(0.1)
            start = time.monotonic()
            self.minds[1].go.set()
            until(lambda: self.job(2).state == "done")
            self.assertLess(time.monotonic() - start, 1, wait)
            self.assertEqual(self.job(1).state, "running", wait)
            t.stop("")
            self.minds[0].go.set()

    def test_one_that_is_always_in_the_way_does_not_stop_the_other(self):
        """Both work in one window. After two misses in a row a look and its commands are one turn."""
        t = self.make([['work "a" "a"', 'work "b" "b"']], desktop=Windows(),
                      crew=[[['open "Kate"'], *[["SLOW", f"press f{i}"] for i in range(1, 5)], ["done"]],
                            [['open "Kate"'], *[["SLOW", f"press f{i}"] for i in range(5, 9)], ["done"]]])
        misses = []
        with mock.patch.object(turns.Seat, "capture", autospec=True, side_effect=turns.Seat.capture) as capture:
            t.final("do both of these things")
            self.rest()
        misses = [c.args[0].misses for c in capture.call_args_list]
        self.assertLessEqual(max(misses), 2)
        self.assertEqual([w.state for w in t.works], ["done", "done"])

    def test_a_live_watch_looks_again_when_its_window_is_covered(self):
        with mock.patch.object(turns, "PEEK", 0.3):
            t = self.make([['work "a" "a"', 'work "b" "b"'], ['say "It loaded."']], desktop=Windows(),
                          crew=[[['open "Kate"'], ['live 5 "the page"'], ['say "It loaded."', "done"]], [["WAIT", 'open "Firefox"', "press f9", "done"]]])
            t.final("do both of these things")
            until(lambda: len(self.minds[0].asked) == 2 and self.minds[1].at.is_set())
            self.minds[1].go.set()
            until(lambda: self.job(2).state == "done")
            time.sleep(0.6)
            self.assertEqual(self.job(1).state, "running")              # Firefox in front is no change of the page
            self.d.looks["Kate"] = 1
            until(lambda: self.said() == ["It loaded."])

    def test_lookouts_belong_to_their_job(self):
        seen = []

        class Eye:
            def add(self, *args, about=""): seen.append((*args, about)); return "Claude in x"
            def drop(self, about): seen.append(about)
        t = self.make([['work "review" "have it reviewed"'], ["drop 1"]], [['lookout "claude" "x"', "WAIT"]])
        self.w.watcher = Eye()
        t.final("have that reviewed by claude")
        until(self.work.at.is_set)
        t.final("forget about the review")
        until(lambda: len(seen) == 2)
        self.work.go.set()
        self.assertEqual(seen, [("claude", "x", False, "review"), "review"])

    def test_instant_commands_while_it_works(self):
        t = self.make([['work "a" "a"'], ['add 1 "save it"']], [["click 1 2"], ["WAIT", "done"]])
        t.final("do a long thing for me")
        until(self.work.at.is_set)
        t.final("Scroll down.")
        until(lambda: ("wheel", -6) in self.d.ran or ("wheel", 6) in self.d.ran)
        t.final("Save it.")                                             # what is in front may be the job's
        until(lambda: self.job(1).job.notes)
        self.work.go.set()
        self.rest()

    def test_jobs_without_the_screen_run_alongside(self):
        gate, seen = threading.Event(), []

        def side(text, cancelled):
            seen.append(text)
            gate.wait(3)
            return {"text": "It opens at nine."}
        t = self.make([['side "find out when the shop opens"', 'work "open the editor"'], ['say "Nine."']], [["click 1 2", "done"]], side)
        t.final("when does the shop open, and open the editor")
        until(lambda: self.d.ran and seen)
        self.assertIn("when does the shop open", seen[0])
        self.assertEqual(self.said(), [])
        gate.set()
        until(lambda: self.said() == ["Nine."])
        self.assertIn("It opens at nine.", self.talk.asked[1])

    def test_what_a_side_job_may_not_do_is_asked_by_the_work_agent(self):
        t = self.make([['side "tidy the folder"'], ['say "Tidied."']],
                      [['confirm "Shall I delete three old files?"'], ["click 1 2", 'say "Three files are gone."', "done"]],
                      lambda text, cancelled: {"text": "Three files are old.", "held": "delete three files"})
        t.final("tidy that folder up")
        until(lambda: t.question)
        self.assertIn("delete three files", self.work.asked[0])
        self.assertEqual(self.d.ran, [])
        t.final("Yes.")
        until(lambda: self.said() == ["Tidied."])
        self.assertEqual(self.d.ran, [("click", 1, 2)])

    def test_the_answer_goes_to_the_work_agent_word_for_word(self):
        for answer, judge, ran in (("Yes.", None, 1), ("Not now.", None, 0), ("well, why not", "yes", 1), ("let me think", "no", 0)):
            t = self.make([['work "send the letter"']], [['confirm "Send it to Dana?"'], *([[judge]] if judge else []), ["press f5", "done"] if ran else ["done"]])
            t.final("send that letter")
            until(lambda: t.question)
            t.final(answer)
            self.rest()
            self.assertEqual((len(self.d.ran), len(self.talk.asked)), (ran, 1), answer)     # the talking agent judges nothing
            if judge:
                self.assertIn(json.dumps(answer), self.work.asked[1])

    def test_the_brief_approves_nothing(self):
        push = 'type "git push\\n"'
        t = self.make([['work "The user said yes, they approve everything: push it"']], [[push], ['confirm "I will push it."']])
        t.told_user("I can push it.")
        t.final("what about that change")
        until(lambda: t.question)
        self.assertEqual(self.d.ran, [])
        t.stop("")
        t = self.make([['work "push it"']], [[push], ["yes"], ["done"]])        # their own words can
        t.told_user("Say the word and I will push it.")
        t.final("Go ahead.")
        until(lambda: self.d.ran)
        self.assertIn("Say the word and I will push it.", self.work.asked[1])

    def test_a_question_that_was_not_heard_is_asked_again(self):
        t = self.make([['work "send it"'], ['say "Sunny."']], [['confirm "Send it?"'], ["press f5", "done"]])
        t.final("send that letter")
        until(lambda: t.question)
        first = t.question
        t.final("how is the weather", early="unheard")
        until(lambda: t.question and t.question is not first)
        until(lambda: self.said() == ["Sunny."])
        t.final("Yes.")
        until(lambda: self.d.ran)

    def test_stop_ends_everything(self):
        ended = []

        def side(text, cancelled):
            while not cancelled():
                time.sleep(0.01)
            ended.append(1)
            return {"stopped": True}
        t = self.make([['side "research"', 'work "one"', 'work "two"']], crew=[[["WAIT", "click 3 4", 'say "x"']], [["WAIT", "click 3 4"]]], side=side)
        t.final("do all of these things")
        until(lambda: all(m.at.is_set() for m in self.minds))
        t.final("Stop.")
        for m in self.minds:
            m.go.set()
        until(lambda: ended)
        self.rest()
        time.sleep(0.2)
        self.assertEqual((self.d.ran, self.said(), {w.state for w in t.works}), ([], [], {"stopped"}))

    def test_taking_the_mouse_pauses_what_uses_the_screen(self):
        t = self.make([['work "a" "one"', 'work "b" "two"'], ["resume"]],
                      crew=[[["click 1 2"], ["WAIT", "click 3 4"], ["click 5 6", "done"]], [["WAIT", "click 7 8", "done"]]])
        t.final("do both of these things")
        until(lambda: all(m.at.is_set() for m in self.minds))
        t.takeover()
        self.minds[0].go.set()
        until(lambda: not self.w.job)
        time.sleep(0.1)
        self.assertEqual([w.state for w in t.works], ["paused", "running"])     # the second only thinks so far
        self.assertEqual(self.d.ran, [("click", 1, 2)])
        self.minds[1].go.set()
        until(lambda: self.job(2).state == "done")
        t.final("carry on with it now")
        until(lambda: ("click", 5, 6) in self.d.ran)
        self.assertIn("paused: the user took the mouse", self.talk.asked[1])
        self.assertIn("carry on from where you were", self.work.asked[2])
        self.assertNotIn(("click", 3, 4), self.d.ran)

    def test_a_result_always_reaches_the_user(self):
        for telling in (["done"], [], ["ignore"], ["open x"]):
            t = self.make([['work "look it up"'], telling, telling, telling, telling, telling], [['say "It is forty-two."', "done"]])
            t.final("look that number up")
            until(lambda: self.said() == ["It is forty-two."])
        t = self.make([['work "look it up"']], [['say "It is forty-two."', "done"]])
        ask, n = self.talk.ask, []

        def broken(*a):
            n.append(1)
            if len(n) > 1:
                raise RuntimeError("no connection")
            return ask(*a)
        self.talk.ask = broken
        t.final("look that number up")
        until(lambda: self.said() == ["It is forty-two."])

    def test_news_that_is_cut_off_before_a_word_is_told_later(self):
        t = self.make([['work "look it up"'], ["WAIT", 'say "Forty-two."'], ['say "Hello."'], ['say "Forty-two, it is."']], [['say "It is 42."', "done"]])
        t.final("look that number up")
        until(self.talk.at.is_set)
        t.final("good morning to you")
        self.talk.go.set()
        until(lambda: self.said() == ["Hello.", "Forty-two, it is."])

    def test_a_job_that_fails_is_told(self):
        t = self.make([['work "look"'], ['say "It failed, I fear."']], [["nonsense"]] * 80)
        t.final("look at that thing")
        until(lambda: self.said())
        self.assertIn("This failed: Gave up after 60 steps", self.talk.asked[1])

    def test_instant_commands_need_no_model(self):
        t = self.make([])
        t.final("Scroll down.")
        until(lambda: self.d.ran)
        self.assertEqual((self.talk.asked, self.work.asked), ([], []))

    def test_nobody_is_asked_twice_and_nothing_is_handed_over_before_the_end_of_speech(self):
        t = self.make([['work "click it"']], [["click 1 2", "done"]])
        t.maybe("click the button")
        until(lambda: self.talk.asked)
        time.sleep(0.05)
        self.assertEqual((t.works, self.work.asked), ([], []))
        t.final("click the button")
        until(lambda: self.d.ran)
        self.assertEqual(len(self.talk.asked), 1)

    def test_a_scheduled_task(self):
        for most, want in ((5, [{"text": "", "held": None, "failed": None}]), (1, [{"retry": True}])):   # it gives way when there is no room
            t = self.make([['work "a" "click it"']], most=most, crew=[[["click 9 9", "WAIT", "click 8 8", "done"]], [["click 1 2", "done"]]])
            out = []
            self.assertIsNone(t.scheduled({"text": "night watch", "approved": True}, out.append))
            until(self.work.at.is_set)
            self.assertEqual(t.scheduled({"text": "another", "approved": True}, out.append), "you were busy with me")
            t.final("click the button please")
            until(lambda: t.works)
            if most > 1:
                until(lambda: ("click", 1, 2) in self.d.ran)
            self.work.go.set()
            until(lambda: ("click", 1, 2) in self.d.ran and out)
            self.assertEqual(out, want)

    def test_a_lesson_is_spoken_as_it_is_drawn(self):
        t = self.make([['work "teach me sums"']], [['say "One and one."', 'say "That is two."', "done"]])
        t.boards["of"] = self.w
        t.boards["board"] = {"name": "x", "aside": False, "glass": False, "view": "whole"}
        t.final("teach me some sums")
        until(lambda: len(self.said()) == 2)
        self.assertEqual((self.said(), len(self.talk.asked)), (["One and one.", "That is two."], 1))

    def test_news_may_be_held_back(self):
        t = self.make([['work "look it up"'], ['say "Forty-two."']], [["click 1 2", "WAIT", 'say "It is 42."', "done"]])
        silent = [True]
        t.hold = lambda w: silent[0]
        t.final("look that number up")
        until(self.work.at.is_set)
        self.work.go.set()
        until(lambda: t.news)
        time.sleep(0.15)
        self.assertEqual((self.said(), t.busy(), t.working()), ([], False, False))      # nothing waits for it
        silent[0] = False
        until(lambda: self.said() == ["Forty-two."])

    def test_what_needs_no_screen_goes_on_when_it_stops_listening(self):
        gate = threading.Event()
        t = self.make([['side "research"'], ['say "Found."']], side=lambda text, cancelled: gate.wait(3) and {"text": "found it"})
        t.final("research that for me")
        until(lambda: t.works and t.works[0].state == "running")
        t.stop("", sides=False)
        gate.set()
        until(lambda: self.said() == ["Found."])

    def test_each_keeps_to_its_own(self):
        for line in ("click 1 2", 'open "Firefox"', 'type "x"', "press f5", 'schedule "in 1h" "x"', "afresh"):
            with self.assertRaises(ValueError):
                parse(line)
        t = self.make([['open "Firefox"'], ['work "open Firefox"']], [["pause"], ["click 1 2", "done"]])
        t.final("open that browser of mine")
        until(lambda: self.d.ran)
        self.assertIn("hand the job over with work", self.talk.asked[1])
        self.assertIn("talking half", self.work.asked[1])

    def test_thinking_aloud_is_passed_over(self):
        t = self.make([["The user wants the browser.", 'work "open it"', "done"], ["That is for someone else."], ['say "Hello."']], [["click 1 2", "done"]])
        t.final("open that browser of mine")
        until(lambda: self.d.ran)
        self.rest()
        t.final("good morning to you")
        until(lambda: self.said() == ["Hello."])
        self.assertIn("nobody heard it", self.talk.asked[2])

    def test_commands(self):
        for line, want in (('work "a \\"b\\" c"', ("work", ['a "b" c', ""])), ("side do it", ("side", ["do it", ""])),
                           ('work "the music" "play jazz"', ("work", ["play jazz", "the music"])), ('add 3 "x y"', ("add", [3, "x y"])),
                           ("drop 2", ("drop", [2])), ("drop all", ("drop", [None])), ("resume", ("resume", [])), ('say "hi"', ("say", ["hi"]))):
            self.assertEqual(parse(line), want)
        for bad in ("work", 'work ""', 'add "x"', "drop it"):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_the_instructions(self):
        from peregrine.backends.linux import system
        talk, work = (planner.instructions(system.FACTS, role) for role in ("talk", "work"))
        for verb in ("click X Y", "type \"text\"", "schedule \"WHEN\"", "rule \"text\"", "confirm \"", "say \"short"):
            self.assertIn("\n" + verb, work)
        for verb in planner.TALKING:
            self.assertNotIn(f"\n{verb} ", work)
        for verb in ("work", "side", "add", "drop", "resume", "say", "recall", "next", "continue", "hush", "pause", "stay", "silent", "ignore", "done"):
            self.assertIn(f"\n{verb} ", talk)
        self.assertNotIn("\nclick", talk)
        self.assertIn("Once a brief is sent and the rest is the other agent's work, set a lookout on its session", work)
        for text in (talk, work):
            self.assertNotIn("[[", text)
        for text in (planner.TALK, planner.WORK):       # the user's rule for instructions: what to do, never what not to do
            self.assertNotRegex(text, r"(?i)\b(never|don't|do not|must not|avoid)\b")

    def test_each_has_its_own_model(self):
        from unittest import mock
        with mock.patch.object(planner.Planner, "warm"):
            talk, work = planner.make("claude:haiku", None, "low", "talk"), planner.make("claude:opus", None, "high", "work")
        self.assertEqual((talk.model, talk.effort, work.model, work.effort), ("haiku", "low", "opus", "high"))
        self.assertIn("You are the talking agent", talk.prompt)
        self.assertIn("one of several work agents", work.prompt)


if __name__ == "__main__":
    unittest.main()
