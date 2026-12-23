"""The peregrine command, against a backend that keeps everything in memory."""
import contextlib, io, os, subprocess, sys, threading, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import app, backends, voice
from peregrine.backends import contract

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def command(*args, backend="fake"):
    """Run the command in a process of its own: (exit code, what it printed, what it complained of)."""
    out = subprocess.run([sys.executable, "-c", "from peregrine.app import main; main()", *args], cwd=ROOT,
                         capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, "PEREGRINE_BACKEND": backend})
    return out.returncode, out.stdout, out.stderr


class NoBackendTest(unittest.TestCase):
    def test_version_and_help_need_no_backend(self):
        code, out, _ = command("--version", backend="nosuch")
        self.assertEqual((code, out.startswith("peregrine ")), (0, True))
        code, out, _ = command("--help", backend="nosuch")
        self.assertEqual(code, 0)
        self.assertNotIn("[[", out)

    def test_anything_else_says_why_not(self):
        code, _, err = command("--quit", backend="nosuch")
        self.assertNotEqual(code, 0)
        self.assertEqual(err.strip(), "Peregrine does not run on nosuch yet")

    def test_help_is_in_the_backends_words(self):
        _, out, _ = command("--help")
        self.assertIn("like F12", out)
        self.assertIn("in the test keyring", out)


class SourceTest(unittest.TestCase):
    def test_shared_code_does_not_talk_to_one_desktop(self):
        for name in ("app", "gui", "agent", "actions", "planner", "schedule", "lessons", "keys", "watcher"):
            with open(os.path.join(ROOT, "peregrine", name + ".py")) as f:
                source = f.read()
            for word in ("gi.repository", "GLib", "Gio.", "sys.platform", "org.kde", "org.freedesktop"):
                self.assertNotIn(word, source, name)


    def test_the_shortcut_is_the_backends(self):
        for name in ("app", "gui"):
            with open(os.path.join(ROOT, "peregrine", name + ".py")) as f:
                self.assertNotIn("Meta+Space", f.read(), name)


class NoSpeechTest(unittest.TestCase):
    def tell(self, e):
        shown, quietly = [], []
        app.no_speech(e, lambda *a: shown.append(a), lambda *a: quietly.append(a))
        return shown, quietly

    def test_a_system_without_speech_is_no_error(self):
        """Told in the window only: a status would end the request that the terminal is following."""
        self.assertEqual(self.tell(backends.Missing("Speech does not work here yet")), ([], [("idle", "Speech does not work here yet")]))

    def test_a_failed_setup_says_what_to_do(self):
        self.assertEqual(self.tell(RuntimeError("Setting up speech failed: x")),
                         ([("error", "Setting up speech failed: x. Then start Peregrine again, or run: peregrine --setup")], []))


class ReportTest(unittest.TestCase):
    def test_no_listening_for_an_answer_without_speech(self):
        """It would put "speech does not work" in the place of the report."""
        with open(os.path.join(ROOT, "peregrine", "app.py")) as f:
            tick = f.read().split("    def tick():")[1].split("timer = ")[0]
        self.assertRegex(tick, r'elif st\["speech"\] and not st\["paused"\]:.*\n\s+run\(listen\)\(True, True\)')


class WakeTest(unittest.TestCase):
    def test_asleep_its_name_is_enough(self):
        for text, rest in (("Hey Peregrine.", ""), ("Peregrine", ""), ("Hey, Peregrine, open Slack.", "open Slack."), ("HeyPeregrine.", ""),
                           ("Perry, what time is it?", "what time is it?")):
            self.assertEqual(voice.woken(text), rest, text)
        for text in ("The peregrine is a falcon.", "They said hey.", ""):
            self.assertIsNone(voice.woken(text), text)

    def test_resting_it_must_be_greeted(self):
        """The user asked it to stop listening: a mention of the name is not a call."""
        for text, rest in (("Hey Peregrine.", ""), ("Okay, Peregrine, open Slack.", "open Slack."), ("HeyPeregrine", ""), ("Hello Peregrin!", "")):
            self.assertEqual(voice.woken(text, resting=True), rest, text)
        for text in ("Peregrine is resting now.", "Perry called.", "I said hey Peregrine and nothing happened.", "Hey, are you there?"):
            self.assertIsNone(voice.woken(text, resting=True), text)

    def test_the_name_run_together_with_a_command(self):
        self.assertEqual(voice.switch("HeyPeregrine, start listening."), "resume")
        self.assertEqual(voice.switch("Hey Peregrine, stop listening."), "pause")

    def test_the_setting_decides_and_no_local_model_is_asked(self):
        with open(os.path.join(ROOT, "peregrine", "app.py")) as f:
            heard = f.read().split("    def on_speech(e):")[1].split("    desk.start()")[0]
        self.assertIn('woken(text, st["paused"]) if kind == "final" and conf["wake"] else None', heard)
        self.assertLess(heard.index("woken(text"), heard.index("run(called)(text)"))


class EarlyTest(unittest.TestCase):
    def test_a_request_that_comes_while_it_starts_waits_for_it(self):
        ready, got = threading.Event(), []
        ask = app.when(ready, got.append)
        t = threading.Thread(target=ask, args=("open Safari",))
        t.start()
        t.join(0.1)
        self.assertEqual((got, t.is_alive()), ([], True))
        ready.set()
        t.join(2)
        self.assertEqual(got, ["open Safari"])

    def test_every_handler_waits(self):
        with open(os.path.join(ROOT, "peregrine", "app.py")) as f:
            made = f.read().split("desktop = desk.Desktop({")[1].split("})")[0]
        for name in ("Ask", "Toggle", "Use", "Set", "Stop", "ClearHistory", "takeover"):
            self.assertRegex(made, f'"{name}": later\\(')


class StartTest(unittest.TestCase):
    def test_the_backend_makes_the_application_before_qt_is_loaded(self):
        """Linux must set a variable before PySide6 is imported: so the backend goes first, and imports it itself."""
        with open(os.path.join(ROOT, "peregrine", "app.py")) as f:
            serve = f.read().split("\ndef serve(a):")[1]
        self.assertLess(serve.index("desk.application()"), serve.index("PySide6"))
        self.assertNotIn("PySide6", "".join(line for line in open(os.path.join(ROOT, "peregrine", "app.py")) if not line.startswith(" ")))


class TerminalTest(unittest.TestCase):
    def setUp(self):
        self.fake = backends.load("desktop", "fake")
        self.fake.reset()
        self.addCleanup(self.fake.reset)
        self.heard = []

    def start(self, **handlers):
        make = lambda name: lambda *args: self.heard.append((name, *args))
        return self.fake.Desktop({**{m: make(m) for m in (*contract.LINK_METHODS, "takeover")}, **handlers})

    def main(self, *args):
        out, code = io.StringIO(), 0
        old = sys.argv
        sys.argv = ["peregrine", *args]
        try:
            with contextlib.redirect_stdout(out):
                app.main()
        except SystemExit as e:
            code = e.code
        finally:
            sys.argv = old
        return code, out.getvalue()

    def test_quit_when_not_running(self):
        self.assertEqual(self.main("--quit"), (0, "Peregrine is not running\n"))

    def test_stop_and_quit_reach_it(self):
        self.start()
        self.main("--stop")
        self.main("--quit")
        self.assertEqual(self.heard, [("Stop",), ("Quit",)])

    def test_listen_toggles(self):
        self.start()
        self.main("--listen")
        self.assertEqual(self.heard, [("Toggle",)])

    def test_a_setting_goes_to_the_running_one(self):
        self.start()
        code, out = self.main("--set", "voice=off")
        self.assertEqual((self.heard, out), ([("Set", "voice=off")], "voice is now off\n"))

    def test_a_request_is_followed_to_its_end(self):
        def ask(text):
            self.heard.append(("Ask", text))
            threading.Timer(0.05, lambda: (desktop.status("thinking", "Looking"), desktop.status("idle", ""))).start()
        desktop = self.start(Ask=ask)
        code, out = self.main("open the garden notes")
        self.assertEqual((code, self.heard), (0, [("Ask", "open the garden notes")]))
        self.assertIn("… Looking", out)

    def test_a_failed_request_exits_with_1(self):
        def ask(text):
            threading.Timer(0.05, lambda: (desktop.status("error", "No"), desktop.status("idle", ""))).start()
        desktop = self.start(Ask=ask)
        code, out = self.main("do the impossible")
        self.assertEqual(code, 1)
        self.assertIn("error: No", out)

    def test_it_says_so_if_peregrine_quits_meanwhile(self):
        desktop = self.start(Ask=lambda text: threading.Timer(0.05, self.fake.reset).start())
        code, out = self.main("anything")
        self.assertEqual((code, out), (1, "Peregrine quit\n"))

    def test_an_empty_request_is_refused(self):
        self.start()
        code, _ = self.main("  ")
        self.assertEqual(code, "the request is empty")


if __name__ == "__main__":
    unittest.main()
