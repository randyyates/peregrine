"""The speech recognition worker, with stand-ins for the model and the sound. It needs numpy, which the workers' Python has."""
import contextlib, io, json, os, sys, tempfile, threading, time, unittest
from unittest import mock
os.environ.setdefault("PEREGRINE_BACKEND", "fake")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:
    import numpy as np
except ImportError:
    np = None
else:
    sys.path.insert(0, os.path.join(ROOT, "peregrine"))     # it runs as a script in there
    import noise, speaker, stt_worker


class Audio:
    """The backend's audio part. broken: the models that do not load."""
    def __init__(self, *broken, heard=()):
        self.broken, self.heard, self.loaded = broken, heard, []
        self.records = []                   # what record() does each time: raise, or return

    def microphone(self):
        return "mic", 1

    def record(self, *args):
        does = self.records.pop(0)
        if isinstance(does, Exception):
            raise does
        return does

    def stt_models(self):
        return [("big", "gpu", "float16"), ("small", "cpu", "int8")]

    def stt_load(self, *choice):
        self.loaded.append(choice)
        if choice[0] in self.broken:
            raise OSError(f"no {choice[0]}")
        return lambda sound: self.heard


@unittest.skipUnless(np, "this Python has no numpy; the workers' own Python does")
class LoadTest(unittest.TestCase):
    def load(self, audio, how=None):
        self.addCleanup(setattr, stt_worker, "audio", stt_worker.audio)
        stt_worker.audio = audio
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                return (how or stt_worker.load_model)()
            finally:
                self.events = [json.loads(line) for line in out.getvalue().splitlines()]

    def test_the_first_model_is_used(self):
        audio = Audio()
        self.load(audio)
        self.assertEqual((audio.loaded, self.events), ([("big", "gpu", "float16")], []))

    def test_the_next_one_if_it_fails(self):
        audio = Audio("big")
        self.load(audio)
        self.assertEqual([c[0] for c in audio.loaded], ["big", "small"])
        self.assertEqual([e["ev"] for e in self.events], ["error"])
        self.assertIn("no big", self.events[0]["text"])

    def test_no_model_at_all(self):
        with self.assertRaisesRegex(OSError, "no small"):
            self.load(Audio("big", "small"))

    def test_a_model_that_cannot_be_fetched_is_told_in_words(self):
        self.addCleanup(setattr, stt_worker, "AGAIN", stt_worker.AGAIN)
        stt_worker.AGAIN = 0.05
        start = time.monotonic()
        with self.assertRaises(OSError):
            self.load(Audio("big", "small"), stt_worker.load_or_tell)
        self.assertGreaterEqual(time.monotonic() - start, 0.05)      # the app starts it again when it ends: not at once
        self.assertRegex(self.events[-1]["text"], "needs a network connection")

    def test_what_is_probably_no_speech_is_left_out(self):
        transcribe = self.load(Audio(heard=[(" Open Safari.", 0.1, -0.2), (" you", 0.6, -0.2), ("Then stop. ", 0.59, -0.3)]))
        self.assertEqual(transcribe(np.zeros(10, np.float32)), "Open Safari. Then stop.")

    def test_what_is_made_up_from_a_noise_is_left_out(self):
        audio = Audio(heard=[(" Thank you.", 0.0, -0.9)])
        transcribe, sound = self.load(audio), np.zeros(10, np.float32)
        self.assertEqual(transcribe(sound, 0.3), "")
        self.assertEqual(transcribe(sound, 0.3, lambda: 0.05), "")
        self.assertEqual(transcribe(sound, 0.3, lambda: 0.5), "Thank you.")      # but it is the user's voice
        audio.heard = [(" Thank you.", 0.0, -0.2)]
        self.assertEqual(transcribe(sound, 0.3), "Thank you.")


@unittest.skipUnless(np, "this Python has no numpy; the workers' own Python does")
class BeginTest(unittest.TestCase):
    """Starting to record."""
    def test_a_microphone_that_may_not_be_used_is_told_once(self):
        audio, rec = Audio(), object()
        audio.records = [RuntimeError("not allowed"), RuntimeError("not allowed"), rec, RuntimeError("not allowed")]
        for name in ("audio", "rec", "mic", "trouble"):
            self.addCleanup(setattr, stt_worker, name, getattr(stt_worker, name))
        stt_worker.audio, out = audio, io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual([stt_worker.begin() for _ in range(4)], [False, False, True, False])
        self.assertEqual([json.loads(line) for line in out.getvalue().splitlines()],
                         [{"ev": "error", "text": "not allowed"}, {"ev": "open"}, {"ev": "error", "text": "not allowed"}])


@unittest.skipUnless(np, "this Python has no numpy; the workers' own Python does")
class VoiceTest(unittest.TestCase):
    """Whose voice it is, with a stand-in for the model: the voiceprint is the pitch of a tone."""
    class Model:
        def print(self, sound):
            peak = np.argmax(np.abs(np.fft.rfft(sound))) * 16000 / len(sound)
            return np.array([np.cos(peak / 1000), np.sin(peak / 1000)], np.float32) if len(sound) > 3200 else None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = os.path.join(self.tmp.name, "voice-profile.json")
        self.judge = self.make()

    def make(self):
        judge = speaker.Judge("model.onnx", self.file)
        judge.model = self.Model()
        return judge

    def tone(self, hz, secs=1.0):
        return np.sin(2 * np.pi * hz * np.arange(int(16000 * secs)) / 16000).astype(np.float32) * 0.3

    def teach(self, *tones):
        self.judge.enrol()
        for hz in tones:
            self.judge.like(self.tone(hz))
            self.judge.keep()
        return self.judge.save()

    def test_a_profile(self):
        self.assertTrue(self.teach(200, 210, 190, 200, 205))
        self.assertEqual(os.stat(self.file).st_mode & 0o777, 0o600)
        self.assertEqual(os.listdir(self.tmp.name), ["voice-profile.json"])
        other = self.make()
        self.assertFalse(other.busy())                      # nothing is compared until the app says so
        other.load()
        self.assertGreater(other.like(self.tone(200)), 0.9)
        self.assertLess(other.like(self.tone(1700)), 0.2)
        self.assertEqual(other.like(self.tone(200, 0.1)), speaker.SHORT)
        other.off()
        self.assertFalse(other.busy())

    def test_what_makes_no_profile_changes_nothing(self):
        self.teach(200, 200, 200, 200)
        with open(self.file) as f:
            before = f.read()
        self.assertFalse(self.teach(200, 1700, 3400, 5000, 200, 6500))       # several voices
        self.assertFalse(self.teach(300, 300))              # too few
        with open(self.file) as f:
            self.assertEqual(f.read(), before)
        self.assertTrue(self.teach(300, 300, 300, 300, 1900))                # one that is unlike the others is left out
        self.judge.load()
        self.assertGreater(self.judge.like(self.tone(300)), 0.99)

    def test_a_failure_lets_everybody_through(self):
        judge = speaker.Judge(os.path.join(self.tmp.name, "missing.onnx"), self.file)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            judge.load()
            self.assertFalse(judge.busy())
            self.assertIsNone(judge.like(self.tone(200)))
        self.assertIn("voices are not told apart", err.getvalue())

    def listen(self, secs=1.5):
        """What the worker reports of a second and a half of a tone, with a pause before and after."""
        self.asked = []
        sound = np.concatenate([np.zeros(16000), self.tone(200, secs), np.zeros(24000)])
        for name, value in (("judge", self.judge), ("listening", stt_worker.listening), ("AGAIN", 0)):
            self.addCleanup(setattr, stt_worker, name, getattr(stt_worker, name))
            setattr(stt_worker, name, value)
        stt_worker.listening.set()
        self.addCleanup(stt_worker.listening.clear)
        pipe, out = io.BytesIO((sound * 32767).astype(np.int16).tobytes()), io.StringIO()
        vad = lambda x: np.full(31, float(np.abs(x[-1536:]).max() > 0.1))
        with contextlib.redirect_stdout(out), mock.patch.object(stt_worker.time, "sleep"):
            stt_worker.listen(pipe, 1, vad, lambda x, *a: self.asked.append(len(x)) or "Open Safari.")
        return {e["ev"]: e for e in map(json.loads, out.getvalue().splitlines()) if e["ev"] != "error"}      # that the sound ended

    def test_work_gets_partials_while_voice_is_silent(self):
        def immediate(fn, *args):
            result = stt_worker.futures.Future()
            result.set_result(fn(*args))
            return result
        with mock.patch.object(stt_worker.decoder, "submit", immediate):
            stt_worker.command("working")
            self.addCleanup(stt_worker.working.clear)
            heard = self.listen()
            self.assertIn("partial", heard)
            self.assertIn("final", heard)
            stt_worker.command("idle")
            self.assertNotIn("partial", self.listen())

    def test_voice_match_before_any_transcript(self):
        stt_worker.partials.set()
        self.addCleanup(stt_worker.partials.clear)
        self.assertNotIn("match", self.listen(0.3))
        self.teach(200, 200, 200, 200)
        self.judge.load()
        self.assertNotIn("match", self.listen(0.1))
        self.assertGreater(self.listen(0.3)["match"]["like"], 0.9)
        stt_worker.partials.clear()
        self.assertNotIn("match", self.listen(0.3))

    def test_the_worker_sends_the_likeness_along(self):
        self.assertNotIn("like", self.listen()["final"])     # not asked to compare
        self.teach(200, 200, 200, 200)
        self.judge.load()
        heard = self.listen()
        for ev in ("maybe", "final"):
            self.assertGreater(heard[ev]["like"], 0.9)
            self.assertAlmostEqual(heard[ev]["secs"], 1.6, delta=0.2)     # the pauses do not count

    def test_a_noise_is_not_transcribed(self):
        self.assertEqual((self.listen(0.1), self.asked), ({}, []))           # a cough, a footstep
        self.assertIn("final", self.listen(0.4))                             # "yeah"

    def test_sound_too_short_or_empty(self):
        self.assertIsNone(speaker.features(np.zeros(100, np.float32)))
        self.assertIsNone(speaker.features(self.tone(200, 0.2)))
        self.assertEqual(speaker.features(self.tone(200, 9)).shape, (speaker.ENDS, speaker.MELS))


@unittest.skipUnless(np, "this Python has no numpy; the workers' own Python does")
class NoiseTest(unittest.TestCase):
    def test_the_gate_follows_the_room(self):
        rng, room = np.random.default_rng(2), noise.Room()
        step = lambda level: rng.normal(0, level, 1600).astype(np.float32)
        for _ in range(100):
            room.above(step(0.0005))
        self.assertTrue(room.above(step(0.002)))            # quiet speech in a quiet room
        for _ in range(130):
            room.above(step(0.02))                          # a fan was switched on
        self.assertFalse(room.above(step(0.02)))
        self.assertTrue(room.above(step(0.06)))
        for _ in range(130):
            room.above(step(0.0005))                        # and off
        self.assertTrue(room.above(step(0.002)))
        room = noise.Room()
        for _ in range(20):
            room.above(np.zeros(1600, np.float32))          # a muted microphone
        self.assertFalse(room.above(np.zeros(1600, np.float32)))

    def test_evidence(self):
        blip, yeah, unsure = noise.Evidence(), noise.Evidence(), noise.Evidence()
        blip.add(np.array([0.1, 0.6, 0.2]))
        for _ in range(3):
            yeah.add(np.array([0.6, 0.95, 0.9]))
            unsure.add(np.array([0.55, 0.62, 0.6]))
        self.assertEqual([(e.real(), e.real(True)) for e in (blip, yeah, unsure)], [(False, False), (True, True), (False, True)])

    def test_what_recognition_makes_up(self):
        for text in ("Thank you.", "Bye.", "Bye-bye.", "Yeah.", "you", "Oh, my God.", "We'll see you next time.", "I don't know."):
            self.assertTrue(noise.invented(text, -0.9, 0.3), text)
            self.assertFalse(noise.invented(text, -0.2, 0.3), text)
            self.assertFalse(noise.invented(text, -0.9, 2.0), text)         # somebody did talk
            self.assertFalse(noise.invented(text, -0.9, 0.3, 0.4), text)    # the user did
        self.assertFalse(noise.invented("Stop.", -0.95, 0.3))
        self.assertFalse(noise.invented("Open Firefox.", -0.9, 0.6))
        self.assertTrue(noise.invented("Cough cough", -1.2, 0.6))
        self.assertFalse(noise.invented("Thank you.", None, 0.3))


@unittest.skipUnless(np, "worker Python required")
class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.backend = mock.Mock()
        self.choices = [("big", "cuda", "float16"), ("big", "cuda", "int8_float16"), ("small", "cpu", "int8")]
        self.backend.stt_models.return_value = self.choices
        self.backend.stt_load.return_value = lambda sound: [("hello", 0.1, -0.2)]
        patch = mock.patch.object(stt_worker, "audio", self.backend)
        patch.start()
        self.addCleanup(patch.stop)

    def test_warmup_failure_falls_back(self):
        self.backend.stt_load.side_effect = [mock.Mock(side_effect=RuntimeError("out of memory")), lambda x: []]
        with mock.patch.object(stt_worker, "emit"):
            model = stt_worker.load_model(warm=True)
        self.assertEqual(model.choice, self.choices[1])

    def test_runtime_oom_replays_same_request(self):
        model = mock.Mock(choice=self.choices[0], side_effect=RuntimeError("CUDA out of memory"))
        recognizer = stt_worker.Recognizer(model)
        with mock.patch.object(stt_worker, "emit"):
            self.assertEqual(recognizer(np.zeros(16000)), "hello")
        self.assertEqual(recognizer.model.choice, self.choices[1])

    def test_busy_gpu_backs_off_early_decodes(self):
        worker = stt_worker.Recognizer(mock.Mock(choice=self.choices[0], return_value="hello"))
        with mock.patch.object(stt_worker.time, "monotonic", side_effect=[5, 5.4, 5.4]):
            self.assertEqual(worker(np.zeros(16000)), "hello")
        self.assertAlmostEqual(worker.prefix_after, 35.4)

    def test_idle_restore_only_if_room(self):
        worker = stt_worker.Recognizer(mock.Mock(choice=self.choices[2]))
        for room in [False, True]:
            worker.next_try = 0
            self.backend.gpu_problem.return_value = "" if room else "Low memory."
            worker.idle()
            worker.retry.result(timeout=2)
            worker.idle()
            self.assertEqual(worker.model.choice, self.choices[0 if room else 2])

    def test_manual_attempt_while_paused_shares_a_pending_retry(self):
        probing, proceed = threading.Event(), threading.Event()
        def probe():
            probing.set()
            proceed.wait(3)
            return ""
        self.backend.gpu_problem.side_effect = probe
        with mock.patch.object(stt_worker, "emit") as report:
            worker = stt_worker.Recognizer(stt_worker.load_model(self.choices[-1:]))
            self.assertFalse(stt_worker.listening.is_set())
            stt_worker.command("gpu", worker)
            self.assertTrue(probing.wait(2))
            try:
                stt_worker.command("gpu", worker)
                self.assertEqual(worker(np.zeros(16000)), "hello")
                self.assertEqual(worker.model.choice[1], "cpu")
            finally:
                proceed.set()
            worker.retry.result(timeout=2)
            self.assertFalse(stt_worker.listening.is_set())
            self.assertEqual([c.kwargs["state"] for c in report.call_args_list], ["ready", "trying", "restored"])
            self.assertEqual(report.call_args.kwargs["device"], "cuda")
            self.backend.gpu_problem.assert_called_once()

    def test_failure_keeps_cpu_and_gives_reason_then_manual_retry_can_succeed(self):
        self.backend.gpu_problem.side_effect = ["Only 300 MiB free.", "", ""]
        with mock.patch.object(stt_worker, "emit") as report:
            worker = stt_worker.Recognizer(stt_worker.load_model(self.choices[-1:]))
            self.backend.stt_load.side_effect = [RuntimeError("out of memory"), RuntimeError("out of memory"), lambda x: []]
            for reason in ("300 MiB", "out of memory"):
                worker.try_gpu()
                worker.retry.result(timeout=2)
                self.assertEqual(report.call_args.kwargs["state"], "failed")
                self.assertIn(reason, report.call_args.kwargs["reason"])
                self.assertEqual(worker(np.zeros(16000)), "hello")
            worker.try_gpu()
            worker.retry.result(timeout=2)
            self.assertEqual(worker.model.choice, self.choices[0])

    def test_cpu_only_and_metal(self):
        cpu = self.choices[-1]
        with mock.patch.object(stt_worker, "emit") as report:
            self.backend.stt_models.return_value = [cpu]
            worker = stt_worker.Recognizer(mock.Mock(choice=cpu))
            self.assertFalse(report.call_args.kwargs["can_retry"])
            self.backend.stt_models.return_value = [("large", "metal", "float16"), cpu]
            worker = stt_worker.Recognizer(mock.Mock(choice=cpu))
            worker.try_gpu()
            worker.retry.result(timeout=2)
            self.assertEqual(worker.model.choice[1], "metal")
            self.backend.gpu_problem.assert_not_called()

    def test_reversible_navigation_only(self):
        self.assertEqual(stt_worker.endpoint("Page down.", 0.9), 0.5)
        self.assertEqual(stt_worker.endpoint("Yes.", 0.9), 0.65)
        self.assertEqual(stt_worker.endpoint("Open settings.", 0.9), 0.9)
        self.assertGreater(stt_worker.endpoint("Open the", 0.9), 0.9)

    def test_discard_stale_preview_and_count_exact_samples(self):
        # Instant executor makes the hop counts independent of thread scheduling.
        def run(fn, *args):
            f = stt_worker.futures.Future()
            f.set_result(fn(*args))
            return f
        model = mock.Mock(side_effect=["stale", "Next tab.", "Open settings."])
        model.model.choice = self.choices[0]
        sound = np.concatenate([np.zeros(16000), np.ones(8000), np.zeros(1600), np.ones(8000),
                                np.zeros(16000), np.ones(8000), np.zeros(16000)])
        pipe = io.BytesIO((sound * 15000).astype(np.int16).tobytes())
        events = []
        stt_worker.listening.set()
        self.addCleanup(stt_worker.listening.clear)
        with mock.patch.object(stt_worker, "emit", lambda ev, **data: events.append((ev, data))), \
             mock.patch.object(stt_worker, "wait", [0.9]), mock.patch.object(stt_worker.time, "sleep"), \
             mock.patch.object(stt_worker.decoder, "submit", run):
            stt_worker.listen(pipe, 1, lambda x: np.full(3, float(x[-1] > 0)), model)
        self.assertEqual([(e["text"], e["waited"]) for ev, e in events if ev == "final"],
                         [("Next tab.", 500), ("Open settings.", 900)])
        self.assertFalse(any(e.get("text") == "stale" for _, e in events))

    def test_incremental_speech_only_on_gpu_and_final_is_decoded_again(self):
        def run(fn, *args):
            f = stt_worker.futures.Future()
            f.set_result(fn(*args))
            return f
        stt_worker.listening.set()
        self.addCleanup(stt_worker.listening.clear)
        sound = np.concatenate([np.zeros(16000), np.ones(64000), np.zeros(16000)])
        for device in ("cuda", "cpu"):
            pipe = io.BytesIO((sound * 15000).astype(np.int16).tobytes())
            model = mock.Mock(side_effect=lambda x, *args: str(len(x)))
            model.model.choice = ("test", device, "float16")
            events = []
            with mock.patch.object(stt_worker, "emit", lambda ev, **data: events.append((ev, data))), \
                 mock.patch.object(stt_worker, "wait", [0.9]), mock.patch.object(stt_worker.time, "sleep"), \
                 mock.patch.object(stt_worker.decoder, "submit", run):
                stt_worker.listen(pipe, 1, lambda x: np.full(3, float(x[-1] > 0)), model)
            heard = [(ev, e["text"]) for ev, e in events if "text" in e and ev != "error"]
            self.assertEqual([ev for ev, _ in heard], ["prefix"] * (2 if device == "cuda" else 0) + ["maybe", "final"])
            self.assertEqual(heard[-1][1], heard[-2][1])
            self.assertNotIn(heard[-1][1], [t for _, t in heard[:-2]])
