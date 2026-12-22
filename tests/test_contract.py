"""Every backend must offer what peregrine/backends/contract says, under the same names and with the same arguments."""
import ast, os, subprocess, sys, tempfile, threading, unittest
from peregrine import backends
from peregrine.backends import contract

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKENDS = os.path.join(ROOT, "peregrine", "backends")
PARTS = ("desktop", "system", "audio")


def shape(source):
    """{name: argument names, or None for a value} of a module's functions, classes' methods and attributes, values."""
    out = {}
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = [a.arg for a in node.args.args]
        elif isinstance(node, ast.ClassDef):
            out[node.name] = None
            for sub in ast.walk(node):
                if isinstance(sub, ast.FunctionDef):
                    out.setdefault(f"{node.name}.{sub.name}", [a.arg for a in sub.args.args])
                elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name) and sub in node.body:
                    out[f"{node.name}.{sub.target.id}"] = None
                elif isinstance(sub, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                    for t in ast.walk(sub):
                        if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self" and isinstance(t.ctx, ast.Store):
                            out.setdefault(f"{node.name}.{t.attr}", None)
                        elif isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store) and sub in node.body:
                            out.setdefault(f"{node.name}.{t.id}", None)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for t in ast.walk(node):
                if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store):
                    out[t.id] = None
    return out


def gaps(wanted, source):
    """What a backend's source lacks of the contract's: a list of sentences."""
    want, have, out = shape(wanted), shape(source), []
    for name, args in want.items():
        if name.split(".")[-1].startswith("_") and not name.endswith(".__init__"):
            continue
        if name not in have:
            out.append(f"{name} is missing")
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
        wanted = "X: int\nclass D:\n    jpeg: bytes\n    def run(self, verb, args): ...\ndef start(): ...\n"
        good = "X = 1\nclass D:\n    def __init__(self):\n        self.jpeg = None\n    def run(self, verb, args):\n        pass\ndef start():\n    pass\n"
        self.assertEqual(gaps(wanted, good), [])
        self.assertEqual(gaps(wanted, good.replace("verb, args", "verb")), ["D.run takes ['self', 'verb'], the contract says ['self', 'verb', 'args']"])
        self.assertEqual(gaps(wanted, good.replace("def start", "def begin")), ["start is missing"])
        self.assertEqual(gaps(wanted, good.replace("self.jpeg", "self.png")), ["D.jpeg is missing"])
        self.assertEqual(gaps(wanted, good.replace("X = 1", "")), ["X is missing"])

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
        name, channels = self.part("audio").microphone()
        self.assertTrue(isinstance(name, str) and channels >= 1)

    def test_speech_setup_shape(self):
        audio = self.part("audio")
        self.assertTrue(all(isinstance(step[0], list) for step in audio.speech_packages()))
        self.assertTrue(all(len(m) == 3 for m in audio.stt_models()))
        self.assertTrue(audio.stt_models() and audio.tts_providers())
        self.assertIsInstance(audio.worker_env(sys.executable), dict)


class FakeSuite(Suite, unittest.TestCase):
    """The fake keeps everything in memory, so nothing here needs a desktop."""
    backend, live = "fake", True

    def setUp(self):
        self.part("desktop").reset()
        self.addCleanup(self.part("desktop").reset)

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

    def test_link_carries_each_method(self):
        link = self.part("desktop").Link()
        self.assertFalse(link.running())
        _, heard = self.desktop()
        self.assertTrue(link.running())
        for method in contract.LINK_METHODS:
            link.send(method, *(["text"] if method in ("Ask", "Use", "Set") else []))
        self.assertEqual(heard, [(m, "text") if m in ("Ask", "Use", "Set") else (m,) for m in contract.LINK_METHODS])

    def test_send_when_none_running(self):
        module = self.part("desktop")
        with self.assertRaises(module.ERRORS):
            module.Link().send("Stop")

    def test_second_desktop_refused(self):
        self.desktop()
        with self.assertRaisesRegex(RuntimeError, "Peregrine is already running"):
            self.desktop()

    def test_status_reaches_follower(self):
        module = self.part("desktop")
        desktop, _ = self.desktop()
        seen, gone = [], []
        follower = threading.Thread(target=module.Link().follow, args=(lambda s, t: seen.append((s, t)) or s == "idle", lambda: gone.append(1), lambda: None))
        follower.start()
        module.followed.wait(2)
        desktop.status("thinking", "one")
        desktop.status("idle", "two")
        follower.join(2)
        self.assertFalse(follower.is_alive())
        self.assertEqual((seen, gone), ([("thinking", "one"), ("idle", "two")], []))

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
        module.Desktop()
        module.Desktop()
        self.assertFalse(module.Link().running())


@unittest.skipUnless(os.path.isdir(os.path.join(BACKENDS, backends.detect())), f"Peregrine does not run on {backends.detect()} yet")
class RealSuite(Suite, unittest.TestCase):
    """This system's own backend. Its facts, shortcuts and program list are checked always; what touches the
    keyring, the sound system or the desktop only with PEREGRINE_LIVE=1."""
    backend, live = backends.detect(), bool(os.environ.get("PEREGRINE_LIVE"))


if __name__ == "__main__":
    unittest.main()
