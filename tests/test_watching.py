"""Live watches: they go on in the background, and the user can talk to Peregrine meanwhile."""
import json, os, subprocess, sys, tempfile, threading, time, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from peregrine import actions, live, planner, sight
from peregrine.agent import Agent
from peregrine.live import Live
from peregrine.tasks import Tasks
from tests.test_agent import FakeDesktop, FakePlanner, until
from tests.test_silence import RUN, SETUP

LIVE = 'live 600 "the download ends" 0 0 500 300'


class Watching(unittest.TestCase):
    def setUp(self):
        for thing, name, value in ((live, "EVERY", 0.01), (sight, "changed", lambda a, b: a != b)):
            self.addCleanup(setattr, thing, name, getattr(thing, name))
            setattr(thing, name, value)

    def make(self, *replies):
        self.shown = []
        self.d, self.p = FakeDesktop(), FakePlanner(*replies)
        self.a = Agent(self.d, self.p, lambda *s: self.shown.append(s))
        self.a.tasks = Tasks()
        self.addCleanup(self.a.end_live)
        return self.a, self.d, self.p

    def said(self, text):
        return ("say", text) in self.shown

    def idle(self):
        until(lambda: not self.a.job and not self.a.running and self.a.jobs.empty())

    def watch(self, *replies, first=(LIVE, 'say "I will tell you."', "done")):
        a, d, p = self.make(list(first), *replies)
        a.final("tell me when the download ends")
        until(lambda: a.lives)
        self.idle()
        return a, d, p

    def over(self):
        self.d.seen = b"changed"
        until(lambda: self.a.news)


class TalkingTest(Watching):
    def test_the_request_is_over_at_once_and_the_watch_goes_on(self):
        a, d, p = self.watch()
        self.assertTrue(self.said("I will tell you."))
        self.assertEqual((len(p.asked), a.acting, len(a.lives)), (1, False, 1))
        self.assertIn(("acting", "Watching for the download ends"), self.shown)

    def test_it_answers_and_acts_while_it_watches(self):
        a, d, p = self.watch(['say "Noon."', "done"], ["click 3 4", "done"])
        for heard, done in (("what time is it", lambda: self.said("Noon.")), ("click the button", lambda: ("click", 3, 4) in d.ran)):
            a.maybe(heard)                              # as when it is spoken: planned at the pause, begun at the end
            a.final(heard)
            until(done)
            self.idle()
        self.assertEqual(len(a.lives), 1)               # neither ended it
        self.assertIn('watching the screen live, in the background, for:\n"the download ends"', p.asked[1])

    def test_the_change_comes_as_a_turn_of_its_own(self):
        a, d, p = self.watch(['say "It has ended."', "done"])
        self.over()
        time.sleep(0.05)
        self.assertEqual(len(p.asked), 1)               # it waits until the app says that all is quiet
        self.assertTrue(a.tell())
        until(lambda: self.said("It has ended."))
        self.idle()
        self.assertEqual(d.watched, (1.0, 0, 0, 500, 300))
        self.assertIn("Live: the screen changed", p.asked[1])
        self.assertIn('"the download ends" again', p.asked[1])
        self.assertIn("The request it was for: tell me when the download ends", p.asked[1])
        self.assertNotIn("The user said", p.asked[1])
        self.assertEqual((p.pics[1][0][1], p.pics[1][-1]), (b"a", ("The screenshot now:", b"x")))
        self.assertFalse(a.tell())                      # once

    def test_it_never_cuts_into_what_goes_on(self):
        a, d, p = self.watch(["SLOW", "SLOW", 'say "Noon."', "done"], ['say "It has ended."', "done"])
        a.final("what time is it")
        until(lambda: len(p.asked) == 2)
        self.over()
        self.assertFalse(a.tell())
        until(lambda: self.said("Noon."))
        self.idle()
        self.assertTrue(a.tell())
        until(lambda: self.said("It has ended."))

    def test_the_user_comes_first_and_the_outcome_is_not_lost(self):
        a, d, p = self.watch(["SLOW", "SLOW", 'say "It has ended."', "done"], ['say "Noon."', "done"], ['say "It has ended."', "done"])
        self.over()
        a.tell()
        until(lambda: len(p.asked) == 2)
        a.maybe("what time is it")
        a.final("what time is it")
        until(lambda: self.said("Noon."))
        self.idle()
        self.assertFalse(self.said("It has ended."))
        self.assertIn("The user said: what time is it", p.asked[2])     # not joined to the words of the watch
        self.assertIn("reaches you next, by itself", p.asked[2])
        self.assertTrue(a.tell())
        until(lambda: self.said("It has ended."))

    def test_the_time_runs_out(self):
        a, d, p = self.watch(['say "Nothing came."', "done"])
        a.lives[0].seconds = 0.05
        until(lambda: a.news)
        a.tell()
        until(lambda: self.said("Nothing came."))
        self.assertIn("seconds you watched for the download ends", p.asked[1])
        self.assertEqual(p.pics[1], b"x")

    def test_a_change_that_is_not_the_one(self):
        a, d, p = self.watch([LIVE], ['say "It has ended."', "done"])
        self.over()
        a.tell()
        until(lambda: a.lives)
        self.idle()
        self.assertEqual((a.lives[0].checks, a.lives[0].request), (1, "tell me when the download ends"))
        self.assertEqual(len(p.asked), 2)               # live alone ends the reply
        a.lives[0].checks = live.CHECKS - 1             # but not for ever
        d.seen = b"again"
        until(lambda: a.news)
        self.p.replies.insert(0, [LIVE])
        a.tell()
        until(lambda: self.said("It has ended."))
        self.assertIn("looked often enough", p.asked[3])

    def test_what_it_does_itself_is_not_the_change_it_waits_for(self):
        a, d, p = self.watch()
        a.acting = True
        d.seen = b"its own window"
        time.sleep(0.1)
        self.assertEqual((len(a.lives), a.news), (1, []))
        d.seen = b"g"                                   # and gone again
        a.acting = False
        time.sleep(0.1)
        self.assertEqual(len(a.lives), 1)

    def test_a_watch_that_fails_is_told_too(self):
        a, d, p = self.watch(['say "I lost it."', "done"])
        def broken(): raise RuntimeError("the display is gone")
        d.seen = broken
        until(lambda: a.news)
        a.tell()
        until(lambda: self.said("I lost it."))
        self.assertIn("ended early: the display is gone", p.asked[1])

    def test_a_screen_that_cannot_be_seen_is_no_change(self):
        self.addCleanup(setattr, live, "BLIND", live.BLIND)
        a, d, p = self.watch()
        d.seen = None
        time.sleep(0.1)
        self.assertEqual(len(a.lives), 1)
        live.BLIND = 0.05
        until(lambda: a.news)
        self.assertEqual(a.news[0].outcome, "blind")

    def test_a_bad_area_and_too_many(self):
        a, d, p = self.make(['live 60 "x" 9 9 9 9'], ['live 60 "a"', 'live 60 "b"', 'live 60 "c"', 'live 60 "d"'], ["done"])
        a.final("watch it")
        until(lambda: len(p.asked) == 3)
        self.assertIn("not a part of the screen", p.asked[1])
        self.assertIn("already watching for 3 things", p.asked[2])
        self.assertEqual([w.what for w in a.lives], ["a", "b", "c"])

    def test_the_view_may_change_meanwhile(self):
        """What a backend is asked to look at is a place on the screen, fixed when the watch begins."""
        a, d, p = self.make()
        d.spot, asked = lambda area: sight.Spot((2560, 0, 100, 100)), []
        d.glimpse = lambda area: asked.append(area) or b"g"
        w = Live(d, 5, "x", (0, 0, 50, 50))
        d.view((0, 0, 100, 100), (100, 100))
        w.seconds = 0
        w.run(lambda: False)
        self.assertEqual(set(asked), {(2560, 0, 100, 100)})

    def test_a_scheduled_task_waits_for_its_own(self):
        a, d, p = self.make([LIVE], ['say "It ended."', "done"])
        outcome = []
        self.assertIsNone(a.scheduled({"text": "wait for the download", "approved": False}, outcome.append))
        until(lambda: a.acting)
        d.seen = b"changed"
        until(lambda: outcome)
        self.assertEqual((outcome[0]["text"], a.lives, a.news), ("It ended.", [], []))
        self.assertIn("Live: the screen changed", p.asked[1])


class EndingTest(Watching):
    def test_stop_watching_by_voice_needs_no_model(self):
        a, d, p = self.watch()
        w = a.lives[0]
        a.maybe("stop watching the screen")
        a.final("Stop watching the screen, please.")
        self.assertTrue(self.said("I've stopped watching."))
        d.seen = b"changed"
        time.sleep(0.05)
        self.assertEqual((a.lives, a.news, w.over.is_set(), len(p.asked)), ([], [], True, 1))

    def test_the_words_for_it(self):
        for text in ("Stop watching.", "Please stop watching the screen", "Cancel the watch", "You can stop watching now", "End the live watch."):
            self.assertTrue(actions.UNWATCH.fullmatch(actions.plain(text)), text)
        for text in ("Stop the music", "Stop watching the build", "Watch the screen", "Stop"):
            self.assertIsNone(actions.UNWATCH.fullmatch(actions.plain(text)), text)

    def test_the_model_ends_it_by_name(self):
        a, d, p = self.watch(['forget "the download"', "done"])
        a.watcher = type("W", (), {"forget": lambda self, name: (_ for _ in ()).throw(ValueError("no such lookout"))})()
        a.final("never mind about the download")
        until(lambda: not a.lives)
        self.idle()
        self.assertEqual(len(p.asked), 2)               # nothing failed

    def test_stop_ends_what_goes_on_first(self):
        a, d, p = self.watch(["press a", "SLOW", "SLOW", "SLOW", "press b"])
        a.final("do something long")
        until(lambda: d.ran)
        a.final("stop")
        self.idle()
        self.assertEqual((len(d.ran), len(a.lives)), (1, 1))        # the watch goes on
        a.final("stop", True)                                       # only its talking was meant
        self.assertEqual(len(a.lives), 1)
        a.final("stop")
        self.assertEqual(a.lives, [])
        self.assertIn(("idle", "Stopped watching"), self.shown)

    def test_switched_off_it_watches_no_more(self):
        a, d, p = self.watch()
        a.stop("")
        self.assertEqual(a.lives, [])
        self.assertIn("watch for the download ends was ended", a.missed[-1])

    def test_an_ended_watch_does_not_come_back(self):
        a, d, p = self.watch(["SLOW", "SLOW", 'say "It has ended."'])
        self.over()
        a.tell()
        until(lambda: len(p.asked) == 2)
        a.end_live()
        a.final("what time is it")
        self.idle()
        self.assertEqual(a.news, [])


class TaskTest(Watching):
    FIRST = ('task "Get the game"', LIVE, "done")

    def go_on(self):
        self.idle()
        return self.a.go_on()

    def test_the_task_waits_for_the_watch_and_goes_on_with_it(self):
        a, d, p = self.watch(["press a", "done"], ["done"], first=self.FIRST)
        self.assertFalse(self.go_on())                  # neither done nor begun again
        self.assertEqual(a.tasks.rows()[0]["says"], "With the screen, for the download ends")
        self.over()
        a.tell()
        until(lambda: d.ran)
        self.idle()
        self.assertIn("It is for task 1", p.asked[1])
        self.assertEqual(a.tasks.get(1)["state"], "done")

    def test_ended_the_task_needs_the_user(self):
        a, d, p = self.watch(first=self.FIRST)
        a.final("stop watching")
        self.assertEqual(a.tasks.get(1)["state"], "needs")

    def test_taken_off_the_list_the_watch_ends(self):
        a, d, p = self.watch(first=self.FIRST)
        a.take_off(1)
        self.assertEqual(a.lives, [])

    def test_put_back_with_its_task(self):
        a, d, p = self.watch(["SLOW", "SLOW", "press a", "done"], ['say "Noon."', "done"], ["press a", "done"], first=self.FIRST)
        self.over()
        a.tell()
        until(lambda: len(p.asked) == 2)
        a.final("what time is it")
        until(lambda: self.said("Noon."))
        self.assertFalse(self.go_on())                  # it is told as what it is, not begun as a task
        self.assertTrue(a.tell())
        until(lambda: d.ran)
        self.idle()
        self.assertEqual(a.tasks.get(1)["state"], "done")


class OvertakenTest(Watching):
    """On 2026-12-29 speech that began after a request had spoken, but before its first click, left it running out of reach: 15 sentences in
    81 seconds were heard, and neither they nor "stop" could end it."""
    def speak_early(self):
        a, d, p = self.make(['say "Right."', "SLOW", "press a", "SLOW", "SLOW", "press b", "done"], ['say "Ninety percent."', "done"])
        a.final("build it with Claude")
        until(lambda: self.said("Right."))
        self.assertFalse(a.acting)
        a.maybe("what is our usage")
        until(lambda: d.ran)                            # meanwhile it has begun to act
        return a, d, p

    def test_what_is_said_reaches_the_request_at_work(self):
        a, d, p = self.speak_early()
        a.final("what is our usage")
        until(lambda: self.said("Ninety percent."))
        self.assertEqual(d.ran, [("press", "a"), ("press", "b")])
        self.assertIn("The user said: what is our usage", p.asked[1])

    def test_so_does_stop(self):
        a, d, p = self.speak_early()
        a.final("stop")
        self.idle()
        self.assertEqual((d.ran, len(p.asked)), ([("press", "a")], 1))

    def test_so_do_words_that_came_out_differently(self):
        a, d, p = self.speak_early()
        a.final("what is our usage at")
        until(lambda: self.said("Ninety percent."))
        self.assertEqual(d.ran, [("press", "a"), ("press", "b")])
        self.assertIn("The user said: what is our usage at", p.asked[1])

    def test_a_false_start_leaves_it_alone(self):
        a, d, p = self.speak_early()
        a.resume()
        self.assertIsNotNone(a.job)                     # it is the one in hand again
        self.idle()
        self.assertEqual(d.ran, [("press", "a"), ("press", "b")])


class OtherWaitsTest(Watching):
    def test_writing_a_teaching_guide_holds_up_nobody(self):
        a, d, p = self.make(['teach "chess"'], ['say "Noon."', "done"])
        written = threading.Event()
        self.addCleanup(written.set)
        a.lessons = type("L", (), {"guide": lambda self, subject, say: written.wait(30) and ("Chess", "text", True)})()
        a.final("teach me chess")
        until(lambda: len(p.asked) == 1)
        time.sleep(0.1)
        begun = time.monotonic()
        a.final("what time is it")
        until(lambda: self.said("Noon."))
        self.assertLess(time.monotonic() - begun, 5)

    def test_a_claude_command_that_hangs_is_ended_once_its_reply_is_dropped(self):
        """It says a line and then nothing more, not even when interrupted."""
        self.addCleanup(setattr, planner, "STALLED", planner.STALLED)
        planner.STALLED = 0.3
        event = {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"text": "press a\n"}}}
        p = planner.ClaudeCLI.__new__(planner.ClaudeCLI)
        p.lock, p.note, p.up, p.wanted, p.model, p.effort = threading.Lock(), lambda: "", True, 0, "m", "low"
        p.p = subprocess.Popen([sys.executable, "-c", f"import time; print({json.dumps(event)!r}, flush=True); time.sleep(60)"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.close)
        lines, dropped = [], threading.Event()
        t = threading.Thread(target=lambda: p.ask("hi", None, lines.append, dropped.is_set), daemon=True)
        t.start()
        until(lambda: lines)
        time.sleep(0.5)
        self.assertTrue(t.is_alive())                   # as long as it is wanted, it may take its time
        dropped.set()
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertFalse(p._alive())                    # so the next request starts another


APP = r"""
from peregrine import live, sight
live.EVERY, sight.changed = 0.02, lambda a, b: a != b
app.BETWEEN = 0.3
def play():
    until(lambda: "hear" in box and "on" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    out, d = {}, box["d"]
    model.replies[:] = [['live 600 "the download ends"', "done"], ['say "Noon."', "done"], ['say "It has ended."', "done"], ['live 600 "a reply"', "done"]]
    d.shortcut()
    until(lambda: box.get("open"))
    says = lambda text: ("say", text) in statuses
    say("Tell me when the download ends.")
    until(lambda: box["window"].watches.count() == 1)       # listed, with a button
    say("What time is it?")
    until(lambda: says("Noon."))
    until(lambda: box["voice"].speaking)
    d.seen = b"changed"
    time.sleep(1.2)
    out["while it speaks"] = says("It has ended.")
    box["voice"].stop()
    until(lambda: says("It has ended."))
    out["listed after"] = box["window"].watches.count()
    box["voice"].stop()
    time.sleep(0.5)
    say("Tell me when a reply comes.")
    until(lambda: box["window"].watches.count() == 1)
    time.sleep(0.5)
    say("Stop watching.")
    until(lambda: says("I've stopped watching."))
    until(lambda: box["window"].watches.count() == 0)
    out["asked"] = len(model.asked)
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""


class AppTest(unittest.TestCase):
    def test_the_whole_app_talks_while_it_watches(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_VAULT": home + "/vault", "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            run = subprocess.run([sys.executable, "-c", SETUP + APP + RUN], env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        self.assertEqual(json.loads(line.split("RESULT ", 1)[1]), {"while it speaks": False, "listed after": 0, "asked": 4})


if __name__ == "__main__":
    unittest.main()
