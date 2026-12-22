"""The Mac backend, as far as it can be tried without touching the desktop."""
import json, os, socket, subprocess, sys, tempfile, threading, time, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")
from peregrine import backends
from peregrine.backends import contract
from peregrine.backends.mac import link
from tests.test_contract import LinkChecks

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


if __name__ == "__main__":
    unittest.main()
