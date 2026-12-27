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
    def state(wait=0.3):
        time.sleep(wait)
        return [box.get("open", False), shown()]
"""
END = r"""
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""
OFF = r"""
    from peregrine import local
    local.warm, local.called_back = lambda: True, lambda text: True        # a local model that takes everything for a call
    click("listen")
    until(lambda: box.get("open"))
    box["hear"]({"ev": "ready"}); box["hear"]({"ev": "open"})
    out["listening"] = state()
    click("off")
    until(lambda: any(s[0] == "stopped" for s in statuses))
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
    out["typed"], out["said so"] = state(), "Click Listen" in w.status.text()
    out["kept"] = keys.settings().get("stopped")
    click("listen")
    until(lambda: box["open"])
    out["clicked"], out["kept after"] = state(), keys.settings().get("stopped")
    click("off")
    until(lambda: not box["open"])
    click("pause")                                          # a click may also take it to the soft one
    until(lambda: box["open"])
    out["paused"] = state()
    say("Start listening.")
    out["by voice"] = state()
"""
PAUSE = r"""
    from peregrine import local
    local.warm = lambda: False
    box["on"]["Set"](f"wake={WAKE}")
    out["ways"] = []
    for stop in (lambda: click("pause"), lambda: say("Stop listening.")):
        for back in ("Hey Peregrine.", "Hey peregrines", "Start listening."):
            click("listen")
            until(lambda: shown() == ["listen"])
            box["hear"]({"ev": "ready"}); box["hear"]({"ev": "open"})
            stop()
            until(lambda: shown() == ["pause"])
            n = len(model.asked)
            say("We ship on the ninth."); say("Peregrine is resting now.")
            before = state(0.1), len(model.asked) - n
            say(back)
            out["ways"].append([*before, state(0.1)])
    n = len(said())
    click("pause")
    until(lambda: shown() == ["pause"])
    out["quietly"] = len(said()) - n
    out["words"] = w.status.text()
    model.replies = [['say "Noon."']]
    say("Hey Peregrine, what time is it?")
    until(lambda: ("say", "Noon.") in statuses)
    out["request"] = [model.asked[-1], state()]
"""
ASLEEP = r"""
    box["d"].shortcut()
    until(lambda: box.get("open"))
    for wake in ("off", "on"):
        box["on"]["Set"](f"wake={wake}")
        until(lambda: keys.settings()["wake"] == (wake == "on"))
        if shown() != ["listen"]:
            box["d"].shortcut()
            until(lambda: shown() == ["listen"])
        box["d"].shortcut()
        until(lambda: shown() != ["listen"])
        out[wake] = state()
"""
AGAIN = r"""
    out["start"], out["words"], out["splash"] = state(1), w.status.text(), box["splash"].isVisible()
    say("Hey Peregrine.")
    out["spoken to"] = state()
    click("listen")
    until(lambda: box.get("open"))
    out["clicked"] = state()
"""


class StopsTest(unittest.TestCase):
    def play(self, steps, before="", **conf):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            os.makedirs(home + "/.config/peregrine")
            with open(home + "/.config/peregrine/config.json", "w") as f:
                json.dump(conf, f)
            run = subprocess.run([sys.executable, "-c", before + SETUP + BEGIN + steps + END + RUN], env=env, capture_output=True, text=True,
                                 timeout=60, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        return json.loads(line.split("RESULT ", 1)[1])

    def test_only_a_click_ends_off(self):
        out = self.play(OFF, wake=True)
        self.assertEqual((out.pop("listening"), out.pop("clicked")), ([True, ["listen"]], [True, ["listen"]]))
        self.assertEqual((out.pop("asked"), out.pop("said so"), out.pop("kept"), out.pop("kept after")), (0, True, True, False))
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


if __name__ == "__main__":
    unittest.main()
