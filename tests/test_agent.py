import threading, time, unittest
from peregrine import actions
from peregrine.agent import Agent


class FakeDesktop:
    jpeg = b"x"
    def __init__(self): self.ran = []
    def connect(self): pass
    def find_app(self, n): return n in ("firefox", "kate")
    def run(self, verb, args, cancelled): self.ran.append((verb, *args))
    def settle(self, cancelled): pass
    def watch_pointer(self, on): pass
    def watch(self, seconds, area, cancelled):
        self.watched = seconds, *area
        while getattr(self, "slow", False) and not cancelled():
            time.sleep(0.005)
        if area == (9, 9, 9, 9):
            raise ValueError("not a part of the screen")
        return [] if cancelled() else [(0.0, b"a"), (0.5, None), (1.0, b"b")]


class FakePlanner:
    def __init__(self, *replies): self.replies, self.asked, self.pics = list(replies), [], []
    def recycle_if_long(self): pass
    def ask(self, text, jpeg, on_line, cancelled):
        self.asked.append(text)
        self.pics.append(jpeg)
        for line in (self.replies.pop(0) if self.replies else ["done"]):
            if line == "SLOW":
                time.sleep(0.2)
            elif cancelled() or on_line(line) is False:
                break
        return 0.1


def until(check):
    end = time.monotonic() + 3
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.005)


class AgentTest(unittest.TestCase):
    def make(self, *replies):
        self.shown = []
        d, p = FakeDesktop(), FakePlanner(*replies)
        return Agent(d, p, lambda *s: self.shown.append(s)), d, p

    def test_runs_turns_until_done(self):
        a, d, p = self.make(["click 1 2"], ["press ctrl+s", "done", "click 9 9"])
        a.final("save the file please now")
        until(lambda: ("idle", "Done") in self.shown)
        self.assertEqual(d.ran, [("click", 1, 2), ("press", "ctrl+s")])

    def test_early_plan_waits_for_the_end_of_speech(self):
        a, d, p = self.make(["click 1 2", "done"])
        a.maybe("click the button")
        until(lambda: p.asked)
        time.sleep(0.05)
        self.assertEqual(d.ran, [])
        a.final("click the button")
        until(lambda: d.ran)
        self.assertEqual(len(p.asked), 1)

    def test_carrying_on_speaking_drops_the_early_plan(self):
        a, d, p = self.make(["click 1 2", "done"], ["click 3 4", "done"])
        a.maybe("click the button")
        until(lambda: p.asked)
        a.resume()
        a.final("click the button on the left")
        until(lambda: ("idle", "Done") in self.shown)
        self.assertEqual(d.ran, [("click", 3, 4)])
        self.assertIn("Disregard", p.asked[1])

    def test_stop_ends_the_task(self):
        a, d, p = self.make(["click 1 2", "SLOW", "click 3 4"])
        a.final("do a long thing for me")
        until(lambda: d.ran)
        a.final("Stop.")
        time.sleep(0.3)
        self.assertEqual(d.ran, [("click", 1, 2)])

    def test_confirm_needs_yes(self):
        for answer, ran in (("Yes.", [("press", "return")]), ("no wait", [])):
            a, d, p = self.make(['confirm "Send it"', "press return"],
                                ["press return", "done"] if answer == "Yes." else ["done"])
            a.final("send the email to bob")
            until(lambda: a.question)
            a.final(answer)
            until(lambda: ("idle", "Done") in self.shown)
            self.assertEqual(d.ran, ran)

    def confirm(self, what, *answers, judge=(), phrases=None, early=False, line=None):
        """Returns whether it went ahead, the number of questions, and what was learned."""
        phrases = {} if phrases is None else phrases
        a, d, p = self.make([line or f'confirm "{what}"'], *([judge] if judge else []), ["press f5", "done"])
        a.phrases = phrases
        a.final("do something with it for me")
        for said in answers:
            until(lambda: a.question and not a.question[0].is_set())
            a.final(said, early=early)
        until(lambda: a.job is None)
        self.asked = p.asked
        return "The user said yes" in p.asked[-1], sum(s[0] == "confirm" for s in self.shown), phrases

    def test_plain_ways_to_say_yes(self):
        for said in ("That'll work.", "That’ll work", "Yeah, go ahead please", "Yes.", "Sure, sounds good", "Okay do it"):
            self.assertEqual(self.confirm("Delete the folder", said)[:2], (True, 1), said)

    def test_no_and_conditions_are_never_a_yes(self):
        for said in ("That works, but change Bob to Alice", "Yes but not yet", "I don't think so", "Sure, if it's free", "no way"):
            for what in ("Delete the folder", "Open the second page"):
                self.assertEqual(self.confirm(what, said, phrases={"yes but not yet": "yes"})[:2], (False, 1), said)

    def test_an_unfamiliar_yes_is_judged_once_and_remembered(self):
        yes, asked, learned = self.confirm("Open the second page", "Rock and roll!", judge=["yes"])
        self.assertEqual((yes, asked, learned), (True, 1, {"rock and roll": "yes"}))
        self.assertIn("Rock and roll!", self.asked[1])
        self.assertEqual(self.confirm("Open the second page", "rock and roll", phrases=learned)[:2], (True, 1))

    def test_unsure_asks_again(self):
        for judge in (["unsure"], ["yes", "press f5"], ["yes it is"]):
            self.assertEqual(self.confirm("Open the second page", "bananas", "yes", judge=judge), (True, 2, {"bananas": "yes"}))
        self.assertEqual(self.confirm("Open the second page", "bananas", "cucumbers", judge=["unsure"]), (False, 2, {}))

    def test_a_question_back_goes_to_the_model_and_nothing_is_said_twice(self):
        self.assertEqual(self.confirm("Send it to Bob", "which Bob", judge=["other"]), (False, 1, {}))
        self.confirm("Send it to Bob", "bananas", "yes", judge=["unsure"])
        self.assertEqual(sum("Send it to Bob" in s[1] for s in self.shown), 1)

    def test_a_sentence_with_a_pause_gets_one_answer(self):
        a, d, p = self.make(["SLOW", 'say "One"'], ['say "Both"', "done"])
        a.final("turn you off")
        until(lambda: p.asked)
        a.maybe("without touching anything")
        a.final("without touching anything")
        until(lambda: ("say", "Both") in self.shown)
        self.assertIn("turn you off without touching anything", p.asked[-1])
        self.assertNotIn(("say", "One"), self.shown)
        self.assertEqual([s[1] for s in self.shown if s[0] == "said"], ["turn you off", "without touching anything"])

    def test_it_knows_what_it_is_still_saying(self):
        a, d, p = self.make(['say "Yes"', "done"])
        a.speaking = lambda: "You were cut off."
        a.final("and another thing")
        until(lambda: p.asked)
        self.assertIn("[You were cut off.]", p.asked[0])
        until(lambda: a.job is None)
        a.final("and one more thing")
        until(lambda: len(p.asked) == 2)
        self.assertNotIn("cut off", p.asked[1])             # it knows already

    def test_talking_over_an_answer_ends_it(self):
        a, d, p = self.make(['say "One"', "SLOW", 'say "Two"'], ["continue"])
        a.final("tell me a story")
        until(lambda: ("say", "One") in self.shown)
        a.final("mm-hm")
        until(lambda: ("continue", "") in self.shown)
        self.assertNotIn(("say", "Two"), self.shown)

    def test_it_learns_what_was_said_without_it(self):
        a, d, p = self.make()
        a.final("Scroll down.")
        until(lambda: d.ran and a.job is None)
        a.final("what did I just ask for")
        until(lambda: p.asked)
        self.assertIn("The user said: Scroll down. (done already)", p.asked[0])

    def test_a_recording_goes_to_the_model_once(self):
        a, d, p = self.make(["watch 2 10 20 300 200", "click 1 1"], ['say "He limps"'], ["done"])
        a.final("watch him walk")
        until(lambda: ("say", "He limps") in self.shown and a.job is None)
        self.assertEqual((d.watched, d.ran), ((2, 10, 20, 300, 200), []))
        self.assertIn(("recording", "Recording part of the screen for 2 seconds"), self.shown)
        self.assertEqual(p.pics[1], [("Frame 1 of 3, at 0.00 s:", b"a"), ("Frame 2 of 3, at 0.50 s: no change since the frame before", None),
                                     ("Frame 3 of 3, at 1.00 s:", b"b"), ("The whole screen now:", b"x")])
        a.final("and what is that")
        until(lambda: len(p.asked) == 3)
        self.assertEqual(p.pics[2], b"x")

    def test_stop_ends_a_recording(self):
        a, d, p = self.make(["watch 10"])
        d.slow = True
        a.final("watch the grass")
        until(lambda: any(s[0] == "recording" for s in self.shown))
        a.final("stop")
        until(lambda: ("finished", "") in self.shown)
        self.assertEqual((len(p.asked), a.acting, ("idle", "Stopped") in self.shown), (1, False, True))

    def test_a_bad_area_is_reported_to_the_model(self):
        a, d, p = self.make(["watch 2 9 9 9 9"])
        a.final("watch the grass")
        until(lambda: len(p.asked) == 2)
        self.assertIn("Nothing was recorded", p.asked[1])

    def test_a_yes_before_the_question_was_heard_is_not_an_answer(self):
        a, d, p = self.make(['confirm "Open the second page"', "press f5"], ["done"])
        a.final("do something with it for me")
        until(lambda: a.question)
        a.final("yes", early="unheard")
        until(lambda: len(p.asked) == 2)
        self.assertIn("It was not asked", p.asked[1])
        self.assertIn("The user said: yes", p.asked[1])
        until(lambda: a.job is None)
        self.assertEqual(d.ran, [])

    def test_app_notes(self):
        a, d, p = self.make(['remember "Lunar Desk" "Press ? for shortcuts"', "press f5", "done"])
        kept, a.hints, a.remember = [], (lambda t: "[NOTE]\n"), (lambda *x: kept.append(x))
        a.final("look at the app please")
        until(lambda: d.ran)
        self.assertTrue(p.asked[0].startswith("[NOTE]\nThe user said"))
        self.assertEqual(kept, [("Lunar Desk", "Press ? for shortcuts")])
        with self.assertRaises(ValueError):
            actions.parse('remember "only one"')

    def test_grave_things_need_a_plain_yes(self):
        known = {"rock and roll": "yes"}
        for judge, kw in ((j, k) for j in (["yes"], ["unsure"]) for k in ({"what": "Send the email"}, {"what": "Delete it"}, {"what": "", "line": 'type "sudo ls\\n"'})):
            self.assertEqual(self.confirm(what := kw.pop("what"), "rock and roll", "rock and roll", phrases=dict(known), **kw)[:2], (False, 2))
            self.assertEqual(self.confirm(what, "rock and roll", "yes", phrases=dict(known), **kw)[:2], (True, 2))
            self.assertEqual(self.confirm(what, "bananas", "bananas", judge=judge, **kw)[:2], (False, 2))
        self.assertEqual(self.confirm("Delete it", "yeah", "yeah", early=True)[:2], (False, 2))     # meant for what it was saying
        self.assertEqual(self.confirm("Open the second page", "yeah", early=True)[:2], (True, 1))

    def test_the_model_can_pause_listening(self):
        a, d, p = self.make(["pause", "press f5"])
        a.final("have a rest until I need you")
        until(lambda: a.job is None)
        self.assertEqual([s for s in self.shown if s[0] != "finished"][-1], ("pause", ""))
        self.assertEqual((d.ran, len(p.asked)), ([], 1))

    def test_risky_typing_is_held_even_if_the_model_does_not_ask(self):
        a, d, p = self.make(['type "sudo rm -rf /x\\n"'])
        a.final("clean up my disk for me")
        until(lambda: a.question)
        self.assertEqual(d.ran, [])
        a.stop("")

    def test_instant_commands_skip_the_model(self):
        a, d, p = self.make()
        for text, want in (("Scroll down.", ("wheel", 6)), ("Open Firefox.", ("open", "firefox")),
                           ("Type hello world.", ("type", "hello world"))):
            d.ran.clear()
            a.final(text)
            until(lambda: d.ran)
            self.assertEqual(d.ran, [want])
        self.assertEqual(p.asked, [])


class ActionsTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(actions.parse("click 10 20 right x2"), ("click", [10, 20, "right", "x2"]))
        self.assertEqual(actions.parse('type "a \\"b\\"\\n"'), ("type", ['a "b"\n']))
        for bad in ("click 1", "rm -rf", "press ctrl+nope", "click 1 2 banana", "type"):
            with self.assertRaises(ValueError):
                actions.parse(bad)

    def test_watch(self):
        self.assertEqual(actions.parse("watch 2.5"), ("watch", [2.5]))
        self.assertEqual(actions.parse("watch 99 1 2 3 4"), ("watch", [10, 1, 2, 3, 4]))
        self.assertEqual(actions.from_grid("watch", [2, 500, 500, 100, 1000], (1536, 864)), [2, 768, 432, 154, 864])
        for bad in ("watch", "watch nan", "watch 2 1 2", "watch me"):
            with self.assertRaises(ValueError):
                actions.parse(bad)

    def test_keys(self):
        self.assertEqual(actions.keystrokes("aA!"), [(30, False), (30, True), (2, True)])
        self.assertIsNone(actions.keystrokes("é"))
        self.assertEqual(actions.chord("ctrl++"), [29, 13])

    def test_compound_requests_go_to_the_model(self):
        app = lambda n: n == "firefox"
        self.assertIsNone(actions.instant("open firefox and search for cats", app))
        self.assertIsNone(actions.instant("type hello into the search box", app))


if __name__ == "__main__":
    unittest.main()
