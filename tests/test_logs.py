"""Keeping the last run's logs when Peregrine starts again."""
import os, tempfile, time, unittest
from unittest import mock
from peregrine import app, logs


class LogsTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.home, True)
        state = os.path.join(self.home, ".local", "state", "peregrine")
        os.makedirs(state)
        self.log = os.path.join(state, "peregrine.log")
        for patch in (mock.patch.dict(os.environ, HOME=self.home, PEREGRINE_BACKEND="fake"),
                      mock.patch.object(logs, "FOLDER", os.path.join(self.home, "peregrine-logs")),
                      mock.patch.object(logs, "STARTED", os.path.join(state, "started")),
                      mock.patch.object(logs, "EXTRA", [os.path.join(state, "peregrine.log.old")])):
            patch.start()
            self.addCleanup(patch.stop)
        self.spawned = []

    def write(self, text, path=None):
        with open(path or self.log, "w") as f:
            f.write(text)

    def set_aside(self, now):
        return logs.set_aside(self.log, now, self.spawned.append)

    def test_nothing_to_keep_the_first_time_or_after_an_empty_run(self):
        self.assertIsNone(self.set_aside(1000.0))
        self.write("")
        self.assertIsNone(self.set_aside(2000.0))
        self.assertEqual((self.spawned, open(logs.STARTED).read()), ([], "2000.000"))

    def test_setting_aside_is_quick_and_the_copying_is_left_to_a_program_of_its_own(self):
        self.write("x" * 5_000_000)
        with open(logs.STARTED, "w") as f:
            f.write("1000.5")
        begin = time.monotonic()
        folder = self.set_aside(time.mktime((2026, 12, 22, 18, 48, 6, 0, 0, -1)))
        self.assertLess(time.monotonic() - begin, 0.1)
        self.assertEqual(os.path.basename(folder), "peregrine-restart-2026-12-22-184806")
        self.assertFalse(os.path.exists(self.log))                  # the new run starts a new one
        argv, = self.spawned
        self.assertEqual(argv[-4:], [folder, self.log + ".2026-12-22-184806", "1000.500", argv[-1]])
        self.assertTrue(os.path.exists(argv[-3]))

    def test_the_folder_is_laid_out_like_the_ones_kept_by_hand(self):
        self.write("18:48:39.081   watch 1 0 0 270 418\nkey sk-ant-api03-abcdefghijklmnop and token=abcdef1234567890\n")
        self.write("older\n", logs.EXTRA[0])
        self.write("x", os.path.join(self.home, ".local", "state", "peregrine", "portal-token"))
        folder = self.set_aside(5000.0)
        logs.keep(*self.spawned[0][-4:], records={"kwin": "a\nb\n", "pipewire": ""})
        files = sorted(os.path.relpath(os.path.join(d, n), folder) for d, _, ns in os.walk(folder) for n in ns)
        self.assertEqual(files, ["MANIFEST.txt", "NOTE.txt", "files/local/state/peregrine/peregrine.log",
                                 "files/local/state/peregrine/peregrine.log.old", "journal/kwin.log", "journal/pipewire.log"])
        kept = open(os.path.join(folder, "files/local/state/peregrine/peregrine.log")).read()
        self.assertIn("watch 1 0 0 270 418", kept)
        self.assertNotIn("abcdefghijklmnop", kept)
        self.assertNotIn("abcdef1234567890", kept)
        manifest = open(os.path.join(folder, "MANIFEST.txt")).read()
        self.assertIn("files/local/state/peregrine/peregrine.log\n  from ~/.local/state/peregrine/peregrine.log,", manifest)
        self.assertIn("2 secrets removed", manifest)
        self.assertIn("journal/kwin.log\n  from the system's records since", manifest)
        self.assertIn("2 entries, 0 secrets removed", manifest)
        self.assertIn("Left out, as it may hold a secret: ~/.local/state/peregrine/portal-token", manifest)
        self.assertIn("Peregrine started again on", open(os.path.join(folder, "NOTE.txt")).read())
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.log))), ["peregrine.log.old", "portal-token", "started"])

    def test_the_real_program_keeps_it_by_itself(self):
        self.write("the run before\n")
        folder = logs.set_aside(self.log, 6000.0)
        end = time.monotonic() + 20
        while not os.path.exists(os.path.join(folder, "NOTE.txt")):
            self.assertLess(time.monotonic(), end, "the folder never came")
            time.sleep(0.05)
        self.assertEqual(open(os.path.join(folder, "files/local/state/peregrine/peregrine.log")).read(), "the run before\n")

    def test_only_the_newest_stay_and_clearing_the_history_takes_them_all(self):
        for n in range(logs.KEEP + 3):
            os.makedirs(os.path.join(logs.FOLDER, f"{logs.NAME}2026-12-{n + 1:02d}-000000"))
        os.makedirs(os.path.join(logs.FOLDER, "my own notes"))
        logs.prune()
        self.assertEqual([os.path.basename(p)[-17:-7] for p in logs.saved()][:1], ["2026-12-04"])
        self.assertEqual(len(logs.saved()), logs.KEEP)
        logs.forget()
        self.assertEqual(os.listdir(logs.FOLDER), ["my own notes"])

    def test_what_counts_as_a_secret(self):
        for text in ("sk-ant-api03-AAAAAAAAAAAAAAAA", "password: hunter22hunter", "Authorization: Bearer abcdefghijklmnopqrstu",
                     "ghp_abcdefghijklmnopqrstuvwxyz", '"api_key": "abcd1234efgh5678"'):
            out, count = logs.scrub(text)
            self.assertEqual(count, 1, text)
            self.assertIn("[removed]", out)
        for text in ("first text 1.11s, 0 tokens", "about 5000 tokens in all", "the portal-token file", "say \"sk is fine\""):
            self.assertEqual(logs.scrub(text), (text, 0))


class StartTest(unittest.TestCase):
    def test_a_start_keeps_the_old_log_before_it_begins_a_new_one(self):
        home = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, home, True)
        log, seen = os.path.join(home, "peregrine.log"), []
        with open(log, "w") as f:
            f.write("before")
        link = mock.Mock(running=mock.Mock(return_value=True))
        begin = lambda *_, stdout, **__: stdout.write(app.READY) and mock.Mock(**{"poll.return_value": None})
        with mock.patch.object(app, "LOG", log), mock.patch.object(app.subprocess, "Popen", begin), \
                mock.patch.object(app.logs, "set_aside", lambda path: seen.append((path, open(path).read()))):
            app.start_in_background(link, "--window")
        self.assertEqual(seen, [(log, "before")])


if __name__ == "__main__":
    unittest.main()
