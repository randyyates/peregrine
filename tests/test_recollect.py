import json, os, subprocess, sys, tempfile, threading, time, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine.agent import Agent
from peregrine.carry import Exchanges
from peregrine.history import Apps, History, KeyFacts, secrets
from peregrine.recollect import LATER, MOST, Recollection
from tests.test_agent import FakeDesktop, FakePlanner, until
from tests.test_silence import RUN, SETUP

DAY = 86400
NOW = time.time()


class Vault(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name + "/vault"
        self.session(9 * DAY, *[("say", f"Nothing to see here: {a}{b} {b}{c} {c}{a}.") for a in "bcdfg" for b in "hjkl" for c in "mnpq"])

    def session(self, ago, *messages):
        """A session that began so many seconds ago, with a message every ten seconds."""
        h = History(folder=self.dir)
        h.file = time.strftime("%Y-%m-%d %H%M.md", time.localtime(NOW - ago))
        for i, (kind, text) in enumerate(messages):
            h.add(kind, text, NOW - ago + 10 * i)
        return h

    def talk(self):
        self.session(3 * DAY, ("said", "what grows well on a shady balcony"),
                     ("say", "Ferns and hostas like a shady balcony, and need little water."),
                     ("say", "The red canoe is stored in the boathouse by the lake."))
        self.session(DAY, ("said", "check the memory in this machine"),
                     ("say", "The machine has four sticks of DDR5 memory, and they fit the new motherboard."),
                     ("say", "Let me check the motherboard and its memory once more."))
        return self.session(0, ("said", "is the motherboard in the cart the right one"), ("say", "It is."))


class RecollectTest(Vault):
    def test_it_finds_what_bears_on_the_talk_and_nothing_else(self):
        r = Recollection(self.talk())
        found = [line for _, line in r.search("do I need to buy memory for that motherboard")]
        self.assertIn("four sticks of DDR5", found[0])
        self.assertNotIn("canoe", " ".join(found))
        self.assertNotIn("balcony", " ".join(found))
        self.assertEqual(r.search("thank you")[:1], r.search("yes please")[:1])        # then the talk itself says what it is about

    def test_one_rare_word_is_enough_and_a_common_one_is_not(self):
        r = Recollection(self.talk())
        self.assertIn("DDR5", " ".join(l for _, l in r.search("which kind of ddr is it")))       # "DDR" is in "DDR5"
        self.assertNotIn("DDR5", " ".join(l for _, l in r.search("which kind of balcony is it")))

    def test_it_finds_facts_in_the_notes_on_apps(self):
        h = self.talk()
        Apps(h).learn("Seed Shop", "The balcony order there holds two hostas and a bag of compost")
        r = Recollection(h)
        self.assertIn("Your note on Seed Shop", " ".join(l for _, l in r.search("what did we put in the balcony order, hostas or ferns")))
        self.assertNotIn("Apps/", h.recall("balcony order hostas"))

    def test_the_newer_of_two_that_say_the_same_counts(self):
        self.session(3 * DAY, ("say", "The garden shed door code box opens with the brass key under the pot."))
        self.session(DAY, ("say", "The garden shed door opens with the steel key under the pot."))
        r = Recollection(self.session(0, ("said", "hello")))
        found = " ".join(l for _, l in r.search("which key opens the garden shed door"))
        self.assertIn("steel", found)
        self.assertNotIn("brass", found)

    def test_passwords_stay_out(self):
        h = self.session(DAY, ("say", "What is the password of the garden router?"), ("said", "garden router tulip seventeen"),
                         ("said", "the garden router stands behind the sofa cushions"))
        self.assertEqual(secrets(h.last(3)), [True, True, False])
        r = Recollection(self.session(0, ("said", "hello")))
        found = " ".join(l for _, l in r.search("where is the garden router"))
        self.assertIn("sofa", found)
        self.assertNotIn("tulip", found)
        seen = []
        KeyFacts(h).grow(lambda prompt, text: seen.append(text) or ["- x"])
        self.assertIn("sofa", seen[0])
        self.assertNotIn("tulip", seen[0])

    def test_nothing_that_this_conversation_has_already(self):
        h = self.talk()
        r = Recollection(h)
        Exchanges(h).note()                 # the request carries the end of the latest talk
        self.assertLess(h.told_from, NOW + 1)
        self.assertNotIn("in the cart the right one", " ".join(l for _, l in r.search("motherboard memory in the cart, the right one")))
        r.think("do I need memory for the motherboard")
        until(lambda: r.finds)
        self.assertIn("DDR5", r.take())
        self.assertIn("DDR5", r.take())     # not sent after all: it still counts as new
        r.gave()
        self.assertEqual(r.take(), "")
        r.fresh()                           # a new conversation has not had it
        self.assertIn("DDR5", r.take())
        h.on = False
        self.assertEqual(r.take(), "")

    def test_a_slow_search_holds_nothing_up(self):
        r = Recollection(self.talk())
        until(lambda: not r.wake.is_set())
        hold, begun = threading.Event(), threading.Event()
        self.addCleanup(hold.set)
        r.finds = [((str(i), 0), f"- fact {i}") for i in range(9)]
        r.search = lambda heard: begun.set() or hold.wait(5) or []
        p = FakePlanner(['press a'], ["done"])
        a = Agent(FakeDesktop(), p, lambda *s: None)
        a.recollection = r
        r.think("something new")
        self.assertTrue(begun.wait(2))
        start = time.monotonic()
        a.final("press the letter")
        until(lambda: len(p.asked) == 2)
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual((p.asked[0].count("- fact"), p.asked[1].count("- fact")), (MOST, LATER))      # what was there by then, and no line twice
        self.assertIn("The user said: press the letter", p.asked[0])
        self.assertNotIn("- fact 0", p.asked[1])

    def test_a_failing_search_only_costs_the_finds(self):
        r = Recollection(self.talk())
        real = r.search
        r.search = lambda heard: 1 / 0
        r.think("memory")
        until(lambda: not r.wake.is_set())
        r.search = real
        r.think("do I need memory for the motherboard")
        until(lambda: r.finds)

    def test_a_find_stays_when_the_request_itself_is_saved(self):
        """Its own words then count as less rare. In 0.18.0 a find near the limit was lost if that search ended first."""
        h, text = self.talk(), "Do I need to buy memory for that motherboard?"
        Exchanges(h).note()
        r, done = Recollection(h), []
        search = r.search
        r.search = lambda heard: (search(heard), done.append(heard))[0]
        def think(heard=""):
            for _ in range(2):                                      # once the second is done, what the first found is in place
                n = len(done)
                r.think(heard)
                until(lambda: len(done) > n)
        think(text)
        until(lambda: r.finds)
        h.add("said", text + " Or not?")
        r.search = lambda heard: (setattr(r, "now", r.now | {"not"}), done.append(heard), [])[2]        # too little now, by itself
        think()
        self.assertIn("four sticks of DDR5", r.take())
        r.search = lambda heard: (search(heard), done.append(heard))[0]
        think("what grows well in the shade of the garden wall")    # something else
        until(lambda: "DDR5" not in str(r.finds))

    def test_key_facts_are_kept_and_found(self):
        h, seen = self.talk(), []
        facts = KeyFacts(h)
        self.assertEqual((facts.note(), facts.new), ("", 3))
        self.assertFalse(facts.due())                               # three requests: the carried exchanges still have them
        facts.new = KeyFacts.EVERY
        self.assertTrue(facts.due())
        self.assertTrue(facts.grow(lambda prompt, text: seen.append(text) or ["- The memory carries over, and the spare fan sits on header two (2026-12-27)"]))
        self.assertIn("Peregrine: The machine has four sticks", seen[0])
        self.assertIn(time.strftime("%Y-%m-%d", time.localtime(NOW - DAY)), seen[0])
        self.assertIn("carries over", facts.note())
        self.assertIn("Your key facts: The memory carries over", " ".join(l for _, l in Recollection(h).search("which header is the spare fan on")))
        self.assertFalse(facts.due())
        self.assertEqual(KeyFacts(h).new, 0)                        # after a restart
        h.clear()
        self.assertEqual(facts.note(), "")

    def test_a_talk_goes_on_across_a_restart(self):
        self.session(2 * DAY, ("said", "the canoe is red"))
        self.session(1800, ("said", "the garden plan has six beds"), ("say", "Six beds it is."))
        h = self.session(0, ("said", "good morning"))
        carried = Exchanges(h).note("good morning")
        self.assertIn("six beds", carried)
        self.assertNotIn("good morning", carried)                   # that is the request itself
        self.assertNotIn("canoe", carried)

    def test_an_index_of_the_old_layout_is_made_again(self):
        import sqlite3
        h = self.talk()
        h._make()
        with sqlite3.connect(self.dir + "/.peregrine/index.db") as db:
            db.execute("CREATE TABLE files (name PRIMARY KEY, stamp)")
            db.execute("CREATE VIRTUAL TABLE said USING fts5(text, name UNINDEXED, n UNINDEXED)")
        self.assertIn("DDR5", h.recall("memory"))
        self.assertIn("DDR5", Recollection(h).search("memory for the motherboard")[0][1])


APP = r"""
def play():
    until(lambda: "hear" in box and "on" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    planner.once = lambda spec, prompt, text: sent.append(text) or (["- The memory carries over (2026-12-27)"] if "key facts" in prompt else [])
    ask, begun, dropped = model.ask, threading.Event(), threading.Event()
    def first(text, jpeg, on_line, cancelled):              # the model is still at the partial request when the user goes on
        begun.set()
        until(cancelled)
        model.asked.append(text)
        model.ask = ask
        dropped.set()
    model.ask = first
    model.replies = [['say "Nothing to buy."'], ['say "It is."'], ['say "Good night."']]
    box["d"].shortcut()
    until(lambda: ("listening", "Listening") in statuses or box.get("open"))
    box["hear"]({"ev": "ready"})
    now, text = time.monotonic(), "Do I need to buy memory for that motherboard?"
    box["hear"]({"ev": "maybe", "text": text, "since": now, "ms": 1})          # a pause in the talk: the search begins
    until(begun.is_set)
    until(lambda: app.box_recollection.finds)
    box["hear"]({"ev": "resume"})
    until(dropped.is_set)
    text += " Or not?"
    say(text)
    until(lambda: ("say", "Nothing to buy.") in statuses)
    say("Is the case the right one for it?")
    until(lambda: ("say", "It is.") in statuses)
    say("Then that is all for tonight.")
    until(lambda: any("Then that is all" in t for t in sent))
    until(lambda: "carries over" in app.box_facts.text())
    out = {"asked": model.asked, "note": planner.Planner.note()}
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""
KEEP = r"""
class Kept(app.Recollection):
    def __init__(self, *a): super().__init__(*a); app.box_recollection = self
app.Recollection = Kept
class Facts(app.KeyFacts):
    EVERY = 3
    def __init__(self, *a): super().__init__(*a); app.box_facts = self
app.KeyFacts = Facts
"""


class AppTest(Vault):
    def test_the_whole_app_knows_what_was_checked(self):
        self.talk()
        env = {**os.environ, "HOME": self.tmp.name, "PEREGRINE_VAULT": self.dir, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
        run = subprocess.run([sys.executable, "-c", SETUP + KEEP + APP + RUN], env=env, capture_output=True, text=True, timeout=100,
                             stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        out = json.loads(line.split("RESULT ", 1)[1])
        self.assertNotIn("Or not?", out["asked"][0])                    # a dropped request has not told the model anything
        self.assertEqual(sum("four sticks of DDR5" in a for a in out["asked"] if "Or not?" in a), 1)
        self.assertIn('Or not?\nYou: say "Nothing to buy."', out["asked"][-1])      # the last exchanges go along
        self.assertNotIn("Nothing to buy.", out["note"])                # what is always carried stays the same from one request to the next
        self.assertIn('recall "key facts"', out["note"])
