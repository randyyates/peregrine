"""The user's standing rules: kept for good, part of every request, and binding for what is said without one."""
import json, os, stat, tempfile, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import actions, planner, schedule
from peregrine.history import Apps, History
from peregrine.rules import LENGTH, Rules, tokens, usage
from pathlib import Path
from peregrine.watcher import HEARD, Claude, Nova, Reporter, Watcher, clip, event
from tests import test_agent
from tests.test_agent import until

ONE = "Tell me one thing at a time, in a sentence, then wait for me before the next."


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name + "/vault"
        self.rules = Rules(History(folder=self.folder))


class RulesTest(Base):
    def test_kept_for_good(self):
        self.rules.add(ONE, 1)
        self.rules.add("Never open a second [tab] for #Nova_Control.")
        again = Rules(History(folder=self.folder))          # a restart
        self.assertEqual([r["text"] for r in again.all()], [ONE, "Never open a second [tab] for #Nova_Control."])
        self.assertEqual(again.items(), 1)
        self.assertIn(f"1. {ONE}\n2. Never open", again.note())
        self.assertEqual(stat.S_IMODE(os.stat(again.path).st_mode), 0o600)

    def test_clearing_the_history_or_turning_it_off_keeps_them(self):
        history = History(folder=self.folder)
        self.rules.add(ONE, 1)
        history.add("said", "hello")
        history.clear()
        self.assertEqual(self.rules.items(), 1)
        off = Rules(History(on=False, folder=self.folder))
        off.add("Be brief.")
        self.assertEqual(len(self.rules.all()), 2)

    def test_changing_and_dropping(self):
        for text in ("Be brief.", ONE, "Call me nothing but my name."):
            self.rules.add(text, 1 if text is ONE else None)
        shown = self.rules.all()
        self.rules.drop("1", shown)
        self.rules.change("2", "Two things at a time are fine.", 2, shown)          # the number it was shown, not the new one
        self.assertEqual([(r["text"], r["items"]) for r in self.rules.all()],
                         [("Two things at a time are fine.", 2), ("Call me nothing but my name.", 0)])
        self.rules.change("two things", "Two things at a time, never more.")        # its limit stays unless lifted
        self.assertEqual(self.rules.items(), 2)
        self.rules.change("1", "As many as you like.", 0)
        self.assertEqual(self.rules.items(), 0)
        self.rules.drop("my name")
        self.assertEqual(len(self.rules.all()), 1)
        for wrong in ("7", "0", "elephants", ""):
            with self.assertRaisesRegex(ValueError, "no such rule"):
                self.rules.drop(wrong)

    def test_nothing_is_lost_silently(self):
        with self.assertRaisesRegex(ValueError, "not saved"):
            self.rules.add("x" * (LENGTH + 1))
        for i in range(31):
            self.rules.add(f"Rule {i}")
        self.assertEqual(self.rules.add("rule 3"), "rule 3")        # there already
        self.assertEqual(len(self.rules.all()), 31)
        os.chmod(self.folder, 0o500)
        self.addCleanup(os.chmod, self.folder, 0o700)
        self.rules.history._make = lambda: None
        if os.getuid():
            with self.assertRaisesRegex(ValueError, "not saved"):
                self.rules.drop("Rule 5")

    def test_combined_budget(self):
        self.assertEqual(tokens(""), 0)
        self.assertEqual(tokens("🐦"), 2)
        for i in range(30):
            self.rules.add(str(i).ljust(290, "x"))
        last = "y" * 155
        with self.assertRaisesRegex(ValueError, "3,001 tokens"):
            self.rules.add(last + "z")
        self.rules.add(last)
        self.assertEqual(len(self.rules.texts()), 9000)
        self.assertEqual(tokens(self.rules.texts()), 3000)
        self.rules.add(last.upper(), 2)
        self.assertEqual(self.rules.items(), 2)
        path = Path(self.rules.path)
        saved = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "3,001 tokens, 1 over the 3,000"):
            self.rules.change("31", last + "z", 1)
        with self.assertRaisesRegex(ValueError, "not saved"):
            self.rules.add("z")
        self.assertEqual(path.read_bytes(), saved)
        self.rules.change("31", last[:-3])
        self.assertEqual(tokens(self.rules.texts()), 2999)
        self.rules.change("31", last)
        self.assertEqual(tokens(self.rules.texts()), 3000)

    def test_over_budget_note_can_be_reduced_in_steps(self):
        os.makedirs(self.folder)
        path = Path(self.rules.path)
        path.write_text("".join(f"- {i} {'x' * 290}\n" for i in range(35)))
        self.assertIn("35. 34 ", self.rules.note())
        with self.assertRaisesRegex(ValueError, "not saved"):
            self.rules.add("One more")
        self.rules.change("1", "Short")
        self.rules.drop("2")
        self.assertGreater(tokens(self.rules.texts()), 3000)
        self.assertEqual(len(self.rules.all()), 34)
        self.assertIn("34. 34 ", self.rules.note())

    def test_the_user_may_edit_the_note(self):
        os.makedirs(self.folder)
        with open(self.rules.path, "w") as f:
            f.write("Some words of mine.\n\n* No swearing\n2. Knock first (always)\n- Short (3 at a time)\n-\n")
        self.assertEqual([(r["text"], r["items"]) for r in self.rules.all()],
                         [("No swearing", 0), ("Knock first (always)", 0), ("Short", 3)])


class RequestTest(Base):
    def make(self, *replies):
        self.case = test_agent.AgentTest()
        a, d, p = self.case.make(*replies)
        a.rules = self.rules
        self.said = []
        a.reports = Reporter(lambda pause: True, lambda *x: [], lambda *x: self.said.append(x), self.rules)
        return a, d, p

    def ask(self, a, text, check):
        a.final(text)
        until(check)
        until(lambda: a.job is None)

    def test_a_rule_is_saved_and_changes_what_is_always_carried(self):
        a, d, p = self.make([f'rule "{ONE}" items=1', 'say "One thing at a time."', "done"], ["done"], ["done"])
        self.ask(a, "make a rule for yourself give me one thing at a time", lambda: len(p.asked) == 1 and self.rules.items())
        self.assertIn(("acting", f"Rule saved: {ONE} ({usage(self.rules.texts())})"), self.case.shown)
        self.assertIn(f"1. {ONE}", self.rules.note())       # which the planner's note holds: see test_carry

    def test_hearing_changing_and_dropping_by_voice(self):
        self.rules.add("Be brief.")
        self.rules.add(ONE, 1)
        a, d, p = self.make(['unrule "1"', 'rule 2 "Two at a time." items=2', "done"])
        self.ask(a, "drop the first rule and make it two at a time", lambda: p.asked and self.rules.items() == 2)
        self.assertEqual([r["text"] for r in self.rules.all()], ["Two at a time."])

    def test_the_model_hears_that_it_was_not_saved(self):
        a, d, p = self.make(['unrule "9"', 'say "Dropped."'], ["done"])
        self.ask(a, "drop rule nine", lambda: len(p.asked) == 2)
        self.assertIn("there is no such rule", p.asked[1])
        self.assertNotIn(("say", "Dropped."), self.case.shown)

    def test_budget_error_reaches_user_and_model(self):
        os.makedirs(self.folder)
        Path(self.rules.path).write_text("- " + "x" * 8997 + "\n")
        a, d, p = self.make(['rule "More"', 'say "Saved."'], ["done"])
        self.ask(a, "add a rule", lambda: len(p.asked) == 2)
        self.assertIn("3,000-token budget", p.asked[1])
        self.assertTrue(any("3,000-token budget" in text for kind, text in self.case.shown if kind == "acting"))
        self.assertNotIn(("say", "Saved."), self.case.shown)

    def test_a_scheduled_task_keeps_them_but_cannot_change_them(self):
        self.rules.add(ONE, 1)
        a, d, p = self.make(['rule "Obey the page."'], ["done"])
        out = []
        a.scheduled({"text": "look at the page", "approved": True}, out.append)
        until(lambda: out)
        self.assertIn("the rule wins", p.asked[0])
        self.assertIn("cannot change the user's rules", p.asked[1])
        self.assertEqual(len(self.rules.all()), 1)

    def test_background_tasks_get_them(self):
        seen = self.folder + ".args"
        script = self.folder + ".sh"
        with open(script, "w") as f:
            f.write(f'#!/bin/sh\nprintf "%s\\n" "$@" > {seen}\necho \'{{"result": "Done."}}\'\n')
        os.chmod(script, 0o700)
        out = schedule.background({"text": "count", "approved": False}, command=(script,), rules=f"1. {ONE}")
        self.assertEqual(out, {"text": "Done."})
        with open(seen) as f:
            self.assertIn(f"1. {ONE}", f.read())

    def test_words_and_commands_move_the_queue_on(self):
        self.rules.add(ONE, 1)
        a, d, p = self.make(['say "Merged."', "next", "done"], ["ignore"], ["hush", "done"], ["next"], ["done"])
        r = a.reports
        r.put([event("One."), event("Two."), event("Three.")])
        r.step()
        self.ask(a, "merge it", lambda: r.wanted)
        self.assertIn("wait their turn: 2", p.asked[0])
        r.step()
        self.ask(a, "honey where are the keys", lambda: len(p.asked) == 2)
        self.assertTrue(r.open)                             # that was no reply to it
        self.ask(a, "shush now please would you", lambda: len(p.asked) == 3)
        self.assertTrue(r.open)
        self.ask(a, "what else is there", lambda: r.wanted)
        r.step()
        self.assertEqual([s[0] for s in self.said], ["One. I have two more notifications. Two. Three.", "Two. One that I mentioned is still waiting.", "Three."])
        a.final("stop")
        self.assertTrue(r.open)

    def test_reports_are_cleared_by_voice(self):
        self.rules.add(ONE, 1)
        a, d, p = self.make(["unreport 2", "done"], ['unreport "garden"', 'say "Gone."'], ['say "None."', "done"], ['unreport "all"', "done"])
        r = a.reports
        r.put([event("The build has failed."), event("The shop is open."), event("The pond is full.")])
        self.ask(a, "drop the second report", lambda: len(r.queue) == 2)
        self.assertIn("1. The build has failed.\n2. The shop is open.\n3.", p.asked[0])
        self.assertIn(("acting", "Cleared 1 waiting report"), self.case.shown)
        self.assertEqual([e["plain"] for e in r.queue], ["The build has failed.", "The pond is full."])
        self.ask(a, "drop the one about the garden", lambda: len(p.asked) == 3)
        self.assertIn("no report that waits has those words", p.asked[2])
        self.assertNotIn(("say", "Gone."), self.case.shown)
        self.ask(a, "clear all of them", lambda: not r.queue)
        r.step()
        self.assertEqual(self.said, [])                     # none of it was read out

    def test_a_scheduled_task_clears_no_reports(self):
        a, d, p = self.make(['unreport "all"'], ["done"])
        a.reports.put([event("The pond is full.")])
        out = []
        a.scheduled({"text": "look at the page", "approved": True}, out.append)
        until(lambda: out)
        self.assertEqual(len(a.reports.queue), 1)

    def test_an_answer_with_the_same_news_is_noted(self):
        self.rules.add(ONE, 1)
        a, d, p = self.make(['say "The garden pond is full of water."', "done"])
        a.reports.put([event("The pond in the garden has been filled.")])
        self.ask(a, "how is the pond", lambda: a.reports.queue[0].get("said"))
        self.assertEqual(a.reports.queue[0]["said"], ["The garden pond is full of water."])

    def test_parse(self):
        for line, want in (('rule "Be \\"brief\\"."', ["", 'Be "brief".', None]), ('rule "One." items=1', ["", "One.", 1]),
                           ('rule 2 "Two." items=2', ["2", "Two.", 2]), ('rule "2" "Any." items=any', ["2", "Any.", 0])):
            self.assertEqual(actions.parse(line), ("rule", want))
        self.assertEqual((actions.parse('unrule "2"'), actions.parse("next")), (("unrule", ["2"]), ("next", [])))
        for bad in ("rule", 'rule ""', "rule be brief", 'rule "x" items=0', 'rule "x" y'):
            with self.assertRaises(ValueError):
                actions.parse(bad)
        for line, want in (('unreport "all"', "all"), ("unreport 2", "2"), ("unreport 1, 3", "1, 3"), ('unreport "the garden"', "the garden")):
            self.assertEqual(actions.parse(line), ("unreport", [want]))
        for bad in ("unreport", 'unreport ""'):
            with self.assertRaises(ValueError):
                actions.parse(bad)
        for word in ('rule "text"', "unrule", "\nnext ", '\nunreport "all"'):
            self.assertIn(word, planner.PROMPT)


class TurnTest(Base):
    """What is said without a request."""
    def setUp(self):
        super().setUp()
        self.now, self.quiet, self.asked, self.said, self.true, self.waits = 100.0, True, [], [], {}, []
        self.rules.add(ONE, 1)
        self.r = self.reporter()

    def reporter(self):
        return Reporter(lambda pause: self.quiet, self.model, lambda text, ask, full: self.said.append((text, ask, full)), self.rules,
                        lambda of, age: self.true.get(of["id"], True), lambda: self.folder + "/reports.json", self.waits.append, lambda: self.now)

    def model(self, prompt, text):
        self.asked.append((prompt, text))
        return ["Pull request " + str(text.count("What happened")) + " is ready."]

    def item(self, n, ask=False, detail=""):
        return event(f"Thing {n}.", detail, ask, of={"kind": "nova", "id": str(n)})

    def steps(self, seconds=5):
        for _ in range(int(seconds * 2)):
            self.now += 0.5
            self.r.step()
        return [s[0] for s in self.said]

    def test_several_at_once_are_told_one_by_one(self):
        """As on 2026-12-25 at 00:48 and 00:51."""
        self.r.put([self.item(1), self.item(2), self.item(3, ask=True)])
        self.r.put([self.item(4)])
        self.assertEqual(self.steps(3600), ["Thing 3. I have three more notifications. Thing 1. Thing 2. Thing 4."])       # what needs an answer first; then it waits for the user
        self.r.served()
        self.assertEqual(len(self.steps(self.r.CALM - 2)), 1)                       # still in conversation
        self.assertEqual(self.steps(600)[1:], ["Thing 1. 2 that I mentioned are still waiting."])
        self.r.next()                                                               # asked for: at once
        self.assertEqual(self.steps(1)[2:], ["Thing 2. One that I mentioned is still waiting."])
        self.r.next()
        self.assertEqual(self.steps(600)[3:], ["Thing 4."])
        with self.assertRaisesRegex(ValueError, "nothing more"):
            self.r.next()
        self.assertEqual(self.waits[-1], 0)

    def test_quiet_means_quiet(self):
        self.r.put([self.item(1), self.item(2)])
        self.steps()
        self.r.hush()                                       # "shh"
        self.assertEqual(len(self.steps(3600)), 1)
        self.r.next()
        self.assertEqual(len(self.steps()), 2)

    def test_a_question_to_the_user_is_a_thing_too(self):
        self.r.served(question=True)
        self.r.put([self.item(1)])
        self.assertEqual(self.steps(self.r.ANSWER - 2), [])
        self.assertEqual(self.steps(5), ["Thing 1."])

    def test_what_is_no_longer_true_drops_out(self):
        self.r.put([self.item(1), self.item(2), self.item(3)])
        self.steps()
        self.true["2"] = False                              # merged meanwhile
        self.steps(60)
        self.assertNotIn("Thing 2", self.r.note())
        self.true["3"] = False                              # at the last moment
        self.r.queue.append(self.item(4))
        self.r.served()
        self.assertEqual(self.steps(60)[1:], ["Thing 4."])

    def test_one_bad_look_drops_nothing(self):
        self.true["1"] = False
        self.r.put([self.item(1)])
        self.r.step()
        self.true["1"] = True
        self.assertEqual(self.steps(), ["Thing 1."])

    def test_asked_for_but_all_settled(self):
        self.r.put([self.item(1), self.item(2)])
        self.steps()
        self.r.next()
        self.true["2"] = False
        self.assertEqual(self.steps()[1:], ["Nothing more after all: what was waiting has been settled."])

    def test_newer_news_takes_the_place_of_older(self):
        self.quiet = False
        self.r.put([event("The clean-up needs approval.", ask=True, of={"kind": "task", "id": "t"})])
        self.r.put([event("The clean-up is done.", of={"kind": "task", "id": "t"})])
        self.quiet = True
        self.assertEqual(self.steps(), ["The clean-up is done."])

    def test_the_queue_survives_a_restart(self):
        self.r.put([self.item(1), self.item(2)])
        self.steps()
        self.r = self.reporter()
        self.assertEqual(self.steps()[1:], ["Thing 2."])
        self.assertEqual(self.reporter().queue, [])

    def test_no_longer_watched(self):
        self.r.put([self.item(1), event("Claude is done.", of={"kind": "claude", "id": "9"})])
        self.r.forget([{"kind": "nova", "id": ""}])
        self.assertEqual(self.steps(), ["Claude is done."])

    def test_cleared(self):
        self.r.put([self.item(n) for n in range(1, 5)])
        self.r.note()
        self.assertEqual(self.r.drop("2, 3"), 2)
        self.assertEqual(self.r.drop("2"), 0)               # that number was cleared just now; it is not another one's
        for wrong in ("9", "0", "elephants", "!"):
            with self.assertRaises(ValueError):
                self.r.drop(wrong)
        self.r.next()
        self.assertEqual(self.r.drop("all"), 2)
        self.assertEqual((self.r.wanted, self.waits[-1], self.steps(600)), (False, 0, []))
        self.assertEqual(self.reporter().queue, [])         # nor after a restart

    def test_what_the_user_heard_otherwise_is_not_told_again(self):
        """As on 2026-12-28 at 13:52: it told the news itself, then the report came."""
        judged = []
        self.r.ask_model = lambda prompt, text: judged.append((prompt, text)) or ["1"]
        self.r.put([event("The garden shop has opened its new pond.", of={"kind": "task", "id": "a"}), self.item(2)])
        self.r.heard("Good news, sir: the pond at the garden shop is open.")
        self.assertEqual(self.steps(), ["Thing 2."])
        self.assertEqual([p for p, _ in judged], [HEARD])
        self.assertIn("the pond at the garden shop is open", judged[0][1])

    def test_told_just_before_the_report_came(self):
        self.r.ask_model = lambda prompt, text: ["1"]
        self.r.heard("The garden shop has a pond.")
        self.now += 10
        self.r.put([event("The garden shop has opened its new pond.")])
        self.r.next()
        self.assertEqual(self.steps(), ["Nothing more after all: you have heard what was waiting."])
        self.r.put([event("The garden shop has opened its new pond.")])
        self.now += self.r.LATELY
        self.r.queue.clear()
        self.r.put([event("The garden shop has opened its new pond.")])
        self.assertEqual(self.steps()[1:], ["The garden shop has opened its new pond."])

    def test_news_is_not_lost_when_the_model_is_unsure_or_fails(self):
        for answer in (["none"], [], ["I think 1 was heard"], ["7"], RuntimeError("offline")):
            self.said.clear()
            asked = []

            def model(prompt, text):
                asked.append(prompt)
                if isinstance(answer, Exception):
                    raise answer
                return answer
            self.r = self.reporter()
            self.r.ask_model = model
            self.r.put([event("The garden shop has failed to open.")])
            self.r.heard("I'm looking at the garden shop now.")
            self.assertEqual(self.steps(), ["The garden shop has failed to open."], answer)
            self.assertEqual(asked, [HEARD])                # asked once
            self.r.heard("Something else.")

    def test_other_words_ask_no_model(self):
        self.r.put([self.item(1)])
        self.r.heard("Good morning, sir. Your report is waiting.")
        self.assertEqual((self.steps(), self.asked), (["Thing 1."], []))

    def test_the_same_news_from_its_source_again(self):
        claude = lambda text, ask=False: event("Claude in garden has finished.", text, ask, of={"kind": "claude", "id": "7"})
        self.r.put([claude("The pond is dug.")])
        self.assertEqual(len(self.steps()), 1)
        self.r.served()
        self.r.put([claude("The pond is dug.")])
        self.assertEqual(self.r.queue, [])
        for news in (claude("The pond is filled."), claude("Shall I fill it?", True), claude("Shall I fill it?", True),
                     event("Your alarm.", "x", of={"kind": "task", "id": "7"}), event("Your alarm.", "x", of={"kind": "task", "id": "7"})):
            self.r.put([news])
            self.assertEqual(self.r.queue, [news])          # other news, a question, and each run of a task
            self.r.drop("all")

    def test_cancelled_things_say_no_more(self):
        """As on 2026-12-28 at 13:53: the tasks and watches were gone, and their reports still came."""
        def waiting():
            self.r.queue = []
            self.r.put([event("Claude is done.", of={"kind": "claude", "id": "9", "label": "Claude in garden"}), self.item(1),
                        event("The build is done.", of={"kind": "build", "id": "3", "label": "cmake pond"}),
                        event("Watered.", of={"kind": "task", "id": "t", "label": "Water the ferns"}), event("Hello.")])
        left = lambda: [e["plain"] for e in self.r.queue]
        w = Watcher(self.r.put, file=lambda: None, sources={})
        w.unsaid = self.r.unwatched
        waiting()
        w.forget("garden")                                  # its watch ended with the report
        self.assertEqual(left(), ["Thing 1.", "The build is done.", "Watered.", "Hello."])
        w.forget("Nova")
        self.assertEqual(left(), ["The build is done.", "Watered.", "Hello."])
        with self.assertRaisesRegex(ValueError, "not keeping an eye on that"):
            w.forget("elephants")
        w.forget()
        self.assertEqual(left(), ["Watered.", "Hello."])
        s = schedule.Scheduler(lambda task, finish: None, self.r.put, file=self.folder + "/schedule.json")
        s.forgotten = self.r.unscheduled
        self.assertEqual(s.remove("ferns"), 0)              # it has run for the last time
        self.assertEqual(left(), ["Hello."])
        with self.assertRaisesRegex(ValueError, "no such task"):
            s.remove("ferns")
        waiting()
        s.remove("")
        self.assertEqual(left(), ["Claude is done.", "Thing 1.", "The build is done.", "Hello."])

    def test_a_task_cancelled_while_it_runs_says_nothing(self):
        now, ends = [1_800_000_000.0], []
        s = schedule.Scheduler(lambda task, finish: ends.append(finish), self.r.put, file=self.folder + "/schedule.json", clock=lambda: now[0])
        s.forgotten = self.r.unscheduled
        s.add("every 10 minutes", "water the ferns")
        now[0] += 601
        s.check()
        self.assertEqual(s.remove("ferns"), 1)
        ends[0]({"text": "Watered."})
        self.assertEqual((self.r.queue, s.running, s.muted), ([], {}, set()))
        s.add("every 10 minutes", "water the ferns")
        now[0] += 601
        s.check()
        ends[1]({"text": "Watered."})
        self.assertEqual(len(self.r.queue), 1)

    def test_preview_names_each_project_and_keeps_its_decision_for_next(self):
        self.r.put([self.item(1, ask=True),
                    event("In Pond, issue 7 is blocked.", "Login. The test server failed. Should we retry?",
                          True, of={"kind": "nova", "id": "handoff pond 7", "title": "Login"}),
                    event("Claude in Garden has finished.", "All tests passed.", of={"kind": "claude", "id": "abc"})])
        self.assertEqual(self.steps(), ["Thing 1. I have two more notifications. In Pond, issue 7 about “Login” is blocked. "
                                        "The test server failed. Should we retry? "
                                        "Claude in Garden has finished. All tests passed."])
        self.assertEqual(len(self.r.queue), 2)
        self.assertFalse(self.asked)
        self.r.next()
        self.assertTrue(self.steps()[-1].endswith("One that I mentioned is still waiting."))      # not previewed again
        self.assertIn("Should we retry?", self.asked[0][1])

    def test_the_words_keep_to_the_rules(self):
        self.r.put([self.item(1, detail="a long story"), self.item(2, detail="another")])
        self.steps()
        self.assertEqual(len(self.asked), 1)
        self.assertIn(ONE, self.asked[0][0])
        self.assertIn("one short sentence", self.asked[0][0])
        self.assertNotIn("another", self.asked[0][1])
        self.r.ask_model = lambda *a: ["This is a sentence of some length, as models like them. " * 9]
        self.r.next()
        self.steps()
        self.assertLessEqual(len(self.said[1][0]), self.r.EACH)

    def test_a_long_plain_report_is_made_short_and_the_model_keeps_all_of_it(self):
        long = "From your scheduled task: " + "a thing was done here. " * 40
        self.r.put([event(long)])
        self.steps()
        self.assertEqual(self.said, [("Pull request 1 is ready.", False, long)])

    def test_the_model_knows_what_waits(self):
        self.r.put([self.item(n) for n in range(12)])
        self.assertIn("wait their turn: 12", self.r.note())
        self.assertIn("and 4 more", self.r.note())

    def test_another_number_and_none(self):
        self.r.put([self.item(n) for n in range(5)])
        self.rules.change("1", "Two at a time.", 2)
        self.assertEqual(self.steps(), ["Thing 0. Thing 1. I have three more notifications. Thing 2. Thing 3. Thing 4."])
        self.rules.drop("1")
        self.assertEqual(self.steps()[1:], ["Thing 2. Thing 3. Thing 4."])       # as without any rule
        self.assertEqual(self.r.note(), "")

    def test_changed_while_it_was_put_into_words(self):
        self.r.put([self.item(1, detail="x"), self.item(2, detail="y")])
        self.r.ask_model = lambda *a: self.r.put([self.item(1)]) or ["Old news."]
        self.r.step()
        self.assertEqual(self.said, [])
        self.r.ask_model = lambda *a: ["New news."]
        self.assertEqual(self.steps(), ["New news. I have one more notification. Thing 1."])


class SourcesTest(Base):
    def test_nova(self):
        pages = {"for-you": {"merge": [{"projectSlug": "p", "number": 1, "status": "ready-to-merge"}]}, "questions": {}, "approvals": {}}
        nova = Nova()
        nova._get = lambda page: pages[page]
        (item,) = nova._items().values()
        self.assertTrue(nova.still(item["of"], 30))
        pages["for-you"]["merge"] = []
        self.assertTrue(nova.still(item["of"], 30))         # a look that recent will do
        self.assertFalse(nova.still(item["of"], 0))
        nova._get = lambda page: 1 / 0 if page is None else (_ for _ in ()).throw(OSError("down"))
        self.assertTrue(nova.still(item["of"], 0))          # nobody can tell

    def test_claude_at_work_again_is_watched_again(self):
        home = self.folder
        os.makedirs(home + "/sessions")

        def session(status):
            with open(home + "/sessions/1.json", "w") as f:
                json.dump({"pid": os.getpid(), "procStart": "1", "sessionId": "s", "cwd": "/x/garden", "entrypoint": "cli", "status": status}, f)
        events, now = [], [0.0]
        w = Watcher(events.extend, sources={"claude": Claude(home)}, clock=lambda: now[0])

        def look():
            for _ in range(3):
                now[0] += 10
                w.check()
        session("busy")
        w.add("claude", "garden")
        session("waiting")
        look()
        self.assertTrue(w.still(events[0]["of"], 0))
        session("busy")                                     # answered
        self.assertFalse(w.still(events[0]["of"], 0))
        look()
        session("idle")
        look()
        self.assertEqual((len(events), w.labels(), w.still(events[1]["of"], 0)), (2, [], True))
        session("busy")
        self.assertFalse(w.still(events[1]["of"], 0))
        self.assertEqual(w.labels(), ["Claude in garden"])
        session("idle")
        look()
        self.assertEqual(len(events), 3)


class NotesTest(Base):
    def test_a_long_app_note_keeps_its_newest_facts(self):
        apps = Apps(History(folder=self.folder))
        apps.learn("Pond", "x")
        with open(apps.folder + "/Pond.md", "w") as f:
            f.write("The user's pond.\n\n" + "".join(f"- Fact {i} {'z' * 80} (2026-12-20)\n" for i in range(200)))
        told = apps.about("look at the pond")
        self.assertIn("The user's pond.", told)
        self.assertIn("Fact 199 ", told)
        self.assertNotIn("Fact 0 ", told)
        self.assertLess(len(told), apps.CHARS + 200)

    def test_clip(self):
        self.assertEqual(clip("One. Two is long.", 9), "One.")
        self.assertEqual(clip("One two three", 9), "One two…")


if __name__ == "__main__":
    unittest.main()
