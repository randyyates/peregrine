import os, stat, tempfile, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import planner
from peregrine.app import parse_setting
from peregrine.agent import Agent
from peregrine.history import Apps, History, Personality, Phrases
from tests.test_agent import FakeDesktop, FakePlanner, until


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name + "/history"

    def session(self, name, *messages):
        h = History(folder=self.dir)
        h.file = name
        for m in messages:
            h.add(*m)
        return h

    def test_survives_a_restart_and_stays_private(self):
        self.session("2026-11-01 1000.md", ("said", "open Firefox"), ("acting", 'type "secret"'), ("say", "Done, “sir”."))
        h = self.session("2026-11-02 1000.md", ("said", "thanks"))
        self.assertEqual([m[1:] for m in h.last(10)], [("said", "open Firefox"), ("say", "Done, “sir”."), ("said", "thanks")])
        self.assertEqual([m[2] for m in h.last(2)], ["Done, “sir”.", "thanks"])
        self.assertEqual(stat.S_IMODE(os.stat(self.dir).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(self.dir + "/Sessions/2026-11-01 1000.md").st_mode), 0o600)

    def test_off_saves_and_recalls_nothing(self):
        h = self.session("2026-11-01 1000.md", ("said", "hello"))
        h.on = False
        h.add("said", "private")
        self.assertEqual((h.last(5), h.latest(5)), ([], []))
        h.on = True
        self.assertEqual(len(h.last(5)), 1)

    def test_clear(self):
        h = self.session("2026-11-01 1000.md", ("said", "hello"))
        h.recall("hello")
        open(self.dir + "/Sessions/My own note.md", "w").close()
        h.clear()
        self.assertEqual((os.listdir(self.dir + "/Sessions"), os.listdir(self.dir + "/.peregrine")), (["My own note.md"], []))
        self.assertEqual((h.last(5), h.latest(5)), ([], []))

    def test_a_line_cut_short_is_skipped(self):
        h = self.session("2026-11-01 1000.md", ("said", "hello"))
        with open(self.dir + "/Sessions/2026-11-01 1000.md", "a") as f:
            f.write("- 10:0")
        self.assertEqual(len(h.last(5)), 1)

    def test_only_the_latest_session_is_given_without_asking(self):
        self.session("2026-12-01 1000.md", ("said", "buy a Acme keyboard"))
        h = self.session("2026-12-18 1000.md", *[("said", f"{i} " + "x" * 1000) for i in range(40)])
        self.assertEqual([m[2][:3] for m in h.latest(2)], ["38 ", "39 "])
        self.assertNotIn("Acme", str(h.latest(99)))

    def test_notes_read_back_exactly_and_make_no_links(self):
        odd = "see [[Other note]] #tag *a* `b` 50% \\[x\\] <b>\n  - 10:00:00 **You:** not me\n\nend"
        h = self.session("2026-11-01 2359.md", ("said", odd, 1793591999), ("say", "past midnight", 1793592060), ("confirm", "Send it?"))
        self.assertEqual([m[1:] for m in h.last(3)], [("said", odd), ("say", "past midnight"), ("confirm", "Send it?")])
        self.assertEqual(h.last(3)[1][0] - h.last(3)[0][0], 61)
        with open(self.dir + "/Sessions/2026-11-01 2359.md") as f:
            self.assertNotIn("[[", f.read())

    def test_editing_a_note_updates_the_index(self):
        h = self.session("2026-11-01 1000.md", ("said", "a zebra"))
        h.recall("zebra")
        path = self.dir + "/Sessions/2026-11-01 1000.md"
        with open(path) as f: text = f.read()
        with open(path, "w") as f: f.write(text.replace("zebra", "camel"))
        os.rename(path, self.dir + "/Sessions/2026-11-01 1000 Animals.md")
        self.assertIn("a camel", h.recall("camel"))
        self.assertIn("Nothing found", h.recall("zebra"))

    def test_recall(self):
        talk = [("say", f"filler {i}") for i in range(6)]
        for day in ("01", "02"):
            self.session(f"2026-12-{day} 1000.md", *talk, ("said", "Compare Acme keyboards"), ("say", "A70 " + "y" * 900), *talk)
        self.session("2026-12-17 1000.md", *talk, ("said", "the acme keyboard again"), ("say", "A95 " + "y" * 900), *talk)
        h = self.session("2026-12-18 1000.md", ("said", "what did we say about the Acme keyboard?"))
        found = h.recall("acme keyboard")
        recent, older = found.split("Session 2026-12-0", 1)
        self.assertIn("2026-12-17", recent)                         # first, and in more detail
        self.assertIn("filler 2", recent)
        self.assertGreater(len(recent), len(older.split("Session")[0]))
        self.assertNotIn("filler 2", older)
        self.assertNotIn("what did we say", found)                  # the question itself
        self.assertIn("Nothing found", h.recall("zebra"))
        for odd in ('"', "NOT (", "a*b", "what did we say"):
            h.recall(odd)
        self.assertIn("A70", h.recall("2026-12-01"))
        self.assertNotIn("A95", h.recall("2026-12-01"))
        latest = h.recall("")
        self.assertIn("y" * 900, latest)
        self.assertIn("Session 2026-12-01 10:00, 14 messages, began: Compare", latest)

    def test_index_keeps_up_and_repairs_itself(self):
        h = self.session("2026-11-01 1000.md", ("said", "hello zebra"), ("say", "ok"))
        self.assertIn("zebra", h.recall("zebras"))
        h.add("say", "a giraffe")
        self.assertIn("giraffe", h.recall("giraffe"))
        with open(self.dir + "/.peregrine/index.db", "wb") as f:
            f.write(b"broken" * 1000)
        self.assertIn("a giraffe", h.recall("giraffe"))
        self.assertEqual(stat.S_IMODE(os.stat(self.dir + "/.peregrine/index.db").st_mode), 0o600)
        h.clear()
        self.assertIn("Nothing is saved", h.recall("giraffe"))

    def test_every_request_starts_clean_with_what_is_always_carried(self):
        did, note = [], ["RULES 1"]

        class P(planner.Planner):
            def _open(self): did.append("open " + self.system()[-7:])
            def _shut(self): pass
            def _clear(self): did.append("clear"); return True
            def _send(self, text, *_):
                did.append(text)
                yield "done"
        P.note = staticmethod(lambda: note[0])
        p = P("m")
        for request in (("a", "b"), ("c",)):
            p.begin()
            for text in request:                                    # the steps of one request are one conversation
                p.ask(text, None, lambda l: True, lambda: False)
        p.rest()
        p.begin()                                                   # clean already
        note[0] = "RULES 2"                                         # a rule was added meanwhile: the next request has it
        p.begin()
        p.ask("d", None, lambda l: True, lambda: False)
        self.assertEqual(did, ["open RULES 1", "a", "b", "clear", "c", "clear", "open RULES 2", "d"])

    def test_the_model_can_ask(self):
        p, shown = FakePlanner(['recall "keyboard"'], ['say "The A70."', "done"]), []
        a = Agent(FakeDesktop(), p, lambda *s: shown.append(s), lambda q: f"[found {q}]")
        a.final("which keyboard was it")
        until(lambda: ("say", "The A70.") in shown)
        self.assertTrue(p.asked[1].startswith("[found keyboard]"))

    def test_phrases_are_a_note_the_user_can_edit(self):
        h = History(folder=self.dir)
        p = Phrases(h)
        self.assertIsNone(p.get("rock and roll"))
        p["rock and roll"] = "yes"
        self.assertEqual((Phrases(h).get("rock and roll"), "rock and roll" in p), ("yes", True))
        with open(p.path) as f: text = f.read()
        with open(p.path, "w") as f: f.write(text.replace("means yes", "means no"))
        self.assertEqual(p.get("rock and roll"), "no")
        h.on = False
        self.assertIsNone(p.get("rock and roll"))
        h.on = True
        h.clear()
        self.assertIsNone(p.get("rock and roll"))

    def test_personality_grows_from_new_conversation_only(self):
        h = self.session("2026-11-01 1000.md", *[("said", f"howdy {i}", 1793541600 + i) for i in range(8)])
        p, seen = Personality(h), []
        self.assertTrue(p.due())
        self.assertEqual(p.note(), "")
        self.assertTrue(p.grow(lambda prompt, text: seen.append(text) or ["Here you are:", "- The user says howdy."]))
        self.assertIn("howdy 7", seen[0])
        self.assertIn("- The user says howdy.", p.note())
        self.assertNotIn("Here you are", p.note())
        p = Personality(h)                                          # after a restart
        self.assertFalse(p.due())
        h.add("said", "ahoy", 1793541700)
        self.assertTrue(p.grow(lambda prompt, text: seen.append(text) or ["- " + "x" * 5000, "- no"]) is False)
        self.assertNotIn("howdy 7", seen[1])
        self.assertIn("ahoy", seen[1])
        self.assertIn("The user says howdy", seen[1])
        self.assertIn("howdy", p.note())                            # a useless answer changes nothing
        h.on = False
        self.assertEqual((p.note(), p.due()), ("", False))
        h.on = True
        h.clear()
        self.assertEqual(p.note(), "")

    def test_notes_on_apps(self):
        h = History(folder=self.dir)
        apps = Apps(h)
        self.assertEqual((apps.note(), apps.about("Lunar Desk")), ("", ""))
        apps.learn("Lunar Desk", "Opens at http://127.0.0.1:8080")
        apps.learn("lunar desk", "Opens at http://127.0.0.1:8080")
        apps.learn("../../evil", "x")
        self.assertEqual(sorted(os.listdir(self.dir + "/Apps")), ["Lunar Desk.md", "evil.md"])
        for heard in ("check Lunar Desk for issues", "check Lunadesk and see", "open LunarDesk."):
            self.assertEqual(apps.about(heard).count("8080"), 1, heard)
        for heard in ("a lunatic at the desk", "clear the desk", "open Firefox", ""):
            self.assertEqual(apps.about(heard), "", heard)
        self.assertIn("Lunar Desk:", apps.note())
        h.clear()
        self.assertIn("8080", apps.about("lunar desk"))

    def test_setting(self):
        self.assertEqual(parse_setting("history=off"), ("history", False))


class ListeningTest(unittest.TestCase):
    def test_it_stops_after_two_quiet_minutes_unless_told_to_stay(self):
        from peregrine.app import SLEEP_AFTER, WARN, sleep_due
        st = {"on": True, "brief": False, "heard": 0.0, "talking": -99.0}
        self.assertIsNone(sleep_due(SLEEP_AFTER - WARN - 1, st, True, False))
        self.assertEqual(sleep_due(SLEEP_AFTER - WARN + 1, st, True, False), "warn")
        st["warned"] = st["heard"]
        self.assertIsNone(sleep_due(SLEEP_AFTER - 1, st, True, False))                 # warned once only
        self.assertEqual(sleep_due(SLEEP_AFTER + 1, st, True, False), "sleep")
        self.assertIsNone(sleep_due(SLEEP_AFTER + 1, st, True, True))                  # not in the middle of something
        self.assertIsNone(sleep_due(10 * SLEEP_AFTER, st, False, False))               # the setting is off: it stays
        brief = {"on": True, "brief": True, "heard": 0.0, "talking": -99.0}
        self.assertEqual(sleep_due(16, brief, False, False), "sleep")                  # a listen for a reply still ends

    def test_the_setting(self):
        self.assertEqual(parse_setting("sleep=off"), ("sleep", False))
        from peregrine import keys
        self.assertTrue(keys.DEFAULTS["sleep"])

    def test_the_log_has_times(self):
        import io, re
        from peregrine.app import Stamped
        out = io.StringIO()
        s = Stamped(out)
        s.write("one\ntw")
        s.write("o\nthree\n")
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(re.match(r"\d\d:\d\d:\d\d\.\d{3} ", l) for l in lines), lines)
        self.assertEqual([l[13:] for l in lines], ["one", "two", "three"])
