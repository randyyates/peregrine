"""The Peregrine app that install-mac.sh makes, in a home folder and with a checkout of its own."""
import os, pathlib, plistlib, shutil, subprocess, sys, tempfile, time, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@unittest.skipUnless(sys.platform == "darwin", "makes a Mac app")
class MacAppTest(unittest.TestCase):
    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        self.here = os.path.join(self.home, "Randy's code")       # a path that needs care
        os.makedirs(os.path.join(self.here, "assets"))
        shutil.copy(os.path.join(ROOT, "install-mac.sh"), self.here)
        shutil.copytree(os.path.join(ROOT, "assets", "icons"), os.path.join(self.here, "assets", "icons"))
        self.asked = os.path.join(self.home, "asked")
        with open(os.path.join(self.here, "run-peregrine"), "w") as f:
            f.write(f'#!/bin/sh\necho "run $*" >> "{self.asked}"\n')
        os.chmod(f.name, 0o755)
        self.app = os.path.join(self.home, "Applications", "Peregrine.app")

    def install(self, *args):
        return subprocess.run(["sh", os.path.join(self.here, "install-mac.sh"), *args], env={**os.environ, "HOME": self.home},
                              capture_output=True, text=True)

    def signature(self):
        out = subprocess.run(["codesign", "-dvvv", self.app], capture_output=True, text=True).stderr
        return next(line for line in out.splitlines() if line.startswith("CDHash="))

    def test_the_app(self):
        done = self.install("--app")
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(os.path.join(self.app, "Contents", "Info.plist"), "rb") as f:
            info = plistlib.load(f)
        self.assertEqual((info["CFBundleIdentifier"], info["CFBundleName"]), ("io.github.randyyates.peregrine", "Peregrine"))
        self.assertIn("Peregrine", info["NSMicrophoneUsageDescription"])        # without one, macOS refuses the microphone
        self.assertNotIn("CFBundleIconName", info)                              # it would hide our icon
        self.assertEqual(subprocess.run(["codesign", "--verify", "--strict", self.app]).returncode, 0)
        before = self.signature()
        self.install("--app")
        self.assertEqual(self.signature(), before)      # another signature would lose the permissions the user gave
        self.install("--remove")
        self.assertFalse(os.path.exists(self.app))

    def test_another_app_of_that_name_is_left_alone(self):
        os.makedirs(self.app)
        self.assertNotEqual(self.install("--app").returncode, 0)
        self.install("--remove")
        self.assertTrue(os.path.exists(self.app))

    @unittest.skipUnless(os.environ.get("PEREGRINE_LIVE"), "shows an icon in the Dock")
    def test_click_click_again_and_quit(self):
        self.assertEqual(self.install("--app").returncode, 0)
        def asked(n):
            end = time.monotonic() + 10
            while time.monotonic() < end:
                lines = pathlib.Path(self.asked).read_text().splitlines() if os.path.exists(self.asked) else []
                if len(lines) >= n:
                    return lines
                time.sleep(0.1)
            return lines
        self.addCleanup(subprocess.run, ["pkill", "-f", self.app])
        # something that looks like Peregrine, so that the app does not think that it has gone
        stand_in = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)  # from peregrine.app import main"])
        self.addCleanup(lambda: (stand_in.kill(), stand_in.wait()))
        for n in (1, 2):
            subprocess.run(["open", "-g", self.app], check=True)
            self.assertEqual(asked(n), ["run "] * n)
            time.sleep(1)
        subprocess.run(["osascript", "-e", f'tell application "{self.app}" to quit'], check=True, timeout=15)
        self.assertEqual(asked(3), ["run ", "run ", "run --quit"])


if __name__ == "__main__":
    unittest.main()
