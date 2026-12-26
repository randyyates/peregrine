"""Equal agents, one journal, one list of tasks and its live view."""
import io, json, os, re, tempfile, threading, time, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from unittest import mock
from peregrine import actions, crew, journal, lookup, planner, turns, voice
from peregrine.crew import Crew, Member, parse
from tests.test_agent import until
from tests.test_duo import Gate, Windows


class Desk(Windows):
    """It can show the screen to one agent while another has the turn."""
    def picture(self, rect, frame):
        return b"peek", {**self.place(), "frame": frame}


class CrewTest(unittest.TestCase):
    def setUp(self):
        for patch in (mock.patch.object(turns.sight, "changed", lambda a, b: a != b), mock.patch.object(journal.SECRETS, "known", set())):
            patch.start()
            self.addCleanup(patch.stop)

    def make(self, *minds, most=5, desktop=None, file=None):
        """minds: the replies of each agent, in the order in which they come to the front or get a job. The very first agent made is
        the first spare, the second one the first at the front."""
        self.shown, self.d = [], desktop or Desk()
        self.minds = [Gate(*m) for m in minds]
        order = [self.minds[i] if i < len(self.minds) else Gate() for i in (1, 0)] + self.minds[2:]
        show = lambda *s: self.shown.append(s)
        self.quiet = True
        self.c = Crew(self.d, lambda screen: Member(screen, order.pop(0) if order else Gate(), show), show, most=lambda: most)
        self.c.talking = lambda: not self.quiet
        self.rows = []
        self.c.view = self.rows.append
        if file:
            self.c.file = lambda: file
            self.c.restore()
        return self.c

    def said(self):
        return [t for s, t in self.shown if s == "say"]

    def rest(self):
        until(lambda: not self.c.busy() and not self.c.working() and not self.c.job)

    def states(self):
        return {w.subject: w.state for w in self.c.works}

    # ---- the journal ----
    def test_the_elephant(self):
        """2026-12-26, 04:00: one agent filmed, the user saw the red sign and asked, and another denied it."""
        c = self.make([["watch 3 100 100 400 300"], ['say "He swayed his trunk in the rain, then wandered off."', "done"]],
                      [['say "Yes, three seconds of the game, without sound."', "done"]])
        self.d.slow = True
        c.final("What is the elephant doing there?")
        until(lambda: any(s == "recording" for s, _ in self.shown))
        c.final("Were you recording?")
        until(lambda: self.said())
        asked = self.minds[1].asked[0]
        self.assertRegex(asked, r"\d\d:\d\d:\d\d job 1 \(What is the elephant doing there\?\): FILMED part of the user's screen for 3 seconds, pictures "
                                r"only, no sound\. A red recording sign is shown")
        self.assertIn("[The list, in hand now:\njob 1 (What is the elephant", asked)
        self.d.slow = False
        until(lambda: len(self.said()) == 2)
        self.assertEqual(self.said(), ["Yes, three seconds of the game, without sound.", "He swayed his trunk in the rain, then wandered off."])

    def test_every_command_leaves_a_line(self):
        self.assertEqual(actions.VERBS - set(journal.WORDS), set())
        examples = {"click": "click 1 2", "move": "move 1 2", "drag": "drag 1 2 3 4", "scroll": "scroll 1 2 3", "press": "press f5", "wait": "wait 5",
                    "remember": 'remember "a" "b"', "lookout": 'lookout "claude" "x"', "schedule": 'schedule "in an hour" "x"', "rule": 'rule "be brief"',
                    "watch": "watch 2", "live": 'live 9 "x"', "view": 'view "left"', "board": 'board "left"', "stay": 'stay "on"', "silent": 'silent "on"',
                    "number": "number 1 2 3", "label": 'label 1 2 "x"', "write": 'write 1 2 "x"', "plot": 'plot 1 2 3 4 "x"', "path": "path 1 2 3 4"}
        for verb in actions.VERBS - journal.UNSAID:
            line = examples.get(verb)
            if not line:
                axes, text = actions.DRAW.get(verb, ("", False))
                line = " ".join([verb, *["9"] * len(axes)]) if axes or verb == "clear" else f'{verb} "x"' if verb not in actions.COUNTS else verb
            j = journal.Journal()
            j.did(None, *actions.parse(line))
            self.assertEqual([e.kind for e in j.lines], [verb], line)
        c = self.make([], [["WAIT"]], [["WAIT"]])       # both jobs last until the end of the test
        for line in ('hand "x" "do x"', 'maybe "y" "do y"', "keep 2", 'pass 1 "more"', 'panel "hide"', "stop 1"):
            n = c.journal.n
            job = crew.Job("words", True)
            c.setting = lambda text: None
            c.command(c.front, job, *parse(line))
            self.assertGreater(c.journal.n, n, line)

    def test_a_sentence_that_is_no_longer_true_is_not_spoken(self):
        c = self.make([['say "I am not recording."', "done"], ['say "Yes, I am filming."', "done"]])
        first = self.minds[0]
        first.replies[0].insert(0, "WAIT")
        c.final("Are you recording?")
        until(first.at.is_set)
        c.journal.did("another", "watch", [3.0])
        first.go.set()
        until(lambda: self.said())
        self.rest()
        self.assertEqual(self.said(), ["Yes, I am filming."])
        self.assertIn("was not spoken", first.asked[1])
        self.assertIn("FILMED", first.asked[1])
        self.assertEqual([w for w in c.works], [])         # it stayed a question

    def test_passwords_stay_out(self):
        d = Desk()
        d.now = "Authentication required"
        out = io.StringIO()
        with mock.patch("sys.stdout", journal.Masked(out)), tempfile.TemporaryDirectory() as folder:
            c = self.make([['type "tulip-9"', 'press return', 'take "unlock"'], ["done"]], [["done"]], desktop=d, file=f"{folder}/tasks.json")
            c.final("Unlock that. The password is Rabbit seven seven")
            self.rest()
            time.sleep(0.6)
            c.final("My password is tulip-9")
            self.rest()
            saved = open(f"{folder}/tasks.json").read()
        self.assertIn(("Authentication required", "type", "tulip-9"), d.log)        # it was typed as it is
        text = " ".join(e.text for e in c.journal.lines)
        for where in (text, out.getvalue(), saved, json.dumps(self.rows)):
            self.assertNotIn("tulip", where)
            self.assertNotIn("Rabbit", where)
        self.assertIn(journal.HIDDEN, text)

    # ---- the front ----
    def test_the_one_who_hears_it_does_it(self):
        c = self.make([["click 1 2", "done"], ['say "Quite well."', "done"]])
        c.final("Close that window.")
        until(lambda: self.d.ran)
        self.rest()
        self.assertEqual(self.minds[0].pics, [b"peek"])
        c.final("How are you?")
        until(lambda: self.said())
        self.assertEqual(len(self.minds[0].asked), 2)       # the same one: nothing took it away from the front
        self.assertEqual(self.states(), {"Close that window": "done"})

    def test_its_first_look_waits_for_nobody(self):
        c = self.make([["open Editor", "WAIT", "click 1 1", "done"]], [['say "A map."', "done"]])
        c.final("Open the editor.")
        until(self.minds[0].at.is_set)
        c.screen.running = True             # the other one is in the middle of its turn
        c.final("What is that on my screen?")
        until(lambda: self.said())
        self.assertEqual(self.minds[1].pics, [b"peek"])
        c.screen.running = False
        self.minds[0].go.set()
        self.rest()

    def test_planning_ahead_only_for_a_whole_sentence(self):
        c = self.make([["click 1 2", "done"]])
        c.maybe("Could you please open the")
        time.sleep(0.1)
        self.assertEqual(self.minds[0].asked, [])
        c.maybe("Could you please open the window?")
        until(lambda: self.minds[0].asked)
        self.assertEqual(self.d.ran, [])
        c.final("Could you please open the window?")
        until(lambda: self.d.ran)
        self.assertEqual(len(self.minds[0].asked), 1)

    def test_a_correction_reaches_its_own_job(self):
        c = self.make([["click 1 1", 'take "table"'], ["click 2 2", "WAIT", "click 3 3"], ["click 5 5", 'say "Booked for seven."', "done"]],
                      [['pass 1 "seven, not six"', "done"]])
        c.final("Book a table for six.")
        until(self.minds[0].at.is_set)
        c.final("Make that seven.")
        until(lambda: c.works[0].job.notes)
        self.minds[0].go.set()
        until(lambda: self.said() == ["Booked for seven."])
        self.assertEqual([w.subject for w in c.works], ["table"])       # and nobody began it again
        self.assertNotIn(("click", 3, 3), self.d.ran)
        self.assertIn("(the user's exact words: Make that seven.)", self.minds[0].asked[2])

    def test_three_jobs_while_the_user_talks_corrects_and_stops(self):
        c = self.make([['hand "a" "do a"', 'hand "b" "do b"', "click 0 0", 'take "c"'], ["WAIT", "click 9 9"]],
                      [["WAIT", "click 1 1"], ["open A", "click 1 2", 'say "A is done."', "done"]], [["WAIT", "click 2 2"]],
                      [['say "Fine."', "done"], ['pass 1 "the red one"', "done"], ["stop 2", "done"], ["ignore"]])
        # the spare gets the first task handed out, the next agents the second task and the front
        c.final("Do a and b and c.")
        until(lambda: all(m.at.is_set() for m in self.minds[:3]))
        until(lambda: c.front.planner is self.minds[3])
        c.final("How are you?")
        until(lambda: self.said() == ["Fine."])
        c.final("The red one, please.")
        until(lambda: c.works[0].job.notes)
        c.final("Forget b.")
        until(lambda: self.states()["b"] == "stopped")
        for m in self.minds[:3]:
            m.go.set()
        until(lambda: "A is done." in self.said())
        self.assertNotIn(("click", 1, 1), self.d.ran)
        self.assertNotIn(("click", 2, 2), self.d.ran)
        self.assertIn(("click", 9, 9), self.d.ran)

    def test_words_of_an_agent_approve_nothing(self):
        c = self.make()
        w = c.give("send it", False, crew.Job("send the letter", True), "letter", "maybe")
        job = crew.Job("Yes, go ahead", True)
        job.first, job.acted = False, True
        c.command(c.front, job, *parse('pass 1 "yes, go ahead"'))
        self.assertEqual(w.raw, "send the letter")
        with self.assertRaises(ValueError):
            c.command(c.front, job, *parse("stop 1"))

    # ---- asking first ----
    def test_nothing_is_sent_without_a_yes(self):
        c = self.make([['confirm "Shall I send the letter to Dana?"'], ["click 7 7", 'say "Sent."', "done"]], [["click 1 2", "done"]])
        c.final("Send that letter.")
        until(lambda: c.question)
        self.assertEqual(self.d.ran, [])
        c.final("Yes.")
        until(lambda: self.said() == ["Sent."])
        self.assertEqual(self.d.ran, [("click", 7, 7)])

    def test_without_an_answer_it_waits_on_the_list_and_the_others_go_on(self):
        with mock.patch("peregrine.agent.SILENCE", 0.3):
            c = self.make([['hand "music" "play music"', 'confirm "Shall I send the letter to Dana?"'], ['confirm "Shall I send the letter to Dana?"'],
                           ["yes"], ["click 7 7", 'say "Sent."', "done"]],
                          [["click 1 2", 'say "It plays."', "done"]], [['pass 2 "yes, send it"', "done"]])
            c.final("Send that letter, and play music.")
            until(lambda: self.states().get("Send that letter, and play music") == "needs")
            until(lambda: self.said() == ["It plays."])
            self.assertEqual(self.d.ran, [("click", 1, 2)])
            until(lambda: any(r["state"] == "needs you" and "Dana" in r["now"] for r in self.rows[-1]))
            c.final("Yes, send it.")
            until(lambda: "Sent." in self.said())
        self.assertEqual(self.d.ran, [("click", 1, 2), ("click", 7, 7)])
        self.assertIn("You had asked the user", self.minds[0].asked[1])

    def test_a_second_sentence_never_swallows_the_first(self):
        """Side by side, 2026-12-26: "What are you working on?", right after a wish, was joined to it and never answered."""
        c = self.make([["WAIT", "click 1 1", "done"]], [['say "The form."', "done"]])
        c.final("Put Dana in the form.")
        until(self.minds[0].at.is_set)
        c.maybe("What are you working on right now?")
        c.final("What are you working on right now?")
        until(lambda: self.said() == ["The form."])
        self.assertIn("job 1 (Put Dana in the form)", self.minds[1].asked[0])
        self.minds[0].go.set()
        until(lambda: self.d.ran == [("click", 1, 1)])

    def test_two_questions_in_a_row_are_both_answered_and_stay_off_the_list(self):
        c = self.make([["WAIT", 'say "Five."', "done"]], [['say "Nine."', "done"]])
        c.final("How many are sent?")
        until(self.minds[0].at.is_set)
        c.final("How many are there?")
        self.minds[0].go.set()
        until(lambda: sorted(self.said()) == ["Five.", "Nine."])
        until(lambda: not c.works)

    def test_the_rest_of_a_sentence_joins_it(self):
        c = self.make([["WAIT"], ["click 1 1", "done"]])
        c.final("Put Dana in the form.")
        until(self.minds[0].at.is_set)
        c.final("and Lyon as the city.")
        self.minds[0].go.set()
        until(lambda: self.d.ran)
        self.assertIn("Put Dana in the form. and Lyon as the city.", self.minds[0].asked[1])

    def test_it_knows_the_open_windows(self):
        d = Desk()
        d.windows = lambda: [("Desk", "Desk"), ("Form", "Membership form")]
        c = self.make([['open "Membership form"', "click 1 1", "done"]], desktop=d)
        c.final("Fill in the form.")
        until(lambda: d.ran)
        self.assertIn('"Desk", "Membership form"]', self.minds[0].asked[0])
        self.assertEqual(d.log, [("Form", "click", 1, 1)])

    # ---- the voice ----
    def test_reports_that_pile_up_are_told_as_one(self):
        c = self.make([['say "Both are done: the gate is B12, and the music plays. More on either?"', "done"]])
        jobs = [c.give(x, False, crew.Job(x, True), x, "maybe") for x in ("flight", "music")]
        self.quiet = False
        c.news += [(jobs[0], "The gate is B12."), (jobs[1], "It plays.")]
        time.sleep(0.2)
        self.assertEqual(self.said(), [])
        self.quiet = True
        until(lambda: self.said())
        self.rest()
        self.assertEqual(len(self.said()), 1)
        self.assertIn("job 1 (flight): The gate is B12.", self.minds[0].asked[0])
        c.news.append((jobs[0], "It leaves at ten."))
        until(lambda: len(self.said()) == 2)
        self.assertEqual((self.said()[1], len(self.minds[0].asked)), ("It leaves at ten.", 1))      # one alone needs no model

    def test_other_sound_is_muted_while_it_speaks(self):
        did = []
        backend = type("B", (), {"quieten": staticmethod(lambda muted: did.append("mute") or [1]), "loud": staticmethod(lambda muted: did.append("loud"))})
        v = type("V", (), {"speaking": False})()
        with mock.patch.object(voice.Hush, "REST", 0.1):
            voice.Hush(v, lambda: True, backend)
            v.speaking = True
            until(lambda: did == ["mute"])
            v.speaking = False
            until(lambda: did == ["mute", "loud"])

    # ---- the list ----
    def test_three_wishes_in_one_breath_are_all_listed_and_done(self):
        c = self.make([['hand "plumber" "call the plumber"', 'hand "tea" "order tea"', "click 3 3", 'take "weather"'], ['say "Sunny."', "done"]],
                      [["WAIT", "click 1 1", "done"]], [], [["click 2 2", "done"]], most=1)
        c.final("Call the plumber, order more tea, and what is the weather tomorrow?")
        until(self.minds[1].at.is_set)
        until(lambda: self.said())
        until(lambda: any({"plumber", "tea"} <= {r["subject"] for r in rows} and any(r["subject"] == "tea" and r["state"] == "waiting" for r in rows)
                            for rows in self.rows))
        self.minds[1].go.set()
        until(lambda: set(self.states().values()) == {"done"})
        self.assertEqual(self.states(), {"plumber": "done", "tea": "done", "weather": "done"})
        until(lambda: [r["state"] for r in self.rows[-1]] == ["done"] * 3)

    def test_more_wishes_while_the_first_are_still_written_down(self):
        c = self.make([['hand "a" "do a"', "WAIT", 'hand "b" "do b"', "done"]], [["open A", "click 1 1", "done"]], [["open C", "click 3 3", "done"]],
                      [["open B", "click 2 2", "done"]])
        c.final("Do a and b.")
        until(self.minds[0].at.is_set)
        c.final("And do c.")
        until(lambda: ("click", 3, 3) in self.d.ran)
        self.minds[0].go.set()
        until(lambda: len(self.d.ran) == 6)
        self.rest()
        self.assertEqual(self.states(), {"a": "done", "b": "done", "And do c": "done"})

    def test_a_maybe_waits_for_the_user(self):
        c = self.make([['maybe "the wall" "find out about repainting the wall"', "done"], ["keep 1", "done"], ['maybe "x" "y"', "done"], ["stop 2", "done"]],
                      [["click 1 1", "done"]])
        c.final("We should repaint that wall some day.")
        self.rest()
        time.sleep(0.1)
        self.assertEqual((self.states(), self.d.ran, self.said()), ({"the wall": "maybe"}, [], []))
        until(lambda: self.rows[-1][0]["state"] == "maybe")
        c.final("Yes, look into the wall.")
        until(lambda: self.states()["the wall"] == "done")
        c.final("One should.")
        until(lambda: "x" in self.states())
        self.rest()
        c.final("No, drop that.")
        until(lambda: self.states()["x"] == "stopped")

    def test_the_list_outlives_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            file = f"{folder}/tasks.json"
            c = self.make([['hand "a" "do a"', 'hand "b" "do b"', "done"]], [["click 1 1", "WAIT"]], most=1, file=file)
            c.final("Yes, do a and b.")
            until(self.minds[1].at.is_set)
            until(lambda: os.path.exists(file) and '"b"' in open(file).read() and '"running"' in open(file).read())
            old, c.file = c, lambda: None
            c = self.make([], [["click 5 5", "done"]], [], [["click 6 6", "done"]], file=file)
            self.assertEqual(self.states(), {"a": "paused", "b": "paused"})
            time.sleep(0.1)
            self.assertEqual(self.d.ran, [])        # not before it listens
            c.wake()
            until(lambda: set(self.states().values()) == {"done"})
            asked = " ".join(m.asked[0] for m in self.minds if m.asked)
            self.assertIn("restarted in the middle of this", asked)
            self.assertEqual([w.raw for w in c.works], ["", ""])        # what they said before approves nothing now
            self.assertEqual(os.stat(file).st_mode & 0o777, 0o600)
            old.stop("")

    def test_stop_ends_what_runs_and_keeps_the_rest(self):
        c = self.make([['hand "a" "do a"', 'hand "b" "do b"', "done"], ["resume", "done"]], [["WAIT", "click 1 1"]], [], [["click 2 2", "done"]], most=1)
        c.final("Do a and b.")
        until(self.minds[1].at.is_set)
        until(lambda: "b" in self.states())
        self.rest_front()
        c.final("Stop.")
        self.assertEqual(self.states(), {"a": "stopped", "b": "paused"})
        self.minds[1].go.set()
        c.final("Go on with the list.")
        until(lambda: self.states()["b"] == "done")
        self.assertNotIn(("click", 1, 1), self.d.ran)

    def rest_front(self):
        until(lambda: not self.c.job)

    def test_what_waits_while_it_does_not_listen(self):
        c = self.make([["click 1 1", 'take "a"'], ["WAIT", "click 2 2"], ["done"]])
        c.final("Do a.")
        until(self.minds[0].at.is_set)
        c.stop("", sides=False)
        self.assertEqual(self.states(), {"a": "paused"})
        self.minds[0].go.set()
        c.wake()
        until(lambda: self.states()["a"] == "done")

    def test_taking_the_mouse_pauses_it(self):
        c = self.make([["click 1 1", "WAIT", "click 2 2"], ["click 3 3", "done"]], [["resume", "done"]])
        c.final("Do a.")
        until(self.minds[0].at.is_set)
        c.takeover()
        self.assertEqual(self.states(), {"Do a": "paused"})
        self.minds[0].go.set()
        c.final("Continue.")
        until(lambda: self.states()["Do a"] == "done")
        self.assertEqual(self.d.ran, [("click", 1, 1), ("click", 3, 3)])

    def test_what_a_lookout_waits_for_is_still_in_work(self):
        c = self.make()
        watcher = type("W", (), {"list": [{"label": "Claude in portal", "for": "the fix"}]})()
        for m in c.crew:
            m.watcher = watcher
        w = c.give("have Claude fix it", False, crew.Job("x", True), "the fix")
        until(lambda: w.state == "watching")
        until(lambda: any(r["now"] == "waiting for Claude in portal" and r["state"] == "in work" for r in self.rows[-1]))
        watcher.list = []
        until(lambda: w.state == "done")

    # ---- the live view ----
    def test_a_screen_job_and_a_background_job_appear_step_by_step(self):
        c = self.make([['hand "the match" "find out who won"', "open Spotify", "click 1 2", 'take "jazz"'], ["WAIT", "press f5"], ["done"]],
                      [["WAIT", 'say "The home team."', "done"]])
        c.final("Put on some jazz, and who won the match?")
        until(lambda: all(m.at.is_set() for m in self.minds[:2]))
        seek = self.minds[1]
        seek.seen_tool("WebSearch", {"query": "match result"})
        seek.seen_tool("WebFetch", {"url": "example.org/match"})
        row = lambda name: next((r for r in self.rows[-1] if r["subject"] == name), None) if self.rows else None
        until(lambda: row("the match") and row("the match")["now"] == "read the page example.org/match")
        self.assertEqual(row("the match")["before"], ["searched the web for match result"])
        self.assertEqual(row("jazz")["before"] + [row("jazz")["now"]], ["opened Spotify", "clicked in Spotify"])
        self.assertEqual({r["state"] for r in self.rows[-1]}, {"in work"})
        start = time.monotonic()
        self.minds[0].go.set()
        until(lambda: row("jazz")["now"] == "pressed f5 in Spotify" or row("jazz")["state"] == "done")
        self.assertLess(time.monotonic() - start, 0.5)
        seek.go.set()
        until(lambda: row("the match")["state"] == "done" and row("jazz")["state"] == "done")

    def test_the_view_on_the_screen(self):
        from PySide6 import QtCore, QtWidgets
        from peregrine.gui import Panel, panel_spot
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        p = Panel(app)
        self.addCleanup(p.deleteLater)
        self.assertTrue(p.windowFlags() & QtCore.Qt.WindowTransparentForInput and p.windowFlags() & QtCore.Qt.WindowStaysOnTopHint)
        rows = [{"n": i, "subject": f"job {i}", "state": "in work", "now": "clicked", "before": ["opened X", "typed “y”"]} for i in range(9)]
        p.change(rows)
        self.assertTrue(p.isVisible())
        self.assertLessEqual(p.height(), p.TALLEST)
        self.assertRegex(p.lines[-1][3], r"^and \d more$")
        area = app.primaryScreen().availableGeometry()
        self.assertTrue(area.contains(p.geometry()))
        self.assertEqual(p.geometry().right() + 1, area.right() + 1 - p.GAP)
        p.option("panel_place", "top left")
        self.assertEqual((p.x(), p.y()), (area.x() + p.GAP, area.y() + p.GAP))
        (x, y, w, h), _ = p.reserved()
        self.assertTrue(QtCore.QRect(x, y, w, h).contains(p.geometry()))
        self.assertFalse(p.grab().toImage().isNull())
        p.option("panel", False)
        self.assertFalse(p.isVisible())
        p.option("panel", True)
        self.assertTrue(p.isVisible())
        p.change([])
        self.assertFalse(p.isVisible())
        two = [("DP-1", 0, 0, 100, 100), ("DP-2", 100, 0, 100, 100)]
        self.assertEqual(panel_spot("top left of the right monitor", two), ("left", "top", "DP-2"))
        self.assertEqual(panel_spot("dp-1", two), ("right", "bottom", "DP-1"))
        self.assertRaises(ValueError, panel_spot, "somewhere", two)

    def test_it_is_moved_by_voice(self):
        c = self.make([['panel "top left"', "done"], ['panel "hide"', "done"]])
        c.setting = mock.Mock()
        c.final("Move the live view to the top left.")
        until(lambda: c.setting.call_args == mock.call("panel_place=top left"))
        self.rest()
        c.final("Hide it.")
        until(lambda: c.setting.call_args == mock.call("panel=off"))

    # ---- the rest ----
    def test_commands(self):
        self.assertEqual([parse(l) for l in ('pass 3 "a \\"b\\""', "stop 2", "stop all", 'hand "x" "y"', 'hand "y"', 'maybe "x" "y"', 'take "z"', "resume", "keep 4")],
                         [("pass", [3, 'a "b"']), ("stop", [2]), ("stop", [None]), ("hand", ["x", "y"]), ("hand", ["", "y"]), ("maybe", ["x", "y"]),
                          ("take", ["z"]), ("resume", []), ("keep", [4])])
        for bad in ('pass "x"', "stop", "stop it", "hand", "keep x", "panel", "maybe"):
            self.assertRaises(ValueError, parse, bad)

    def test_the_instructions(self):
        text = planner.instructions(role="crew")
        for verb in crew.OWN:
            self.assertRegex(text, rf"(?m)^{verb}\b")
        self.assertIsNone(re.search(r"\b(never|don't|do not|must not|avoid)\b", planner.CREW, re.I))

    def test_lookups_only_read(self):
        for line in ("git -C /x log -3", "git status", "git branch -a", "gh pr list -R a/b", "ps aux", "df -h"):
            lookup.command(line)
        for line in ("git push", "git log --output=x", "git branch -D x", "gh pr merge 1", "gh pr view 1 --web", "rm x", "git -c a=b log", "df; rm x", ""):
            self.assertRaises(ValueError, lookup.command, line)
        self.assertIn("load", lookup.look("uptime"))


if __name__ == "__main__":
    unittest.main()
