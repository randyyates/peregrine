"""The Mac backend, as far as it can be tried without touching the desktop."""
import json, os, socket, subprocess, sys, tempfile, threading, time, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")
from peregrine import actions, backends, lessons, planner, schedule
from peregrine.backends import contract
from peregrine.backends.mac import audio, keys, link, system
from tests.test_contract import LinkChecks
try:
    import Quartz
    from peregrine.backends.mac import input as mac_input
except ImportError:                         # not a Mac, or not Peregrine's own Python there
    Quartz = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class LinkTest(LinkChecks, unittest.TestCase):
    """The peregrine command's socket. self is the "desk" of LinkChecks: it has Link and ERRORS."""
    ERRORS = (OSError,)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")       # a socket's path must be short
        self.addCleanup(tmp.cleanup)
        self.path, self.heard, self.desk = tmp.name + "/state/link.sock", [], self
        self.desktop = self.serve()

    def Link(self):
        return link.Client(self.path)

    def serve(self):
        make = lambda name: lambda *args: self.heard.append((name, *args))
        server = link.Server({m: make(m) for m in (*contract.LINK_METHODS, "takeover")}, self.path)
        self.addCleanup(server.close)
        return server

    def wait(self, until):
        end = time.monotonic() + 3
        while time.monotonic() < end and not until():
            time.sleep(0.01)

    def raw(self, line):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3)
            s.connect(self.path)
            s.sendall(line)
            return json.loads(s.makefile().readline())

    def test_only_the_user_can_reach_it(self):
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(self.path)).st_mode & 0o777, 0o700)

    def test_nothing_running(self):
        self.desktop.close()
        self.assertFalse(self.Link().running())
        with self.assertRaises(OSError):
            self.Link().send("Stop")

    def other(self, then=""):
        """Another process that tries to be the running Peregrine: prints "won" or why not."""
        code = (f"import sys, time\nfrom peregrine.backends.mac import link\ntry:\n    s = link.Server({{}}, {self.path!r})\n"
                f"except RuntimeError as e:\n    print(e)\nelse:\n    print('won', flush=True)\n{then}")
        return subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def test_a_second_one_is_refused(self):
        self.assertEqual(self.other().communicate()[0].strip(), "Peregrine is already running")
        self.assertTrue(self.Link().running())      # and does the first no harm

    def test_it_starts_after_a_crash(self):
        self.desktop.close()
        p = self.other("    sys.stdin.read()")
        self.assertEqual(p.stdout.readline().strip(), "won")
        p.kill()
        p.communicate()
        self.assertTrue(os.path.exists(self.path))          # left behind
        self.assertFalse(self.Link().running())
        self.desktop = self.serve()
        self.assertTrue(self.Link().running())

    def test_of_many_started_together_one_runs(self):
        self.desktop.close()
        many = [self.other("    sys.stdin.read()") for _ in range(10)]
        said = [p.stdout.readline().strip() for p in many]
        running = self.Link().running()
        for p in many:
            p.communicate()
        self.assertEqual(sorted(said), ["Peregrine is already running"] * 9 + ["won"])
        self.assertTrue(running)

    def test_nonsense_is_answered_and_survived(self):
        for line in (b"nonsense\n", b"[]\n", b'{"call": "takeover"}\n', b'{"call": "__init__", "args": []}\n', b'{"call": "Ask", "args": [1]}\n',
                     b'{"call": "Ask", "args": []}\n', b'{"call": "Stop", "args": ["x"]}\n', b"\xff\xfe\n"):
            self.assertIn("error", self.raw(line), line)
        self.assertEqual(self.heard, [])
        self.Link().send("Ask", "ça\nva ✓")
        self.wait(lambda: self.heard)
        self.assertEqual(self.heard, [("Ask", "ça\nva ✓")])

    def test_a_handler_that_fails_does_not_stop_the_link(self):
        def fail():
            raise ValueError("broken")
        self.desktop.handlers["Stop"] = fail
        self.Link().send("Stop")
        self.Link().send("Window")
        self.wait(lambda: self.heard)
        self.assertEqual(self.heard, [("Window",)])

    def test_a_follower_that_does_not_read_holds_nobody_up(self):
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(self.path)
            s.sendall(b'{"follow": true}\n')
            self.assertTrue(s.recv(100))
            longest = 0
            for _ in range(200):
                start = time.monotonic()
                self.desktop.status("say", "x" * 10000)
                longest = max(longest, time.monotonic() - start)
        self.assertLess(longest, 0.5)

    def test_a_follower_hears_when_it_quits(self):
        gone, begun = [], threading.Event()
        t = threading.Thread(target=self.Link().follow, args=(lambda *a: False, lambda: gone.append(1), begun.set))
        t.start()
        self.assertTrue(begun.wait(3))
        self.desktop.close()
        t.join(3)
        self.assertEqual((t.is_alive(), gone), (False, [1]))


class SystemTest(unittest.TestCase):
    def test_the_texts_speak_of_a_mac(self):
        for text in (planner.PROMPT, lessons.WRITE, schedule.AUTHOR):
            text = contract.fill(text, system.FACTS)
            self.assertNotIn("[[", text)
            for word in ("Linux", "KDE", "Meta+", "ctrl+l", "secret-tool"):
                self.assertNotIn(word, text)
        self.assertIn("macOS", contract.fill(planner.PROMPT, system.FACTS))

    def test_key_codes(self):
        want = {"a": 0, "return": 36, "space": 49, "backspace": 51, "escape": 53, "delete": 117, "left": 123, "meta": 55, "1": 18, "[": 33}
        self.assertEqual(system.key_codes(list(want)), list(want.values()))
        codes = system.key_codes(sorted(contract.KEY_NAMES))
        same = len(codes) - len(set(codes))
        self.assertEqual(same, 2)           # "plus" is the = key and "minus" the - key; no other two may share one

    def test_the_example_keys_are_real(self):
        for spec in system.FACTS["example_keys"].split(", ") + [system.FACTS["address_key"], *system.SHORTCUTS.values()]:
            system.key_codes(actions.chord(spec))

    def test_speech_is_not_there_yet(self):
        with self.assertRaisesRegex(backends.Missing, "Type your requests"):
            audio.speech_packages()
        self.assertEqual(audio.worker_env("python"), {})


class KeychainTest(unittest.TestCase):
    """With a stand-in for the security command, which notes its arguments and what it was told."""
    def setUp(self):
        self.calls, self.answer = [], (0, "")
        def run(args, input=None):
            self.calls.append((args, input))
            return self.answer
        old, system.security = system.security, run
        self.addCleanup(setattr, system, "security", old)

    def test_a_key_is_never_on_a_command_line(self):
        system.secret_set("openai", "sk-a b\"c")
        args, told = self.calls[0]
        self.assertEqual(args, ["-i"])
        self.assertNotIn("sk-a", str(self.calls[1:]))       # it looks whether the key is there
        self.assertNotIn("sk-a", told)
        self.assertIn("sk-a b\"c".encode().hex(), told)

    def test_what_would_not_come_back_as_it_was_is_refused(self):
        for key in ("é", "a\nb", "tab\t"):
            with self.assertRaises(ValueError):
                system.secret_set("openai", key)
        for vendor in ("x y", "a;b", ""):
            with self.assertRaises(ValueError):
                system.secret_set(vendor, "k")
        self.assertEqual(self.calls, [])

    def test_reading(self):
        self.answer = 0, "sk-abc\n"
        self.assertEqual(system.secret_get("openai"), "sk-abc")
        self.answer = 44, ""
        self.assertIsNone(system.secret_get("openai"))
        self.answer = 51, "the user said no"
        with self.assertRaises(RuntimeError):
            system.secret_get("openai")

    def test_removing_what_is_not_there(self):
        self.answer = 44, ""
        system.secret_set("openai", "")
        self.assertEqual(self.calls[0][0][0], "delete-generic-password")

    def test_failing_to_save_says_so(self):
        self.answer = 1, "no keychain"
        with self.assertRaisesRegex(RuntimeError, "no keychain"):
            system.secret_set("openai", "k")


@unittest.skipUnless(backends.detect() == "mac", "asks a Mac")
class ProgramsTest(unittest.TestCase):
    def child(self, *args):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", *args])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p

    def test_arguments_come_whole(self):
        p = self.child("two words", "", "é")
        self.assertEqual(system.processes()[p.pid][2][-3:], ["two words", "", "é"])

    def test_the_start_has_no_spaces_and_stays_the_same(self):
        p = self.child()
        start = system.processes()[p.pid][1]
        self.assertNotIn(" ", start)
        self.assertEqual(system.processes()[p.pid][1], start)

    def test_another_program_with_the_same_number_is_not_it(self):
        p = self.child()
        self.assertFalse(system.Holds().hold(f"{p.pid} another-time"))

    def test_an_exit_code_is_known_even_of_a_stranger(self):
        """A build in a terminal is not our child."""
        shell = subprocess.Popen(["sh", "-c", "(sleep 0.5; exit 3) & echo $!; wait"], stdout=subprocess.PIPE, text=True)
        pid = int(shell.stdout.readline())
        holds, key = system.Holds(), f"{pid} {system.processes()[pid][1]}"
        self.assertTrue(holds.hold(key))
        self.assertEqual(holds.state(key), "running")
        shell.communicate()
        self.assertEqual([holds.state(key), holds.state(key)], ["ended 3", "ended 3"])
        holds.let_go(key)

    def test_a_terminal_is_no_log(self):
        p = self.child()
        self.assertEqual(system.log_of(1), "")
        p.kill()
        p.wait()
        self.assertEqual(system.log_of(p.pid), "")


@unittest.skipUnless(Quartz, "needs PyObjC")
class InputTest(unittest.TestCase):
    """The events are made for real, and noted instead of sent."""
    PLACE = {"origin": (100, 50), "size": (2056, 1329), "frame": (1536, 992)}
    FLAGS = {"meta": 0x100000, "shift": 0x20000, "alt": 0x80000, "ctrl": 0x40000}

    def setUp(self):
        self.events = []
        self.input = mac_input.Input(lambda: self.PLACE, self.events.append)
        for name in ("GAP", "REST", "TICK"):        # no waiting here
            self.addCleanup(setattr, mac_input, name, getattr(mac_input, name))
            setattr(mac_input, name, 0)

    def run_(self, verb, *args, cancelled=lambda: False):
        self.events.clear()
        self.assertTrue(self.input.run(verb, list(args), cancelled))
        return self.events

    def kinds(self):
        return [Quartz.CGEventGetType(e) for e in self.events]

    def keys(self):
        """[(code, down, the modifiers it carries)]"""
        out = []
        for e in self.events:
            code, flags = Quartz.CGEventGetIntegerValueField(e, Quartz.kCGKeyboardEventKeycode), Quartz.CGEventGetFlags(e)
            kind = Quartz.CGEventGetType(e)
            own = next((f for n, f in self.FLAGS.items() if keys.NAMED[n] == code), 0)
            down = bool(flags & own) if kind == Quartz.kCGEventFlagsChanged else kind == Quartz.kCGEventKeyDown
            out.append((code, down, {n for n, f in self.FLAGS.items() if flags & f}))
        return out

    def text(self):
        out = ""
        for e in self.events:
            code = Quartz.CGEventGetIntegerValueField(e, Quartz.kCGKeyboardEventKeycode)
            if Quartz.CGEventGetType(e) == Quartz.kCGEventKeyDown:
                out += {36: "\n", 48: "\t"}.get(code) or Quartz.CGEventKeyboardGetUnicodeString(e, 100, None, None)[1]
        return out

    def test_a_pixel_is_a_place_on_the_desktop(self):
        self.run_("move", 0, 0)
        at = Quartz.CGEventGetLocation(self.events[-1])
        self.assertEqual((at.x, at.y), (100, 50))
        self.run_("move", 768, 496)
        at = Quartz.CGEventGetLocation(self.events[-1])
        self.assertEqual((at.x, at.y), (100 + 1028, 50 + 664.5))
        self.assertEqual(self.input.expected, (1128, 714.5))

    def test_outside_the_screen_is_refused(self):
        for x, y in ((1536, 0), (0, 992), (-1, 5)):
            with self.assertRaisesRegex(ValueError, "outside the screen"):
                self.input.run("click", [x, y], lambda: False)
        self.assertEqual(self.events, [])

    def test_a_chord(self):
        self.run_("press", "cmd+shift+t")
        both = {"meta", "shift"}
        self.assertEqual(self.keys(), [(55, True, {"meta"}), (56, True, both), (17, True, both), (17, False, both), (56, False, {"meta"}), (55, False, set())])

    def test_arrows_keep_what_makes_them_arrows(self):
        self.run_("press", "cmd+left")
        plain = Quartz.CGEventGetFlags(Quartz.CGEventCreateKeyboardEvent(None, 123, True))
        self.assertTrue(plain & Quartz.kCGEventFlagMaskSecondaryFn)
        self.assertEqual(Quartz.CGEventGetFlags(self.events[1]) & plain & 0xFF0000, plain & 0xFF0000)

    def test_keys_are_let_go_even_after_a_failure(self):
        sent = []
        def fail_at_t(e):
            if Quartz.CGEventGetIntegerValueField(e, Quartz.kCGKeyboardEventKeycode) == 17:
                raise RuntimeError("lost")
            sent.append(e)
        broken = mac_input.Input(lambda: self.PLACE, fail_at_t)
        with self.assertRaises(RuntimeError):
            broken.run("press", ["cmd+t"], lambda: False)
        self.assertEqual(Quartz.CGEventGetFlags(sent[-1]) & self.FLAGS["meta"], 0)

    def test_text_arrives_whole(self):
        for text in ("wörld ✓", "family 👩‍👩‍👧 and 👍🏽", "x" * 500, "one\ntwo\tthree\n", "e\u0301" * 40):
            self.run_("type", text)
            self.assertEqual(self.text(), text)
            for e in self.events:
                piece = Quartz.CGEventKeyboardGetUnicodeString(e, 100, None, None)[1]
                self.assertLessEqual(len(piece.encode("utf-16-le")) // 2, 20)       # more is cut off

    def test_text_carries_no_modifiers(self):
        self.run_("type", "Ab")
        self.assertTrue(all(mods == set() for _, _, mods in self.keys()))

    def test_typing_stops_when_told(self):
        self.events.clear()
        self.input.run("type", ["x" * 500], lambda: len(self.events) >= 4)
        self.assertLessEqual(len(self.events), 6)

    def test_clicks(self):
        state = lambda e: Quartz.CGEventGetIntegerValueField(e, Quartz.kCGMouseEventClickState)
        self.run_("click", 10, 10)
        self.assertEqual(self.kinds(), [Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp])
        self.run_("click", 10, 10, "x2")
        self.assertEqual([state(e) for e in self.events[1:]], [1, 1, 2, 2])
        self.run_("click", 10, 10, "right")
        self.assertEqual(self.kinds()[1:], [Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp])
        self.run_("click", 10, 10, "middle")
        self.assertEqual(self.kinds()[1:], [Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp])

    def test_a_drag(self):
        self.run_("drag", 10, 10, 200, 100)
        kinds = self.kinds()
        self.assertEqual((kinds[1], kinds[-1]), (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp))
        self.assertGreaterEqual(kinds.count(Quartz.kCGEventLeftMouseDragged), 8)
        end = Quartz.CGEventGetLocation(self.events[-1])
        self.assertAlmostEqual(end.x, 100 + 200 * 2056 / 1536)

    def test_a_drag_out_of_the_screen_begins_nothing(self):
        with self.assertRaises(ValueError):
            self.input.run("drag", [10, 10, 5000, 10], lambda: False)
        self.assertEqual(self.events, [])

    def test_a_cancelled_drag_lets_go(self):
        self.run_("drag", 10, 10, 200, 100, cancelled=lambda: len(self.events) > 3)
        self.assertEqual(self.kinds()[-1], Quartz.kCGEventLeftMouseUp)
        self.assertLess(len(self.events), 8)

    def test_positive_scrolls_down(self):
        lines = lambda e: Quartz.CGEventGetIntegerValueField(e, Quartz.kCGScrollWheelEventDeltaAxis1)
        self.run_("wheel", 2)
        down = sum(map(lines, self.events))
        self.assertLess(down, 0)
        self.run_("scroll", 10, 10, -2)
        self.assertEqual(self.kinds()[0], Quartz.kCGEventMouseMoved)
        self.assertEqual(sum(map(lines, self.events[1:])), -down)
        self.run_("scroll", 10, 10, 500)
        self.assertEqual(sum(map(lines, self.events[1:])), 15 * down)       # at most 30 steps

    def test_scrolling_stops_when_told(self):
        self.run_("wheel", 30, cancelled=lambda: len(self.events) >= 3)
        self.assertEqual(len(self.events), 3)

    def test_the_steps_of_the_wheel_do_not_come_at_once(self):
        mac_input.TICK, times = 0.02, []
        hand = mac_input.Input(lambda: self.PLACE, lambda e: times.append(time.monotonic()))
        hand.run("wheel", [3], lambda: False)
        self.assertTrue(all(b - a >= 0.019 for a, b in zip(times, times[1:])), times)

    def test_other_verbs_are_not_its_own(self):
        self.assertFalse(self.input.run("open", ["Safari"], lambda: False))


if __name__ == "__main__":
    unittest.main()
