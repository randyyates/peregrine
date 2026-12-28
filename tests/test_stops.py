"""The two ways to stop it listening, in the whole app off screen: Pause, which a voice ends, and Off, which only a click ends."""
import json, os, subprocess, sys, tempfile, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import keys
from peregrine.app import parse_setting
from tests.test_silence import RUN, SETUP

BEGIN = r"""
def play():
    until(lambda: "hear" in box and "on" in box and "window" in box and getattr(box.get("d"), "shortcut", None))
    time.sleep(0.5)
    out, w = {}, box["window"]
    click = lambda name: gui.QtCore.QMetaObject.invokeMethod(w.ears[name], "click", gui.T.QueuedConnection)
    shown = lambda: [name for name, b in w.ears.items() if b.isChecked()]
    said = lambda: [o["say"] for o in spoken if "say" in o]
    def state(wait=0.3):                                    # after a moment in which nothing may happen
        time.sleep(wait)
        return [box.get("open", False), shown()]
    WORDS = {"listen": ("listening",), "pause": ("resting",), "off": ("stopped",), None: ("off",)}
    # Do f, and wait until the app has said so and the window shows it. What it showed before could be the same.
    def becomes(mode, f, *args):
        n = len(statuses)
        f(*args)
        until(lambda: any(s[0] in WORDS[mode] for s in statuses[n:]))
        until(lambda: shown() == ([mode] if mode else []))
        return [box.get("open", False), shown()]
"""
END = r"""
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""
OFF = r"""
    from peregrine import local
    local.warm, local.called_back = lambda: True, lambda text: True        # a local model that takes everything for a call
    becomes("listen", click, "listen")
    box["hear"]({"ev": "ready"}); box["hear"]({"ev": "open"})
    out["listening"] = state()
    becomes("off", click, "off")
    out["off"], n = state(), len(model.asked)
    for text in ("Hey Peregrine.", "Hey Peregrine, what time is it?", "Start listening.", "Peregrine, start listening.", "Wake up!", "Listen again.",
                 "Turn listening on.", "Silent mode.", "Silent mode off.", "I need you again.", "Yes.", "Stop."):
        say(text)
        box["hear"]({"ev": "partial", "text": text, "since": time.monotonic()})
    out["spoken to"], out["asked"] = state(), len(model.asked) - n
    for name, args in (("Set", ["wake=on"]), ("Set", ["silent=on"]), ("Set", ["silent=off"]), ("Set", ["enrol=on"]), ("Toggle", []),
                       ("Ask", ["start listening"]), ("Ask", ["silent mode"]), ("Ask", ["stop listening"])):
        box["on"][name](*args)
        out[" ".join([name, *args])] = state()
    box["d"].shortcut()
    out["shortcut"] = state()
    app.time.sleep, real = lambda s: real(0.01), time.sleep
    box["hear"]({"ev": "died"})
    app.time.sleep = real
    out["speech began anew"] = state()
    model.replies = [['say "Typed."']]
    box["on"]["Ask"]("do what I type")                      # it is only deaf
    until(lambda: ("say", "Typed.") in statuses)
    until(lambda: "Click Listen" in w.status.text())
    out["typed"], out["kept"] = state(), keys.settings().get("stopped")
    out["clicked"] = becomes("listen", click, "listen")
    until(lambda: not keys.settings().get("stopped"))
    becomes("off", click, "off")
    out["paused"] = becomes("pause", click, "pause")        # a click may also take it to the soft one
    out["by voice"] = becomes("listen", say, "Start listening.")
"""
PAUSE = r"""
    from peregrine import local
    local.warm = lambda: False
    box["on"]["Set"](f"wake={WAKE}")
    until(lambda: any(s[0] == ("resting" if WAKE == "on" else "off") for s in statuses))
    out["ways"] = []
    for stop in (lambda: click("pause"), lambda: say("Stop listening.")):
        for back in ("Hey Peregrine.", "Hey peregrines", "Start listening."):
            becomes("listen", click, "listen")
            box["hear"]({"ev": "ready"}); box["hear"]({"ev": "open"})
            becomes("pause", stop)
            n = len(model.asked)
            say("We ship on the ninth."); say("Peregrine is resting now.")
            before = state(0.1), len(model.asked) - n
            out["ways"].append([*before, becomes("listen", say, back)])
    n = len(said())
    becomes("pause", click, "pause")
    out["quietly"] = len(said()) - n
    out["words"] = w.status.text()
    model.replies = [['say "Noon."']]
    say("Hey Peregrine, what time is it?")
    until(lambda: ("say", "Noon.") in statuses)
    out["request"] = [model.asked[-1], state()]
"""
ASLEEP = r"""
    for wake, mode in (("on", "pause"), ("off", None)):     # it starts with "off"
        becomes(mode, box["on"]["Set"], f"wake={wake}")
        becomes("listen", box["d"].shortcut)
        out[wake] = becomes(mode, box["d"].shortcut)
"""
RAPID = r"""
    from peregrine import local
    local.warm = lambda: False
    voice, out["ends"] = box["voice"], []
    stop = voice.stop
    voice.stop = lambda: (time.sleep(0.05), stop())[1]      # to stop takes longer than to start: a click on Listen could overtake it
    modes = lambda: sum(s[0] in ("listening", "resting", "stopped") for s in statuses)
    def ends(last, n):
        until(lambda: modes() >= n)                         # each has had its effect
        until(lambda: gui.QtCore.QMetaObject.invokeMethod(w, "update", gui.T.BlockingQueuedConnection))
        out["ends"].append([last, *state(0.1)])
    for clicks in (["off", "listen"], ["listen", "off"], ["pause", "listen"], ["listen", "pause"], ["off", "pause", "listen", "off"],
                   ["pause", "off", "listen", "pause"], ["off", "listen"] * 4, ["listen", "off"] * 4):
        n = modes() + len(clicks)
        for name in clicks:
            click(name)
        ends(clicks[-1], n)
    becomes("listen", click, "listen")
    presses = lambda: sum(s[0] in ("listening", "off") for s in statuses)
    n = presses()
    box["d"].shortcut(); box["d"].shortcut(); box["d"].shortcut()
    until(lambda: presses() >= n + 3)
    out["three presses"] = state()
"""
AGAIN = r"""
    until(lambda: shown() == ["off"])
    out["start"], out["words"], out["splash"] = state(1), w.status.text(), box["splash"].isVisible()
    say("Hey Peregrine.")
    out["spoken to"] = state()
    out["clicked"] = becomes("listen", click, "listen")
"""
QUIET = r"""
    from peregrine import local
    local.warm = lambda: False
    voice, on = box["voice"], lambda: becomes("listen", click, "listen")
    becomes("listen", click, "listen")
    box["hear"]({"ev": "ready"}); box["hear"]({"ev": "open"})
    def talk():                                             # it is in the middle of an answer
        model.replies = [['say "The lamp turns slowly in the tower."']]
        box["on"]["Ask"]("tell me about the lamp")
        until(lambda: voice.text.startswith("The lamp") and voice.speaking)
        until(lambda: box["agent"].job is None)
        voice._event({"ev": "start", "text": voice.text, "secs": 9.0})
    def told(name, f, *args, reply=None):
        n, asked = len(said()), len(model.asked)
        model.replies = [reply] if reply else []
        f(*args)
        if not name.startswith("click"):
            until(lambda: len(said()) > n)
        time.sleep(0.3)
        out[name] = [said()[n:], len(model.asked) - asked]
        if voice.speaking:
            voice._event({"ev": "start", "text": voice.text, "secs": 0.1})
            voice._event({"ev": "done", "n": voice.n})
        voice.played = [(a - 60, b - 60, t) for a, b, t in voice.played]      # a minute goes by
    for text in ("Be quiet.", "Hey Peregrine, shut up.", "Stop talking.", "Stop."):
        talk(); told("talking: " + text, say, text)
    for text in ("Shut up.", "Peregrine, be quiet."):
        told("idle: " + text, say, text)
    told("typed", box["on"]["Ask"], "be quiet")
    told("model hush", say, "Not another word out of you.", reply=["hush", 'say "Certainly."', "done"])
    talk(); told("model hush, talking", say, "Not another word out of you, my friend.", reply=["hush", "done"])
    told("stop listening", say, "Stop listening.")
    out["then"] = state(); on()
    told("model pause", say, "Have a rest until I need you.", reply=["pause"])
    out["then, too"] = state()
    talk()                                                  # resting, and it answers what was typed
    def over():
        for _ in range(2):
            box["hear"]({"ev": "partial", "text": "Be quiet.", "since": time.monotonic()})
        say("Be quiet.")
    told("resting", over); on()
    told("go silent", say, "Go silent.")
    say("Be quiet."); time.sleep(0.2)
    out["silent"] = said()[-1]; on()
    told("click pause", click, "pause"); on()
    told("click silent", box["on"]["Set"], "silent=on"); on()
    say("Be quiet.")                                        # and it hears itself say so
    until(lambda: voice.speaking)
    voice._event({"ev": "start", "text": voice.text, "secs": 1.0})
    told("click: echo", say, "Shut up.")
"""


class StopsTest(unittest.TestCase):
    def test_told_to_be_quiet_it_says_one_thing(self):
        """In any words, by voice or typed. A click or a key needs no answer."""
        keep = "from peregrine import agent as _a\n_i = _a.Agent.__init__\n" \
               "def _made(self, *a, **k): box['agent'] = self; _i(self, *a, **k)\n_a.Agent.__init__ = _made\n"
        out = self.play(QUIET, keep)
        self.assertEqual((out.pop("then"), out.pop("then, too"), out.pop("silent")), ([True, ["pause"]], [True, ["pause"]], "Shutting up, sir"))
        self.assertEqual(len(out), 16)
        for how, (words, asked) in out.items():
            self.assertEqual(words, [] if how.startswith("click") else ["Shutting up, sir"], how)
            self.assertEqual(asked, int(how.startswith("model")), how)

    def play(self, steps, before="", **conf):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            os.makedirs(home + "/.config/peregrine")
            with open(home + "/.config/peregrine/config.json", "w") as f:
                json.dump(conf, f)
            run = subprocess.run([sys.executable, "-c", before + SETUP + BEGIN + steps + END + RUN], env=env, capture_output=True, text=True,
                                 timeout=100, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        return json.loads(line.split("RESULT ", 1)[1])

    def test_only_a_click_ends_off(self):
        out = self.play(OFF, wake=True)
        self.assertEqual((out.pop("listening"), out.pop("clicked")), ([True, ["listen"]], [True, ["listen"]]))
        self.assertEqual((out.pop("asked"), out.pop("kept")), (0, True))
        self.assertEqual((out.pop("paused"), out.pop("by voice")), ([True, ["pause"]], [True, ["listen"]]))
        self.assertEqual(len(out), 13)
        for what, state in out.items():
            self.assertEqual(state, [False, ["off"]], what)

    def test_off_outlasts_a_restart(self):
        out = self.play(AGAIN, "AT_START = True\n", stopped=True, wake=True)
        self.assertEqual((out["start"], out["spoken to"], out["clicked"]), ([False, ["off"]], [False, ["off"]], [True, ["listen"]]))
        self.assertIn("Click Listen", out["words"])
        self.assertFalse(out["splash"])                     # there is nothing to wait for

    def test_no_setting_ends_off(self):
        self.assertNotIn("stopped", keys.DEFAULTS)
        with self.assertRaises(ValueError):
            parse_setting("stopped=off")

    def test_a_voice_ends_a_pause(self):
        """Also "Hey Peregrine" where that is not set to wake it: the microphone is open anyway."""
        for wake in ("on", "off"):
            out = self.play(PAUSE, f"WAKE = {wake!r}\n")
            self.assertEqual(out["ways"], [[[True, ["pause"]], 0, [True, ["listen"]]]] * 6, wake)
            self.assertEqual(out["quietly"], 0)             # after a click it says nothing aloud
            self.assertIn("Hey Peregrine", out["words"])
            self.assertIn("what time is it?", out["request"][0])
            self.assertEqual(out["request"][1], [True, ["listen"]])

    def test_asleep_it_shows_whether_a_voice_can_wake_it(self):
        self.assertEqual(self.play(ASLEEP), {"off": [False, []], "on": [True, ["pause"]]})

    def test_of_clicks_close_together_the_last_one_counts(self):
        """In 0.18.0 each had a thread of its own: a click on Listen could overtake one on Off, or the other way round."""
        out = self.play(RAPID)
        self.assertEqual(len(out["ends"]), 8)
        for last, open_, shown in out["ends"]:
            self.assertEqual((open_, shown), (last != "off", [last]))
        self.assertEqual(out["three presses"], [False, []])


if __name__ == "__main__":
    unittest.main()
