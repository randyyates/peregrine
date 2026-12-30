"""The parts of the Linux backend that need no Linux: its key codes, its words, and the commands it would run for sound."""
import json, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock
from peregrine import actions, backends
from peregrine.backends import contract
from peregrine.backends.linux import audio, keys, system


class KeysTest(unittest.TestCase):
    def test_codes(self):
        self.assertEqual(keys.codes(actions.chord("ctrl++")), [29, 13])
        self.assertEqual(keys.codes(actions.chord("ctrl+shift+t")), [29, 42, 20])
        self.assertEqual(keys.codes(actions.chord("cmd+space")), [125, 57])
        self.assertEqual(keys.codes(actions.chord("shift+del")), [42, 111])

    def test_every_key_name_has_a_code(self):
        for name in contract.KEY_NAMES:
            self.assertIsInstance(keys.codes([name])[0], int, name)

    def test_keystrokes(self):
        self.assertEqual(keys.keystrokes("aA!"), [(30, False), (30, True), (2, True)])
        self.assertIsNone(keys.keystrokes("é"))


class PhoneSoundTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg"), "there is no ffmpeg here")
    def test_the_sound_for_the_phone_is_an_aac_file(self):
        self.assertTrue(audio.PACKS)
        made = audio.packed(b"\0\1" * 24000)                      # a second
        self.assertEqual((made[0], made[1] & 0xF6), (0xFF, 0xF0))   # ADTS
        self.assertLess(len(made), 8000)


class StartTest(unittest.TestCase):
    def test_qt_is_started_in_the_order_it_always_was(self):
        """The module cannot be loaded without Linux's libraries, so its text is read."""
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "peregrine", "backends", "linux", "desktop.py")
        with open(path) as f:
            body = f.read().split("\ndef application():")[1].split("\ndef ")[0]
        steps = ['os.environ["QT_NO_GLIB"] = "1"', "from PySide6 import", 'QApplication(["peregrine", "-platform", "xcb"])',
                 'del os.environ["QT_NO_GLIB"]', 'setApplicationName("peregrine")', 'setApplicationDisplayName("Peregrine")',
                 'setDesktopFileName("peregrine")']
        places = [body.index(step) for step in steps]
        self.assertEqual(places, sorted(places))


class FactsTest(unittest.TestCase):
    def test_facts_and_shortcuts_are_complete(self):
        self.assertEqual(sorted(system.FACTS), sorted(contract.FACT_KEYS))
        self.assertEqual(sorted(system.SHORTCUTS), sorted(contract.MEANINGS))
        for keys_ in system.SHORTCUTS.values():
            keys.codes(actions.chord(keys_))


class AudioTest(unittest.TestCase):
    SOURCES = "57\talsa_output.pci.monitor\tPipeWire\ts32le 2ch 48000Hz\tSUSPENDED\n58\talsa_input.usb-mic\tPipeWire\ts16le 1ch 48000Hz\tRUNNING\n"

    def pactl(self, argv, **kw):
        return "alsa_input.usb-mic\n" if argv[1] == "get-default-source" else self.SOURCES

    def test_the_default_microphone(self):
        with mock.patch.object(audio.subprocess, "check_output", self.pactl):
            self.assertEqual(audio.microphone(), ("alsa_input.usb-mic", 1))
            self.assertIn("\talsa_input.usb-mic\t", audio.microphones())

    def test_a_chosen_microphone(self):
        with mock.patch.object(audio.subprocess, "check_output", self.pactl), mock.patch.dict(os.environ, PEREGRINE_MIC="alsa_output.pci.monitor"):
            self.assertEqual(audio.microphone(), ("alsa_output.pci.monitor", 2))

    def test_only_current_peregrine_playback_moves_with_the_default(self):
        streams = [{"index": i, "properties": {"application.name": name, "application.process.binary": "pacat"}}
                   for i, name in enumerate(["Other", "Peregrine"])]
        with mock.patch.object(audio.subprocess, "check_output", return_value=json.dumps(streams)), \
                mock.patch.object(audio.subprocess, "run") as move:
            audio.follow_output()
        move.assert_called_once_with(["pactl", "move-sink-input", "1", "@DEFAULT_SINK@"],
                                     timeout=2, stderr=subprocess.DEVNULL)

    def test_the_commands_for_sound(self):
        with mock.patch.object(audio.subprocess, "Popen") as popen, mock.patch.dict(os.environ, PEREGRINE_ECHO="off"):
            self.assertEqual(audio.record("mic", 2, 16000).channels, 2)
            audio.play(24000)
        self.assertEqual([c.args[0] for c in popen.call_args_list], [
            ["parec", "-d", "mic", "--raw", "--rate=16000", "--channels=2", "--format=s16le", "--latency-msec=30", "--no-remix", "--no-remap"],
            ["pacat", "--device=@DEFAULT_SINK@", "--raw", "--rate=24000", "--channels=1", "--format=s16le", "--latency-msec=40", "--client-name=Peregrine"]])
        self.assertEqual([c.kwargs for c in popen.call_args_list], [{"stdout": subprocess.PIPE}, {"stdin": subprocess.PIPE}])

    @unittest.skipUnless(backends.detect() == "linux", "needs the Linux backend")
    def test_listening_through_the_canceller_is_not_a_call(self):
        from peregrine.backends.linux import desktop
        d, outs = desktop.Desktop.__new__(desktop.Desktop), [{"source": 1, "properties": {"node.name": "peregrine-microphone-in"}}]
        d._call = lambda *a: (False,)
        answer = lambda argv, **kw: json.dumps([{"index": 1}] if argv[-1] == "sources" else outs)
        with mock.patch.object(desktop.subprocess, "check_output", answer):
            self.assertFalse(d.engaged(510))
            outs.append({"source": 1, "properties": {"node.name": "zoom"}})
            self.assertTrue(d.engaged(510))

    def test_the_echo_canceller(self):
        """Every channel of the microphone goes into it, and one without echo comes out."""
        ports = {"-i": "peregrine-microphone-in:input_MONO\n", "-o": "mic:capture_AUX0\nmic:capture_AUX1\nother:capture_FL\n"}
        look = lambda argv, **kw: ports[argv[1]] if argv[0] == "pw-link" else "7\tperegrine-microphone\tPipeWire\n"
        with mock.patch.object(audio.subprocess, "Popen") as popen, mock.patch.object(audio.subprocess, "check_output", look), \
                mock.patch.object(audio.subprocess, "run") as run, mock.patch.object(audio.shutil, "which", lambda name: name), \
                tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, XDG_RUNTIME_DIR=folder, PEREGRINE_ECHO=""):
            popen.return_value.poll.return_value = None
            rec = audio.record("mic", 4, 16000)
            self.assertEqual(rec.channels, 1)
            self.assertEqual([c.args[0][1:] for c in run.call_args_list],
                             [[f"mic:capture_AUX{i}", "peregrine-microphone-in:input_MONO"] for i in (0, 1)])
            self.assertEqual(popen.call_args_list[-1].args[0][:3], ["parec", "-d", "peregrine-microphone"])
            rec.kill()
            self.assertEqual(popen.return_value.kill.call_count, 2)     # both programs end
            popen.reset_mock()
            popen.return_value.poll.return_value = 1                    # it does not start here: the microphone as it is
            self.assertEqual(audio.record("mic", 4, 16000).channels, 4)
            self.assertEqual(popen.call_args_list[-1].args[0][:3], ["parec", "-d", "mic"])

    def test_what_speech_runs_on(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("PEREGRINE_STT", None)
            self.assertEqual(audio.stt_models(), [("mobiuslabsgmbh/faster-whisper-large-v3-turbo", "cuda", "float16"),
                                                  ("mobiuslabsgmbh/faster-whisper-large-v3-turbo", "cuda", "int8_float16"),
                                                  ("Systran/faster-whisper-small.en", "cpu", "int8")])
            os.environ["PEREGRINE_STT"] = "other/model"
            self.assertEqual(audio.stt_models()[0], ("other/model", "cuda", "float16"))
        self.assertEqual(audio.tts_providers(), ["CUDAExecutionProvider", "CPUExecutionProvider"])

    def test_recovery_checks_the_visible_card_and_leaves_headroom(self):
        with mock.patch.dict(os.environ, CUDA_VISIBLE_DEVICES="2,0"), \
             mock.patch.object(audio.subprocess, "check_output", side_effect=[b"4095", b"4096", OSError()]) as probe:
            self.assertIn("4,095 MiB", audio.gpu_problem())
            self.assertEqual(probe.call_args.args[0][2], "2")
            self.assertEqual(audio.gpu_problem(), "")
            self.assertIn("driver", audio.gpu_problem())

    def test_missing_gpu_diagnostics(self):
        with mock.patch.dict(os.environ, CUDA_VISIBLE_DEVICES="-1"):
            self.assertIn("disabled", audio.gpu_problem())
        with mock.patch.dict(os.environ, CUDA_VISIBLE_DEVICES="0"), mock.patch.object(audio.subprocess, "check_output",
                side_effect=[FileNotFoundError(), subprocess.TimeoutExpired("nvidia-smi", 2)]):
            self.assertIn("missing", audio.gpu_problem())
            self.assertIn("timed out", audio.gpu_problem())

    def test_the_workers_find_the_gpu_libraries(self):
        import sysconfig
        site = sysconfig.get_path("purelib")
        self.assertEqual(audio.worker_env(sys.executable), {"LD_LIBRARY_PATH": f"{site}/nvidia/cublas/lib:{site}/nvidia/cudnn/lib"})


if __name__ == "__main__":
    unittest.main()
