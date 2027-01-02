"""The Mac backend, as far as it can be tried without touching the desktop."""
import json, os, socket, subprocess, sys, tempfile, threading, time, types, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")
from unittest import mock
from peregrine import actions, backends, lessons, planner, schedule, sight
from peregrine.backends import contract
from peregrine.backends.mac import audio, coreaudio, desktop, keys, link, system
from tests.test_contract import LinkChecks
try:
    import Quartz
    from peregrine.backends.mac import apps, screen, windows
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

    def test_one_that_says_nothing_is_hung_up_on(self):
        self.addCleanup(setattr, link, "PATIENCE", link.PATIENCE)
        link.PATIENCE = 0.1
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(2)
            s.connect(self.path)
            self.assertIn(b"error", s.recv(200))
            self.assertEqual(s.recv(200), b"")

    def test_a_crash_in_the_middle_of_a_line_is_a_quit(self):
        self.desktop.close()
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with socket.socket(socket.AF_UNIX) as s:
            s.bind(self.path)
            s.listen()
            def serve():
                c, _ = s.accept()
                c.recv(100)
                c.sendall(b'{"ok": true}\n{"status": ["thin')
                c.close()
            threading.Thread(target=serve, daemon=True).start()
            gone, seen = [], []
            self.Link().follow(lambda *a: seen.append(a), lambda: gone.append(1), lambda: None)
        self.assertEqual((gone, seen), ([1], []))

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


class CoreAudioTest(unittest.TestCase):
    """Devices 7 (a microphone, the default), 8 (speakers) and 9 (a headset); programs 50 and 51, of which 51 records."""
    def setUp(self):
        self.answers = {(1, "dIn "): [7], (1, "dev#"): [7, 8, 9], (7, "stm#"): [70], (8, "stm#"): [], (9, "stm#"): [90],
                        (7, "slay"): [1, 0, 1, 0, 0, 0], (9, "slay"): [2, 0, 2, 0, 0, 0, 1, 0, 0, 0], (1, "dOut"): [8],
                        (7, "lnam"): "Desk Mic", (8, "lnam"): "Speakers", (9, "lnam"): "Headset",
                        (1, "prs#"): [50, 51], (50, "ppid"): [500], (50, "piri"): [0], (51, "ppid"): [510], (51, "piri"): [1]}
        self.addCleanup(setattr, coreaudio, "get", coreaudio.get)
        coreaudio.get = lambda thing, what: self.answers.get((thing, what))
        self.addCleanup(os.environ.pop, "PEREGRINE_MIC", None)
        os.environ.pop("PEREGRINE_MIC", None)

    def test_the_microphone(self):
        self.assertEqual(audio.microphone(), ("Desk Mic", 1))
        os.environ["PEREGRINE_MIC"] = "Headset"
        self.assertEqual(audio.microphone(), ("Headset", 3))        # the worker listens to the live one
        os.environ["PEREGRINE_MIC"] = "Gone"
        self.assertEqual(audio.microphone(), ("Gone", 1))

    def test_no_microphone_at_all(self):
        for none in ([0], [], None):
            self.answers[1, "dIn "] = none
            with self.assertRaises(ValueError):         # the worker waits and tries again
                audio.microphone()

    def test_every_microphone_is_between_tabs(self):
        names = audio.microphones()
        self.assertIn("\tDesk Mic\t", names)
        self.assertIn("\tHeadset\t", names)
        self.assertNotIn("Speakers", names)

    def test_following_the_default(self):
        self.addCleanup(setattr, audio, "LOOK", audio.LOOK)
        audio.LOOK = 0.01
        calls = []
        threading.Thread(target=audio.follow, args=(lambda: calls.append(1),), daemon=True).start()
        def settled(n):
            end = time.monotonic() + 2
            while len(calls) < n and time.monotonic() < end:
                time.sleep(0.005)
            time.sleep(0.05)
            self.assertEqual(len(calls), n)
        settled(0)
        self.answers[1, "dIn "] = [9]                   # the headset was connected
        settled(1)
        self.answers[1, "dev#"] = [8, 9]                # the other one was unplugged
        settled(2)

    def test_in_a_call(self):
        d = desktop.Desktop.__new__(desktop.Desktop)
        self.assertTrue(d.engaged(None))
        self.assertFalse(d.engaged(510))                # our own ears
        self.answers[51, "ppid"] = [os.getpid()]
        self.assertFalse(d.engaged(None))
        self.answers[1, "prs#"] = None                  # an older macOS
        self.assertFalse(d.engaged(None))


class Sound:
    """In place of sounddevice. The test says when the system hands over or fetches sound."""
    class CallbackStop(Exception):
        pass

    class CallbackAbort(Exception):
        pass

    class PortAudioError(Exception):
        pass

    def __init__(self):
        self.streams, self.looked, self.fails = [], 0, None
        outer = self

        class Stream:
            def __init__(self, **options):
                if outer.fails:
                    raise outer.PortAudioError(outer.fails)
                self.options, self.callback, self.closed = options, options["callback"], False
                self.finished = options.get("finished_callback")
                outer.streams.append(self)

            def start(self):
                pass

            def abort(self):
                pass

            def close(self):
                self.closed = True

            def fetch(self, size):
                """As the system does, on a thread of its own."""
                out = bytearray(b"x" * size)
                try:
                    self.callback(memoryview(out), size // 2, None, None)
                except (outer.CallbackStop, outer.CallbackAbort) as e:
                    self.finished()
                    return bytes(out), type(e).__name__
                return bytes(out), None
        self.RawInputStream = self.RawOutputStream = Stream

    def query_devices(self):
        return [{"name": "Speakers", "max_input_channels": 0}, {"name": "Desk Mic", "max_input_channels": 1}]

    def _terminate(self):
        self.looked += 1

    def _initialize(self):
        pass


class Speaker:
    """In place of the system's queue of sound. The test says when a piece has been taken and when the last is heard."""
    all, fails = [], None

    def __init__(self, rate, size, back):
        if self.fails:
            raise OSError(self.fails)
        self.size, self.back, self.pieces, self.heard, self.did, self.on = size, back, [], b"", [], True
        self.all.append(self)

    def put(self, sound):
        assert len(sound) <= self.size and "close" not in self.did
        self.pieces.append(bytes(sound))

    def take(self, n=1):
        for _ in range(n):
            self.heard += self.pieces[0]
            self.back(len(self.pieces.pop(0)))

    def finish(self):
        self.did.append("finish")

    def running(self):
        return self.on

    def close(self):
        self.did.append("close")


class SoundTest(unittest.TestCase):
    def setUp(self):
        Speaker.all, Speaker.fails, self.real = [], None, getattr(coreaudio, "Queue", None)
        self.sd = Sound()
        self.addCleanup(sys.modules.pop, "sounddevice", None)
        sys.modules["sounddevice"] = self.sd
        audio.streams.clear()
        self.audible = True
        for name, value in (("permission", lambda: 3), ("audible", lambda: self.audible), ("Queue", Speaker), ("STUCK", 0.3), ("LOOK", 0.02)):
            where = audio if name.isupper() else coreaudio
            self.addCleanup(setattr, where, name, getattr(where, name, None))
            setattr(where, name, value)

    def later(self, f, *args):
        """Run f on another thread: (the thread, what it returned or raised)."""
        out = []
        def go():
            try:
                out.append(f(*args))
            except Exception as e:
                out.append(e)
        t = threading.Thread(target=go, daemon=True)
        t.start()
        return t, out

    def test_what_is_recorded_arrives_whole(self):
        rec = audio.record("Desk Mic", 1, 16000)
        stream = self.sd.streams[0]
        self.assertEqual((stream.options["device"], stream.options["samplerate"], stream.options["channels"], stream.options["dtype"]),
                         (1, 16000, 1, "int16"))
        t, out = self.later(rec.stdout.read, 6)
        for piece in (b"abcd", b"efgh"):
            stream.callback(memoryview(piece), 2, None, None)
        t.join(2)
        self.assertEqual(out, [b"abcdef"])
        stream.callback(memoryview(b"ij"), 1, None, None)
        self.assertEqual(rec.stdout.read(4), b"ghij")
        rec.kill()
        rec.wait()
        self.assertTrue(stream.closed)

    def test_ending_a_recording_that_waits(self):
        rec = audio.record("Desk Mic", 1, 16000)
        t, out = self.later(rec.stdout.read, 100)
        rec.kill()
        t.join(0.2)
        self.assertEqual(out, [b""])
        rec.kill()
        rec.wait()

    def test_a_microphone_that_falls_silent_for_good_ends(self):
        """An unplugged one may just stop sending."""
        t, out = self.later(audio.record("Desk Mic", 1, 16000).stdout.read, 100)
        t.join(2)
        self.assertEqual(out, [b""])

    def test_a_microphone_without_sound_while_the_mac_sleeps_is_not_gone(self):
        """A sleeping Mac wakes for a few seconds now and then, with its sound switched off."""
        self.audible = False
        t, out = self.later(audio.record("Desk Mic", 1, 16000).stdout.read, 2)
        t.join(0.6)
        self.assertEqual(out, [])
        self.audible = True
        self.sd.streams[0].callback(memoryview(b"ab"), 1, None, None)
        t.join(2)
        self.assertEqual(out, [b"ab"])

    def test_the_microphone_is_not_allowed(self):
        for refused in (1, 2):
            coreaudio.permission = lambda: refused
            with self.assertRaisesRegex(RuntimeError, "Privacy & Security, Microphone"):
                audio.record("Desk Mic", 1, 16000)
        self.assertEqual(self.sd.streams, [])
        coreaudio.permission = lambda: 0                # not asked yet: opening it makes macOS ask
        audio.record("Desk Mic", 1, 16000)

    def test_the_question_about_the_microphone_is_answered(self):
        """An open stream would go on giving silence after a no."""
        for answer in (2, 3):
            coreaudio.permission = lambda: 0
            rec = audio.record("Desk Mic", 1, 16000)
            t, out = self.later(rec.stdout.read, 4)
            self.sd.streams[-1].callback(memoryview(b"abcd"), 2, None, None)
            t.join(2)
            self.assertEqual(out, [b"abcd"])            # not answered yet
            coreaudio.permission = lambda: answer
            time.sleep(0.03)
            self.sd.streams[-1].callback(memoryview(b"abcd"), 2, None, None)
            self.assertEqual(rec.stdout.read(4), b"", answer)
            rec.wait()
        audio.record("Desk Mic", 1, 16000)              # and now it is not looked at again

    def test_a_device_that_takes_long_to_open_is_not_gone(self):
        self.sd.RawInputStream.start = lambda stream: time.sleep(0.4)
        rec = audio.record("Desk Mic", 1, 16000)
        t, out = self.later(rec.stdout.read, 2)
        time.sleep(0.02)
        self.sd.streams[0].callback(memoryview(b"ab"), 1, None, None)
        t.join(2)
        self.assertEqual(out, [b"ab"])

    def test_a_device_that_does_not_start_is_closed(self):
        def start(stream):
            raise self.sd.PortAudioError("busy")
        self.sd.RawInputStream.start = start
        with self.assertRaises(RuntimeError):
            audio.record("Desk Mic", 1, 16000)
        self.assertTrue(self.sd.streams[0].closed)
        self.assertFalse(audio.streams)

    def test_a_microphone_that_does_not_open(self):
        with self.assertRaisesRegex(RuntimeError, "Gone Mic"):
            audio.record("Gone Mic", 1, 16000)
        self.sd.fails = "busy"
        with self.assertRaisesRegex(RuntimeError, "busy"):
            audio.record("Desk Mic", 1, 16000)

    def test_playing_a_sentence(self):
        """1000 a second, two bytes each. The system gets all of it at once: Python may be held up while it plays."""
        p = audio.play(1000)
        speaker, sound = Speaker.all[0], bytes(range(250)) * 4
        t, out = self.later(p.stdin.write, sound)
        t.join(0.05)
        self.assertEqual((b"".join(speaker.pieces), len(speaker.pieces)), (sound, 5))
        speaker.take(3)
        t.join(0.05)
        self.assertTrue(t.is_alive())                   # 400 to go, and only 200 may be ahead
        speaker.take()
        t.join(2)
        self.assertEqual(out, [None])
        p.stdin.flush()
        p.stdin.close()
        t, out = self.later(p.wait)
        t.join(0.05)
        self.assertEqual(speaker.did, [])               # told to finish before the last piece is taken, it might drop that
        speaker.take()
        t.join(0.05)
        self.assertEqual((t.is_alive(), speaker.did), (True, ["finish"]))       # taken, and not yet heard
        speaker.on = False
        t.join(2)
        self.assertEqual((t.is_alive(), speaker.heard, speaker.did), (False, sound, ["finish", "close"]))

    def test_stopping_in_the_middle(self):
        p, other = audio.play(1000), audio.play(1000)
        t, out = self.later(p.stdin.write, bytes(9000))
        time.sleep(0.02)
        p.kill()
        self.assertEqual(Speaker.all[0].did, ["close"])
        t.join(0.2)
        self.assertIsInstance(out[0], BrokenPipeError)
        start = time.monotonic()
        p.wait()
        p.wait()
        self.assertLess(time.monotonic() - start, 0.05)
        self.assertEqual(Speaker.all[0].did, ["close"])         # once, and at once
        with self.assertRaises(BrokenPipeError):
            p.stdin.write(b"ab")
        other.stdin.write(b"ab")
        self.assertEqual(Speaker.all[1].pieces, [b"ab"])

    def test_stopping_while_the_end_is_heard(self):
        p = audio.play(1000)
        p.stdin.write(b"ab")
        p.stdin.close()
        Speaker.all[0].take()
        t, out = self.later(p.wait)
        t.join(0.05)
        self.assertTrue(t.is_alive())
        p.kill()
        t.join(0.05)
        self.assertEqual((t.is_alive(), Speaker.all[0].did), (False, ["finish", "close"]))

    def test_a_player_that_waits_for_sound_is_not_stuck(self):
        p = audio.play(1000)
        time.sleep(0.4)
        p.stdin.write(b"ab")
        p.stdin.write(b"cd")
        self.assertEqual(Speaker.all[0].pieces, [b"ab", b"cd"])

    def test_a_speaker_that_fails_in_the_middle(self):
        p = audio.play(1000)
        Speaker.all[0].put = lambda sound: (_ for _ in ()).throw(OSError("gone"))
        with self.assertRaises(BrokenPipeError):        # what every user of a player expects
            p.stdin.write(b"ab")
        p.wait()
        self.assertEqual(Speaker.all[0].did, ["close"])

    def test_a_speaker_that_goes_away_holds_nothing_up(self):
        p = audio.play(1000)
        t, out = self.later(p.stdin.write, bytes(9000))
        t.join(2)
        self.assertIsInstance(out[0], BrokenPipeError)
        t, out = self.later(p.wait)
        t.join(2)
        self.assertFalse(t.is_alive())

    def test_no_speaker_is_silence_and_not_a_crash(self):
        Speaker.fails = "no device"
        p = audio.play(1000)
        with self.assertRaises(BrokenPipeError):
            p.stdin.write(b"ab")
        p.kill()
        p.wait()

    def test_new_devices_are_looked_for_when_nothing_is_open(self):
        first = audio.record("Desk Mic", 1, 16000)
        self.assertEqual(self.sd.looked, 1)
        second = audio.record("Desk Mic", 1, 16000)     # looking again would end the first
        self.assertEqual(self.sd.looked, 1)
        for rec in (first, second):
            rec.kill()
            rec.wait()
        audio.record("Desk Mic", 1, 16000)
        self.assertEqual(self.sd.looked, 2)

    @unittest.skipUnless(sys.platform == "darwin" and os.environ.get("PEREGRINE_LIVE"), "plays silence on this Mac's speaker")
    def test_the_real_speaker(self):
        coreaudio.Queue, audio.STUCK = self.real, 3
        start, p = time.monotonic(), audio.play(24000)
        p.stdin.write(bytes(48000))
        p.stdin.close()
        p.wait()
        self.assertTrue(1 <= time.monotonic() - start < 1.6, time.monotonic() - start)
        p = audio.play(24000)
        t, out = self.later(p.stdin.write, bytes(480000))
        time.sleep(0.3)
        start = time.monotonic()
        p.kill()
        p.wait()
        self.assertLess(time.monotonic() - start, 0.2)



class SpeechSetupTest(unittest.TestCase):
    @mock.patch.object(audio.platform, "machine", return_value="arm64")
    def test_what_is_installed(self, _):
        steps = audio.speech_packages()
        self.assertEqual([words[:3] for words, _ in steps], [["install", "--python", "{python}"]] * 2)
        packages = [w for words, _ in steps for w in words[3:]]
        self.assertTrue(all("==" in p for p in packages), packages)
        self.assertEqual(packages, ["faster-whisper==1.2.1", "kokoro-onnx==0.6.1", "onnxruntime==1.32.0", "sounddevice==0.5.6",
                                    "mlx-whisper==0.4.3", "mlx==0.33.0"])      # those it was tried with
        self.assertEqual([text.split(":")[0] for _, text in steps], ["Setting up speech (2 of 4)", "Setting up speech (3 of 4)"])

    def test_an_intel_mac(self):
        """It has no Metal library for speech, and newer versions of ONNX Runtime do not run there."""
        with mock.patch.object(audio.platform, "machine", return_value="x86_64"), mock.patch.dict(os.environ):
            os.environ.pop("PEREGRINE_STT", None)
            (words, text), = audio.speech_packages()
            self.assertEqual(words[3:], ["faster-whisper==1.2.1", "kokoro-onnx==0.6.1", "onnxruntime==1.23.2", "sounddevice==0.5.6"])
            self.assertTrue(text.startswith("Setting up speech (2 of 4)"))
            self.assertEqual(audio.stt_models(), [("Systran/faster-whisper-small.en", "cpu", "int8")])
            os.environ["PEREGRINE_STT"] = "other"
            self.assertEqual(audio.stt_models()[0], ("other", "cpu", "int8"))

    @mock.patch.object(audio.platform, "machine", return_value="arm64")
    def test_the_models(self, _):
        self.addCleanup(os.environ.pop, "PEREGRINE_STT", None)
        os.environ.pop("PEREGRINE_STT", None)
        self.assertEqual(audio.stt_models(), [("mlx-community/whisper-large-v3-turbo", "metal", "float16"),
                                              ("Systran/faster-whisper-small.en", "cpu", "int8")])
        os.environ["PEREGRINE_STT"] = "other"
        self.assertEqual(audio.stt_models()[0], ("other", "metal", "float16"))
        self.assertEqual((audio.tts_providers(), audio.worker_env("python")), (["CPUExecutionProvider"], {}))


    def test_recognition_on_the_graphics_processor(self):
        """As in the package: mlx_whisper.transcribe is a module, but the package has a function of that name in its place."""
        package, module, mlx, core = (types.ModuleType(n) for n in ("mlx_whisper", "mlx_whisper.transcribe", "mlx", "mlx.core"))
        loaded, asked = [], []

        class ModelHolder:
            @staticmethod
            def get_model(name, kind):
                loaded.append((name, kind))

        def transcribe(sound, **options):
            asked.append((sound, options))
            return {"segments": [{"text": " Hello.", "no_speech_prob": 0.2, "avg_logprob": -0.3, "start": 0}]}
        module.ModelHolder, module.transcribe, package.transcribe, package.__path__ = ModelHolder, transcribe, transcribe, []
        mlx.core, mlx.__path__, core.float16 = core, [], "half"
        limits = []
        core.set_cache_limit = limits.append
        for m in (package, module, mlx, core):
            self.addCleanup(sys.modules.pop, m.__name__, None)
            sys.modules[m.__name__] = m
        hear = audio.stt_load("big", "metal", "float16")
        self.assertEqual(limits, [256 << 20])           # else it grows by the sentence
        self.assertEqual(loaded, [("big", "half")])     # already, so that a failure leads to the next model
        self.assertEqual(hear("sound"), [(" Hello.", 0.2, -0.3)])
        self.assertEqual(asked, [("sound", {"path_or_hf_repo": "big", "language": "en", "temperature": 0.0, "without_timestamps": True,
                                            "condition_on_previous_text": False, "verbose": None})])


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
        for key in ("é", "a\nb", "tab\t", "x" * 1001):       # security cuts off a long line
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

    def test_every_key_is_the_one_macos_has_there(self):
        def letter(name):
            e = Quartz.CGEventCreateKeyboardEvent(None, keys.NAMED[name], True)
            Quartz.CGEventSetFlags(e, 0)
            return Quartz.CGEventKeyboardGetUnicodeString(e, 10, None, None)[1]
        if [letter(n) for n in "aqzy"] != list("aqzy"):
            self.skipTest("another keyboard layout")
        single = [n for n in contract.KEY_NAMES if len(n) == 1]
        self.assertEqual({n: letter(n) for n in single}, {n: n for n in single})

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


class Eye:
    """A stand-in for a ScreenCaptureKit stream: the test sends the pictures."""
    made = []

    def __init__(self, size, on_picture, on_end):
        self.size, self.picture, self.end, self.open = size, on_picture, on_end, True
        Eye.made.append(self)
        if Eye.first:
            on_picture(Eye.first, 10 ** 6)

    def stop(self):
        self.open = False


@unittest.skipUnless(Quartz, "needs PyObjC")
class ScreenTest(unittest.TestCase):
    def setUp(self):
        Eye.made, Eye.first = [], self.image(1536, 992)
        self.shown, self.allowed = [], {"screen": True, "input": True}
        for name, new in (("Stream", Eye), ("allowed", lambda what: self.allowed[what]), ("show_settings", self.shown.append),
                          ("display", lambda: ((0, 0), (2056, 1329), (4112, 2658)))):
            self.addCleanup(setattr, screen, name, getattr(screen, name))
            setattr(screen, name, new)
        self.screen = screen.Screen()
        self.addCleanup(self.screen.close)

    @staticmethod
    def image(w, h, color=(1, 0, 0)):
        return Quartz.CIImage.imageWithColor_(Quartz.CIColor.colorWithRed_green_blue_(*color)).imageByCroppingToRect_(((0, 0), (w, h)))

    def size(self, jpeg):
        image = Quartz.CIImage.imageWithData_(jpeg)
        return image.extent().size.width, image.extent().size.height

    def test_the_size_of_the_pictures(self):
        for size, want in (((2056, 1329), (1536, 992)), ((1920, 1080), (1536, 864)), ((1080, 1920), (864, 1536)), ((1280, 800), (1280, 800))):
            self.assertEqual(screen.fit(size), want)

    def test_a_stream_gone_quiet_is_started_anew(self):
        """A display that slept may leave a stream that never says so, with an old picture."""
        self.screen.open()
        self.screen.heard -= screen.QUIET + 1
        self.screen.open()
        self.assertEqual([e.open for e in Eye.made], [False, True])
        self.screen.heard -= screen.QUIET - 1
        self.screen.open()
        self.assertEqual(len(Eye.made), 2)

    def test_a_stream_that_could_not_start_sends_nothing_any_more(self):
        def late(size, on_picture, on_end):
            Eye(size, lambda *a: None, on_end).picture = on_picture
            raise RuntimeError("macOS did not answer")
        screen.Stream = late
        with self.assertRaisesRegex(RuntimeError, "did not answer"):
            self.screen.open()
        Eye.made[0].picture(self.image(8, 8), 10 ** 6)
        self.assertEqual((self.screen.jpeg, self.screen.connected), (None, False))

    def test_quitting_does_not_wait_for_a_permission(self):
        waiting, go = threading.Event(), threading.Event()
        def slow(*args):
            waiting.set()
            go.wait(5)
            return Eye(*args)
        screen.Stream, failed = slow, []
        def opening():
            try:
                self.screen.open()
            except RuntimeError as e:
                failed.append(e)
        t = threading.Thread(target=opening)
        t.start()
        waiting.wait(2)
        start = time.monotonic()
        self.screen.close()
        self.assertLess(time.monotonic() - start, 1)
        go.set()
        t.join(2)
        self.assertEqual((len(failed), self.screen.connected, Eye.made[0].open), (1, False, False))

    def test_a_recording_when_the_screen_has_gone(self):
        self.screen.open()
        Eye.first = None
        Eye.made[0].end("asleep")
        with self.assertRaisesRegex(RuntimeError, "no longer shared"):
            self.screen.watch(0.1, None, lambda: False)
        self.assertFalse(any(e.open for e in Eye.made[1:]))

    def test_opening(self):
        self.assertFalse(self.screen.connected)
        self.screen.open()
        self.assertTrue(self.screen.connected)
        self.assertEqual(self.size(self.screen.jpeg), (1536, 992))
        self.assertIsInstance(self.screen.jpeg, bytes)
        self.assertEqual(self.screen.place(), {"origin": (0, 0), "size": (2056, 1329), "frame": (1536, 992),
                                               "stream": ((0, 0), (2056, 1329))})
        self.screen.open()
        self.assertEqual(len(Eye.made), 1)          # nothing if already done
        self.screen.close()
        self.assertEqual((self.screen.connected, Eye.made[0].open), (False, False))

    def test_a_permission_that_is_missing(self):
        for what, words in (("screen", "Screen & System Audio Recording"), ("input", "Accessibility")):
            self.allowed.update(screen=True, input=True)
            self.allowed[what] = False
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeError, words):
                    self.screen.open()
        self.assertEqual(self.shown, ["screen", "input"])   # the settings open once each
        self.assertEqual(Eye.made, [])

    def test_all_permissions_that_are_missing_are_asked_for_at_once(self):
        self.allowed.update(screen=False, input=False)
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, "Screen & System Audio Recording"):
                self.screen.open()
        self.assertEqual(self.shown, ["screen", "input"])

    def test_no_picture(self):
        Eye.first, screen.FIRST = None, 0.1
        self.addCleanup(setattr, screen, "FIRST", 5)
        with self.assertRaisesRegex(RuntimeError, "no picture arrived"):
            self.screen.open()
        self.assertEqual((self.screen.connected, Eye.made[0].open), (False, False))

    def test_a_stream_that_ends_by_itself(self):
        self.screen.open()
        Eye.made[0].end("the display went to sleep")
        self.assertFalse(self.screen.connected)
        self.assertIsNone(self.screen.jpeg)         # nothing may be done by an old picture
        self.screen.open()
        self.assertEqual((self.screen.connected, len(Eye.made)), (True, 2))
        Eye.made[0].end("late news of the old one")
        Eye.made[0].picture(self.image(8, 8), 10 ** 6)
        self.assertTrue(self.screen.connected)
        self.assertEqual(self.size(self.screen.jpeg), (1536, 992))

    def test_a_blinking_cursor_is_no_change(self):
        self.screen.open()
        before = self.screen.frame_at
        time.sleep(0.02)
        Eye.made[0].picture(self.image(1536, 992, (0, 1, 0)), 134)
        self.assertEqual(self.screen.frame_at, before)
        Eye.made[0].picture(self.image(1536, 992, (0, 0, 1)), 5000)
        self.assertGreater(self.screen.frame_at, before)

    def test_settling(self):
        self.screen.open()
        start = time.monotonic()
        self.screen.settle(lambda: False)
        self.assertLess(time.monotonic() - start, 0.4)
        stop = threading.Event()
        def change():
            while not stop.wait(0.02):
                self.screen.frame_at = time.monotonic()
        threading.Thread(target=change, daemon=True).start()
        start = time.monotonic()
        self.screen.settle(lambda: False)
        stop.set()
        self.assertTrue(0.9 < time.monotonic() - start < 1.3)

    def test_a_recording(self):
        self.screen.open()
        Eye.first = self.image(4112, 2658)
        clip = self.screen.watch(0.5, None, lambda: False)
        self.assertEqual(Eye.made[1].size, (4112, 2658))    # at full size, only meanwhile
        self.assertFalse(Eye.made[1].open)
        self.assertTrue(self.screen.connected)
        n = len(sight.times(0.5))
        self.assertEqual((len(clip), [j for _, j in clip[1:]]), (n, [None] * (n - 1)))      # the same as the one before
        self.assertEqual(max(self.size(clip[0][1])), 768)
        times = [t for t, _ in clip]
        self.assertEqual(times, sorted(times))
        self.assertAlmostEqual(times[-1], 0.5, delta=0.1)

    def test_a_recording_of_a_part_is_of_that_part(self):
        self.screen.open()
        left, right = self.image(2056, 2658), self.image(2056, 2658, (0, 0, 1))
        Eye.first = right.imageByApplyingTransform_(Quartz.CGAffineTransformMakeTranslation(2056, 0)).imageByCompositingOverImage_(left)
        for area, red in (((0, 0, 100, 50), True), ((1400, 0, 100, 50), False)):
            clip = self.screen.watch(0.1, area, lambda: False)
            image = Quartz.CIImage.imageWithData_(clip[0][1])
            self.assertAlmostEqual(image.extent().size.width / image.extent().size.height, 2, delta=0.05)
            from PySide6 import QtGui
            color = QtGui.QImage.fromData(clip[0][1]).pixelColor(20, 20)
            self.assertEqual(color.red() > color.blue(), red, area)

    def test_the_top_of_a_part_is_its_top(self):
        """Core Image counts from the bottom."""
        self.screen.open()
        low, high = self.image(4112, 1329), self.image(4112, 1329, (0, 0, 1))
        Eye.first = high.imageByApplyingTransform_(Quartz.CGAffineTransformMakeTranslation(0, 1329)).imageByCompositingOverImage_(low)
        from PySide6 import QtGui
        color = QtGui.QImage.fromData(self.screen.watch(0.1, (0, 0, 100, 50), lambda: False)[0][1]).pixelColor(20, 20)
        self.assertGreater(color.blue(), color.red())

    def test_a_recording_that_cannot_be(self):
        self.screen.open()
        for area in ((1600, 0, 50, 50), (0, 0, 4, 4)):
            with self.assertRaisesRegex(ValueError, "not a part of the screen"):
                self.screen.watch(1, area, lambda: False)
            with self.assertRaises(ValueError):
                self.screen.spot(area)
        self.assertEqual(self.screen.watch(1, None, lambda: True), [])

    def test_the_times_are_linux_s(self):
        self.assertEqual(screen.times(4), sight.times(4))


@unittest.skipUnless(Quartz, "needs PyObjC")
class StreamTest(unittest.TestCase):
    """The real Stream's parts, without sharing the screen."""
    def test_a_late_answer_is_dealt_with(self):
        handlers, late = [], []
        with self.assertRaisesRegex(RuntimeError, "did not answer"):
            screen.answer(handlers.append, "share the screen", 0.05, lambda: late.append(1))
        self.assertEqual(late, [])
        self.assertIsNone(handlers[0](None))
        self.assertEqual(late, [1])

    def test_an_answer_in_time(self):
        late = []
        self.assertEqual(screen.answer(lambda h: h("content", None), "x", 1, lambda: late.append(1)), "content")
        self.assertEqual(late, [])

    def test_a_stopped_stream_is_let_go(self):
        """Python cannot see the circle through the Objective-C object, and each holds a picture of 44 MB."""
        import gc, weakref
        class Capture:
            def stopCaptureWithCompletionHandler_(self, handler):
                handler(None)
        s = screen.Stream.__new__(screen.Stream)
        s.output, s.stream = screen.Output.alloc().initWithStream_(s), Capture()
        gone = weakref.ref(s)
        s.stop()
        del s
        gc.collect()
        self.assertIsNone(gone())


@unittest.skipUnless(Quartz, "needs PyObjC")
class AppsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name in ("Safari", "Visual Studio Code", "zoom.us", "Utilities/Disk Utility", "Chrome Apps/Gmail", "Mail", "A/B/C"):
            os.makedirs(f"{tmp.name}/{name}.app/Contents")
        self.addCleanup(setattr, apps, "FOLDERS", apps.FOLDERS)
        apps.FOLDERS = [tmp.name, tmp.name + "/not there"]

    def test_finding(self):
        for said, app in (("safari", "Safari"), ("Safari.", "Safari"), ("visual studio code", "Visual Studio Code"), ("code", "Visual Studio Code"),
                          ("zoom us", "zoom.us"), ("zoom", "zoom.us"), ("disk utility", "Disk Utility"), ("gmail", "Gmail"), ("finder", "Finder")):
            found = apps.find_app(said)
            self.assertEqual(found and os.path.basename(found), app + ".app", said)
        for said in ("co", "vis", "nothing like it", "", "c"):
            self.assertIsNone(apps.find_app(said), said)

    def test_an_app_that_is_not_there(self):
        with self.assertRaisesRegex(ValueError, "no app called nonsuch"):
            apps.open_app("nonsuch")

    def windows(self, *rows):
        self.addCleanup(setattr, apps, "on_screen", apps.on_screen)
        apps.on_screen = lambda: [{"kCGWindowOwnerName": app, "kCGWindowName": title, "kCGWindowLayer": layer,
                                   "kCGWindowBounds": {"X": x, "Y": 10, "Width": 800, "Height": 600}} for app, title, layer, x in rows]

    def test_a_window(self):
        self.windows(("Notes", "Safari tips", 0, 1), ("Safari", "News", 0, 2), ("Safari", "Mail", 0, 3), ("Window Server", "Menubar", 24, 4),
                     ("Google Chrome", None, 0, 5))
        self.assertEqual(apps.window("safari"), ("Safari", 2, 10, 800, 600))        # the app before a title, the front one first
        self.assertEqual(apps.window("tips"), ("Notes", 1, 10, 800, 600))
        self.assertEqual(apps.window("chrome"), ("Google Chrome", 5, 10, 800, 600))
        self.assertIsNone(apps.window("menubar"))
        self.assertIsNone(apps.window("nothing"))


class DesktopTest(unittest.TestCase):
    def test_the_command_is_quick(self):
        """peregrine --quit must not load what only the running Peregrine needs."""
        code = ("import sys; from peregrine import backends; backends.load('desktop', 'mac').Link().running();"
                "print([m for m in ('objc', 'Quartz', 'PySide6') if m in sys.modules])")
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True).stdout.strip(), "[]")

    def test_a_hand_on_the_mouse(self):
        ours, then = (500, 500), 100.0
        for at, now, by_hand in (((560, 500), 101, False), ((561, 500), 101, True), ((530, 531), 101, True), ((900, 900), 100.2, False), ((900, 900), 100.3, True)):
            self.assertEqual(desktop.by_hand(at, ours, then, now), by_hand, (at, now))

    def setUp(self):
        self.ran = []
        class Program:
            def __init__(me, args, **kw):
                self.ran.append(me)
                me.args, me.up = args, True
            def kill(me): me.up = False
            def wait(me): pass
        self.addCleanup(setattr, desktop, "Popen", desktop.Popen)
        desktop.Popen = Program

    def test_a_notification_is_text_and_never_script(self):
        text = '-e "quoted" \\ & (do shell script "x")'
        desktop.Desktop.notify(None, text)
        args = self.ran[0].args
        self.assertEqual((args[0], args[-2:]), ("/usr/bin/osascript", ["Peregrine", text]))
        self.assertNotIn("quoted", " ".join(args[:-1]))

    def test_staying_awake(self):
        desk = desktop.Desktop.__new__(desktop.Desktop)
        desk.holds, desk.hold_lock = {}, threading.Lock()
        desk.hold("sleep", "")
        self.assertEqual(self.ran, [])
        desk.hold("sleep", "tasks")
        desk.hold("sleep", "tasks")
        desk.hold("lock", "tasks")
        self.assertEqual([p.args for p in self.ran], [["/usr/bin/caffeinate", flag, "-w", str(os.getpid())] for flag in ("-i", "-d")])
        desk.hold("sleep", "")
        self.assertEqual([p.up for p in self.ran], [False, True])
        desk.hold("lock", "another reason")
        self.assertEqual([p.up for p in self.ran], [False, True])      # held already, whatever for


@unittest.skipUnless(Quartz, "needs PyObjC")
class WholeDesktopTest(unittest.TestCase):
    """The parts joined, with a stand-in for the screen and the events noted instead of sent."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, link, "PATH", link.PATH)
        link.PATH = tmp.name + "/link.sock"
        ScreenTest.setUp(self)
        self.taken = threading.Event()
        self.desk = desktop.Desktop({"takeover": self.taken.set})
        self.addCleanup(self.desk.link.close)
        self.addCleanup(self.desk.close)
        self.events, self.at = [], (10, 10)
        self.desk.input.post, self.desk.input.where = self.events.append, lambda: self.at

    image = staticmethod(ScreenTest.image)

    def test_it_works_as_one(self):
        self.assertIsNone(self.desk.jpeg)
        self.desk.connect()
        self.assertTrue(self.desk.connected and self.desk.jpeg and self.desk.frame_at)
        self.assertEqual(self.desk.frame_size, (1536, 992))
        self.desk.run("click", [768, 496], lambda: False)
        self.assertEqual(len(self.events), 3)
        start = time.monotonic()
        self.desk.run("wait", [100], lambda: False)
        self.assertTrue(0.09 < time.monotonic() - start < 0.3)
        with self.assertRaisesRegex(ValueError, "no app called"):
            self.desk.run("open", ["nonsuch app"], lambda: False)
        self.desk.close()
        self.assertFalse(self.desk.connected)

    def test_nothing_is_done_once_the_screen_is_gone(self):
        self.desk.connect()
        Eye.made[0].end("asleep")
        with self.assertRaisesRegex(RuntimeError, "no longer"):
            self.desk.run("click", [10, 10], lambda: False)
        self.assertEqual(self.events, [])

    def test_the_users_mouse_takes_over(self):
        self.desk.connect()
        self.desk.watch_pointer(True)
        self.desk.watch_pointer(True)
        time.sleep(0.15)
        self.assertFalse(self.taken.is_set())       # it has not moved
        self.at = (300, 300)
        self.assertTrue(self.taken.wait(1))
        self.desk.watch_pointer(False)
        time.sleep(0.1)
        self.taken.clear()
        self.at = (800, 800)
        self.assertFalse(self.taken.wait(0.2))

    def test_the_pointer_is_followed(self):
        seen = []
        self.desk.follow_pointer(lambda *at: seen.append(at))
        time.sleep(0.1)
        self.at = (300, 300)
        time.sleep(0.2)
        self.desk.follow_pointer(None)
        self.assertEqual((len(seen), seen[-1]), (2, (300, 300, 0)))
        time.sleep(0.1)
        self.at = (800, 800)
        time.sleep(0.1)
        self.assertEqual(len(seen), 2)

    def test_our_own_moves_do_not(self):
        self.desk.connect()
        self.desk.watch_pointer(True)
        self.desk.run("move", [768, 496], lambda: False)
        self.at = self.desk.input.expected
        self.assertFalse(self.taken.wait(0.5))
        self.desk.watch_pointer(False)


@unittest.skipUnless(Quartz, "needs PyObjC")
class WindowsTest(unittest.TestCase):
    def test_the_pill_is_below_the_camera(self):
        for y, menu, camera, want in ((10, 39, 38, 49), (10, 0, 38, 48), (10, 24, 0, 34), (10, 0, 0, 10), (200, 39, 38, 200)):
            self.assertEqual(windows.pill_top(y, menu, camera), want)


if __name__ == "__main__":
    unittest.main()
