import contextlib, hashlib, io, os, plistlib, shutil, stat, subprocess, sys, sysconfig, tempfile, unittest
from unittest import mock
from peregrine import backends, paths, prepare

LINUX = backends.load("audio", "linux")       # what these tests install is Linux's; it loads on any system

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class StartScriptTest(unittest.TestCase):
    """run-peregrine, with a stand-in for uname that names the system."""
    def start(self, system, **env):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in (("uname", f"echo {system}"), ("python", 'echo "own python: $@"')):
                with open(f"{tmp}/{name}", "w") as f:
                    f.write(f"#!/bin/sh\n{text}\n")
                os.chmod(f"{tmp}/{name}", 0o755)
            env = {k: v.format(tmp=tmp) for k, v in env.items()}
            return subprocess.run(["sh", "-x", f"{HERE}/run-peregrine", "--version"], capture_output=True, text=True,
                                  env={**os.environ, "HOME": tmp, "PATH": f"{tmp}:{os.environ['PATH']}", **env})

    def test_linux_runs_the_systems_python(self):
        self.assertIn("exec /usr/bin/python3 -c", self.start("Linux", PEREGRINE_PYTHON="{tmp}/python").stderr)

    def test_a_mac_runs_its_own_python(self):
        out = self.start("Darwin", PEREGRINE_PYTHON="{tmp}/python")
        self.assertEqual(out.returncode, 0)
        self.assertTrue(out.stdout.startswith("own python: -c "))
        self.assertTrue(out.stdout.strip().endswith("--version"))

    def test_a_mac_without_it_says_what_to_run(self):
        out = self.start("Darwin", PEREGRINE_PYTHON="")
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertIn("./install-mac.sh", out.stderr)


class MacAppTest(unittest.TestCase):
    """Peregrine.app: permissions must go to it, and not to Python or to a terminal."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.app = f"{self.home}/Applications/Peregrine.app"
        os.makedirs(f"{self.app}/Contents/Resources")
        os.makedirs(f"{self.app}/Contents/MacOS")

    def belongs_to(self, folder):
        with open(f"{self.app}/Contents/Resources/checkout", "w") as f:
            f.write(folder + "\n")

    def test_starting_goes_through_the_app_of_the_same_checkout(self):
        desktop, system = backends.load("desktop", "mac"), backends.load("system", "mac")
        env = {k: v for k, v in os.environ.items() if k != "PEREGRINE_PYTHON"}
        command = ["/code/run-peregrine", "--serve", "--window"]
        with mock.patch.object(system, "APP", self.app), mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(desktop.background(command, "/log"), (command, {}))        # no app
            self.belongs_to("/other")
            self.assertEqual(desktop.background(command, "/log"), (command, {}))
            self.belongs_to("/code")
            self.assertEqual(desktop.background(command, "/log"), (["/usr/bin/open", "-n", "-W", self.app, "--args", "--serve", "--window"],
                                                                   {"PEREGRINE_LOG": "/log"}))
            self.assertIn("-g", desktop.background(command[:2], "/log")[0])             # without a window, nothing comes to the front
            with mock.patch.dict(os.environ, PEREGRINE_PYTHON="/python"):
                self.assertEqual(desktop.background(command, "/log"), (command, {}))

    def test_whom_to_allow(self):
        system = backends.load("system", "mac")
        with mock.patch.dict(os.environ, PEREGRINE_APP="1"):
            self.assertIn("switch on Peregrine.", system.how_to_allow("Microphone"))
        with mock.patch.dict(os.environ, PEREGRINE_APP=""):
            self.assertIn("such as Terminal", system.how_to_allow("Microphone"))

    def test_what_the_app_says_of_itself(self):
        with open(f"{HERE}/packaging/mac/Info.plist", "rb") as f:
            info = plistlib.load(f)
        self.assertEqual(info["CFBundleIdentifier"], "io.github.randyyates.peregrine")
        self.assertTrue(info["NSMicrophoneUsageDescription"])

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("clang")
                         and os.path.exists(f"{sysconfig.get_config_var('INCLUDEPY')}/Python.h")
                         and os.path.exists(f"{sys.base_prefix}/lib/{sysconfig.get_config_var('LDLIBRARY')}"), "needs a Mac, clang and a Python to embed")
    def test_the_launcher_runs_python_within_itself(self):
        code, program = f"{self.home}/code", f"{self.app}/Contents/MacOS/Peregrine"
        os.makedirs(f"{code}/peregrine")
        with open(f"{code}/peregrine/app.py", "w") as f:
            f.write("import os, sys, subprocess\ndef main():\n    print(sys.argv[1:], sys.executable, os.getcwd(), os.environ.get('PEREGRINE_LOG'), flush=True)\n"
                    "    print(subprocess.check_output(['/bin/ps', '-o', 'comm=', '-p', str(os.getpid())], text=True).strip(), flush=True)\n"
                    "    subprocess.run([sys.executable, '-c', 'import sys; print(sys.prefix)'])\n    sys.exit(3)\n")
        self.belongs_to(code)
        venv = f"{self.home}/.local/share/peregrine/app"
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", venv], check=True)
        subprocess.run(["clang", "-Wall", "-Werror", f"-I{sysconfig.get_config_var('INCLUDEPY')}", f"{HERE}/packaging/mac/launcher.c", "-o", program], check=True)
        log = f"{self.home}/log"
        out = subprocess.run([program, "--serve", "a b"], env={"HOME": self.home, "PATH": "/usr/bin:/bin", "PEREGRINE_LOG": log}, capture_output=True, text=True)
        with open(log) as f:
            said = f.read()
        self.assertEqual((out.returncode, out.stdout, out.stderr), (3, "", ""), said)
        self.assertEqual(said.splitlines(), [f"['--serve', 'a b'] {venv}/bin/python {code} None", program, venv])
        os.rename(code, code + "2")
        out = subprocess.run([program], env={"HOME": self.home}, capture_output=True, text=True)
        self.assertEqual(out.returncode, 1)
        self.assertIn("its folder has moved", out.stderr)


class PathsTest(unittest.TestCase):
    def test_everything_of_the_users_is_in_their_home(self):
        home = os.path.expanduser("~")
        for path in (paths.DATA, paths.VOICES):
            self.assertTrue(path.startswith(home + "/.local/share/peregrine"), path)
        self.assertTrue(paths.VAULT.startswith(home) or "PEREGRINE_VAULT" in os.environ)
        self.assertRegex(paths.version(), r"^\d+\.\d+\.\d+$")

    def test_a_checkout_uses_its_own_venv_and_a_package_its_users(self):
        code = "from peregrine import paths; print(paths.VENV)"
        with tempfile.TemporaryDirectory() as tmp:          # an installed copy, with no .venv beside it
            os.symlink(os.path.join(HERE, "peregrine"), os.path.join(tmp, "peregrine"))
            env = {k: v for k, v in os.environ.items() if k != "PEREGRINE_VENV"}
            out = subprocess.check_output(["/usr/bin/python3", "-c", code], cwd=tmp, env=env, text=True).strip()
            self.assertEqual(out, os.path.join(paths.DATA, "venv"))


    def test_a_menu_launch_finds_the_users_own_commands(self):
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, ".local", "bin"))
            code = "import os; from peregrine import paths; print(paths.user_path())"
            env = {"HOME": home, "PATH": "/usr/bin:/bin"}       # what the session gives an app started from the menu
            out = subprocess.check_output(["/usr/bin/python3", "-c", code], cwd=HERE, env=env, text=True).strip()
            self.assertEqual(out, f"/usr/bin:/bin:{home}/.local/bin")       # added once, after the system's
            env["PATH"] = out
            again = subprocess.check_output(["/usr/bin/python3", "-c", code], cwd=HERE, env=env, text=True).strip()
            self.assertEqual(again, out)


class PrepareTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.venv, self.voices = tmp.name, os.path.join(tmp.name, "venv"), os.path.join(tmp.name, "voices")

    def fake_uv(self, fail_on=""):
        """Writes what it was asked, and makes the venv's python."""
        path = os.path.join(self.dir, "uv")
        with open(path, "w") as f:
            f.write(f"""#!/bin/sh
echo "$*" >> {self.dir}/calls
case "$*" in *"{fail_on or 'never'}"*) echo broken; exit 1;; esac
if [ "$1" = venv ]; then mkdir -p {self.venv}/bin && printf '#!/bin/sh\\n' > {self.venv}/bin/python && chmod +x {self.venv}/bin/python; fi
""")
        os.chmod(path, stat.S_IRWXU)
        return path

    def calls(self):
        with open(os.path.join(self.dir, "calls")) as f:
            return f.read().splitlines()

    def voice_files(self):
        os.makedirs(self.voices, exist_ok=True)
        for name in [*prepare.VOICE_FILES, paths.SPEAKER]:
            with open(os.path.join(self.voices, name), "w") as f:
                f.write("x")

    def test_it_sets_up_what_is_missing_once(self):
        self.voice_files()
        said = []
        self.assertFalse(prepare.libraries_ready(self.venv))
        prepare.run(said.append, self.venv, self.voices, self.fake_uv(), LINUX)
        calls = self.calls()
        self.assertTrue(calls[0].startswith(f"venv --clear --python {prepare.PYTHON_VERSION} --system-site-packages"))
        self.assertIn("faster-whisper", calls[1])
        self.assertIn("--reinstall", calls[3])
        python = os.path.join(self.venv, "bin", "python")
        self.assertEqual(calls, [                           # exactly what Linux ran before backends were split off
            f"venv --clear --python 3.13 --system-site-packages {self.venv}",
            f"pip install --python {python} faster-whisper kokoro-onnx nvidia-cublas-cu12 nvidia-cudnn-cu12 nvidia-cuda-runtime-cu12 nvidia-cufft-cu12",
            f"pip uninstall --python {python} onnxruntime",
            f"pip install --reinstall --python {python} onnxruntime-gpu"])
        self.assertEqual(said, ["Setting up speech (1 of 4): Python 3.13",
                                "Setting up speech (2 of 4): downloading the libraries, about 4 GB. This takes a while",
                                "Setting up speech (3 of 4): the GPU build of ONNX Runtime", "Speech is ready"])
        self.assertTrue(prepare.libraries_ready(self.venv))
        self.assertEqual(said[-1], "Speech is ready")
        prepare.run(said.append, self.venv, self.voices, self.fake_uv(), LINUX)
        self.assertEqual(len(self.calls()), 4)               # nothing more to do

    def test_a_failure_is_reported_and_tried_again_next_time(self):
        self.voice_files()
        with self.assertRaisesRegex(RuntimeError, "(?s)Setting up speech failed.*broken"):
            prepare.run(lambda t: None, self.venv, self.voices, self.fake_uv(fail_on="faster-whisper"), LINUX)
        self.assertFalse(prepare.libraries_ready(self.venv))     # half done does not count

    def test_the_voice_is_needed_too(self):
        self.assertFalse(prepare.voice_ready(self.voices))
        self.voice_files()
        self.assertTrue(prepare.voice_ready(self.voices))

    def test_the_model_that_tells_voices_apart(self):
        def arrives(data):
            return mock.patch.object(prepare.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(data))
        with arrives(b"half"), self.assertRaisesRegex(RuntimeError, "did not arrive whole"):
            prepare.fetch_speaker(self.voices)
        self.assertEqual((prepare.speaker_ready(self.voices), os.listdir(self.voices)), (False, []))
        with arrives(b"whole"), mock.patch.object(prepare, "SPEAKER_SHA256", hashlib.sha256(b"whole").hexdigest()):
            prepare.fetch_speaker(self.voices)
        self.assertEqual((prepare.speaker_ready(self.voices), os.listdir(self.voices)), (True, [paths.SPEAKER]))

    def test_speech_is_set_up_without_it(self):
        self.voice_files()
        os.unlink(os.path.join(self.voices, paths.SPEAKER))
        said = []
        with mock.patch.object(prepare, "fetch_speaker", side_effect=RuntimeError("no network")), contextlib.redirect_stdout(io.StringIO()):
            prepare.run(said.append, self.venv, self.voices, self.fake_uv(), LINUX)
        self.assertEqual(said[-1], "Speech is ready")
        self.assertTrue(prepare.voice_ready(self.voices))


class DebTest(unittest.TestCase):
    def test_the_package(self):
        if not subprocess.run(["which", "dpkg-deb"], capture_output=True).returncode == 0:
            self.skipTest("no dpkg-deb")
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.check_output([os.path.join(HERE, "packaging", "build-deb.sh")], text=True,
                                          env={**os.environ, "TMPDIR": tmp}).strip()
            self.addCleanup(lambda: None)
            files = subprocess.check_output(["dpkg-deb", "-c", out], text=True)
            info = subprocess.check_output(["dpkg-deb", "-I", out], text=True)
        for path in ("./usr/lib/peregrine/peregrine/app.py", "./usr/lib/peregrine/run-peregrine", "./usr/bin/peregrine -> ",
                     "./usr/lib/peregrine/peregrine/backends/__init__.py", "./usr/lib/peregrine/peregrine/backends/contract/desktop.py",
                     "./usr/lib/peregrine/peregrine/backends/linux/desktop.py", "./usr/lib/peregrine/peregrine/backends/linux/audio.py",
                     "./usr/share/applications/peregrine.desktop", "./usr/share/icons/hicolor/scalable/apps/peregrine.svg"):
            self.assertIn(path, files)
        for private in (".venv", "memory/", "__pycache__", "tests/", ".git/"):
            self.assertNotIn(private, files)
        self.assertIn(f"Version: {paths.version()}", info)
        self.assertIn("root/root", files)
