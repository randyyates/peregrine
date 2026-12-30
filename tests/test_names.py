"""A name of its own: what wakes it, for any name, and that nothing else does."""
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from PySide6 import QtWidgets
from peregrine import actions, app as program, gui, keys, local, names, planner, voice, whose
from peregrine.silence import Silence, wish
from tests.test_silence import RUN, SETUP

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
NAMES = ("Emma", "George", "Max", "Bo", "Mary Ann", "Blue Jay", "O'Neil", "Zoë", "Priya", "R2D2", "Bartholomew", "Rose", "Will")


class Named(unittest.TestCase):
    def setUp(self):
        self.addCleanup(names.call, "")

    def wakes(self, name, text):
        names.call(name)
        rest, silent = voice.woken(text, True), names.called(text, silent=True)
        self.assertEqual(rest, voice.woken(text))           # resting or asleep: the same
        return rest, silent


class WakeTest(Named):
    def test_both_forms_wake_every_name(self):
        for name in NAMES:
            for text, rest in (("Hey {}.", ""), ("Hey, {}, open Slack.", "open Slack."), ("hey {} open Slack", "open Slack"), ("Hey{}, open Slack.", "open Slack."),
                               ("{}.", ""), ("{}?", ""), ("{}, open Slack.", "open Slack."), ("Okay, {}, open Slack.", "open Slack."),
                               ("{}, which date is it?", "which date is it?"), ("{}, who is calling?", "who is calling?"), ("{}, stop.", "stop.")):
                self.assertEqual(self.wakes(name, text.format(name)), (rest, rest), text.format(name))

    def test_the_name_alone_before_a_request_without_a_pause(self):
        for name in ("Emma", "George", "Mary Ann", "Bo", "Priya"):
            for rest in ("what time is it?", "open Slack", "can you check my mail?", "I need you", "set a timer for ten minutes", "is there any news?", "what’s next"):
                self.assertEqual(self.wakes(name, f"{name} {rest}"), (rest, rest), (name, rest))

    def test_a_mention_does_not(self):
        for name in NAMES:
            for text in ("I talked to {} yesterday.", "{} said no.", "{} is on her way.", "{}'s laptop is broken.", "{}’s here.", "{} and I went home.", "{}, who I met, agreed.",
                         "{}, Dana and I went home.", "{} opened the window.", "Did you see {}?", "This is {}.", "Tell {} to open Slack.", "Ask {}, she knows.",
                         "{} can open it.", "{} set the table.", "{} put the light on.", "{} read a book.", "Um, {} was there.", "{} did it.", "{} does that.", "{} called.", "Is {} there?", "I said hey to {}."):
                self.assertEqual(self.wakes(name, text.format(name)), (None, None), text.format(name))

    def test_each_wakes_only_to_its_own(self):
        for name in NAMES:
            for other in (*NAMES, "Peregrine", "Perry"):
                if other == name:
                    continue
                for text in (f"Hey {other}.", f"Hey {other}, open Slack.", f"{other}.", f"{other}, open Slack.", f"Hey {other}, tell {name} to open Slack."):
                    self.assertEqual(self.wakes(name, text), (None, None), (name, text))

    def test_names_that_are_alike_are_still_two(self):
        for name, others in {"Martin": ("Martina", "Marvin", "Morton Smith"), "Eric": ("Erica",), "Anna": ("Hannah", "Anne"), "Max": ("Mac", "Matt"), "Emma": ("Emmy", "Gemma", "Ella", "Emmett"),
                             "George": ("Georgia", "Joe"), "Dan": ("Stan", "Dana", "Dean"), "Julia": ("Julie",), "Mary Ann": ("Mary", "Ann", "Mary Lou"), "Blue Jay": ("Blue", "Jay")}.items():
            for other in others:
                for text in (f"Hey {other}, open Slack.", f"{other}, open Slack."):
                    self.assertEqual(self.wakes(name, text), (None, None), (name, text))

    def test_mishearings_after_hey(self):
        for name, heard in {"Emma": ("Ema", "emma", "Em ma"), "George": ("Jorge",), "Mary Ann": ("Marianne", "Maryann", "Mary-Ann", "Mary Anne"), "Blue Jay": ("Bluejay", "Blue Jey"),
                            "Katherine": ("Catherine", "Kathryn", "Catharine"), "Bartholomew": ("Bartolomew", "Barthalomew"), "Max": ("Macks",), "Zoë": ("Zoe",), "Philip": ("Phillip", "Filip")}.items():
            for text in heard:
                self.assertEqual(self.wakes(name, f"Hey {text}, open Slack."), ("open Slack.",) * 2, (name, text))

    def test_an_s_at_its_end_after_hey(self):
        for name in ("Mary Ann", "Blue Jay", "Priya"):
            self.assertEqual(self.wakes(name, f"Hey {name}s!"), ("", ""))
            self.assertEqual(self.wakes(name, f"Hey, {name}'s."), ("", ""))
            for text in ("Hey, {}'s here.", "{}s!", "{}'s."):
                self.assertEqual(self.wakes(name, text.format(name)), (None, None), text)

    def test_the_name_alone_is_stricter(self):
        for name, text in (("Katherine", "Kathryn"), ("Bartholomew", "Barthalomew"), ("Emma", "Em ma")):
            self.assertIsNotNone(self.wakes(name, f"Hey {text}.")[0], text)
            self.assertEqual(self.wakes(name, f"{text}, open Slack."), (None, None), text)
        self.assertEqual(self.wakes("Sarah", "Sara, open Slack."), ("open Slack.",) * 2)      # one sound, two spellings

    def test_everyday_words_are_no_mishearings(self):
        for name, text in (("Roz", "Hey Rose, look."), ("Thera", "Hey there, look."), ("Wil", "Hey, will you come?"), ("Wil", "Will you come?"), ("Yu", "Hey you.")):
            self.assertEqual(self.wakes(name, text), (None, None), text)

    def test_a_name_that_is_an_everyday_word_needs_a_pause(self):
        self.assertEqual(self.wakes("Will", "Will call you later."), (None, None))
        self.assertEqual(self.wakes("Will", "Will, call Dana."), ("call Dana.",) * 2)

    def test_in_a_call(self):
        for text, rest in (("We ship on the ninth. Emma, note the date.", "note the date."), ("That works, hey Emma, note the date.", "note the date."),
                           ("Hi Emma, how are you?", None), ("They hey'd Emma.", None), ("We ship. Emma said so.", None), ("We told Emma. Hey Dana.", None)):
            names.call("Emma")
            self.assertEqual(names.called(text, silent=True), rest, text)

    def test_without_a_name_nothing_changes(self):
        for name in ("", "Peregrine", " peregrine "):
            names.call(name)
            self.assertEqual((names.own, voice.woken("Hey Peregrine, open Slack.", True), voice.woken("Peregrine, open Slack.")), ("", "open Slack.", "open Slack."))
            self.assertIsNone(voice.woken("Peregrine, open Slack.", True))
            self.assertIsNone(voice.woken("Hey Emma, open Slack."))
            self.assertFalse(voice.elsewhere("Hey George, are you there?"))
            self.assertEqual((names.phrase(), names.note()), ("Hey Peregrine", ""))


class PhraseTest(Named):
    """What is decided on this computer, said with the name."""
    def test_the_fixed_phrases(self):
        for name in ("Emma", "Mary Ann", "O'Neil", "Bo", "Stop", "Quiet", "Open"):
            names.call(name)
            self.assertEqual(voice.switch(f"Hey {name}, stop listening."), "pause", name)
            self.assertEqual(voice.switch(f"Start listening, {name}."), "resume")
            self.assertEqual(voice.pace(f"{name}, speak faster."), "faster")
            self.assertEqual(voice.theme(f"{name}, make your window dark"), "dark")
            self.assertTrue(voice.hushes(f"Be quiet, {name}."))
            self.assertTrue(voice.stops(f"Stop, {name}.", ""))
            self.assertTrue(voice.stops("Stop.", ""))
            self.assertIs(wish(f"{name}, silent mode on."), True)
            self.assertEqual(actions.patience(f"Yes, {name}."), actions.QUICK)
            self.assertEqual(actions.instant(f"Hey {name}, open Slack.", lambda app: True), ['open "slack"'])
            self.assertEqual(actions.instant("Open Slack.", lambda app: True), ['open "slack"'])

    def test_its_name_stays_in_what_is_asked(self):
        names.call("Emma")
        self.assertEqual(voice.woken("Hey Emma, write to Emma Stone."), "write to Emma Stone.")
        self.assertEqual(actions.instant("Open Emma.", lambda app: True), ['open "emma"'])
        self.assertIsNone(voice.switch("George, stop listening."))

    def test_what_is_for_another(self):
        names.call("Emma")
        for text in ("Hey George, start listening.", "George, you around?", "Hey Peregrine, start listening.", "Start listening, Peregrine.", "Priya, are you there?"):
            self.assertTrue(voice.elsewhere(text), text)
        for text in ("Hey Emma, start listening.", "Start listening.", "Okay, break's over.", "Right, I need you again.", "Hey, you can come back.", "Hey. Come back.", "Emma, start listening."):
            self.assertFalse(voice.elsewhere(text), text)

    def test_the_local_model_knows_it(self):
        self.assertEqual(local.rules(), local.RULES)
        names.call("Blue Jay")
        self.assertIn("name is Blue Jay", local.rules())
        self.assertIn('"Blue Jay, you around?" yes', local.rules())

    def test_the_gate_leans_to_its_own_name(self):
        conf = {**keys.DEFAULTS, "only_me": True}
        mine = lambda text: whose.Gate().mine({"ev": "partial", "text": text, "like": 0.27, "secs": 2.0}, conf)
        names.call("Priya")
        self.assertTrue(mine("Hey Priya, open the calendar"))
        self.assertFalse(mine("Hey Peregrine, open the calendar"))
        self.assertIn("Hey Priya, please", whose.sentence(0))
        self.assertTrue(whose.sentence(5).startswith("Priya, write"))


class SettingTest(Named):
    def test_a_name_is_tidied_and_never_refused(self):
        for given, kept in (("Emma", "Emma"), ("  Mary   Ann ", "Mary Ann"), ("O’Neil!", "O’Neil"), ("Bo", "Bo"), ("", ""), ("<b>x</b>\n", "b x b"), ("the", "the"), ("x" * 50, "x" * 30)):
            self.assertEqual(program.parse_setting(f"name={given}"), ("name", kept))

    def test_the_warning(self):
        for name in ("", "Emma", "George", "Priya", "Mary Ann", "Blue Jay", "Peregrine"):
            self.assertEqual(names.warning(name), "", name)
        for name in ("Bo", "Max", "Al"):
            self.assertRegex(names.warning(name), "short.*without “Hey”", name)
        for name in ("Rose", "Will", "Computer", "Okay", "The Boss"):
            self.assertIn("ordinary talk", names.warning(name), name)

    def test_the_model_is_told(self):
        self.assertEqual(names.note(), "")
        names.call("Blue Jay")
        self.assertRegex(names.note(), "Your name is Blue Jay.*another name.*ignore")

    def window(self, changed, **conf):
        nothing = lambda *_: None
        return gui.Window(program.COLORS, nothing, nothing, nothing, changed.append, {**keys.DEFAULTS, **conf}, nothing)

    def test_the_window(self):
        changed = []
        w = self.window(changed)
        self.assertRegex(w.windowTitle(), r"^Peregrine \d")
        self.assertEqual((w.name.text(), w.options["wake"].text(), w.poor.isHidden()), ("", "Wake on “Hey Peregrine”", True))
        voice_before = w.voices.box.currentData() if hasattr(w.voices, "box") else None
        w.name.setText(" Blue Jay ")
        w.name.editingFinished.emit()
        self.assertEqual(changed, ["name=Blue Jay"])
        w.set_option("name", "Blue Jay")
        w.name.editingFinished.emit()                       # the focus leaves the field: nothing new
        self.assertEqual(changed, ["name=Blue Jay"])
        self.assertRegex(w.windowTitle(), r"^Blue Jay · Peregrine \d")
        self.assertIn(">Blue Jay<", w.title.text())
        w.change("resting", "")
        for text in (w.status.text(), w.options["wake"].text(), w.options["silent"].toolTip(), w.ears["pause"].toolTip()):
            self.assertIn("“Hey Blue Jay”", text)
            self.assertNotIn("Hey Peregrine", text)
        if voice_before:
            self.assertEqual(w.voices.box.currentData(), voice_before)
        w.set_option("voice_name", "af_nova")
        self.assertEqual(w.name.text(), "Blue Jay")
        w.set_option("name", "Bo")
        self.assertFalse(w.poor.isHidden())
        w.set_option("name", "")
        self.assertRegex(w.windowTitle(), r"^Peregrine \d")
        self.assertTrue(w.poor.isHidden())
        self.assertIn(">Mary Ann<", self.window([], name="Mary Ann").title.text())


PLAY = r"""
from peregrine import local, names, planner
local.warm, local.called_back = lambda: False, lambda text: True        # a local model that takes everything for a call
def play():
    until(lambda: "hear" in box and "on" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    w, out = box["window"], {"first": keys.settings()["name"]}
    on = lambda: w.mode == "listen"
    def becomes(want, f, *args):
        f(*args)
        until(lambda: on() == want)
    def tries(texts, ways):
        "Each from rest: whether it wakes it."
        got = []
        for text in texts:
            becomes(True, click, "listen")
            becomes(False, click, ways)
            say(text, early=False)
            time.sleep(0.4)
            got.append(on())
        return got
    click = lambda how: w.ears[how].click()
    if out["first"]:
        out["title"] = w.windowTitle()
        sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
        os._exit(0)
    box["hear"]({"ev": "ready"}); box["hear"]({"ev": "open"})
    becomes(True, click, "listen"); becomes(False, click, "pause")
    until(lambda: "stopped" in keys.settings())
    before = keys.settings()
    out["words"] = [w.status.text()]
    box["on"]["Set"]("name=Mary Ann")                       # while it rests: no restart
    until(lambda: "Hey Mary Ann" in w.status.text())
    out["words"].append(w.status.text())
    after = keys.settings()
    out["changed"] = sorted(k for k in after if after[k] != before[k])
    out["wakes"] = tries(["Hey Mary Ann.", "Mary Ann.", "Hey Marianne.", "Mary Ann, start listening.", "Start listening."], "pause")
    out["does not"] = tries(["Hey Peregrine.", "Hey Peregrine, start listening.", "Hey George, start listening.", "Hey George, you around?",
                             "I talked to Mary Ann yesterday.", "Mary Ann said no."], "pause")
    becomes(True, click, "listen")
    say("Silent mode.")
    until(lambda: statuses[-1][0] == "silent")
    out["silent"] = statuses[-1][1]
    n = len(model.asked)
    for text in ("Hey Peregrine, open the mail.", "Hey George, open the mail.", "I talked to Mary Ann.", "Hey Peregrine, silent mode off."):
        say(text)
    time.sleep(0.4)
    out["asked in a call"] = len(model.asked) - n, statuses[-1][0]
    say("Mary Ann, which date did they say?")
    until(lambda: len(model.asked) > n)
    out["request"] = "which date did they say?" in model.asked[-1]
    out["note"] = "Your name is Mary Ann" in planner.Planner.note(), "Your name is Mary Ann" in planner.Planner.fast_note()
    box["on"]["Set"]("voice_name=af_nova")
    until(lambda: keys.settings()["voice_name"] == "af_nova")
    out["name kept"] = keys.settings()["name"]
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""


class AppTest(unittest.TestCase):
    def run_it(self, home):
        env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
        env.pop("PEREGRINE_VAULT", None)
        run = subprocess.run([sys.executable, "-c", SETUP + PLAY + RUN], env=env, capture_output=True, text=True, timeout=100, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        return json.loads(line.split("RESULT ", 1)[1])

    def test_the_whole_app(self):
        with tempfile.TemporaryDirectory() as home:
            out, again = self.run_it(home), self.run_it(home)
        self.assertIn("“Hey Peregrine”", out["words"][0])
        self.assertIn("“Hey Mary Ann”", out["words"][1])
        self.assertEqual(out["changed"], ["name"])                      # the voice stays
        self.assertEqual(out["wakes"], [True] * 5)
        self.assertEqual(out["does not"], [False] * 6)
        self.assertIn("Hey Mary Ann", out["silent"])
        self.assertEqual((out["asked in a call"], out["request"]), ([0, "silent"], True))
        self.assertEqual((out["note"], out["name kept"]), ([True, True], "Mary Ann"))
        self.assertEqual(again["first"], "Mary Ann")                    # after a restart
        self.assertTrue(again["title"].startswith("Mary Ann · Peregrine"))


if __name__ == "__main__":
    unittest.main()
