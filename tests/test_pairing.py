"""Pairing an iPhone from the window: peregrine/pairing.py, and the whole app off screen with a phone and a relay in its process."""
import json, os, subprocess, sys, tempfile, time, unittest
from unittest import mock
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop or keyring
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets
from peregrine import gui, keys, pairing
from peregrine import app as program
from tests import test_silence
from tests.test_phone import KEY, MISSING

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
CODE = {"code": [[True, False], [False, True]], "ends": 0, "name": "George", "old": ""}


class WindowTest(unittest.TestCase):
    def setUp(self):
        no, self.asked = lambda *_: None, []
        self.w = gui.Window(program.COLORS, no, no, no, no, dict(keys.DEFAULTS), no, pairing=lambda *a: self.asked.append(a))
        self.d = self.w.scanning
        self.addCleanup(self.w.close)
        self.addCleanup(self.d.close)

    def code(self, left=600, **more):
        self.w.phone({**CODE, "ends": time.time() + left, **more})

    def page(self):
        return self.d.pages.currentWidget()

    def test_with_a_relay_the_code_comes_at_once(self):
        self.w.pair.click()
        self.assertEqual(self.asked, [("pair",)])
        self.code()
        self.assertIs(self.page(), self.d.scan)
        self.assertIn("“George”", self.d.how.text())
        self.assertRegex(self.d.left.text(), r"another (9:5\d|10:00)")
        self.assertNotIn("replaced", self.d.how.text())
        self.code(old="Old phone")
        self.assertIn("Old phone stays paired until then", self.d.how.text())

    def test_without_one_it_asks_with_the_key_hidden(self):
        d = self.d
        self.w.pair.click()
        self.w.phone({"ask": ""})
        self.assertIs(self.page(), d.relay)
        self.assertEqual(d.key.echoMode(), QtWidgets.QLineEdit.Password)
        d.next.click()
        self.assertIn("Enter the address", d.problem.text())
        d.address.setText(" wss://x.example/v1 ")
        d.key.setText(KEY)
        d.next.click()
        self.assertEqual(self.asked[-1], ("relay", "wss://x.example/v1", KEY, True))        # and then on to the code
        self.assertIn("Asking the relay", d.problem.text())
        d.key.returnPressed.emit()                              # once is enough
        self.assertEqual(len(self.asked), 2)
        self.assertFalse(d.next.isEnabled())
        self.w.phone({"problem": "That is not a relay key"})
        self.assertEqual((d.problem.text(), d.next.isEnabled(), self.page()), ("That is not a relay key", True, d.relay))
        self.code()
        self.assertEqual((d.key.text(), d.problem.text()), ("", ""))

    def test_the_relay_alone(self):
        w, d = self.w, self.d
        w.phone({"paired": "", "connected": False, "why": "", "relay": False})
        self.assertIn("not set yet", w.phones.text())
        w.relay.click()
        self.assertEqual(self.asked, [("change",)])
        w.phone({"ask": "wss://x.example/v1"})                  # there is one already: its key is not shown, but may stay
        self.assertEqual((d.address.text(), d.key.text(), d.next.text()), ("wss://x.example/v1", "", "Check and save"))
        self.assertIn("Saved", d.key.placeholderText())
        d.address.setText("wss://y.example/v1")
        d.next.click()
        self.assertIn("Enter the address and the key", d.problem.text())        # the saved key goes to no other address
        d.key.setText(KEY)
        d.next.click()
        self.assertEqual(self.asked[-1], ("relay", "wss://y.example/v1", KEY, False))
        w.phone({"saved": True, "again": "Apple5"})
        self.assertIs(self.page(), d.done_text)
        self.assertRegex(d.done_text.text(), r"accepted the key(.|\n)*Apple5 still uses the old address")
        self.assertEqual(d.key.text(), "")
        d.close_button.click()
        self.assertEqual(self.asked[-1][0], "relay")            # nothing to stop
        w.relay.click()
        w.phone({"ask": "wss://y.example/v1"})
        d.next.click()
        self.assertEqual(self.asked[-1], ("relay", "wss://y.example/v1", "", False))        # the saved ones, asked again
        w.pair.click()
        self.assertEqual((d.next.text(), d.windowTitle()), ("Continue", "Pair iPhone"))

    def test_it_expires_and_there_is_a_new_one(self):
        self.w.pair.click()
        self.code(left=-1)
        self.assertIn("expired", self.d.left.text())
        self.assertEqual(self.d.code.rows, ())
        self.d.again.click()
        self.assertEqual(self.asked[-1], ("pair",))
        self.code()
        self.w.phone({"gone": True})
        self.assertIn("no longer works", self.d.left.text())

    def test_it_says_when_the_phone_has_paired(self):
        self.w.pair.click()
        self.code()
        self.w.phone({"paired": "Apple5", "connected": False, "why": "", "done": "Apple5"})
        self.assertIn("Paired with Apple5", self.d.done_text.text())
        self.assertEqual((self.d.code.rows, self.d.close_button.text()), ((), "Done"))
        self.d.close_button.click()
        self.assertEqual(self.asked, [("pair",)])               # nothing to stop
        self.assertIn("Paired with Apple5", self.w.phones.text())

    def test_closing_it_ends_the_code(self):
        self.w.pair.click()
        self.d.close()                                          # before there is one: it may be on its way
        self.assertEqual(self.asked, [("pair",), ("stop",)])
        self.code()
        self.assertEqual(self.d.code.rows, ())                  # what comes too late is not kept
        self.w.pair.click()
        self.code()
        self.d.reject()                                         # Escape
        self.assertEqual((self.asked[-1], self.d.code.rows), (("stop",), ()))

    def test_a_failure_can_be_tried_again(self):
        self.w.pair.click()
        self.w.phone({"problem": "Peregrine could not use the system's keyring."})
        self.assertIn("keyring", self.d.problem.text())
        self.assertFalse(self.d.again.isHidden())
        self.code()
        self.w.phone({"problem": "The relay cannot be reached."})
        self.assertFalse(self.d.problem.isHidden())
        self.w.phone({"problem": ""})
        self.assertTrue(self.d.problem.isHidden())

    def test_the_paired_phone_and_removing_it(self):
        w = self.w
        self.assertTrue(w.unpair.isHidden())
        for now, words in (({"connected": True, "why": ""}, "connected now"), ({"connected": False, "why": ""}, "not open"),
                           ({"connected": False, "why": "the relay cannot be reached"}, "relay cannot be reached"),
                           ({"connected": False, "why": "the relay refused this Peregrine: check its key with peregrine --phone relay"}, "Press Relay… and check the key")):
            w.phone({"paired": "Apple5", **now})
            self.assertIn(words, w.phones.text())
            self.assertNotIn("--phone", w.phones.text())
        Box = QtWidgets.QMessageBox
        with mock.patch.object(Box, "question", return_value=Box.No) as ask:
            w.unpair.click()
        self.assertIn("Apple5", ask.call_args[0][2])
        self.assertEqual(self.asked, [])
        with mock.patch.object(Box, "question", return_value=Box.Yes):
            w.unpair.click()
        self.assertEqual(self.asked, [("unpair",)])
        w.phone({"paired": "", "connected": False, "why": ""})
        self.assertEqual((w.phones.text(), w.unpair.isHidden()), ("No iPhone is paired.", True))

    def test_the_code_is_whole_and_black_on_white(self):
        c = pairing.Code()
        rows = [[(x * y + x) % 3 == 0 for x in range(77)] for y in range(77)]
        c.show_code(rows)
        image = c.grab().toImage()
        size = image.width() // 85
        self.assertGreaterEqual(size, 4)
        left = (image.width() - 85 * size) // 2
        for y, row in enumerate(rows):
            for x, on in enumerate(row):
                at = image.pixelColor(left + (x + 4) * size + size // 2, left + (y + 4) * size + size // 2)
                self.assertEqual(at.lightness(), 0 if on else 255)


PLAY = r"""
from PySide6.QtCore import QTimer
from urllib.parse import parse_qsl, urlsplit
from peregrine import phone
from tests import test_phone
relay, codes, real = test_phone.Relay(), [], phone.qr
phone.qr = lambda code: (codes.append(code), real(code))[1]
keys.save(name="Ada")

def play():
    until(lambda: "hear" in box and "on" in box and "window" in box and getattr(box.get("d"), "shortcut", None), 20)
    w, out = box["window"], {}
    d = w.scanning
    ui = lambda f: (QTimer.singleShot(0, w, f), time.sleep(0.05))
    here = lambda page: until(lambda: d.pages.currentWidget() is page, 10)
    until(lambda: "No iPhone" in w.phones.text())
    time.sleep(0.5)
    ui(w.pair.click)
    here(d.relay)
    def enter(key):
        d.address.setText(relay.url); d.key.setText(key); d.next.click()
    ui(lambda: enter("short"))
    until(lambda: "64" in d.problem.text())
    ui(lambda: enter("cd" * 32))                                 # well formed, but not this relay's
    until(lambda: "refused" in d.problem.text())
    out["refused"], out["kept nothing"] = d.problem.text(), phone.load(phone.RELAY) is None and d.pages.currentWidget() is d.relay
    ui(lambda: enter(test_phone.KEY))                            # taken: on to the code by itself
    here(d.scan)
    ui(d.change.click)
    here(d.relay)
    out["asked again"] = [d.address.text() == relay.url, d.key.text()]
    ui(d.next.click)                                             # the saved key
    here(d.scan)
    def scan():
        code = dict(parse_qsl(urlsplit(codes[-1]).query))
        until(lambda: code["room"] in relay.rooms, 10)
        a = test_phone.App(code["relay"], code["room"], code["token"])
        out.setdefault("pair", []).append(a.pair(code))
        a.close()
        here(d.done_text)
        return code
    first = scan()
    out["name"], out["done"] = first["name"], d.done_text.text()
    ui(d.close_button.click)
    ui(w.pair.click)                                            # another one: the first stays until it has paired
    here(d.scan)
    out["old"] = phone.load(phone.PAIRED)["room"] == first["room"]
    ui(d.close)
    until(lambda: phone.load(phone.PENDING) is None)
    out["still"] = phone.load(phone.PAIRED)["room"] == first["room"]
    box["on"]["Set"]("phone=changed")                            # as the command does it
    phone.unpair(); box["on"]["Set"]("phone=changed")
    until(lambda: "No iPhone" in w.phones.text())
    out["rows"] = len(real(codes[0]))
    rooms = set(relay.rooms)
    saved = phone.load(phone.RELAY)                              # Relay… by itself, on a computer that is set up
    ui(w.relay.click)
    here(d.relay)
    ui(lambda: enter("cd" * 32))
    until(lambda: "refused" in d.problem.text())
    out["wrong key keeps"] = phone.load(phone.RELAY) == saved
    ui(lambda: (d.address.setText("ws://127.0.0.1:9"), d.key.setText(test_phone.KEY), d.next.click()))
    until(lambda: "Nothing answered" in d.problem.text())
    out["silence keeps"] = phone.load(phone.RELAY) == saved
    ui(lambda: enter(test_phone.KEY))
    here(d.done_text)
    out["saved"] = d.done_text.text()
    ui(d.close_button.click)
    slow, real_try = threading.Event(), phone.try_relay
    phone.try_relay = lambda *a: slow.wait(10) and "ok"
    ui(w.relay.click)
    here(d.relay)
    ui(lambda: enter("ef" * 32))
    time.sleep(0.3)
    ui(d.close)                                                 # closed while it asks: nothing changes afterwards
    time.sleep(0.3); slow.set(); time.sleep(0.5)
    out["closed keeps"] = phone.load(phone.RELAY) == saved
    out["rooms left"] = len(set(relay.rooms) - rooms)
    log = open(os.path.expanduser("~/.local/state/peregrine/peregrine.log")).read() if os.path.exists(os.path.expanduser("~/.local/state/peregrine/peregrine.log")) else ""
    told = log + repr(statuses)
    out["leaks"] = [x[:4] for c in codes for x in (c, *(dict(parse_qsl(urlsplit(c).query))[k] for k in ("token", "secret", "room"))) if x in told] + \
        [k[:4] for k in (test_phone.KEY, "cd" * 32, "ef" * 32) if k in told]
    sys.__stdout__.write("RESULT " + json.dumps(out) + "\n"); sys.__stdout__.flush()
    os._exit(0)

"""


@unittest.skipIf(MISSING, MISSING)
class AppTest(unittest.TestCase):
    def test_the_whole_way(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PEREGRINE_BACKEND": "fake", "QT_QPA_PLATFORM": "offscreen"}
            env.pop("PEREGRINE_VAULT", None)
            run = subprocess.run([sys.executable, "-c", test_silence.SETUP + PLAY + test_silence.RUN], env=env, capture_output=True, text=True, timeout=100, stdin=subprocess.DEVNULL)
        line = next((x for x in run.stdout.splitlines() if "RESULT " in x), None)
        self.assertTrue(line, run.stdout[-3000:] + run.stderr[-3000:])
        out = json.loads(line.split("RESULT ", 1)[1])
        self.assertNotIn("--phone", out["refused"])
        self.assertIn("answered, but refused this key", out["refused"])
        self.assertEqual([out[k] for k in ("kept nothing", "wrong key keeps", "silence keeps", "closed keeps")], [True] * 4)
        self.assertIn("answered and accepted the key", out["saved"])
        self.assertEqual(out["rooms left"], 0)                  # the tries leave none behind
        self.assertEqual(out["asked again"], [True, ""])        # the key is never shown again
        self.assertEqual((out["pair"], out["name"]), ([{"ok": True}], "Ada"))
        self.assertIn("Paired with Phone", out["done"])
        self.assertEqual((out["old"], out["still"], out["leaks"]), (True, True, []))
        self.assertLessEqual(out["rows"], 82)                   # with its margin at least 4 pixels a module in 360


if __name__ == "__main__":
    unittest.main()
