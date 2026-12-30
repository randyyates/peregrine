"""Answering only when called by name: what counts as a call, and the whole app with two Peregrines' worth of talk in the room."""
import json, os, subprocess, sys, tempfile, time, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from PySide6 import QtWidgets
from peregrine import app as program, gui, keys, names
from peregrine.address import Address, addressed, together
from tests.test_silence import RUN, SETUP

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class Named(unittest.TestCase):
    def setUp(self):
        self.addCleanup(names.call, "")
        self.addCleanup(setattr, names, "only", False)


class AddressedTest(Named):
    def test_called(self):
        for name in ("Emma", "George", "Mary Ann", "Priya"):
            names.call(name)
            for text, rest in (("{}, open Slack.", "open Slack."), ("Hey {}, open Slack.", "open Slack."), ("{} open Slack", "open Slack"),
                               ("Hello {}, how are you?", "how are you?"), ("What time is it, {}?", "What time is it"), ("Yes, {}.", "Yes"),
                               ("Yes {}.", "Yes"), ("Stop {}!", "Stop"), ("Thank you, {}.", "Thank you"), ("Good morning {}.", "Good morning"),
                               ("I'll be late. {}, tell Dana.", "tell Dana."), ("I'll be late today, {}.", "I'll be late today"),
                               ("Did it rain? {}?", "Did it rain?"), ("What's on my calendar, {}?", "What's on my calendar"),
                               ("{}, the build is broken again.", "the build is broken again."), ("{}.", ""), ("Hey {}!", ""), ("Okay, {}.", "")):
                self.assertEqual(addressed(text.format(name)), rest, text.format(name))

    def test_not_called(self):
        names.call("Emma")
        for text in ("Open Slack.", "Yes.", "Stop.", "And what about tomorrow?", "George, open Slack.", "Hey George, open Slack.", "Hey Peregrine, open Slack.",
                     "What time is it, George?", "I talked to Emma.", "Emma said no.", "Emma is late.", "Call Emma.", "Tell Emma to open Slack.",
                     "This is my sister, Emma.", "I invited Dana and Emma.", "Dana, George, and Emma.", "What does Emma do?", "Emma's phone rang.", ""):
            self.assertIsNone(addressed(text), text)

    def test_of_two_only_the_one_that_is_called(self):
        for text, whose in (("Emma, open Slack.", "Emma"), ("What's the weather, George?", "George"), ("Hey George, ask Emma.", "George"), ("What's the weather?", None)):
            for name in ("Emma", "George"):
                names.call(name)
                self.assertEqual(addressed(text) is not None, name == whose, (text, name))

    def test_a_question_to_another_about_it_is_not_for_it(self):
        about = ("George, what do you think of Perry?", "George, what do you think about, Perry?", "George, have you heard from him, Perry?", "Hey George, is that Perry?",
                 "Hey George, who is faster, you or Perry?", "George what do you think, Perry?", "Okay George, tell me about Perry.", "George. What's your view on this, Perry?",
                 "What do you think of Perry, George?", "Actually, George, how is Perry?", "What do you think about, Perry?", "Did you hear of Perry?")
        names.call("Perry")
        for text in about:
            self.assertIsNone(addressed(text), text)
        names.call("George")
        for text in about[:9]:
            self.assertIsNotNone(addressed(text), text)
        names.call("Perry")
        for text, rest in (("George, thanks. Perry, open Slack.", "open Slack."), ("Perry, what do you think of George?", "what do you think of George?"),
                           ("Actually, what time is it, Perry?", "Actually, what time is it"), ("On Monday, what's planned, Perry?", "On Monday, what's planned"),
                           ("Monday, what's planned, Perry?", "Monday, what's planned"), ("What's the weather in Paris, Perry?", "What's the weather in Paris")):
            self.assertEqual(addressed(text), rest, text)

    def test_what_goes_on_with_another_is_for_them(self):
        names.call("Perry")
        a, now = Address(), time.monotonic()
        self.assertEqual(a.hear("Is it raining, Perry?", now), "Is it raining")
        self.assertIsNone(a.hear("George, how are you?", now))
        for text in ("And do you get on, Perry?", "Is he quicker, Perry?", "Yes, Perry."):
            self.assertIsNone(a.hear(text, now + 5), text)
        self.assertEqual(a.hear("Stop, Perry!", now + 5), "Stop")           # this must always reach it
        a.hear("George, go on.", now)
        self.assertEqual(a.hear("Yes, Perry.", now + 5, asked=True), "Yes")  # it has a question open
        a.hear("George, go on.", now)
        self.assertEqual(a.hear("Perry, is it raining?", now + 5), "is it raining?")
        self.assertEqual(a.hear("Is it raining, Perry?", now + 6), "Is it raining")      # the talk is with this one again
        a.hear("George, go on.", now)
        self.assertEqual(a.hear("Is it raining, Perry?", now + 90), "Is it raining")     # and that one is long over

    def test_all_at_once(self):
        names.call("Emma")
        for text, rest in (("All of you, stop.", "stop."), ("Stop, all of you!", "Stop"), ("You guys, be quiet.", "be quiet."), ("Everybody, stop listening.", "stop listening."),
                           ("Hey guys, stop talking.", "stop talking."), ("Y'all stop.", "stop.")):
            self.assertEqual(together(text), (rest, True), text)
        self.assertEqual(together("Yes, all of you.", asked=True), ("Yes", True))
        for text in ("All of you, what time is it?", "What do you guys think?", "Can all of you hear me?", "Hey everyone, open Slack.", "Everybody, tell me your name.", "Hey guys, what's for dinner?",
                     "What's the time, everyone?", "Thanks, everyone.", "Peregrines, what's the weather?", "Do you all know the plan?", "Yes, all of you."):
            self.assertEqual(together(text), (text, False), text)       # to the assistants, or to people: that takes the context
        for text in ("Everyone is here.", "I told you guys.", "She said you guys left.", "Everybody loves pizza.", "Dana, are you guys coming?", "George, what do you guys think?",
                     "I met everybody.", "All of us went.", "The guys are late.", "I'll tell you all about it.", "What time is it?", ""):
            self.assertIsNone(together(text), text)

    def test_the_context_goes_along_only_then(self):
        names.call("Emma")
        a = Address()
        self.assertIsNone(a.hear("George, is it raining?"))
        self.assertEqual((a.hear("Emma, what about Paris?"), a.context), ("what about Paris?", ""))
        self.assertIsNone(a.hear("What do you guys think?", final=False))        # nothing is planned before it is all said
        self.assertEqual(a.hear("What do you guys think?"), "What do you guys think?")
        self.assertRegex(a.context, r"(?s)George, is it raining\?.*, to you: Emma, what about Paris\?.*]$")
        self.assertIn("write only: ignore", a.context)
        self.assertEqual((a.hear("Emma, stop."), a.context), ("stop.", ""))
        self.assertIsNone(a.hear("What do you guys think?", awake=False))
        self.assertEqual(a.hear("All of you, start listening.", awake=False), "start listening.")
        for n in range(40):
            a.hear(f"Remark {n}.")
        a.hear("What do you guys think?")
        self.assertNotIn("Remark 20.", a.context)
        self.assertIn("Remark 39.", a.context)
        a.forget()
        a.hear("What do you guys think?")
        self.assertIn("Nothing else was heard", a.context)

    def test_without_a_name_of_its_own_it_is_peregrine(self):
        for text, rest in (("Peregrine, open Slack.", "open Slack."), ("Hey Peregrine open Slack.", "open Slack."), ("What time is it, Peregrine?", "What time is it"),
                           ("Hey Pelegrine, stop.", "stop.")):
            self.assertEqual(addressed(text), rest, text)
        for text in ("Open Slack.", "Peregrine falcons are fast.", "I read about the peregrine.", "Perry, open Slack."):
            self.assertIsNone(addressed(text), text)

    def test_okay_is_an_answer_only_to_a_question(self):
        names.call("Emma")
        self.assertEqual((addressed("Okay, Emma."), addressed("Okay, Emma.", True)), ("", "Okay"))

    def test_its_name_alone_then_one_remark(self):
        names.call("Emma")
        a, now = Address(), time.monotonic()
        self.assertEqual(a.hear("Emma."), "")
        self.assertEqual(a.hear("What time", now + 2, final=False), "What time")
        self.assertIsNone(a.hear("George, what time is it?", now + 2, final=False))
        self.assertEqual(a.hear("What time is it?", now + 2), "What time is it?")
        self.assertIsNone(a.hear("And in Paris?", now + 4))
        a.hear("Emma.")
        self.assertIsNone(a.hear("What time is it?", time.monotonic() + 60))
        a.hear("Emma.")
        self.assertIsNone(a.hear("Hey Peregrine, open Slack."))
        self.assertIsNone(a.hear("Open Slack."))                # that ended it


class SettingTest(Named):
    def test_it_is_off_until_it_is_ticked(self):
        self.assertIs(keys.DEFAULTS["name_only"], False)
        self.assertEqual(program.parse_setting("name_only=on"), ("name_only", True))
        changed, no = [], lambda *_: None
        w = gui.Window(program.COLORS, no, no, no, changed.append, {**keys.DEFAULTS, "name": "Emma"}, no)
        self.addCleanup(w.close)
        box = w.options["name_only"]
        self.assertFalse(box.isChecked())
        self.assertIn("“Emma, open my mail”", box.toolTip())
        box.click()
        self.assertEqual(changed, ["name_only=on"])
        w.set_option("name_only", False)
        self.assertFalse(box.isChecked())

    def test_the_model_is_told(self):
        names.only = True
        self.assertIn("“Peregrine, yes”".replace("“", '"').replace("”", '"'), names.note())
        names.call("Emma")
        self.assertRegex(names.note(), r'(?s)Your name is Emma.*only when you are called by name.*"Emma, yes"')


PLAY = r"""
from peregrine import names
def play():
    until(lambda: "hear" in box and "on" in box and "window" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    w, out, hear = box["window"], {}, lambda e: box["hear"](e)
    said = lambda: [o["say"] for o in spoken if "say" in o]
    done = lambda: box["voice"]._event({"ev": "done", "n": box["voice"].n})
    def ignored(*texts):
        "What came of remarks that are not for it: requests, status lines, spoken words."
        asked, shown, aloud = len(model.asked), len(statuses), len(said())
        for text in texts:
            now = time.monotonic()
            hear({"ev": "prefix", "text": text, "since": now})
            say(text)
        time.sleep(0.4)
        return [model.asked[asked:], statuses[shown:], said()[aloud:]]
    box["on"]["Set"]("name=Emma")
    until(lambda: names.own == "Emma")
    w.ears["listen"].click()
    until(lambda: w.mode == "listen")
    hear({"ev": "ready"}); hear({"ev": "open"})
    say("Which date is it?")                                    # off: as ever, no name is needed
    until(lambda: ("say", "The ninth.") in statuses); done()
    w.options["name_only"].click()
    until(lambda: names.only and any(s == ("listening", "Listening for “Emma”") for s in statuses))
    out["saved"] = keys.settings()["name_only"]
    time.sleep(1)
    out["others"] = ignored("And the day after?", "George, open the mail.", "Hey George, stop listening.", "Yes.", "Stop.", "Silent mode.", "Stop listening.",
                            "I talked to Emma.", "Speak faster.")
    say("Emma, send that to Dana.")
    until(lambda: ("confirm", "Send it to Dana?") in statuses)
    out["request"] = model.asked[-1]
    done()
    out["bare yes"] = ignored("Yes.", "George, yes.")
    time.sleep(0.6)
    say("Yes, Emma.")
    until(lambda: ("say", "Sent.") in statuses)
    out["still speaking"] = box["voice"].speaking
    for _ in range(4):                                          # the room talks while it speaks
        hear({"ev": "partial", "text": "no stop I think we should go to lunch now", "since": time.monotonic()})
    out["talked over"] = box["voice"].speaking
    for _ in range(4):
        hear({"ev": "partial", "text": "Emma, stop", "since": time.monotonic()})
    out["told to stop"] = box["voice"].speaking
    say("Emma, stop.")
    time.sleep(0.3); done()
    out["after"] = ignored("And to George?")
    out["about it"] = ignored("George, what do you think of Emma?", "And do you like her, Emma?", "George, is he quicker than you, Emma?")
    say("Emma.")
    until(lambda: ("say", "Yes?") in statuses); done()
    n = len(model.asked)
    say("What did I type?")
    until(lambda: len(model.asked) > n)
    out["after its name"] = "What did I type?" in model.asked[-1]
    until(lambda: ("say", "Typed answer.") in statuses); done()
    out["one only"] = ignored("And before that?")
    n = len(model.asked)
    box["on"]["Ask"]("Say it aloud")                            # typed: no name
    until(lambda: len(model.asked) > n)
    until(lambda: ("say", "Aloud again.") in statuses); done()
    n, shown = len(model.asked), len(statuses)
    model.replies.append(['say "I am Emma."'])
    say("Dana, lunch is at one."); say("Emma, stop."); say("What are you all called?")
    until(lambda: ("say", "I am Emma.") in statuses); done()
    out["all"] = [model.asked[-1], len(model.asked) - n]
    model.replies.append(["ignore"])
    n, shown = len(model.asked), len(said())
    say("Hey guys, what's for dinner?")
    until(lambda: ("idle", "Not for me") in statuses)
    out["people"] = [len(model.asked) - n, said()[shown:]]
    say("All of you, stop listening.")
    until(lambda: w.mode == "pause" and statuses[-1][0] == "resting")
    out["paused"] = statuses[-1][1]
    out["resting"] = ignored("Start listening.", "George, start listening.", "Hey Peregrine.")
    say("Emma, start listening.", early=False)
    until(lambda: w.mode == "listen")
    say("Emma, silent mode."); until(lambda: any(s[0] == "silent" for s in statuses))
    out["silent"] = ignored("Silent mode off.", "What was that?")
    say("Emma, silent mode off."); until(lambda: w.mode == "listen")
    path = os.path.expanduser("~/.local/state/peregrine/peregrine.log")
    out["window"] = [t for t in ("day after", "to lunch", "before that") if any(t in str(s) for s in statuses)]
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""


class AppTest(unittest.TestCase):
    def test_the_whole_app(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", SETUP + PLAY + RUN], env=env, capture_output=True, text=True, timeout=100, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-5000:] + run.stderr[-3000:])
        out, nothing = json.loads(line.split("RESULT ", 1)[1]), [[], [], []]
        for what in ("others", "bare yes", "after", "about it", "one only", "resting", "silent"):
            self.assertEqual(out[what], nothing, what)
        self.assertTrue(out["saved"])
        self.assertIn("send that to Dana.", out["request"])
        self.assertEqual((out["still speaking"], out["talked over"], out["told to stop"]), (True, True, False))
        self.assertTrue(out["after its name"])
        self.assertEqual(out["paused"], "Paused. Say “Hey Emma”")
        self.assertEqual(out["window"], [])
        self.assertIn("What are you all called?", out["all"][0])
        self.assertIn("Dana, lunch is at one.", out["all"][0])
        self.assertEqual((out["all"][1], out["people"]), (1, [1, []]))
        self.assertNotIn("lunch", run.stdout.split("RESULT ")[0])


if __name__ == "__main__":
    unittest.main()
