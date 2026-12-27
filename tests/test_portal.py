"""One portal session at a time, on the Linux backend, against a portal of the test's own.

On 2026-12-27 Peregrine's listening and a request asked for the screen in the same moment as it woke. Each opened a
session, and the one not used stayed open after its permission request had run out: two Remote Control icons."""
import os, tempfile, threading, time, unittest
from unittest import mock

try:
    from gi.repository import GLib
    from peregrine.backends.linux import desktop
except (ImportError, ValueError):           # not Linux, or no GStreamer
    desktop = None


class Portal:
    """Stands for the bus, with the desktop portal on it. It notes the sessions and requests that are open."""
    def __init__(self):
        self.lock, self.heard = threading.Lock(), {}
        self.sessions, self.requests, self.most, self.asked = set(), set(), 0, []
        self.codes, self.silent, self.slow, self.fails = {}, set(), 0, set()    # by method: refusals, no answers, errors

    def get_unique_name(self):
        return ":1.23"

    def signal_subscribe(self, _sender, _iface, _name, path, _arg, _flags, heard):
        self.heard[path] = heard
        return path

    def signal_unsubscribe(self, path):
        del self.heard[path]

    def call_sync(self, _dest, path, iface, method, args, *_):
        if method == "Close":
            open_ = self.sessions if iface.endswith("Session") else self.requests
            if path not in open_:
                raise GLib.Error("no such object")
            open_.remove(path)
            return GLib.Variant("()", ())
        if method in self.fails:
            raise GLib.Error("the portal is not there")
        args = args.unpack()
        self.asked.append(method)
        request = f"{desktop.PATH}/request/1_23/{args[-1]['handle_token']}"
        self.requests.add(request)
        answer = {}
        if method == "CreateSession":
            session = f"{desktop.PATH}/session/1_23/{args[0]['session_handle_token']}"
            with self.lock:
                self.sessions.add(session)
                self.most = max(self.most, len(self.sessions))
            answer = {"session_handle": session}
        if method == "Start":
            answer = {"devices": 3, "streams": [(7, {"size": (640, 360)})]}
        if method not in self.silent:
            threading.Timer(self.slow, self.answer, (request, self.codes.get(method, 0), answer)).start()
        return GLib.Variant("(o)", (request,))

    def answer(self, request, code, answer):
        self.requests.discard(request)
        said = mock.Mock()
        said.unpack.return_value = (code, answer)
        self.heard[request](None, None, None, None, None, said)

    def call_with_unix_fd_list_sync(self, _dest, _path, _iface, method, *_):
        if method in self.fails:
            raise GLib.Error("no picture for you")
        return GLib.Variant("(h)", (0,)), mock.Mock()


@unittest.skipIf(desktop is None, "needs the Linux backend")
class PortalTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(desktop, "TOKEN_FILE", os.path.join(folder.name, "token"))
        patch.start()
        self.addCleanup(patch.stop)
        self.portal = Portal()
        d = self.d = desktop.Desktop.__new__(desktop.Desktop)
        d.connect_lock, d.tries, d.refused, d.move_lock = threading.RLock(), 0, "", threading.Lock()
        d.bus, d.session, d.sink, d.paster, d.played = self.portal, None, None, mock.Mock(), []
        d._play, d._arrives = d.played.append, lambda seconds: True

    def together(self, n=2):
        """n parts connect in the same moment. Returns what each was told, "" for a success."""
        told, gate = [], threading.Barrier(n)

        def part():
            gate.wait()
            try:
                self.d.connect()
                told.append("")
            except Exception as e:
                told.append(str(e))
        parts = [threading.Thread(target=part, daemon=True) for _ in range(n)]
        for p in parts:
            p.start()
        for p in parts:
            p.join(10)
        self.assertEqual(len(told), n, "a part still waits")
        return told

    def impatient(self, seconds=0.2):
        """The user is given only so long to answer."""
        request = self.d._request
        self.d._request = lambda *a: request(*a, timeout=seconds)

    def test_parts_that_connect_together_share_one_session(self):
        self.portal.slow = 0.05
        self.assertEqual(self.together(4), [""] * 4)
        self.assertEqual((self.portal.asked.count("CreateSession"), self.portal.most, len(self.d.played)), (1, 1, 1))
        self.assertEqual(self.portal.sessions, {self.d.session})
        self.d._unshare()
        self.assertEqual((self.portal.sessions, self.d.session), (set(), None))

    def test_a_refused_request_leaves_no_session_and_is_asked_once(self):
        self.portal.slow = 0.05
        for method in ("CreateSession", "SelectDevices", "SelectSources", "Start"):
            with self.subTest(method=method):
                self.portal.codes, self.portal.asked = {method: 1}, []
                told = self.together()
                self.assertIn("you cancelled it", told[0])
                self.assertEqual(told[0], told[1])
                self.assertEqual(self.portal.asked.count(method), 1)
                self.assertEqual((self.portal.sessions, self.portal.requests, self.d.session), (set(), set(), None))

    def test_an_error_on_the_way_leaves_no_session(self):
        for method in ("SelectSources", "Start", "OpenPipeWireRemote"):
            with self.subTest(method=method):
                self.portal.fails = {method}
                with self.assertRaises(GLib.Error):
                    self.d.connect()
                self.assertEqual((self.portal.sessions, self.d.session), (set(), None))

    def test_a_request_that_runs_out_leaves_no_session_and_no_window(self):
        self.impatient()
        for method in ("CreateSession", "Start"):
            with self.subTest(method=method):
                self.portal.silent, self.portal.asked = {method}, []
                self.assertEqual(self.together(), ["the permission window was not answered"] * 2)
                self.assertEqual(self.portal.asked.count(method), 1)
                self.assertEqual((self.portal.sessions, self.portal.requests, self.d.session), (set(), set(), None))

    def test_no_picture_leaves_no_session(self):
        self.d._arrives = lambda seconds: False
        with self.assertRaisesRegex(RuntimeError, "no picture"):
            self.d.connect()
        self.assertEqual((self.portal.sessions, self.d.session), (set(), None))

    def test_after_a_failure_it_can_be_asked_again(self):
        self.portal.codes = {"Start": 1}
        with self.assertRaises(RuntimeError):
            self.d.connect()
        self.portal.codes = {}
        self.d.connect()
        self.assertEqual(self.portal.sessions, {self.d.session})
        self.d.connect()                    # already connected
        self.assertEqual(self.portal.asked.count("CreateSession"), 2)


if __name__ == "__main__":
    unittest.main()
