"""The whole app, off screen, with the iPhone app connected through a relay in its process: see peregrine/phone.py."""
import json, os, subprocess, sys, tempfile, unittest
from tests import test_silence
from tests.test_phone import MISSING

PLAY = r"""
from peregrine import phone
from peregrine.phone import unb64
from tests import test_phone
holds = {}
make.hold = lambda self, what, why: holds.__setitem__(what, why)
relay = test_phone.Relay()
k = os.urandom(32)
phone.save(phone.RELAY, {"url": relay.url, "key": test_phone.KEY})
phone.change_identity(name="George")
phone.save(phone.PAIRED, {"room": "r" * 22, "token": "t" * 43, "key": phone.b64(k), "name": "Phone", "push": "", "sandbox": True})
relay.rooms["r" * 22] = {"token": "t" * 43, "mac": None, "phone": None, "turn": 0}

def play():
    until(lambda: "hear" in box and "on" in box and "window" in box and getattr(box.get("d"), "shortcut", None), 20)
    until(lambda: relay.rooms["r" * 22]["mac"] is not None)
    box["voice"]._event({"ev": "ready"})
    until(lambda: "sleep" in holds)
    out, said = {"holds": dict(holds)}, lambda: [o["say"] for o in spoken if "say" in o]
    a = test_phone.App(relay.url, "r" * 22, "t" * 43)
    a.next(lambda m: m.get("peer") is True)
    all_ = a.hello(k)
    out["all"] = {"name": all_["name"], "features": all_["features"]}
    msgs = lambda: a.next(lambda m: "message" in m, 15)["message"]
    a.say({"do": "ask", "id": "q1", "text": "Which date did they say?", "with": ["Emma"]})
    out["r1"] = a.next(lambda m: m.get("id") == "q1")
    out["m1"] = [msgs(), msgs()]
    a.say({"do": "ask", "id": "q2", "text": "Send that to Dana."})
    q = a.next(lambda m: "question" in m and m["question"], 15)["question"]
    out["question"] = q["text"]
    a.say({"do": "ask", "id": "q2b", "text": "Something else."})
    out["while asked"] = a.next(lambda m: m.get("id") == "q2b")["error"]
    a.say({"do": "answer", "id": "q3", "question": "nonsense", "text": "Yes."})
    out["wrong question"] = a.next(lambda m: m.get("id") == "q3")["error"]
    a.say({"do": "answer", "id": "q4", "question": q["id"], "text": "Yes."})
    a.next(lambda m: m.get("id") == "q4")
    until(lambda: ("say", "Sent.") in statuses, 15)
    out["no question"] = a.next(lambda m: "question" in m and m["question"] is None)["question"]
    a.say({"do": "note", "id": "n1", "from": "Emma", "to": [], "text": "I booked the train."})
    out["n1"] = a.next(lambda m: m.get("id") == "n1")
    a.say({"do": "ask", "id": "q5", "text": "What did Emma do?"})
    until(lambda: ("say", "Typed answer.") in statuses, 15)
    out["emma heard"] = "I booked the train." in model.asked[-1] and "Emma" in model.asked[-1]
    out["both"] = "Emma" in model.asked[0]
    a.say({"do": "settings", "id": "s1"})
    s = a.next(lambda m: "settings" in m)["settings"]
    out["settings"] = [x["name"] for x in s]
    a.say({"do": "set", "id": "s2", "name": "voice_speed", "value": 1.25})
    out["setting"] = a.next(lambda m: "setting" in m)["setting"]
    until(lambda: keys.settings()["voice_speed"] == 1.25)
    a.say({"do": "set", "id": "s3", "name": "voice_speed", "value": 9})
    out["wrong value"] = a.next(lambda m: m.get("id") == "s3")["error"]
    box["on"]["Set"]("subtitles=off")             # at the computer: the phone learns of it
    out["from the computer"] = a.next(lambda m: m.get("setting", {}).get("name") == "subtitles", 10)["setting"]
    out["aloud while at the phone"] = said()
    box["on"]["Ask"]("And now?")               # someone at the computer: aloud again
    until(lambda: "Aloud again." in said(), 15)
    out["at the computer"] = [a.next(lambda m: m.get("message", {}).get("text") == t, 15)["message"]["kind"] for t in ("And now?", "Aloud again.")]
    box["on"]["ClearHistory"]()
    out["cleared"] = a.next(lambda m: "all" in m, 15)["all"]["messages"]
    out["holds after"] = dict(holds)
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""


@unittest.skipIf(MISSING, MISSING)
class PhoneAppTest(unittest.TestCase):
    def test_the_phone_with_the_whole_app(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", test_silence.SETUP + PLAY + test_silence.RUN], env=env, capture_output=True,
                                 text=True, timeout=120, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-4000:] + run.stderr[-4000:])
        out = json.loads(line.split("RESULT ", 1)[1])
        self.assertEqual(out["holds"]["sleep"], "The iPhone app can reach Peregrine")
        self.assertEqual(out["all"], {"name": "George", "features": ["note"]})
        self.assertEqual(out["r1"], {"id": "q1", "error": None})
        self.assertEqual([(m["kind"], m["text"], m.get("request")) for m in out["m1"]],
                         [("said", "Which date did they say?", "q1"), ("say", "The ninth.", None)])
        self.assertTrue(out["both"])                # it knew Emma was asked as well
        self.assertEqual(out["question"], "Send it to Dana?")
        self.assertEqual(out["while asked"], "A question waits for its answer: answer it first.")
        self.assertEqual(out["wrong question"], "That question no longer waits.")
        self.assertIsNone(out["no question"])
        self.assertEqual(out["n1"], {"id": "n1", "error": None})
        self.assertTrue(out["emma heard"])
        self.assertIn("voice_speed", out["settings"])
        self.assertIn("model", out["settings"])
        self.assertEqual(out["setting"]["value"], 1.25)
        self.assertEqual(out["aloud while at the phone"], [])      # nothing aloud at the computer while Randy is at the phone
        self.assertEqual(out["at the computer"], ["said", "say"])
        self.assertEqual(out["cleared"], [])
        self.assertTrue(out["wrong value"])
        self.assertEqual(out["from the computer"], {"name": "subtitles", "value": False})
