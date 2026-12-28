import os, tempfile, time, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import carry, planner
from peregrine.carry import ALL, MOST, Exchanges
from peregrine.history import Apps, History, KeyFacts, Personality
from peregrine.lessons import Lessons
from peregrine.rules import Rules
from peregrine.tasks import Tasks
from tests import test_agent, test_planner
from tests.test_agent import until


class ExchangesTest(unittest.TestCase):
    def test_the_last_few_in_order_with_what_was_done(self):
        e = Exchanges()
        for n in range(12):
            e.add(f"request {n}", [f'open "App {n}"', "wait 500", f'say "Here is {n}."', "done"])
        note = e.note()
        self.assertNotIn("request 3\n", note)
        self.assertLess(note.index("request 4\n"), note.index("request 11\n"))
        self.assertIn('You: open "App 11" | say "Here is 11."', note)       # neither the wait nor done
        self.assertEqual(note.count("The user:"), MOST)

    def test_it_stays_small(self):
        e = Exchanges()
        for n in range(MOST):
            e.add("start " + "x" * 5000 + " end", ['say "' + "y" * 5000 + '"'])
        self.assertLess(len(e.note()), ALL + 300)
        self.assertIn("start", e.note())

    def test_what_was_not_meant_for_it_does_not_push_out_the_rest(self):
        e = Exchanges()
        e.add("open the garden plan", ['open "Garden"'])
        for n in range(20):
            e.add(f"to someone else {n}", ["ignore"])
        self.assertIn("garden plan", e.note())
        self.assertIn("someone else 19", e.note())          # it may have been for Peregrine after all
        self.assertNotIn("someone else 17", e.note())
        e.add("I meant you", ['say "Pardon."'])
        self.assertNotIn("someone else", e.note())

    def test_after_a_start_they_come_from_the_saved_talk(self):
        with tempfile.TemporaryDirectory() as folder:
            h = History(folder=folder)
            now = time.time()
            for i, (kind, text) in enumerate((("said", "the canoe is red"), ("say", "Red it is."), ("said", "paint it green"))):
                h.add(kind, text, now - 100 + i)
            e = Exchanges(h)
            note = e.note("paint it green")
            self.assertIn("The user: the canoe is red\nYou: Red it is.", note)
            self.assertNotIn("paint it green", note)        # that is the request which is being answered
            self.assertAlmostEqual(h.told_from, now - 100, delta=2)         # the search leaves out what is carried
            e.forget()
            self.assertEqual((e.note(), h.told_from), ("", float("inf")))


class RequestTest(unittest.TestCase):
    def go(self, *turns):
        """[(what the user says, what the model replies)]"""
        self.case = test_agent.AgentTest()
        a, d, p = self.case.make(*[lines for _, lines in turns])
        for text, _ in turns:
            n = len(p.asked)
            a.final(text)
            until(lambda: len(p.asked) > n)
            until(lambda: a.job is None)
        return a, d, p

    def test_do_it_again_finds_what_was_done(self):
        a, d, p = self.go(("put the lamp on the left", ["press ctrl+l", 'say "It is on the left."', "done"]), ("now do it again", ['say "Done."']))
        self.assertIn('The user: put the lamp on the left\nYou: press ctrl+l | say "It is on the left."', p.asked[1])
        self.assertTrue(p.asked[1].endswith("The user said: now do it again"))
        self.assertEqual(p.begun, [0, 1])                   # each on a clean page

    def test_steps_of_one_request_do_not_repeat_it(self):
        a, d, p = self.go(("what is two and two", ['say "Four."']), ("close the garden window for me", ["press alt+f4"]))
        until(lambda: len(p.asked) == 3)
        self.assertNotIn("Four.", p.asked[2])
        self.assertEqual(p.begun, [0, 1])

    def test_news_and_a_stop_reach_the_model_though_an_early_plan_was_dropped(self):
        case = test_agent.AgentTest()
        a, d, p = case.make(["click 1 2"], ['say "Yes."'], ['say "Still yes."'])
        a.missed.append("You reported, about what you keep an eye on: the build is finished")
        a.maybe("is the")
        until(lambda: p.asked)
        a.resume()                                          # the user goes on: that plan and its page are gone
        a.final("is the build finished then")
        until(lambda: len(p.asked) == 2)
        until(lambda: a.job is None)
        self.assertIn("the build is finished", p.asked[1])
        a.final("are you sure of that one")
        until(lambda: len(p.asked) == 3)
        self.assertIn("the build is finished", p.asked[2])  # and it is carried from there
        self.assertNotIn("Also said since", p.asked[2])
        self.assertNotIn("The user: is the\n", p.asked[2])


class VaultTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.h = History(folder=tmp.name)
        self.apps, self.facts, self.tasks = Apps(self.h), KeyFacts(self.h), Tasks()
        self.h.add("say", "The ferns stand on the north balcony.", time.time() - 90000)
        self.apps.learn("Seed Shop", "Opens at shop.example")
        with open(self.facts.path, "w") as f:
            f.write(KeyFacts.HEAD + "\n\n- The balcony gets four hostas (2026-12-20)\n")
        with open(tmp.name + "/Boat list.md", "w") as f:
            f.write("---\ntags: [x]\n---\n# Boat\n- the oars are in the attic\nthe boat password is tulip\n")
        Rules(self.h).add("Never delete a photo.")

    def recall(self, text):
        return carry.recall(text, self.h, self.apps, self.facts, self.tasks)

    def test_the_index_names_what_there_is_and_stays_the_same(self):
        index = carry.index(self.h, self.apps, Lessons(None, self.h.folder + "/none"))
        for part in ("Seed Shop", "Boat list", 'recall "key facts"', 'recall "task list"'):
            self.assertIn(part, index)
        self.assertNotIn("Rules", index)                    # it has those in full
        self.assertNotIn("hostas", index)
        self.h.add("said", "one more thing")
        self.tasks.add("water the ferns")
        self.assertEqual(index, carry.index(self.h, self.apps, Lessons(None, self.h.folder + "/none")))     # so it stays in the cache

    def test_every_rule_is_always_carried(self):
        rules = Rules(self.h)
        for n in range(20):
            rules.add(f"Rule number {n} holds.")
        self.assertEqual(sum(f"Rule number {n} holds." in rules.note() for n in range(20)), 20)
        self.assertIn("Never delete a photo.", rules.note())

    def test_everything_can_be_asked_for(self):
        self.assertIn("four hostas", self.recall("key facts"))
        self.tasks.add("water the ferns")
        self.assertIn("1 waiting: water the ferns", self.recall("Task list"))
        self.assertIn("north balcony", self.recall("ferns"))
        self.assertIn("Your key facts: The balcony gets four hostas", self.recall("hostas"))
        self.assertIn("oars are in the attic", self.recall("Boat list"))
        self.assertIn("The user's note Boat list: the oars", self.recall("where are the oars"))
        self.assertNotIn("tulip", self.recall("Boat list") + self.recall("boat password"))
        self.assertIn("shop.example", self.recall("Seed Shop"))

    def test_a_long_note_comes_with_what_bears_on_the_request(self):
        for n in range(60):
            self.apps.learn("Seed Shop", f"Shelf {n} holds seeds of sort {n * 7} and nothing else at all")
        self.apps.learn("Seed Shop", "Press F7 for the basket")
        for n in range(60, 90):
            self.apps.learn("Seed Shop", f"Shelf {n} holds seeds of sort {n * 7} and nothing else at all")
        note = self.apps.about("open the basket in Seed Shop")
        self.assertIn("F7", note)
        self.assertIn('recall "Seed Shop"', note)
        self.assertLess(len(note), Apps.BRIEF + 200)
        self.assertGreater(len(self.recall("Seed Shop")), 4000)


class PageTest(unittest.TestCase):
    """Over the direct API: what is always carried is cached, and a request does not bring the one before."""
    def setUp(self):
        self.case = test_planner.PlannerTest()              # its made-up server and claude command
        self.case.setUp()
        self.addCleanup(self.case.tearDown)

    def test_anthropic_starts_clean(self):
        P = type("P", (planner.Anthropic,), {"note": staticmethod(lambda: "RULES")})
        p = P("m", self.case.url, "k")
        for text in ("one", "two"):
            p.begin()
            self.case.ask(p, text)
        first, second = [body for _, _, body in test_planner.Server.seen[-2:]]
        self.assertEqual(first["system"], second["system"])
        self.assertTrue(second["system"][0]["text"].endswith("RULES"))
        self.assertEqual(second["system"][0]["cache_control"], {"type": "ephemeral"})
        self.assertEqual([m["role"] for m in second["messages"]], ["user"])

    def test_the_claude_command_is_cleared_not_started_again(self):
        done = {"type": "result"}
        p, sent = self.case.claude([self.case.text("done"), done], [{"type": "conversation_reset"}, done], [self.case.text("ignore"), done], [self.case.text("done"), done])
        p.note, p.opening, p.clean = (lambda: ""), "", True
        p.ask("one", None, lambda l: True, lambda: False)
        p.rest()
        p.begin()                                           # clean already
        p.ask("two", None, lambda l: True, lambda: False)
        content = [s["message"]["content"] for s in sent]
        self.assertEqual([c if isinstance(c, str) else c[-1]["text"] for c in content], ["one", "/clear", "Warm-up. Reply: ignore", "two"])

    def test_a_command_that_cannot_clear_is_started_again(self):
        p, sent = self.case.claude([{"type": "result"}])
        p.note, p.opening, p.clean, p.prompt = (lambda: ""), "", False, "x"
        opened = []
        p._shut, p._open = (lambda: None), (lambda: opened.append(1))
        p.begin()
        self.assertEqual((opened, p.clean), ([1], True))


if __name__ == "__main__":
    unittest.main()
