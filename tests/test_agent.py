import os
import json, threading, time, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import actions, agent
from peregrine.agent import Agent
from peregrine.backends.fake.desktop import Desktop
from peregrine.backends.linux.still import Watcher

FakeDesktop = lambda: Desktop({})

json_quote = json.dumps


class FakePlanner:
    def __init__(self, *replies): self.replies, self.asked, self.pics, self.begun = list(replies), [], [], []
    def begin(self): self.begun.append(len(self.asked))     # a clean page before the request that comes next
    def rest(self): pass
    def context(self): return ""
    def spent(self): return ""
    def ask(self, text, jpeg, on_line, cancelled):
        self.asked.append(text)
        self.pics.append(jpeg)
        for line in (self.replies.pop(0) if self.replies else ["done"]):
            if line == "SLOW":
                time.sleep(0.2)
            elif cancelled() or on_line(line) is False:
                break
        return 0.1


class Thinker(FakePlanner):
    """Takes its time before the first line, and is dropped as soon as nobody wants the reply."""
    think = 0.7

    def ask(self, text, jpeg, on_line, cancelled):
        end, self.dropped = time.monotonic() + self.think, getattr(self, "dropped", 0)
        while time.monotonic() < end:
            if cancelled():
                self.asked.append(text)
                self.pics.append(jpeg)
                self.dropped += 1
                return None
            time.sleep(0.005)
        return super().ask(text, jpeg, on_line, cancelled)


class Film(Desktop):
    """A desktop whose window in use changes at set times after the first click, watched by the real Watcher."""
    W, H = 400, 200

    def __init__(self, *changes):
        super().__init__({})
        self.changes, self.clicked = changes, None      # (seconds after the click, what the window shows from then on: patches)
        self.frame_size, self.frames = (self.W, self.H), {}
        where = {"id": "a", "title": "A", "rect": (0, 0, self.W, self.H), "covers": []}
        self.still = Watcher(self.look, lambda: where, lambda: ((0, 0), (self.W, self.H)))

    def view(self, rect, frame): pass

    def look(self):
        since = time.monotonic() - self.clicked if self.clicked else -1
        n = sum(at <= since for at, _ in self.changes)
        if n not in self.frames:
            rows = [bytearray(self.W * 4) for _ in range(self.H)]
            for x, y, w, h, shade in self.changes[n - 1][1] if n else ():
                for r in rows[y:y + h]:
                    r[x * 4:(x + w) * 4] = bytes([shade]) * (w * 4)
            self.frames[n] = type("Frame", (), {"width": self.W, "height": self.H, "stride": self.W * 4, "offset": 0,
                                                "data": b"".join(rows), "n": n})()
        return self.frames[n]

    def picture(self):
        where, frame = self.still.seen(), self.look()
        return b"%d" % frame.n, (where, frame)

    def matches(self, seen, what="all"): return self.still.matches(seen, what)
    def early(self, ms, cancelled): return self.still.early(ms / 1000, cancelled)
    def settle(self, cancelled, start=0.12, still=0.12, most=1.0): self.still.settle(cancelled, start, still, most)

    def run(self, verb, args, cancelled):
        if verb == "wait":
            return self.still.wait(args[0] / 1000, cancelled)
        self.still.mark()
        self.ran.append((verb, *args, self.look().n))
        self.clicked = self.clicked or time.monotonic()


PAGE, MORE = (0, 0, 400, 100, 90), (0, 100, 400, 100, 50)


def until(check, seconds=20):
    """Wait for check(). The seconds are for a busy computer: all that they cost is a longer wait for a failure."""
    end = time.monotonic() + seconds
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.005)


class AheadTest(unittest.TestCase):
    """The model gets the next screenshot while the wait goes on, and its answer counts only if the screen still matches."""
    def go(self, desktop, *replies, words="open the page for me please", think=0.7):
        self.shown = []
        p = Thinker(*replies)
        p.think = think
        a = Agent(desktop, p, lambda *s: self.shown.append(s))
        a.final(words)
        until(lambda: ("finished", "") in self.shown)
        return p

    def test_a_window_that_settles_once(self):
        d = Film((0.1, [PAGE]))
        p = self.go(d, ["click 10 10", "wait 3000"], ["click 20 150", "done"])
        self.assertEqual(d.ran, [("click", 10, 10, 0), ("click", 20, 150, 1)])
        self.assertEqual((p.pics, p.dropped), ([b"0", b"1"], 0))

    def test_a_window_that_changes_again_after_the_early_screenshot(self):
        d = Film((0.1, [PAGE]), (0.6, [PAGE, MORE]))
        p = self.go(d, ["click 10 10", "wait 3000"], ["click 20 150", "done"])
        self.assertEqual(p.dropped, 1)
        self.assertEqual(p.pics, [b"0", b"1", b"2"])    # the old one, too soon, and once more
        self.assertEqual(d.ran, [("click", 10, 10, 0), ("click", 20, 150, 2)])      # one click, and on what the last screenshot showed
        self.assertIn("leave that screenshot out of account", p.asked[2])
        self.assertTrue(p.asked[2].endswith(p.asked[1]))                # nothing it was told is lost

    def test_a_window_that_changes_twice_more(self):
        d = Film((0.1, [PAGE]), (0.6, [PAGE, MORE]), (1.2, [MORE]))
        p = self.go(d, ["click 10 10", "wait 3000"], ["click 20 150", "done"])
        self.assertEqual((p.pics, p.dropped), ([b"0", b"1", b"2", b"3"], 2))
        self.assertEqual(d.ran, [("click", 10, 10, 0), ("click", 20, 150, 3)])
        self.assertEqual(p.asked[3].count("leave that screenshot"), 1)

    def test_a_window_that_keeps_changing(self):
        d = Film(*[(0.05 * i, [(0, 0, 400, 100, i % 250)]) for i in range(1, 400)])
        p = self.go(d, ["click 10 10", "wait 500"], ["click 20 50", "click 20 180"], ["click 20 180", "done"])
        self.assertEqual(p.dropped, 0)                  # no early screenshot of it, and nothing goes round in circles
        self.assertEqual([r[:3] for r in d.ran], [("click", 10, 10), ("click", 20, 180)])      # not where it moves; where it stays, yes
        self.assertIn("the screen has changed there since your screenshot", p.asked[2])

    def test_one_that_changes_now_and_then_is_soon_left_to_rest(self):
        d = Film(*[(0.6 * i, [(0, 0, 400, 100, 9 * i)]) for i in range(1, 20)])
        wait = ["click 20 180", "wait 1000"]
        p = self.go(d, *[wait] * 4, ["done"])
        self.assertLessEqual(p.dropped, 2 * (agent.RESTARTS + len(d.ran)))
        self.assertLessEqual(len(d.ran), 4)
        self.assertEqual({r[:3] for r in d.ran}, {("click", 20, 180)})

    def test_stop_ends_it_while_it_looks_ahead(self):
        d, self.shown = Film((0.1, [PAGE])), []
        p = Thinker(["click 10 10", "wait 3000"], ["click 20 150", "done"])
        a = Agent(d, p, lambda *s: self.shown.append(s))
        a.final("open the page for me please")
        until(lambda: d.ran)
        time.sleep(0.4)
        a.final("Stop.")
        until(lambda: ("finished", "") in self.shown)
        self.assertEqual(len(d.ran), 1)
        until(lambda: not any(t.name == "looking ahead" for t in threading.enumerate()))

    def ran(self, changed, *replies, words="write to them for me please"):
        d = FakeDesktop()
        d.changed = changed
        p = self.go(d, *replies, words=words, think=0)
        return d, p

    def test_keys_go_only_to_the_window_in_the_screenshot(self):
        d, p = self.ran(("most",), ['type "hello"', "press tab"], ['type "hello"', "press tab", "done"])
        self.assertEqual(d.ran, [("type", "hello"), ("press", "tab")])         # once held up; a window that never rests does not do so again
        self.assertIn("the window in use has changed since your screenshot", p.asked[1])
        d, p = self.ran(("most", "window"), ['type "hello"'], ['type "hello"'], ["done"])
        self.assertEqual(d.ran, [])

    def test_its_own_changes_do_not_stop_the_keys_that_follow(self):
        d = FakeDesktop()
        run = d.run
        d.run = lambda verb, args, cancelled: (run(verb, args, cancelled), setattr(d, "changed", ("all", "most", "window")))
        self.go(d, ["press ctrl+l", 'type "example.org\\n"', "done"], think=0)
        self.assertEqual(len(d.ran), 2)

    def test_a_drag_needs_both_its_ends(self):
        d, p = self.ran(((30, 40),), ["drag 10 20 30 40"], ["done"])
        self.assertEqual(d.ran, [])

    def test_check_the_whole_stroke_before_touching_the_canvas(self):
        stroke = "drag 10 20 30 40 50 60"
        d, p = self.ran(((30, 40),), [stroke], ["done"])
        self.assertEqual(d.ran, [])
        self.assertIn("(30, 40)", p.asked[1])
        d, p = self.ran((), [stroke, "done"])
        self.assertEqual(d.ran, [("drag", 10, 20, 30, 40, 50, 60)])
        self.assertEqual(len(p.asked), 1)

    def test_an_approval_stands_when_the_window_has_changed(self):
        d = FakeDesktop()
        d.changed = ("window",)
        self.shown = []
        line = 'type "rm -r old\\n"'
        p = FakePlanner([line], ['confirm "Delete the old folder?"'], ["press alt+tab", line, "done"])
        a = Agent(d, p, lambda *s: self.shown.append(s))
        a.final("delete the old folder for me")
        until(lambda: a.question)
        a.final("Yes.")
        until(lambda: ("finished", "") in self.shown)
        self.assertIn("it has not been done", p.asked[2])
        self.assertEqual([r[0] for r in d.ran], ["press", "type"])              # in the right window, and without a second question
        self.assertEqual(sum(s[0] == "confirm" for s in self.shown), 1)

    def test_a_wait_in_the_middle_is_waited_for(self):
        d, p = self.ran((), ["click 1 2", "wait 100", "click 3 4", "done"])
        self.assertEqual(d.ran, [("click", 1, 2), ("wait", 100), ("click", 3, 4)])


class AgentTest(unittest.TestCase):
    def make(self, *replies):
        self.shown, self.drawn = [], []
        d, p = FakeDesktop(), FakePlanner(*replies)
        return Agent(d, p, lambda *s: self.shown.append(s), draw=self.drawn.append), d, p

    def test_it_says_when_it_cannot_see_rather_than_use_an_old_picture(self):
        a, d, p = self.make(['say "I cannot see the screen"', "done"])
        d.jpeg, d.blind = None, "no picture comes from the screen, even after opening the screen share again"
        a.final("what is on my screen")
        until(lambda: p.asked and any(s[0] == "say" for s in self.shown))
        self.assertIn("You cannot see the screen now: no picture comes from the screen", p.asked[0])
        self.assertEqual(p.pics, [None])            # no picture at all, not an old one

    def test_it_is_told_how_large_its_conversation_is(self):
        a, d, p = self.make(["click 1 2"], ["done"])
        p.context = lambda: "[Your conversation so far: 12,345 tokens.]"
        a.final("how full is your memory right now")
        until(lambda: ("idle", "Done") in self.shown)
        self.assertTrue(p.asked[0].startswith("[Your conversation so far: 12,345 tokens.]"))
        self.assertNotIn("12,345", p.asked[1])          # once a request, not every step
        a.final("save the file please now")
        until(lambda: len(p.asked) == 3)
        self.assertNotIn("12,345", p.asked[2])          # and only when it is asked

    def test_it_can_start_a_new_conversation(self):
        a, d, p = self.make(['say "Four."'], ['say "Starting afresh"', "afresh", "done"], ["done"])
        for n, text in enumerate(("what is two and two", "start a new conversation", "good morning to you"), 1):
            a.final(text)
            until(lambda: len(p.asked) == n)
            until(lambda: a.job is None)
        self.assertIn("what is two and two\nYou: say \"Four.\"", p.asked[1])
        self.assertIn("Starting afresh", p.asked[2])
        self.assertNotIn("Four.", p.asked[2])           # only the last exchange stays

    def test_work_survives_speech(self):
        a, d, p = self.make(["click 1 2", "SLOW", "press k"], ["done"])
        a.final("play that video")
        until(lambda: d.ran)
        a.maybe("That sounds good")
        a.final("That sounds good")
        until(lambda: a.job is None)
        self.assertEqual(d.ran, [("click", 1, 2), ("press", "k")])
        self.assertIn("That sounds good", p.asked[-1])

    def test_interruption_before_final_transcript(self):
        for words in ("Stop", "Cancel", "Hold on", "No, click the other one", "Don't press that"):
            a, d, p = self.make(["click 1 2", "SLOW", "press k"])
            a.final("play that video")
            until(lambda: d.ran)
            job = a.job
            self.assertFalse(a.interrupt("That sounds good"))
            self.assertTrue(a.interrupt(words), words)
            self.assertTrue(job.cancelled.wait(0.1))
            until(lambda: a.running is None)
            self.assertEqual(d.ran, [("click", 1, 2)])

    def test_failed_pause_is_not_success(self):
        a, d, p = self.make(["click 1 2"], ["press k"], ['say "The video is paused."', "done"],
                            ['say "I could not pause the video."'])
        d.watching_video = True
        d.matches = lambda *args: False
        a.final("Pause the video")
        until(lambda: a.job is None)
        self.assertFalse(d.ran)
        for i, line in enumerate(("click 1 2", "press k"), 1):
            self.assertIn(f"Command {line!r} was not done", p.asked[i])
        self.assertNotIn(("say", "The video is paused."), self.shown)
        self.assertIn(("say", "I could not pause the video."), self.shown)

    def test_a_user_pausing_does_not_make_a_rejected_command_succeed(self):
        a, d, p = self.make(["press k"], ['say "I paused it."'], ["done"])
        d.matches = lambda *args: False
        a.final("Pause the video")
        until(lambda: a.job is None)
        self.assertNotIn(("say", "I paused it."), self.shown)
        self.assertNotIn(("idle", "Done"), self.shown)

    def test_pause_verified_after_retry(self):
        a, d, p = self.make(["click 1 2"], ["press k"], ['say "It is paused."', "done"])
        d.watching_video = True
        d.matches = lambda seen, where: where == "most"
        def pause(verb, args, cancelled):
            self.assertEqual((verb, args[0]), ("press", "k"))
            d.watching_video = False
        d.run = pause
        a.final("Pause the video")
        until(lambda: a.job is None)
        self.assertIn(("say", "It is paused."), self.shown)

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
        self.assertNotIn("click the button\n", p.asked[1])          # a clean page: it never sees the partial request
        self.assertEqual(p.begun, [0, 1])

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

    def test_plain_answers_need_no_model(self):
        for what in ("Delete the folder", "Open the second page"):
            for said in ("Yeah.", "Yep", "Go ahead.", "Do it!", "Just do it.", "Right, exactly.", "That’ll work", "Yes, yes, yes.", "Sure, sounds good", "Okay, just do it then"):
                self.assertEqual(self.confirm(what, said)[:2], (True, 1), said)
                self.assertEqual(len(self.asked), 2, said)
            for said in ("No.", "Nope", "Leave it.", "No, leave it alone", "Not now, thanks", "Don't", "Oh, forget it"):
                self.assertEqual(self.confirm(what, said)[:2], (False, 1), said)
                self.assertEqual(len(self.asked), 2, said)

    def test_stop_and_never_mind_end_it(self):
        for said in ("Stop.", "Never mind."):
            a, d, p = self.make(['confirm "Send it"', "press return"])
            a.final("send the email to bob")
            until(lambda: a.question)
            a.final(said)
            until(lambda: ("finished", "") in self.shown)
            self.assertEqual((d.ran, len(p.asked)), ([], 1))

    def test_fillers_alone_are_no_answer(self):
        for said in ("Please", "oh", "thanks", "and then", "well", "not exactly", "no right", "yes but not yet"):
            self.assertIsNone(actions.POSITIVE.fullmatch(said.lower()), said)

    def test_the_meaning_of_other_answers_is_judged(self):
        """A word such as "don't" or "not" in them does not make them a no."""
        for said in ("Fine by me, no need to check with me every time.", "Carry on with that one.", "Make it so", "I don't mind at all"):
            for what in ("Delete the folder", "Open the second page"):
                self.assertEqual(self.confirm(what, said, judge=["yes"])[:2], (True, 1), said)
                self.assertIn(said, self.asked[1])
                self.assertIn(what, self.asked[1])
        for said in ("I'd rather you didn't", "let's keep it"):
            self.assertEqual(self.confirm("Delete the folder", said, judge=["no"])[:2], (False, 1), said)

    def test_conditions_are_for_the_model_to_sort_out(self):
        self.assertEqual(self.confirm("Delete the folder", "That works, but change Bob to Alice", judge=["other"])[:2], (False, 1))
        for said in ("Yes but not yet", "Sure, if it's free"):      # even if the model took it for a yes
            self.assertEqual(self.confirm("Delete the folder", said, "no", judge=["yes"])[:2], (False, 2), said)

    def test_what_an_answer_meant_before_is_a_hint(self):
        yes, asked, learned = self.confirm("Open the second page", "Rock and roll!", judge=["yes"])
        self.assertEqual((yes, asked, learned), (True, 1, {"rock and roll": "yes"}))
        self.assertEqual(self.confirm("Open the second page", "rock and roll", judge=["no"], phrases=learned)[:2], (False, 1))
        self.assertIn("it meant yes", self.asked[1])

    def test_an_unclear_answer_is_asked_about_once(self):
        for judge in (["unsure"], ["yes", "press f5"], ["yes it is"]):
            self.assertEqual(self.confirm("Open the second page", "bananas", "yep, go ahead", judge=judge)[:2], (True, 2))
        self.assertIn(("confirm", "I didn't catch whether that was a yes. Shall I go ahead?"), self.shown)
        self.assertEqual(self.confirm("Open the second page", "bananas", "cucumbers", judge=["unsure"])[:2], (False, 2))

    def test_a_question_back_goes_to_the_model(self):
        self.assertEqual(self.confirm("Send it to Bob", "which Bob", judge=["other"]), (False, 1, {}))

    def test_a_sentence_with_a_pause_gets_one_answer(self):
        a, d, p = self.make(["SLOW", 'say "One"'], ['say "Both"', "done"])
        a.final("find a recipe")
        until(lambda: p.asked)
        a.maybe("for onion soup")
        a.final("for onion soup")
        until(lambda: ("say", "Both") in self.shown)
        self.assertIn("find a recipe for onion soup", p.asked[-1])
        self.assertNotIn(("say", "One"), self.shown)
        self.assertEqual([s[1] for s in self.shown if s[0] == "said"], ["find a recipe", "for onion soup"])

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

    def test_a_reply_that_was_never_heard_is_not_lost(self):
        a, d, p = self.make(["ignore"], ['say "Scrolled. And the build failed."'])
        a.lost, a.speaking = (lambda: True), (lambda: "Never heard: the build failed.")
        a.final("no I was talking to Dana")             # not for it: the reply is said after all
        until(lambda: ("continue", "") in self.shown)
        until(lambda: a.job is None)
        a.told = ""
        a.final("Scroll down.")                         # done without the model, which then weighs the reply again
        until(lambda: ("say", "Scrolled. And the build failed.") in self.shown)
        self.assertEqual(len(d.ran), 1)
        self.assertIn("[Never heard: the build failed.]", p.asked[1])
        self.assertIn("Scroll down. (done already", p.asked[1])

    def test_without_one_nothing_is_added(self):
        a, d, p = self.make(["ignore"])
        a.final("no I was talking to Dana")
        until(lambda: ("idle", "Not for me") in self.shown)
        until(lambda: a.job is None)
        a.final("Scroll down.")
        until(lambda: d.ran and a.job is None)
        self.assertEqual((len(p.asked), ("continue", "") in self.shown), (1, False))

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
                                     ("Frame 3 of 3, at 1.00 s:", b"b"), ("The screenshot now:", b"x")])
        a.final("and what is that")
        until(lambda: len(p.asked) == 3)
        self.assertEqual(p.pics[2], b"x")

    def two(self, *replies, planner_limits=(2576, 4784)):
        """An agent on two monitors side by side, 2560x1440 each, and a model that takes large pictures."""
        self.shown, self.drawn = [], []
        d, p = FakeDesktop(), FakePlanner(*replies)
        d.shared = d.rect = (0, 0, 5120, 1440)
        p.limits = planner_limits
        a = Agent(d, p, lambda *s: self.shown.append(s), draw=self.drawn.append,
                  screens=lambda: [("DP-2", 0, 0, 2560, 1440), ("DP-3", 2560, 0, 2560, 1440)])
        return a, d, p

    def test_the_screenshot_shows_the_monitor_in_use_at_full_size(self):
        a, d, p = self.two(["click 100 50"], ["done"])
        d.window_in_use = ("Konsole", 2700, 100, 1200, 800)
        a.final("close that tab")
        until(lambda: a.job is None and len(p.asked) == 2)
        self.assertEqual(d.views[0], ((2560, 0, 2560, 1440), (2560, 1440)))
        self.assertIn('[The screenshot shows the right monitor DP-3, at 2560x1440. To see another part, write view "left"', p.asked[0])
        self.assertNotIn("[The screenshot shows", p.asked[1])          # told once, while it stays
        self.assertEqual(d.ran, [("click", 100, 50)])
        self.assertEqual(d.place()["origin"], (2560, 0))               # where the click lands: the backend counts from there

    def test_the_model_can_view_an_area_larger(self):
        a, d, p = self.two(["view 100 40 400 100"], ["click 10 10"], ["done"])
        d.window_in_use = ("Konsole", 2700, 100, 1200, 800)
        a.final("what are the tab names")
        until(lambda: a.job is None and len(p.asked) == 3)
        self.assertEqual(d.views[1], ((2660, 40, 400, 100), (800, 200)))          # twice its size: it is small
        self.assertIn("[The screenshot shows part of the desktop, 400x100 at 2660 40, at 800x200.", p.asked[1])
        a.final("and now")
        until(lambda: len(p.asked) == 4)
        self.assertEqual(d.views[-1][0], (2560, 0, 2560, 1440))        # a new request starts on the monitor in use

    def test_the_model_can_choose_a_monitor_or_all(self):
        a, d, p = self.two(['view "left"'], ['view "whole"'], ['view "DP-9"'], ["done"])
        a.final("look around")
        until(lambda: a.job is None and len(p.asked) == 4)
        self.assertEqual([v[0] for v in d.views[:3]], [(0, 0, 5120, 1440), (0, 0, 2560, 1440), (0, 0, 5120, 1440)])
        self.assertEqual(d.views[2][1], (2576, 724))
        self.assertIn("The view did not change: there is no monitor “dp-9”: there are DP-2, DP-3", p.asked[3])

    def test_one_screen_is_not_mentioned(self):
        a, d, p = self.make(["done"])
        a.final("hello")
        until(lambda: a.job is None and p.asked)
        self.assertNotIn("[The screenshot shows", p.asked[0])

    def test_the_board_s_monitor_is_shown_while_it_is_up(self):
        a, d, p = self.two(['board "the left monitor"'], ["done"])
        d.window_in_use = ("Konsole", 2700, 100, 1200, 800)       # the user works on the right one meanwhile
        a.final("teach me on the left monitor")
        until(lambda: a.job is None and len(p.asked) == 2)
        self.assertEqual(d.rect, (0, 0, 2560, 1440))
        self.assertEqual(a.board["rect"], [0, 0, 2560, 1440])
        a.final("next")
        until(lambda: len(p.asked) == 3)
        self.assertEqual(d.rect, (0, 0, 2560, 1440))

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
        now, rest = p.asked[0].split("\n", 1)
        self.assertRegex(now, r"^\[Now: \w+day \d{4}-\d\d-\d\d \d\d:\d\d\]$")       # for "tomorrow at 9" and the like
        self.assertTrue(rest.startswith("[NOTE]\nThe user said"))
        self.assertEqual(kept, [("Lunar Desk", "Press ? for shortcuts")])
        with self.assertRaises(ValueError):
            actions.parse('remember "only one"')

    def test_what_a_question_is_about(self):
        about = lambda heard, question: actions.told(question, heard)
        q = "I'll send Sam a message saying the build is fixed, with how to check it."
        self.assertTrue(about("Here it is. I'll send Sam a message", q))
        self.assertFalse(about("Here it is. I'll send Sam", q))
        q = "I'll send Sam this: The build is fixed. Please check it."       # the very words count
        self.assertFalse(about("I'll send Sam this:", q))
        self.assertTrue(about("I'll send Sam this: The build is fixed", q))
        q = "I'll delete the old folder, then push the rest, all right?"      # all of what is risky
        self.assertFalse(about("I'll delete the old folder, then", q))
        self.assertTrue(about("I'll delete the old folder, then push the rest", q))
        self.assertFalse(about("Shall I go", "Shall I go ahead?"))
        self.assertTrue(about("Shall I go ahead?", "Shall I go ahead?"))

    def test_it_tells_what_it_is_asking(self):
        a, d, p = self.make(['confirm "Send it to Sam"'], ["done"])
        a.final("send the draft to sam")
        until(lambda: a.question)
        self.assertEqual(a.asking, "Send it to Sam. Shall I?")

    def test_a_yes_to_something_risky_must_follow_the_question(self):
        self.assertEqual(self.confirm("Delete it", "yeah", "yeah", early=True)[:2], (False, 2))     # meant for what it was saying
        self.assertEqual(self.confirm("Open the second page", "yeah", early=True)[:2], (True, 1))

    def held(self, *replies):
        a, d, p = self.make(['type "sudo apt update; rm -rf /x\\n"'], *replies)
        a.final("clean up my disk for me")
        until(lambda: a.question)
        return a, d, p

    def questions(self):
        return [t for s, t in self.shown if s == "confirm"]

    def test_commands_are_never_read_aloud(self):
        raw = "I'm about to run a command that could change things on your computer. Shall I?"
        for reply, want in ((['confirm "I will delete the old files. Shall I?"'], "I will delete the old files. Shall I?"),
                            (['confirm "I will run rm -rf /x"'], raw), (["done"], raw), (["click 1 2"], raw)):
            a, d, p = self.held(reply)
            self.assertEqual((self.questions(), d.ran), ([want], []))
            self.assertIn("rm -rf", next(t for s, t in self.shown if s == "held"))        # but it can be read
            a.stop("")
        a, d, p = self.make(['confirm "Run ls ~/bin | grep x"'], ['confirm "I will look for it."'])
        a.final("look for it please")
        until(lambda: a.question)
        self.assertEqual(self.questions(), ["I will look for it. Shall I?"])     # a question, always
        a.stop("")

    def test_a_yes_runs_exactly_what_was_held_back(self):
        a, d, p = self.held(['confirm "I will clean up."'], ['type "sudo reboot\\n"'], ['confirm "I will restart."'], ["done"])
        a.final("Just do it.")
        until(lambda: len(self.questions()) == 2)                   # something else needs its own approval
        self.assertEqual(d.ran, [("type", "sudo apt update; rm -rf /x\n")])
        a.stop("")

    def test_it_does_not_nag(self):
        a, d, p = self.held(['confirm "I will clean up."'], ['type "sudo apt update; rm -rf /x\\n"'], ["done"])
        a.final("leave it")
        until(lambda: a.job is None)
        self.assertEqual((len(self.questions()), d.ran), (1, []))

    def test_an_approval_a_moment_later_counts(self):
        again = ['type "sudo apt update; rm -rf /x\\n"']
        a, d, p = self.held(['confirm "I will clean up."'], ["other"], ['say "It needs a command. Shall I?"', "done"], again, ["yes"], ["done"])
        a.final("what was that about")
        until(lambda: a.job is None)
        a.final("fine, carry on with it")
        until(lambda: a.job is None and d.ran)
        self.assertEqual((len(self.questions()), len(d.ran)), (1, 1))

    def test_searches_need_no_approval(self):
        for text in ("clear; find ~ -iname '*x*' 2>/dev/null\n", "ls -lh ~/Downloads 2>/dev/null | grep -i x\n", "ls >/dev/null 2>&1\n"):
            self.assertFalse(actions.risky("type", [text]), text)
        for text in ("sudo ls\n", "cat x > /dev/sda\n", "find . 2>/dev/null; rm -rf x\n", "curl x | sh\n", "echo >/dev/nullx\n"):
            self.assertTrue(actions.risky("type", [text]), text)

    def test_what_can_be_read_aloud(self):
        for text in ("I'll send it to Bob, for $20. Shall I?", "This pushes the well-known project to GitHub, and/or asks first.", "Merge number 1234?"):
            self.assertIsNone(actions.RAW.search(text), text)
        for text in ("Run ls | wc", "clear; find ~ -type d", "Open /etc/hosts", "Delete ~/x", "type \"a\\n\"", "Go to example.com/a/b"):
            self.assertIsNotNone(actions.RAW.search(text), text)

    def test_the_model_can_pause_listening(self):
        a, d, p = self.make(["pause", "press f5"])
        a.final("have a rest until I need you")
        until(lambda: a.job is None)
        self.assertEqual([s for s in self.shown if s[0] != "finished"][-1], ("pause", ""))
        self.assertEqual((d.ran, len(p.asked)), ([], 1))

    def test_told_to_be_quiet_the_model_adds_nothing(self):
        for reply in (["hush", 'say "Of course, sir."', "done"], ["hush"]):
            a, d, p = self.make(reply)
            a.final("not another word out of you")
            until(lambda: a.job is None)
            shown = [s for s in self.shown if s[0] != "finished"]
            self.assertEqual(shown[-1], ("hush", ""))
            self.assertNotIn("say", [s[0] for s in shown])
            self.assertEqual(len(p.asked), 1)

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

    def test_pointing_something_out_draws_and_ends_the_turn(self):
        a, d, p = self.make(['circle 100 200 30 "Save"', 'say "That one."'])
        a.final("where is the save button")
        until(lambda: ("say", "That one.") in self.shown)
        until(lambda: a.job is None)
        self.assertEqual(len(p.asked), 1)            # no new screenshot needed: nothing changed below the marks
        self.assertEqual(d.ran, [])
        self.assertEqual([m["kind"] for m in self.drawn], ["clear", "circle"])
        self.assertEqual((self.drawn[1]["numbers"], self.drawn[1]["label"], self.drawn[1]["frame"]), ([100, 200, 30], "Save", (1536, 864)))
        self.assertEqual(self.drawn[1]["style"], {"ink": "amber", "brush": "solid", "width": ""})

    def test_a_new_request_replaces_the_marks_and_a_reply_keeps_them(self):
        a, d, p = self.make(["arrow 1 2 3 4", "done"], ["highlight 1 2 3 4", "click 5 5"], ["label 9 9 \"here\"", "done"])
        a.final("show me the menu")
        until(lambda: a.job is None and len(self.drawn) == 2)
        a.final("and the other one")
        until(lambda: a.job is None and len(p.asked) == 3)
        self.assertEqual([m["kind"] for m in self.drawn], ["clear", "arrow", "clear", "highlight", "label"])

    def test_the_marks_can_be_cleared_by_voice_without_the_model(self):
        a, d, p = self.make()
        a.final("Clear the drawings.")
        until(lambda: self.drawn)
        self.assertEqual(self.drawn, [{"kind": "clear"}])
        self.assertEqual((p.asked, d.ran), ([], []))


class StayTest(unittest.TestCase):
    def test_staying_by_voice_without_the_model_and_by_the_model(self):
        made = AgentTest()
        a, d, p = made.make(['stay "on"', 'say "I will."'])
        changed = []
        a.setting = changed.append
        a.final("Keep listening.")
        until(lambda: changed)
        a.final("You can stop listening by yourself again.")
        until(lambda: len(changed) == 2)
        self.assertEqual((changed, p.asked), (["sleep=off", "sleep=on"], []))
        a.final("make sure you don't go off of listening mode, I am stepping away")
        until(lambda: ("say", "I will.") in made.shown)
        self.assertEqual(changed[-1], "sleep=off")
        self.assertEqual(actions.parse('stay "off"'), ("stay", [False]))
        with self.assertRaises(ValueError):
            actions.parse("stay maybe")


class PaceTest(unittest.TestCase):
    def test_the_model_can_change_how_fast_it_speaks(self):
        made, changed = AgentTest(), []
        a, d, p = made.make(['pace "a bit slower"', 'say "Better?"'])
        a.setting = changed.append
        a.final("I can hardly follow you when you rattle on like that")
        until(lambda: ("say", "Better?") in made.shown)
        self.assertEqual(changed, ["voice_speed=a bit slower"])
        self.assertEqual([actions.parse(f"pace {x}") for x in ('"Faster"', "1.5", "2")], [("pace", ["faster"]), ("pace", ["1.5"]), ("pace", ["2"])])
        for bad in ("pace", 'pace "3"', "pace 0.4", 'pace "quick"'):
            with self.assertRaises(ValueError):
                actions.parse(bad)


class ThemeTest(unittest.TestCase):
    def test_the_model_can_change_how_the_window_looks(self):
        made, changed = AgentTest(), []
        a, d, p = made.make(['theme "dark"', "done"])
        a.setting = changed.append
        a.final("that window of yours is blinding me at night")
        until(lambda: ("acting", "My window is dark") in made.shown)
        self.assertEqual(changed, ["theme=dark"])
        self.assertEqual([actions.parse(f"theme {x}") for x in ('"System"', "light")], [("theme", ["system"]), ("theme", ["light"])])
        for bad in ("theme", 'theme "blue"'):
            with self.assertRaises(ValueError):
                actions.parse(bad)


class ActionsTest(unittest.TestCase):
    def test_stroke_coordinates(self):
        verb, args = actions.parse("drag 50 100 200 300 400 500")
        self.assertEqual(actions.from_grid(verb, args, (2000, 500)), [100, 50, 400, 150, 800, 250])
        for bad in ("drag 1 2 3 4 5", "drag" + " 1 2" * 25):
            with self.assertRaises(ValueError):
                actions.parse(bad)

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

    def test_marks(self):
        plain = {"ink": "amber", "brush": "solid", "width": ""}
        self.assertEqual(actions.parse('circle 10 20 30 "Save button"'), ("circle", [10, 20, 30, "Save button", plain]))
        self.assertEqual(actions.parse("arrow 1 2 3.4 4"), ("arrow", [1, 2, 3, 4, "", plain]))
        self.assertEqual(actions.parse("highlight 1 2 3 4 Menu"), ("highlight", [1, 2, 3, 4, "Menu", plain]))
        self.assertEqual(actions.parse('label 5 6 "red"'), ("label", [5, 6, "red", plain]))      # quoted: words, not a colour
        self.assertEqual(actions.parse("clear"), ("clear", []))
        self.assertEqual(actions.parse('circle 1 2 3 red dashed thick "Save"'),
                         ("circle", [1, 2, 3, "Save", {"ink": "red", "brush": "dashed", "width": "thick"}]))
        self.assertEqual(actions.parse('path 1 2, 3 4, 5 6 "route" blue marker')[1],
                         [1, 2, 3, 4, 5, 6, "route", {"ink": "blue", "brush": "marker", "width": ""}])
        self.assertEqual(actions.parse("number 10 20 3")[1][:3], [10, 20, 3])
        for verb, line in (("ping", "ping 1 2 glow"), ("cross", "cross 1 2 3"), ("check", "check 1 2 3 green"),
                           ("spotlight", "spotlight 1 2 3 4"), ("rect", "rect 1 2 3 4 dotted"), ("line", "line 1 2 3 4 marker")):
            self.assertEqual(actions.parse(line)[0], verb)
        self.assertEqual(len(actions.parse("label 1 1 " + json_quote("x" * 200))[1][2]), actions.LABEL_MAX)
        for bad in ("circle 1 2", "circle 1 2 0", "label 1 2", "write 1 2", 'clear "x"', "clear red", "arrow 1 2 3", "highlight 1 2 -3 4",
                    "path 1 2", "path 1 2 3 4 5", "path " + " 1" * 34, "number 1 2"):
            with self.assertRaises(ValueError, msg=bad):
                actions.parse(bad)
        self.assertEqual(actions.from_grid("circle", [500, 500, 50, "", plain], (1536, 864)), [768, 432, 77, "", plain])
        self.assertEqual(actions.from_grid("highlight", [0, 500, 1000, 100, "x", plain], (1536, 864)), [0, 432, 1536, 86, "x", plain])
        self.assertEqual(actions.from_grid("number", [1000, 1000, 3, "", plain], (1536, 864)), [1536, 864, 3, "", plain])
        self.assertEqual(actions.from_grid("path", [0, 0, 500, 500, 1000, 1000, "", plain], (1536, 864))[:6], [0, 0, 768, 432, 1536, 864])
        for said in ("clear the drawings", "Please remove those circles from the screen.", "hide the marks", "get rid of the arrows"):
            self.assertEqual(actions.instant(said, lambda n: False), ["clear"], said)
        for said in ("clear the screen", "clear that", "remove the file"):
            self.assertIsNone(actions.instant(said, lambda n: False), said)

    def test_keys(self):
        self.assertEqual(actions.chord("ctrl++"), ["ctrl", "plus"])
        self.assertEqual(actions.chord("Control+T"), ["ctrl", "t"])
        self.assertEqual(actions.chord("cmd+space"), ["meta", "space"])
        self.assertEqual(actions.chord("ctrl+ "), ["ctrl", "space"])
        with self.assertRaisesRegex(ValueError, "unknown key 'nope' in ctrl\\+nope"):
            actions.chord("ctrl+nope")
        self.assertTrue(actions.risky("press", ["shift+del"]))
        self.assertTrue(actions.risky("press", ["Shift+Delete"]))
        self.assertFalse(actions.risky("press", ["shift+d"]))
        for keys in ("cmd+shift+backspace", "Cmd+Alt+Backspace", "cmd+alt+delete"):      # a Mac: empty the Trash, delete without it
            self.assertTrue(actions.risky("press", [keys]), keys)
        for keys in ("cmd+backspace", "delete", "backspace", "shift+backspace"):
            self.assertFalse(actions.risky("press", [keys]), keys)

    def test_shortcuts_by_meaning(self):
        no, keys = lambda n: False, {"new_tab": "meta+t", "back": "meta+[", "redo": "meta+shift+z", "zoom_in": "meta+="}
        self.assertEqual(actions.instant("new tab", no, keys), ["press meta+t"])
        self.assertEqual(actions.instant("go back", no, keys), ["press meta+["])
        self.assertEqual(actions.instant("redo that", no, keys), ["press meta+shift+z"])
        self.assertEqual(actions.instant("zoom in", no, keys), ["press meta+="])
        self.assertEqual(actions.instant("new tab", no), ["press ?"])       # only whether it is one matters
        self.assertEqual(actions.patience("new tab"), actions.QUICK)

    def test_the_agent_uses_the_desktops_shortcuts(self):
        d, p = FakeDesktop(), FakePlanner()
        a = Agent(d, p, lambda *s: None)
        a.final("New tab.")
        until(lambda: d.ran)
        self.assertEqual(d.ran, [("press", d.shortcuts["new_tab"])])
        self.assertEqual(p.asked, [])

    def test_only_what_is_inside_the_quotes_is_typed(self):
        no = lambda n: False
        for text, typed in (('type "wörld ✓"', "wörld ✓"), ("type 'hello'", "hello"), ("type \u201chello there\u201d", "hello there"),
                            ("type \u2018ok\u2019", "ok"), ('type "Dr. Smith".', "Dr. Smith"), ('type "log in"', "log in"),
                            ('type ""', ""), ('Type: "a b"', "a b")):
            self.assertEqual(actions.instant(text, no), ["type " + json.dumps(typed)], text)
        for text, typed in (('type he said "hi"', 'he said "hi"'), ('type "a" or "b"', '"a" or "b"'), ("type it's", "it's"),
                            ('type "hello', '"hello')):
            self.assertEqual(actions.instant(text, no), ["type " + json.dumps(typed)], text)
        self.assertIsNone(actions.instant('type "a" into the search box', no))

    def test_compound_requests_go_to_the_model(self):
        app = lambda n: n == "firefox"
        self.assertIsNone(actions.instant("open firefox and search for cats", app))
        self.assertIsNone(actions.instant("type hello into the search box", app))


if __name__ == "__main__":
    unittest.main()
