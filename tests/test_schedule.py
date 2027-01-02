import datetime as dt, json, os, stat, tempfile, threading, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import actions, schedule, watcher
from peregrine.agent import Agent
from peregrine.schedule import LATE, RETRY, Scheduler, background, describe, parse
from tests.test_agent import FakeDesktop, FakePlanner, until

MONDAY = dt.datetime(2026, 12, 21, 10, 0).timestamp()      # Monday 21 December 2026, 10:00


def at(*args):
    return dt.datetime(*args).timestamp()


class ParseTest(unittest.TestCase):
    def test_once(self):
        for when, then in (("in 20m", at(2026, 12, 21, 10, 20)), ("in 1h30m", at(2026, 12, 21, 11, 30)),
                           ("in 2 hours", at(2026, 12, 21, 12, 0)), ("In 1 day.", at(2026, 12, 22, 10, 0)),
                           ("18:30", at(2026, 12, 21, 18, 30)), ("9:15", at(2026, 12, 22, 9, 15)),     # passed today
                           ("6pm", at(2026, 12, 21, 18, 0)), ("6:30 am", at(2026, 12, 22, 6, 30)), ("at 11", at(2026, 12, 21, 11, 0)),
                           ("12am", at(2026, 12, 22, 0, 0)), ("12pm", at(2026, 12, 21, 12, 0)),
                           ("tomorrow 9:00", at(2026, 12, 22, 9, 0)), ("tomorrow at 9", at(2026, 12, 22, 9, 0)),
                           ("fri 9:00", at(2026, 12, 25, 9, 0)), ("Monday 9:00", at(2026, 12, 28, 9, 0)),
                           ("monday 11:00", at(2026, 12, 21, 11, 0)), ("2026-12-24 18:30", at(2026, 12, 24, 18, 30))):
            self.assertEqual(parse(when, MONDAY), (then, None), when)

    def test_repeats(self):
        first, every = parse("every 2h", MONDAY)
        self.assertEqual((first, every["seconds"]), (MONDAY + 7200, 7200))
        self.assertEqual(parse("every hour", MONDAY)[1]["seconds"], 3600)
        first, every = parse("every weekday 8:00", MONDAY)
        self.assertEqual((first, every), (at(2026, 12, 22, 8, 0), {"days": [0, 1, 2, 3, 4], "at": [8, 0]}))
        self.assertEqual(parse("every day at 10:30", MONDAY)[0], at(2026, 12, 21, 10, 30))
        first, every = parse("every mon,thu 18:30", MONDAY)
        self.assertEqual((first, every["days"]), (at(2026, 12, 21, 18, 30), [0, 3]))
        self.assertEqual(schedule.following(every, first), at(2026, 12, 24, 18, 30))
        self.assertEqual(schedule.following(parse("every weekday 8:00", MONDAY)[1], at(2026, 12, 25, 9, 0)), at(2026, 12, 28, 8, 0))
        self.assertEqual(parse("every saturday and sunday 7am", MONDAY)[1]["days"], [5, 6])

    def test_what_cannot_be(self):
        for when in ("2026-12-20 9:00", "today 9:00", "every 1m", "soon", "in a while", "every blursday 8:00", "9",
                     "2026-02-30 9:00", "25:00", "13pm", "every 5m30"):
            with self.assertRaises(ValueError, msg=when):
                parse(when, MONDAY)
        self.assertEqual(parse("every day", MONDAY)[1]["seconds"], 86400)

    def test_described(self):
        for when, said in (("in 20m", "at 10:20"), ("tomorrow 9:00", "tomorrow at 9:00"), ("fri 9:00", "on Friday at 9:00"),
                           ("2027-01-05 9:00", "on Tuesday 5 January at 9:00"), ("every 2h", "every 2 hours"),
                           ("every 90m", "every 90 minutes"), ("every day 8:00", "every day at 8:00"),
                           ("every weekday 8:05", "every weekday at 8:05"), ("every tue,fri 18:30", "every Tuesday, Friday at 18:30")):
            first, every = parse(when, MONDAY)
            self.assertEqual(describe({"next": first, "every": every}, MONDAY), said, when)
        self.assertEqual(schedule.spoken(MONDAY - 86400, MONDAY), "yesterday at 10:00")

    def test_the_command(self):
        self.assertEqual(actions.parse('schedule "in 20m" "check the oven timer"'), ("schedule", ["in 20m", "check the oven timer", False, False]))
        self.assertEqual(actions.parse('schedule "every day 8:00" "sum up my mail" background approved'),
                         ("schedule", ["every day 8:00", "sum up my mail", True, True]))
        self.assertEqual(actions.parse('unschedule "2"'), ("unschedule", ["2"]))
        self.assertEqual(actions.parse("schedules"), ("schedules", []))
        for bad in ('schedule "in 20m"', 'schedule in 20m do it', 'schedule "in 20m" "x" always', 'schedule "" "x"'):
            with self.assertRaises(ValueError, msg=bad):
                actions.parse(bad)


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now, self.events, self.started, self.why, self.changes = MONDAY, [], [], None, 0
        self.s = self.make()

    def make(self):
        def changed():
            self.changes += 1
        return Scheduler(self.begin, self.events.extend, changed, self.tmp.name + "/schedule.json", lambda: self.now)

    def begin(self, task, finish):
        if self.why:
            return self.why
        self.started.append((task, finish))

    def heard(self):
        out, self.events[:] = [(e["plain"], e["ask"]) for e in self.events], []
        return out

    def test_once_at_its_time(self):
        self.s.add("in 20m", "check the oven")
        self.now += 19 * 60
        self.s.check()
        self.assertEqual(self.started, [])
        self.now += 60
        self.s.check()
        self.s.check()                      # not twice
        self.assertEqual([t["text"] for t, _ in self.started], ["check the oven"])
        self.assertEqual((self.s.list, self.s.busy()), ([], True))     # running
        self.started[0][1]({"text": "The oven is off."})
        self.assertEqual(self.heard(), [("From your scheduled task: The oven is off.", False)])
        self.assertFalse(self.s.busy())

    def test_repeats_move_on(self):
        self.s.add("every weekday 8:00", "sum up my mail")
        for day in (22, 23, 24):
            self.now = at(2026, 12, day, 8, 0, 30)
            self.s.check()
            self.started.pop()[1]({"text": "Nothing new."})
            self.assertEqual(self.s.list[0]["next"], at(2026, 12, day + 1, 8, 0))
        self.now = at(2026, 12, 25, 8, 1)
        self.s.check()
        self.started.pop()[1]({})
        self.assertEqual(self.s.list[0]["next"], at(2026, 12, 28, 8, 0))       # past the weekend
        self.assertEqual(self.heard()[-1], ("Your scheduled task, sum up my mail, is done.", False))

    def test_late_runs_up_to_a_limit(self):
        self.s.add("in 1h", "water the plants")
        self.now += 3600 + LATE - 60
        self.s.check()
        self.assertEqual(len(self.started), 1)
        self.s.add("in 1h", "feed the cat")
        self.now += 3600 + LATE + 60
        self.s.check()
        self.assertEqual(len(self.started), 1)
        self.assertEqual(self.s.list, [])
        self.assertIn("I missed a task you scheduled, feed the cat, because Peregrine was not running", self.heard()[0][0])

    def test_waiting_for_the_screen(self):
        self.s.add("in 1m", "tidy the desktop")
        self.why = "the screen was locked"
        for _ in range(3):
            self.now += 1800
            self.s.check()
        self.assertEqual((self.started, len(self.s.list)), ([], 1))
        self.why = None
        self.now += 60
        self.s.check()
        self.assertEqual(len(self.started), 1)
        self.s.add("in 1m", "tidy it again")
        self.why = "the screen was locked"
        self.now += 120
        self.s.check()
        self.now += LATE
        self.s.check()
        self.assertIn("because the screen was locked", self.heard()[0][0])

    def test_taken_over_tries_again(self):
        self.s.add("every day 10:05", "back up the photos")
        self.now += 300
        self.s.check()
        self.started.pop()[1]({"retry": True})
        self.assertEqual(self.heard(), [])
        self.assertEqual(sorted((t["next"] - self.now, bool(t["every"])) for t in self.s.list),
                         [(RETRY, False), (86400, True)])
        self.now += RETRY
        self.s.check()
        self.assertEqual(self.started[0][0]["text"], "back up the photos")
        self.assertEqual(len(self.s.list), 1)

    def test_what_held_or_failed_is_reported(self):
        self.s.add("in 1m", "send the report to Ana")
        self.now += 60
        self.s.check()
        self.started.pop()[1]({"text": "The report is written.", "held": "sending it to Ana"})
        self.assertEqual(watcher.preview(self.events[0]), "Your scheduled task, send the report to Ana, needs your approval for sending it to Ana. The report is written.")
        self.assertEqual(self.heard(), [("From your scheduled task, send the report to Ana: The report is written. It's waiting "
                                         "for your approval of this: sending it to Ana", True)])
        self.s.add("in 1m", "x")
        self.now += 60
        self.s.check()
        self.started.pop()[1]({"failed": "No network."})
        self.assertEqual(self.heard(), [("Your scheduled task, x, failed. No network.", False)])
        self.s.add("in 1m", "y")
        self.now += 60
        self.s.check()
        self.started.pop()[1]({"stopped": True})
        self.assertEqual(self.heard(), [])

    def test_kept_and_cancelled(self):
        self.s.add("in 2h", "second")
        self.s.add("in 1h", "first one", background=True, approved=True)
        self.s.add("every day 9:00", "third")
        self.assertEqual(self.make().list, self.s.list)
        self.assertEqual(os.stat(self.tmp.name + "/schedule.json").st_mode & 0o777, 0o600)
        told = self.s.told()
        self.assertIn("1. first one: at 11:00, in the background, fully approved", told)
        self.assertIn("3. third: every day at 9:00, next tomorrow at 9:00, on the screen", told)
        self.assertEqual(self.s.remove("2"), 1)
        self.assertEqual([t["text"] for t in self.s.list], ["first one", "third"])
        self.assertEqual(self.s.remove("First One"), 1)
        with self.assertRaisesRegex(ValueError, "(?s)no such task.*third"):
            self.s.remove("fourth")
        self.assertEqual(self.s.remove(""), 1)
        self.assertEqual((self.make().list, self.s.busy()), ([], False))

    def test_the_window_list(self):
        self.s.add("in 2h", "second")
        task = self.s.add("in 1h", "first", approved=True)
        self.assertEqual(self.s.entries(), [(task["id"], "At 11:00: first (fully approved)"), (self.s.list[0]["id"], "At 12:00: second")])
        self.s.remove(task["id"])
        self.assertEqual(len(self.s.entries()), 1)

    def test_an_id_of_digits_only_is_still_an_id(self):
        """The window cancels by id, and about one random id in 43 has no letter in it."""
        for n in (1, 2, 3):
            self.s.add(f"in {n}h", f"task {n}")
        self.s.list[1]["id"] = "00000001"   # as a number, it would be the first task
        self.assertEqual(self.s.remove("00000001"), 1)
        self.assertEqual([t["text"] for t in self.s.list], ["task 1", "task 3"])
        self.assertEqual(self.s.remove("2"), 1)             # a spoken number is still a place in the list
        self.assertEqual([t["text"] for t in self.s.list], ["task 1"])

    def test_limits(self):
        for bad in (("in 1m", " "), ("in 1m", "x" * 2001), ("whenever", "x")):
            with self.assertRaises(ValueError):
                self.s.add(*bad)
        for i in range(schedule.MOST):
            self.s.add("in 1h", f"task {i}")
        with self.assertRaisesRegex(ValueError, "cancel one"):
            self.s.add("in 1h", "one too many")

    def test_a_broken_file_is_no_schedule(self):
        with open(self.tmp.name + "/schedule.json", "w") as f:
            f.write("[{}, 3")
        self.assertEqual(self.make().list, [])


class BackgroundTest(unittest.TestCase):
    """Claude Code is replaced by a script that writes what it was given and answers as told."""
    def run_(self, answer, approved=False, **kw):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fake, args = os.path.join(tmp.name, "claude"), os.path.join(tmp.name, "args")
        with open(fake, "w") as f:
            f.write(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {args}\n{answer}\n")
        os.chmod(fake, stat.S_IRWXU)
        out = background({"text": "sum up the logs", "approved": approved}, "haiku", command=(fake,), **kw)
        with open(args) as f:
            self.args = f.read().split("\n")
        return out

    def reply(self, **d):
        return "printf '%s\\n' '" + json.dumps({"type": "result", "is_error": False, "result": "", **d}) + "'"     # dash's echo reads \\n

    def test_it_reports_what_was_found(self):
        out = self.run_(self.reply(result="The logs are **clean**. `0` errors."))
        self.assertEqual(out, {"text": "The logs are clean. 0 errors."})
        self.assertEqual(self.args[:2], ["-p", "sum up the logs"])
        self.assertIn("dontAsk", self.args)
        self.assertNotIn("bypassPermissions", self.args)
        self.assertEqual(self.args[self.args.index("--model") + 1], "haiku")

    def test_the_users_own_verbose_setting_changes_nothing(self):
        """With it Claude Code writes every event, the result last, instead of the result alone."""
        events = [{"type": "system", "subtype": "init"}, {"type": "assistant"}, {"type": "result", "is_error": False, "result": "All clean."}]
        said = lambda e: "printf '%s\\n' '" + json.dumps(e) + "'"
        self.assertEqual(self.run_(said(events)), {"text": "All clean."})
        self.assertIn("no answer", self.run_(said(events[:2]))["failed"])

    def test_what_was_refused_waits_for_approval(self):
        out = self.run_(self.reply(result="The summary is written.\nWAITING: saving it to your notes", permission_denials=[{"tool_name": "Write"}]))
        self.assertEqual(out, {"text": "The summary is written.", "held": "saving it to your notes"})
        out = self.run_(self.reply(result="There are 15 files.", permission_denials=[{"tool_name": "Bash"}]))
        self.assertEqual(out, {"text": "There are 15 files."})       # it found another way: nothing waits

    def test_full_approval_asks_nothing(self):
        self.run_(self.reply(result="Done."), approved=True)
        self.assertIn("bypassPermissions", self.args)
        self.assertNotIn("dontAsk", self.args)

    def test_failures(self):
        self.assertEqual(self.run_(self.reply(is_error=True, result="Rate limited."))["failed"], "Rate limited.")
        self.assertIn("no answer", self.run_("echo broken >&2")["failed"])
        self.assertIn("more than", self.run_("sleep 30", limit=4)["failed"])
        self.assertEqual(schedule.RUNNING, set())
        stop = threading.Event()
        threading.Timer(4, stop.set).start()
        self.assertEqual(self.run_("sleep 30", cancelled=stop.is_set), {"stopped": True})


class AgentScheduleTest(unittest.TestCase):
    def make(self, *replies):
        self.shown, self.aside, self.done = [], [], []
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d, p = FakeDesktop(), FakePlanner(*replies)
        a = Agent(d, p, lambda *s: self.shown.append(s), aside=self.aside.append)
        a.scheduler = Scheduler(lambda *_: None, lambda e: None, file=self.tmp.name + "/s.json")
        return a, d, p

    def task(self, a, text="tidy the desktop", approved=False):
        return a.scheduled({"text": text, "approved": approved}, self.done.append)

    def test_scheduling(self):
        a, d, p = self.make(['schedule "in 20m" "check the oven"', 'say "I will."', "done"])
        a.final("check the oven in twenty minutes")
        until(lambda: a.job is None)
        self.assertEqual([(t["text"], t["approved"], t["background"]) for t in a.scheduler.list], [("check the oven", False, False)])
        self.assertIn(("acting", f"Scheduled {a.scheduler.describe(a.scheduler.list[0])}: check the oven"), self.shown)

    def test_full_approval_is_confirmed(self):
        for answer, kept in (("Yes.", [True]), ("No.", [])):
            a, d, p = self.make(['schedule "every day 8:00" "email Bob the sales figures" background approved'], ['say "Done."', "done"])
            a.final("every morning email Bob the figures, no need to ask me")
            until(lambda: a.question)
            self.assertIn("I won't ask you first", self.shown[-1][1])
            a.final(answer)
            until(lambda: a.job is None)
            self.assertEqual([t["approved"] for t in a.scheduler.list], kept)
            self.assertIn("it is scheduled, fully approved" if kept else "nothing was scheduled", p.asked[-1])

    def test_a_bad_time_goes_back_to_the_model(self):
        a, d, p = self.make(['schedule "whenever" "x" approved'], ["done"])
        a.final("do x whenever")
        until(lambda: a.job is None)
        self.assertIn("Nothing was scheduled: cannot read", p.asked[-1])
        self.assertEqual(a.scheduler.list, [])

    def test_listing_and_cancelling(self):
        a, d, p = self.make(["schedules"], ['unschedule "oven"', "done"])
        a.scheduler.add("in 20m", "check the oven")
        a.final("what have you got planned, and cancel the oven one")
        until(lambda: a.job is None)
        self.assertRegex(p.asked[1], r"1\. check the oven: (tomorrow )?at")     # tomorrow, late in the evening
        self.assertEqual(a.scheduler.list, [])

    def test_a_task_runs_and_reports(self):
        a, d, p = self.make(["press ctrl+s", 'say "Saved it."', "done"])
        self.assertIsNone(self.task(a))
        until(lambda: self.done)
        self.assertEqual(self.done, [{"text": "Saved it.", "held": None, "failed": None}])
        self.assertEqual((d.ran, self.aside), ([("press", "ctrl+s")], ["Saved it."]))
        self.assertNotIn("say", [s[0] for s in self.shown])         # not aloud
        self.assertIn("never ask them anything", p.asked[0])
        self.assertIn("The task: tidy the desktop", p.asked[0])

    def test_not_while_busy(self):
        a, d, p = self.make(["SLOW", "done"])
        a.final("do a slow thing")
        until(lambda: p.asked)
        self.assertEqual(self.task(a), "you were busy with me")

    def test_without_approval_it_stops_there(self):
        a, d, p = self.make(['confirm "Send the email to Bob"', "press return"])
        self.task(a, "send Bob the figures")
        until(lambda: self.done)
        self.assertEqual(self.done[0]["held"], "Send the email to Bob")
        self.assertEqual((d.ran, a.question), ([], None))
        a, d, p = self.make(['type "sudo rm -rf /tmp/x\\n"'], ['confirm "Delete the folder"'])
        self.task(a, "clear the folder")
        until(lambda: self.done)
        self.assertEqual((d.ran, self.done[0]["held"]), ([], "Delete the folder"))

    def test_full_approval_goes_ahead(self):
        a, d, p = self.make(['type "rm -r ~/old\\n"', 'confirm "Send it"'], ["press return", "done"])
        self.task(a, "clear out old and send it", approved=True)
        until(lambda: self.done)
        self.assertEqual(d.ran, [("type", "rm -r ~/old\n"), ("press", "return")])
        self.assertIn("Approved in advance", p.asked[1])
        self.assertIsNone(self.done[0]["held"])
        self.assertNotIn("confirm", [s[0] for s in self.shown])

    def test_a_task_cannot_schedule(self):
        a, d, p = self.make(['schedule "in 1m" "again" approved'], ["done"])
        self.task(a)
        until(lambda: self.done)
        self.assertIn("cannot change the schedule", p.asked[1])
        self.assertEqual(a.scheduler.list, [])

    def test_only_stop_and_takeover_interrupt_the_running_commands(self):
        for interrupt in ("takeover", "talk", "stop"):
            a, d, p = self.make(["click 1 1", "SLOW", "SLOW", "click 2 2"], ["done"])
            self.task(a)
            until(lambda: d.ran)
            if interrupt == "takeover":
                a.takeover()
            elif interrupt == "talk":
                a.final("open my mail please")
            else:
                a.final("Stop.")
            until(lambda: self.done)
            until(lambda: a.job is None)
            if interrupt == "talk":
                self.assertIn(("click", 2, 2), d.ran)
                self.assertNotIn("open my mail", p.asked[1])
                self.assertIn("open my mail", p.asked[2])
                continue
            self.assertEqual(self.done, [{"stopped": True} if interrupt == "stop" else {"retry": True}], interrupt)
            self.assertNotIn(("click", 2, 2), d.ran)


if __name__ == "__main__":
    unittest.main()


class ScriptTest(unittest.TestCase):
    """Scripts in a folder of their own; Claude Code is a stand-in that writes one and answers as told."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.folder = tmp.name, os.path.join(tmp.name, "scripts")

    def program(self, name, body, folder=None):
        path = os.path.join(folder or self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, stat.S_IRWXU)
        return path

    def claude(self, last_line, makes=None):
        """A stand-in for Claude Code that, in the folder it runs in, writes a script, and ends its answer with the line."""
        make = f"printf '#!/bin/sh\\necho 42 GB free\\n' > {makes}\n" if makes else ""      # Peregrine makes it executable
        reply = json.dumps({"type": "result", "is_error": False, "result": f"I wrote it.\n{last_line}"})
        return self.program("claude", f"printf '%s\\n' \"$@\" > {self.dir}/args\npwd > {self.dir}/pwd\n{make}printf '%s\\n' '{reply}'")

    def args(self):
        with open(f"{self.dir}/args") as f:
            return f.read().split("\n")

    def test_a_script_is_written_in_its_folder(self):
        fake = self.claude("SCRIPT: free_space.sh /home", makes="free_space.sh")
        line, why = schedule.author({"text": "say how much space is free", "approved": False}, "haiku", command=(fake,), folder=self.folder)
        self.assertEqual((line, why), ("free_space.sh /home", None))
        with open(f"{self.dir}/pwd") as f:
            self.assertEqual(f.read().strip(), os.path.realpath(self.folder))
        self.assertTrue(os.path.exists(os.path.join(self.folder, "INDEX.md")))
        args = self.args()
        self.assertIn("dontAsk", args)
        self.assertIn(f"Write(/{os.path.realpath(self.folder)}/**)", args)
        self.assertNotIn("bypassPermissions", args)
        self.assertIn("must never send", "\n".join(args[args.index("--append-system-prompt") + 1:]))
        out = schedule.scripted({"text": "x", "approved": False, "script": line}, folder=self.folder)
        self.assertEqual(out, {"detail": "42 GB free", "held": None, "script": True})

    def test_an_approved_task_gets_a_dry_run(self):
        fake = self.claude('SCRIPT: `bash send.sh --to "Ana B"`', makes="send.sh")
        os.makedirs(self.folder, exist_ok=True)
        line, _ = schedule.author({"text": "send it", "approved": True}, command=(fake,), folder=self.folder)
        self.assertEqual(line, "send.sh --to 'Ana B'")             # by its name: Peregrine runs it, and nothing in front
        args = self.args()
        self.assertIn("--dry-run option", "\n".join(args[args.index("--append-system-prompt") + 1:]))
        self.assertIn("dontAsk", args)          # writing it is never fully approved

    def test_no_script(self):
        for last, makes, why in (("NO SCRIPT: it needs judgement about the mail", None, "it needs judgement about the mail"),
                                 ("SCRIPT: missing.sh", None, "no such script"), ("SCRIPT: ../claude", None, "no such script"),
                                 ("Nothing to say", None, "I wrote it.")):
            line, said = schedule.author({"text": "x", "approved": False}, command=(self.claude(last, makes),), folder=self.folder)
            self.assertIsNone(line, last)
            self.assertIn(why, said, last)

    def test_only_its_own_scripts_run(self):
        self.program("ok.sh", "echo fine", self.folder)
        self.program("outside.sh", "echo no")
        with open(os.path.join(self.folder, "plain.sh"), "w") as f:
            f.write("echo not executable")
        self.assertEqual(schedule.script("ok.sh a 'b c'", self.folder), [os.path.join(os.path.realpath(self.folder), "ok.sh"), "a", "b c"])
        self.assertEqual(schedule.script("./ok.sh", self.folder)[0], os.path.join(os.path.realpath(self.folder), "ok.sh"))
        self.assertEqual(schedule.script("python3 ok.sh", self.folder)[1:], [])
        for bad in ("../outside.sh", self.dir + "/outside.sh", "bash ../outside.sh", "", "bash", "'unclosed"):
            with self.assertRaises(ValueError, msg=bad):
                schedule.script(bad, self.folder)
        self.assertIn("not executable", schedule.scripted({"text": "x", "approved": False, "script": "plain.sh"}, folder=self.folder)["failed"])

    def test_what_a_script_does(self):
        run = lambda body, approved=False, **kw: schedule.scripted(
            {"text": "x", "approved": approved, "script": "s.sh"}, folder=self.folder, **kw) if self.program("s.sh", body, self.folder) else None
        self.assertEqual(run("echo 3 new mails\necho 'WAITING: replying to Ana'"),
                         {"detail": "3 new mails", "held": "replying to Ana", "script": True})
        self.assertIsNone(run("echo sent\necho 'WAITING: x'", approved=True)["held"])
        self.assertIn("ended with an error: no network", run("echo no network >&2; exit 2")["failed"])
        self.assertIn("more than", run("sleep 20", limit=1)["failed"])

    def test_a_failed_script_falls_back_and_is_written_anew(self):
        self.program("s.sh", "exit 1", self.folder)
        fake = self.program("claude", "printf '%s\\n' '" + json.dumps({"type": "result", "result": "Done the slow way."}) + "'")
        out = schedule.carry_out({"text": "x", "approved": False, "script": "s.sh"}, folder=self.folder, command=(fake,))
        self.assertTrue(out["rescript"])
        self.assertIn("Done the slow way. Its script failed", out["text"])
        out = schedule.carry_out({"text": "x", "approved": True, "script": "s.sh"}, folder=self.folder, command=(fake,))
        self.assertIn("ended with an error", out["failed"])          # an approved one may have half done it: never twice
        self.assertNotIn("rescript", out)


class SchedulerScriptTest(unittest.TestCase):
    def test_background_tasks_get_scripts(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        writing, events, started = [], [], []
        s = Scheduler(lambda task, finish: started.append((task, finish)), events.extend, file=tmp.name + "/s.json",
                      clock=lambda: MONDAY, scripting=writing.append)
        s.add("in 2h", "on the screen")
        task = s.add("in 1h", "say how much space is free", background=True)
        self.assertEqual([t["text"] for t in writing], ["say how much space is free"])
        self.assertTrue(s.set_script(task["id"], "free_space.sh /home"))
        self.assertFalse(s.set_script("gone", "x.sh"))
        self.assertIn("by the script free_space.sh /home", s.told())
        self.assertTrue(s.entries()[0][1].endswith("(script)"))
        every = s.add("every day 11:00", "check the disks", background=True)
        s.set_script(every["id"], "disks.sh")
        s.clock = lambda: MONDAY + 3600
        s.check()
        self.assertEqual(len(started), 2)
        for t, finish in started:
            finish({"detail": "42 GB free", "held": None} if t["text"].startswith("say") else {"failed": "x", "rescript": True})
        self.assertEqual((events[0]["plain"], events[0]["detail"]), ("Your scheduled task, say how much space is free, is done.", "42 GB free"))
        self.assertIsNone(s.list[-1]["script"])                     # written anew
        self.assertEqual(writing[-1]["text"], "check the disks")
