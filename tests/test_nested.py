"""The desktop of Peregrine's own on Linux: its files, its menu, and which bus is asked what. The session itself needs a
real KWin: it was tried in a pretend user session (kwin_wayland --virtual) with two monitors."""
import json, os, subprocess, sys, tempfile, threading, unittest
from unittest import mock
from peregrine.monitors import spoken

try:
    from peregrine.backends.linux import desktop, nested
except (ImportError, ValueError):
    desktop = nested = None


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def read(path):
    with open(path) as f:
        return f.read()


@unittest.skipIf(nested is None, "needs the Linux backend")
class FilesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.at = lambda *path: os.path.join(folder.name, *path)

    def test_the_users_settings_are_linked_and_plasmas_are_not(self):
        real, own = self.at("real"), self.at("own")
        for name in ("katerc", "plasmashellrc", "plasmarc", "kwinrc", "google-chrome/x", "gtk-3.0/settings.ini", "kwalletrc"):
            write(os.path.join(real, name), "user")
        nested.farm(real, own, nested.OWN["config"], nested.COPIED)
        self.assertEqual(sorted(os.listdir(own)), ["google-chrome", "gtk-3.0", "katerc", "plasmarc"])
        self.assertEqual([n for n in sorted(os.listdir(own)) if os.path.islink(os.path.join(own, n))], ["google-chrome", "katerc"])
        write(os.path.join(own, "plasmarc"), "changed here")
        write(os.path.join(own, "gtk-3.0", "settings.ini"), "changed here")
        self.assertEqual((read(real + "/plasmarc"), read(real + "/gtk-3.0/settings.ini")), ("user", "user"))
        os.unlink(real + "/katerc")
        nested.farm(real, own, nested.OWN["config"], nested.COPIED)     # the next start
        self.assertEqual((os.path.lexists(own + "/katerc"), read(own + "/plasmarc")), (False, "changed here"))

    def test_browsers_get_a_profile_and_snaps_the_users_bus(self):
        change = lambda command: nested.changed(command, "/own")
        self.assertEqual(change("/usr/bin/google-chrome-stable %U"),
                         "/usr/bin/google-chrome-stable --user-data-dir=/own/google-chrome --no-first-run %U")
        self.assertEqual(change("firefox %u"), "firefox --no-remote --profile /own/firefox %u")
        self.assertEqual(change("kate -b %U"), "kate -b %U")
        with mock.patch.dict(os.environ, {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/user/bus", "HOME": "/h"}):
            self.assertEqual(change("/snap/bin/firefox %u"), "env DBUS_SESSION_BUS_ADDRESS=unix:path=/user/bus /snap/bin/firefox "
                             "--no-remote --profile /h/snap/firefox/common/peregrine %u")
            self.assertEqual(change("env A=b /snap/bin/code %F"), "env A=b DBUS_SESSION_BUS_ADDRESS=unix:path=/user/bus /snap/bin/code %F")

    def test_the_menu_has_only_what_changes(self):
        first, second, own = self.at("a"), self.at("b"), self.at("own")
        write(first + "/chromium.desktop", "[Desktop Entry]\nExec=chromium %U\nDBusActivatable=true\nName=C\n")
        write(second + "/chromium.desktop", "[Desktop Entry]\nExec=/other/chromium %U\n")
        write(second + "/kate.desktop", "[Desktop Entry]\nExec=kate\n")
        nested.menu(own, [first, second, self.at("none")], self.at("profiles"))
        self.assertEqual(os.listdir(own), ["chromium.desktop"])
        self.assertEqual(read(own + "/chromium.desktop"),
                         f"[Desktop Entry]\nExec=chromium --user-data-dir={self.at('profiles')}/chromium --no-first-run %U\nName=C\n")
        self.assertTrue(os.path.isdir(self.at("profiles", "chromium")))

    def test_its_programs_know_only_its_own_desktop(self):
        n = nested.Nested(self.at("run"), self.at("home"))
        with mock.patch.dict(os.environ, {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0", "PEREGRINE_X": "1", "XDG_RUNTIME_DIR": "/run/u"}):
            env = n.environment()
        self.assertFalse({"DISPLAY", "WAYLAND_DISPLAY", "PEREGRINE_X"} & set(env))
        self.assertEqual((env["DBUS_SESSION_BUS_ADDRESS"], env["XDG_RUNTIME_DIR"], env["PULSE_SERVER"]),
                         (f"unix:path={self.at('run')}/bus", self.at("run"), "unix:/run/u/pulse/native"))

    def test_only_its_own_programs_are_ended(self):
        n = nested.Nested(self.at("run"), self.at("home"))
        os.makedirs(self.at("run"))
        sleep = lambda **env: subprocess.Popen([sys.executable, "-c", "import time; print(1, flush=True); time.sleep(60)"],
                                               env={**os.environ, **env}, stdout=subprocess.PIPE)
        ours, other = sleep(**{nested.MARK: self.at("run")}), sleep(**{nested.MARK: self.at("run2")})
        for p in (ours, other):
            self.addCleanup(lambda p=p: (p.kill(), p.wait(), p.stdout.close()))
            p.stdout.readline()
        write(n.state, json.dumps({"kwin": (ours.pid, nested.start_time(ours.pid))}))
        self.assertTrue(n.alive())
        n.stop()
        self.assertEqual((ours.wait(5), other.poll(), n.alive()), (-15, None, False))
        write(n.state, json.dumps({"kwin": (other.pid, "1")}))      # its number is another program's by now
        self.assertFalse(n.alive())


@unittest.skipIf(desktop is None, "needs the Linux backend")
class WhereTest(unittest.TestCase):
    def setUp(self):
        d = self.d = desktop.Desktop.__new__(desktop.Desktop)
        d.move_lock, d.script_lock, d.scripts, d.watching, d.session, d.sink = threading.Lock(), threading.RLock(), {}, None, None, None
        d.connect_lock, d.tries, d.refused = threading.RLock(), 0, ""
        d.bus, d.size, d.origin, d.rect, d.frame_size = "user", (2560, 1440), (0, 0), (100, 0, 1000, 1000), (500, 500)
        d.close = lambda: None

    def test_live_watch_on_its_own_desktop_and_back(self):
        from peregrine import actions, sight
        from peregrine.live import Live
        d = self.d
        d._kwin = lambda js, bus: json.dumps([["DP-3", 2560, 0, 2560, 1440]])
        d.own = mock.Mock(pids={"kwin": 1})
        d.own.alive.return_value = False
        d._visible, d._reach = mock.Mock(), mock.Mock()
        d.glimpse = mock.Mock(return_value=b"first frame")
        d.rect, d.frame_size = (0, 0, 2560, 1440), (2560, 1440)
        d.move_to("DP-3")
        _, (seconds, what, *area) = actions.parse('live 30 "the printer\'s status and queue appear" 0 136 1400 400')
        watch = Live(d, seconds, what, area)
        self.assertIsInstance(watch.spot, sight.Spot)
        self.assertEqual(watch.spot, (0, 136, 1400, 400))
        d.glimpse.assert_called_once_with(watch.spot)
        d.move_to("")
        self.assertEqual(Live(d, seconds, what).spot, d.rect)

    def test_marks_are_drawn_on_the_monitor_it_is_on(self):
        self.assertEqual((self.d.shown(), self.d.monitors()), (self.d.place(), []))
        self.d.monitor, self.d.monitor_geometry = "DP-3", ("DP-3", 2560, 0, 2560, 1440)
        self.assertEqual(self.d.place()["origin"], (100, 0))
        self.assertEqual((self.d.shown()["origin"], self.d.shown()["stream"]), ((2660, 0), ((2560, 0), (2560, 1440))))
        self.assertEqual(self.d.monitors(), [("DP-3", 0, 0, 2560, 1440)])

    def test_an_absent_monitor_is_told_and_the_users_desktop_is_not_used(self):
        self.d._kwin = lambda js, timeout=1.0, bus=None: json.dumps([["DP-2", 0, 0, 10, 10]])
        with self.assertRaisesRegex(RuntimeError, "DP-9"):
            self.d.move_to("DP-9")
        self.assertEqual(self.d.monitor, "DP-9")
        with self.assertRaisesRegex(RuntimeError, "DP-9"):
            self.d.connect()

    def test_a_desktop_that_cannot_be_seen_is_told(self):
        self.d.monitor, self.d.called = "DP-3", "the right monitor"
        answers = ["it is minimized", ""]
        self.d._kwin = lambda js, timeout=1.0, bus=None: answers.pop(0)
        self.d._visible(1)                                              # shown a moment later
        self.d._kwin = lambda js, timeout=1.0, bus=None: "it is minimized"
        with self.assertRaisesRegex(RuntimeError, "cannot be seen on the right monitor: it is minimized"):
            self.d._visible(1, seconds=0)

    def test_what_a_person_calls_a_monitor(self):
        side, stacked = [("DP-3", 2560, 0, 2560, 1440), ("DP-2", 0, 0, 2560, 1440)], [("A", 0, 0, 10, 10), ("B", 0, 10, 10, 10)]
        self.assertEqual([spoken(n, side) for n in ("DP-2", "DP-3", "DP-9")], ["the left monitor", "the right monitor", "the monitor DP-9"])
        self.assertEqual([spoken(n, stacked) for n in "AB"], ["the upper monitor", "the lower monitor"])
        self.assertEqual(spoken("A", stacked[:1]), "the monitor A")

    def test_a_window_that_stays_keeps_the_desktop(self):
        own = self.d.own = mock.Mock()
        self.d.monitor, self.d.far = "DP-3", mock.Mock()
        self.d.far.is_closed.return_value = False
        for answer in (None, json.dumps(["Untitled *"])):          # no answer counts as a window
            self.d._kwin = lambda js, timeout=1.0, bus=None: answer
            with mock.patch.object(desktop.time, "sleep"), mock.patch.object(desktop.time, "monotonic", side_effect=range(0, 1000, 3)):
                with self.assertRaisesRegex(RuntimeError, "did not close"):
                    self.d.move_to("")
            self.assertEqual((self.d.monitor, self.d.own), ("DP-3", own))
        own.stop.assert_not_called()
        self.d._kwin = lambda js, timeout=1.0, bus=None: "[]"
        self.d.move_to("")
        own.stop.assert_called_once()
        self.assertEqual((self.d.monitor, self.d.own, self.d.far, self.d.at), ("", None, None, "user"))

    def test_each_script_gets_a_number_of_its_own(self):
        """KWin numbers a script by how many are loaded, and runs whichever took the number first."""
        loaded, paths, ran = [], {}, []

        def call(dest, path, iface, method, args=None, timeout=5000, bus=None):
            if method == "loadScript":
                name = args.unpack()[1]
                loaded.append(name)
                paths.setdefault(len(loaded) - 1, name)
                return (len(loaded) - 1,)
            if method == "unloadScript":
                name = args.unpack()[0]
                loaded.remove(name)
                for n in [n for n, owner in paths.items() if owner == name]:
                    del paths[n]
            if method == "run":
                ran.append(paths[int(path.rsplit("Script", 1)[1])])
        self.d._call = call
        first, second = self.d._load("1"), self.d._load("2")
        self.d._unload(first)
        third = self.d._load("3")
        self.assertEqual((ran, loaded), ([first, second, third], [second, third]))

    def test_a_script_of_a_desktop_that_ended_is_forgotten(self):
        def gone(*_, **__):
            raise desktop.GLib.Error("The connection is closed")
        self.d._call, self.d.scripts = gone, {"a": 1, "b": 2}
        self.d._unload("a", "its own bus")
        self.assertEqual(self.d.scripts, {"b": 2})
        with self.assertRaises(desktop.GLib.Error):
            self.d._unload("b", "user")


if __name__ == "__main__":
    unittest.main()
