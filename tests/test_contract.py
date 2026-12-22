"""Every backend must offer what peregrine/backends/contract says, under the same names and with the same arguments."""
import ast, os, subprocess, sys, tempfile, threading, time, unittest
from peregrine import backends
from peregrine.backends import contract

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKENDS = os.path.join(ROOT, "peregrine", "backends")
PARTS = ("desktop", "system", "audio")


def signature(f):
    """'(self, cancelled, start=, *, most=)': a function's arguments, with "=" after those that have a default."""
    a = f.args
    names = [x.arg for x in a.posonlyargs + a.args]
    parts = [n + ("=" if i >= len(names) - len(a.defaults) else "") for i, n in enumerate(names)]
    if a.vararg:
        parts.append("*" + a.vararg.arg)
    elif a.kwonlyargs:
        parts.append("*")
    parts += [k.arg + ("=" if d is not None else "") for k, d in zip(a.kwonlyargs, a.kw_defaults)]
    if a.kwarg:
        parts.append("**" + a.kwarg.arg)
    return "(" + ", ".join(parts) + ")"


def stored(node):
    return [t.id for t in ast.walk(node) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)]


def shape(source):
    """{name: its arguments, or None for a value} of what a module defines itself: functions, values, and for each
    class its own methods and attributes (those set on self in a method count; a property is a value)."""
    out = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef):
            out[node.name] = signature(node)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            out.update(dict.fromkeys(stored(node)))
        elif isinstance(node, ast.ClassDef):
            out[node.name] = None
            for sub in node.body:
                if isinstance(sub, ast.FunctionDef):
                    out[f"{node.name}.{sub.name}"] = None if sub.decorator_list else signature(sub)
                elif isinstance(sub, (ast.Assign, ast.AnnAssign)):
                    out.update(dict.fromkeys(f"{node.name}.{n}" for n in stored(sub)))
            for sub in node.body:
                for t in ast.walk(sub) if isinstance(sub, ast.FunctionDef) else ():
                    if isinstance(t, ast.Attribute) and isinstance(t.ctx, ast.Store) and isinstance(t.value, ast.Name) and t.value.id == "self":
                        out.setdefault(f"{node.name}.{t.attr}")
    return out


def gaps(wanted, source):
    """What a backend's source lacks of the contract's: a list of sentences."""
    want, have, out = shape(wanted), shape(source), []
    for name, args in want.items():
        if name.split(".")[-1].startswith("_") and not name.endswith(".__init__"):
            continue
        if name not in have:
            out.append(f"{name} is missing")
        elif args is not None and have[name] is None:
            out.append(f"{name} is not a function")
        elif args is not None and have[name] != args:
            out.append(f"{name} takes {have[name]}, the contract says {args}")
    return out


def read(*path):
    with open(os.path.join(BACKENDS, *path)) as f:
        return f.read()


def names():
    return sorted(d for d in os.listdir(BACKENDS)
                  if os.path.isdir(os.path.join(BACKENDS, d)) and d not in ("contract", "__pycache__"))


class CheckTest(unittest.TestCase):
    def test_the_check_itself(self):
        wanted = ("X: int\nclass D:\n    jpeg: bytes\n    def run(self, verb, args): ...\n"
                  "    def settle(self, cancelled, start=0.12, *, most=1.0): ...\n    def send(self, method, *args): ...\ndef start(): ...\n")
        good = ("X = 1\nclass D:\n    def __init__(self):\n        self.jpeg = None\n    def run(self, verb, args):\n        pass\n"
                "    def settle(self, cancelled, start=1, *, most=2):\n        pass\n    def send(self, method, *args):\n        pass\ndef start():\n    pass\n")
        self.assertEqual(gaps(wanted, good), [])
        self.assertEqual(gaps(wanted, good.replace("verb, args", "verb")), ["D.run takes (self, verb), the contract says (self, verb, args)"])
        self.assertEqual(gaps(wanted, good.replace("def start", "def begin")), ["start is missing"])
        self.assertEqual(gaps(wanted, good.replace("self.jpeg", "self.png")), ["D.jpeg is missing"])
        self.assertEqual(gaps(wanted, good.replace("X = 1", "")), ["X is missing"])
        # what a looser check let through
        self.assertEqual(gaps(wanted, good.replace("method, *args", "method")), ["D.send takes (self, method), the contract says (self, method, *args)"])
        self.assertEqual(gaps(wanted, good.replace("start=1", "start")), ["D.settle takes (self, cancelled, start, *, most=), the contract says (self, cancelled, start=, *, most=)"])
        self.assertEqual(gaps(wanted, good.replace("*, most=2", "most=2")), ["D.settle takes (self, cancelled, start=, most=), the contract says (self, cancelled, start=, *, most=)"])
        nested = good.replace("    def run(self, verb, args):\n        pass\n", "    def other(self):\n        def run(self, verb, args):\n            pass\n")
        self.assertEqual(gaps(wanted, nested), ["D.run is missing"])
        self.assertEqual(gaps(wanted, good.replace("    def run(self, verb, args):\n        pass\n", "    run = None\n")), ["D.run is not a function"])
        self.assertEqual(gaps(wanted, good.replace("def start():\n    pass", "start = 1")), ["start is not a function"])

    def test_every_backend_has_every_name(self):
        for name in names():
            for part in PARTS:
                with self.subTest(backend=name, part=part):
                    self.assertEqual(gaps(read("contract", part + ".py"), read(name, part + ".py")), [])

    def test_the_contract_has_all_three_parts(self):
        for part in PARTS:
            self.assertTrue(shape(read("contract", part + ".py")), part)


class LoadTest(unittest.TestCase):
    def test_missing_backend_says_so(self):
        with self.assertRaisesRegex(backends.Missing, "does not run on nosuch yet"):
            backends.load("system", "nosuch")

    def test_the_setting_chooses(self):
        old = os.environ.get("PEREGRINE_BACKEND")
        os.environ["PEREGRINE_BACKEND"] = "nosuch"
        try:
            self.assertEqual(backends.name(), "nosuch")
        finally:
            os.environ.pop("PEREGRINE_BACKEND") if old is None else os.environ.update(PEREGRINE_BACKEND=old)

    def test_this_system_has_a_name(self):
        self.assertIn(backends.detect(), ("linux", "mac", "windows"))

    def test_loads_as_top_level_package(self):
        """The speech workers run as scripts inside peregrine/: the folder must not hide Python's own modules."""
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import backends, platform; platform.system(); "
                "print(backends.detect())")
        out = subprocess.run([sys.executable, "-c", code, os.path.join(ROOT, "peregrine")], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), backends.detect())

    def test_key_names(self):
        self.assertIn("ctrl", contract.KEY_NAMES)
        self.assertEqual(contract.ALIASES["cmd"], "meta")
        self.assertTrue(set(contract.ALIASES.values()) <= contract.KEY_NAMES)
        self.assertFalse(set(contract.ALIASES) & contract.KEY_NAMES)


class Suite:
    """What must hold for any backend. A subclass names one and says whether the desktop may be touched."""
    backend, live = None, False

    def part(self, part):
        return backends.load(part, self.backend)

    def test_shortcuts_cover_meanings(self):
        shortcuts = self.part("system").SHORTCUTS
        self.assertEqual(sorted(shortcuts), sorted(contract.MEANINGS))
        for meaning, keys in shortcuts.items():
            for key in keys.replace("++", "+plus").split("+"):
                self.assertIn(contract.ALIASES.get(key, key), contract.KEY_NAMES, f"{meaning}: {keys}")

    def test_facts_cover_keys(self):
        facts = self.part("system").FACTS
        self.assertEqual(sorted(facts), sorted(contract.FACT_KEYS))
        self.assertTrue(all(isinstance(v, str) and v for v in facts.values()))

    def test_the_desktop_knows_the_shortcuts(self):
        if not self.live:
            self.skipTest("needs the desktop: set PEREGRINE_LIVE=1")
        self.assertEqual(self.part("desktop").Desktop.shortcuts, self.part("system").SHORTCUTS)

    def test_secret_round_trip(self):
        if not self.live:
            self.skipTest("writes to the keyring: set PEREGRINE_LIVE=1")
        system = self.part("system")
        system.secret_set("peregrine-test", "abc")
        self.assertEqual(system.secret_get("peregrine-test"), "abc")
        system.secret_set("peregrine-test", "")
        self.assertIsNone(system.secret_get("peregrine-test"))

    def test_processes_shape(self):
        system = self.part("system")
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "peregrine-contract-test"])
        try:
            table = system.processes()
            self.assertIn(child.pid, table)
            parent, start, argv = table[child.pid]
            self.assertEqual(parent, os.getpid())
            self.assertTrue(isinstance(start, str) and start)
            self.assertEqual(argv[-1], "peregrine-contract-test")
            self.assertTrue(system.alive(child.pid))
        finally:
            child.kill()
            child.wait()
        self.assertFalse(system.alive(child.pid))

    def test_hold_states(self):
        system = self.part("system")
        child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read(); sys.exit(3)"], stdin=subprocess.PIPE)
        key = f"{child.pid} {system.processes()[child.pid][1]}"
        holds = system.Holds()
        self.assertTrue(holds.hold(key))
        self.assertEqual(holds.state(key), "running")
        child.stdin.close()
        child.wait()
        self.assertIn(holds.state(key), ("ended 3", "ended"))
        holds.let_go(key)
        self.assertFalse(system.Holds().hold(key))

    def test_log_of(self):
        system = self.part("system")
        with tempfile.NamedTemporaryFile(suffix=".log") as log:
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], stdout=log)
            try:
                self.assertEqual(os.path.realpath(system.log_of(child.pid)), os.path.realpath(log.name))
            finally:
                child.kill()
                child.wait()

    def test_microphone_shape(self):
        if not self.live:
            self.skipTest("asks the sound system: set PEREGRINE_LIVE=1")
        try:
            name, channels = self.part("audio").microphone()
        except backends.Missing as e:
            self.skipTest(str(e))
        self.assertTrue(isinstance(name, str) and channels >= 1)

    def test_every_key_name_has_a_code(self):
        names = sorted(contract.KEY_NAMES)
        codes = self.part("system").key_codes(names)
        self.assertEqual(len(codes), len(names))
        self.assertTrue(all(isinstance(c, int) for c in codes))
        with self.assertRaises(KeyError):
            self.part("system").key_codes(["no such key"])

    def test_speech_setup_shape(self):
        audio = self.part("audio")
        try:
            steps = audio.speech_packages()
        except backends.Missing as e:
            self.skipTest(str(e))
        self.assertTrue(all(isinstance(step[0], list) for step in steps))
        self.assertTrue(all(len(m) == 3 for m in audio.stt_models()))
        self.assertTrue(audio.stt_models() and audio.tts_providers())
        self.assertIsInstance(audio.worker_env(sys.executable), dict)


class LinkChecks:
    """The peregrine command's link to a running Peregrine. A subclass gives desk (the desktop part), desktop (one
    that is running, made with handlers that note what they get in heard) and wait(until)."""

    def test_link_carries_each_method(self):
        link = self.desk.Link()
        self.assertTrue(link.running())
        del self.heard[:]
        want = [(m, "text") if m in ("Ask", "Use", "Set") else (m,) for m in contract.LINK_METHODS]
        for method, *args in want:
            link.send(method, *args)
        self.wait(lambda: len(self.heard) >= len(want))
        self.assertEqual(self.heard, want)

    def test_status_reaches_follower(self):
        seen, gone = [], []
        send = lambda: threading.Timer(0.1, lambda: (self.desktop.status("thinking", "one"), self.desktop.status("idle", "two"))).start()
        follower = threading.Thread(target=self.desk.Link().follow, args=(lambda s, t: seen.append((s, t)) or s == "idle", lambda: gone.append(1), send))
        follower.start()
        self.wait(lambda: not follower.is_alive())
        self.assertFalse(follower.is_alive())
        self.assertEqual((seen, gone), ([("thinking", "one"), ("idle", "two")], []))

    def test_a_follower_stays_through_a_long_silence(self):
        """A request may think for many seconds before its next status."""
        seen, gone = [], []
        send = lambda: threading.Timer(0.7, lambda: self.desktop.status("idle", "at last")).start()
        follower = threading.Thread(target=self.desk.Link().follow, args=(lambda s, t: seen.append((s, t)) or s == "idle", lambda: gone.append(1), send))
        follower.start()
        self.wait(lambda: not follower.is_alive())
        self.assertEqual((seen, gone), ([("idle", "at last")], []))

    def test_errors_are_exceptions(self):
        self.assertTrue(self.desk.ERRORS)
        self.assertTrue(all(isinstance(e, type) and issubclass(e, BaseException) for e in self.desk.ERRORS))


class FakeSuite(Suite, LinkChecks, unittest.TestCase):
    """The fake keeps everything in memory, so nothing here needs a desktop."""
    backend, live = "fake", True

    def setUp(self):
        self.desk = self.part("desktop")
        self.desk.reset()
        self.addCleanup(self.desk.reset)
        if self._testMethodName in dir(LinkChecks):
            self.desktop, self.heard = self.desktop()

    def wait(self, until):
        end = time.monotonic() + 3
        while time.monotonic() < end and not until():
            time.sleep(0.01)

    def test_nothing_is_running_at_first(self):
        self.assertFalse(self.desk.Link().running())

    def desktop(self, **handlers):
        heard = []
        make = lambda name: lambda *args: heard.append((name, *args))
        return self.part("desktop").Desktop({**{m: make(m) for m in (*contract.LINK_METHODS, "takeover")}, **handlers}), heard

    def child(self, *more):
        """A stand-in for a running program, in the fake's table."""
        system = self.part("system")
        system.reset()
        self.addCleanup(system.reset)
        system.TABLE[4242] = (os.getpid(), "s1", [sys.executable, *more])
        return system

    def test_processes_shape(self):
        system = self.child("peregrine-contract-test")
        self.assertEqual(system.processes()[4242], (os.getpid(), "s1", [sys.executable, "peregrine-contract-test"]))
        self.assertTrue(system.alive(4242))
        self.assertFalse(system.alive(4243))

    def test_hold_states(self):
        system, holds = self.child(), self.part("system").Holds()
        self.assertTrue(holds.hold("4242 s1"))
        self.assertEqual(holds.state("4242 s1"), "running")
        del system.TABLE[4242]
        system.ENDED["4242 s1"] = "ended 3"
        self.assertEqual(holds.state("4242 s1"), "ended 3")
        holds.let_go("4242 s1")
        self.assertFalse(system.Holds().hold("4242 s1"))

    def test_a_hold_is_for_one_program_only(self):
        self.child()
        self.assertFalse(self.part("system").Holds().hold("4242 s2"))

    def test_log_of(self):
        system = self.child()
        system.LOGS[4242] = "/tmp/build.log"
        self.assertEqual((system.log_of(4242), system.log_of(1)), ("/tmp/build.log", ""))

    def test_send_when_none_running(self):
        module = self.part("desktop")
        with self.assertRaises(module.ERRORS):
            module.Link().send("Stop")

    def test_second_desktop_refused(self):
        self.desktop()
        with self.assertRaisesRegex(RuntimeError, "Peregrine is already running"):
            self.desktop()

    def test_follower_hears_when_it_quits(self):
        module = self.part("desktop")
        self.desktop()
        gone = []
        follower = threading.Thread(target=module.Link().follow, args=(lambda s, t: False, lambda: gone.append(1), lambda: None))
        follower.start()
        module.followed.wait(2)
        module.reset()
        follower.join(2)
        self.assertEqual(gone, [1])

    def test_a_desktop_without_handlers_claims_nothing(self):
        module = self.part("desktop")
        module.Desktop({})
        module.Desktop({})
        self.assertFalse(module.Link().running())


@unittest.skipUnless(os.path.isdir(os.path.join(BACKENDS, backends.detect())), f"Peregrine does not run on {backends.detect()} yet")
class RealSuite(Suite, unittest.TestCase):
    """This system's own backend. Its facts, shortcuts and program list are checked always; what touches the
    keyring, the sound system or the desktop only with PEREGRINE_LIVE=1."""
    backend, live = backends.detect(), bool(os.environ.get("PEREGRINE_LIVE"))


if __name__ == "__main__":
    unittest.main()
