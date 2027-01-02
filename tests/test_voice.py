import os, subprocess, sys, time, unittest
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine.app import parse_setting
from peregrine import actions
from peregrine.voice import hushes, LAG, PREROLL, TAIL, WAKE, Interruption, Voice, events, is_echo, murmur, phantom, stops, strip_echo, switch, without_echo

SAID = "Firefox is open on the results page for peregrine falcons."


class VoiceTest(unittest.TestCase):
    def test_a_misheard_word_or_two_at_the_start_is_an_echo(self):
        """26 December: "Partly, sir" came back as "partly so" and "Partly served.", which cut the answer off."""
        said = "Partly, sir. They're kept to save time"
        for heard in ("partly so", "Partly served.", "Partly, sir."):
            ear = Interruption()
            self.assertEqual([ear.check(heard, said) for _ in range(3)], [False] * 3, heard)
            self.assertEqual(without_echo(heard, said, 0, None), "", heard)
        for heard in ("Partly stop", "Partly wrong", "stop", "Wait, why?", "You're getting", "no, keep them", "It's free."):
            ear = Interruption()
            self.assertTrue(any([ear.check(heard, said) for _ in range(2)]), heard)

    def test_its_own_voice_is_ignored(self):
        self.assertTrue(is_echo("Firefox is open on the results page", SAID))
        self.assertTrue(is_echo("firefox is opened on the results", SAID))     # a mishearing
        self.assertFalse(is_echo("now search for golden eagles", SAID))

    def test_an_answer_may_repeat_the_question(self):
        """21 December, 13:09: twice the user's "commit and push" was taken for Peregrine's own last words."""
        for heard, said in (("Yeah, commit and push. This is working well.", "It wants to know whether it should commit and push."),
                            ("I did. It's just it didn't pick it up. I said commit and push. This is working well.",
                             "Say the word and I'll tell it to commit and push.")):
            self.assertNotIn("commit and push", strip_echo(heard, said))         # what went wrong
            for stopped in (0.2, 0.8):      # its voice ended before they were noticed, or just after
                self.assertEqual(without_echo(heard, said, 0.0, stopped), heard, (heard, stopped))
        self.assertEqual(without_echo("Commit and push.", "should it commit and push?", 0.0, 0.3), "Commit and push.")

    def test_once_it_stops_its_echo_can_only_come_first(self):
        said = "should it commit and push?"
        self.assertEqual(without_echo("commit and push.", said, 0.0, 1.0), "")             # its voice set it off
        self.assertEqual(without_echo("and push. Yes, do it.", said, 0.0, 0.8), "Yes, do it.")
        self.assertEqual(without_echo("and push. Yes, do it.", said, 0.0, 0.3), "Yes, do it.")
        self.assertEqual(without_echo("Firefox is opened on the results", SAID, 0.0, 1.5), "")     # misheard, all of it
        self.assertEqual(without_echo("Commit and push.", said, 2.0, 1.5), "Commit and push.")       # silent by then
        self.assertEqual(without_echo("Commit and push.", "", 0.0, None), "Commit and push.")

    def test_while_it_talks_the_echo_may_be_anywhere(self):
        self.assertEqual(without_echo("Open Kate. Firefox is open on the", SAID, 0.0, None), "Open Kate.")
        self.assertEqual(without_echo("Firefox is open on the results page", SAID, 0.0, None), "")
        for heard in ("The lamp turns. Tell me more about the lamp, please", "The lamp turns slowly."):     # they cut in: as before
            old = "" if is_echo(heard, "The lamp turns slowly.", sure=True) else strip_echo(heard, "The lamp turns slowly.", True)
            self.assertEqual(without_echo(heard, "The lamp turns slowly.", 0.0, 5.0, hold=True), old, heard)

    def test_when_its_voice_died_away(self):
        v = Voice(lambda e: None)
        self.assertEqual(v.stopped(), 0.0)                  # it has said nothing
        v.speaking = True
        self.assertIsNone(v.stopped())
        v.speaking, v.played = False, [(10.0, 12.5, "Done.")]
        self.assertAlmostEqual(v.stopped(), 12.5 + LAG + TAIL)
        self.assertEqual(PREROLL, 0.5)                      # as stt_worker keeps from before the voice is noticed

    def test_stop_is_told_from_other_requests(self):
        for heard in ("Stop.", "results page for stop", "Peregrine falcons. Be quiet, please"):
            self.assertTrue(stops(heard, SAID), heard)
        for heard in ("no close that window instead", "the results no close that window instead", "stop the music",
                      "open on the result page four", "wait for the build"):
            self.assertFalse(stops(heard, SAID), heard)

    def test_the_words_for_quiet(self):
        for text in ("Be quiet.", "Hey Peregrine, shut up!", "Shut up, Peregrine.", "Stop talking.", "Please stop speaking now", "Shh.", "Hush.",
                     "Quiet, please.", "You can be quiet now", "Keep quiet for a while.", "Silence!"):
            self.assertTrue(hushes(text), text)
            self.assertTrue(stops(text, SAID), text)
        for text in ("Enough.", "Stop.", "Stop listening.", "Is it quiet there?", "Stop talking to Dana", "Shut up the shop", "Quiet the fans",
                     "Shutting up, sir", ""):
            self.assertFalse(hushes(text), text)

    def test_what_is_said_over_it_is_heard(self):
        self.assertEqual(strip_echo("results page. No, close it", SAID), "No, close it")
        self.assertEqual(strip_echo("Open Kate. Firefox is open on the", SAID), "Open Kate.")
        self.assertEqual(strip_echo("The second page, please", SAID), "The second page, please")
        both = "Firefox is opened on the results page for peregrine falcons open kate"
        self.assertFalse(is_echo(both, SAID))
        self.assertEqual(strip_echo(both, SAID), "open kate")

    def test_the_user_may_use_its_words(self):
        said = "A lighthouse has a strong lamp. The lamp turns all night."
        for heard in ("tell me how a lighthouse works", "tell me more about the lamp"):
            self.assertEqual(strip_echo(heard, said, True), heard)
            self.assertEqual(strip_echo("The lamp turns. " + heard, said, True), heard)

    def test_yes_is_not_an_echo_of_the_question(self):
        self.assertFalse(is_echo("Yes", "Send the email to Bob"))

    def test_cutting_in(self):
        ear = Interruption()
        for heard in ("Firefox is open on", "fox is opened on the results", "on the results page for pere", "peregrine falcons"):
            self.assertFalse(ear.check(heard, SAID), heard)
        self.assertFalse(ear.check("results page for pair", SAID))             # a word cut in half...
        self.assertFalse(ear.check("page for peregrine falcons", SAID))        # ...is gone the next time
        self.assertFalse(ear.check("page for peregrine no", SAID))
        self.assertTrue(ear.check("peregrine no wait", SAID))
        for heard, said in (("He is the red bought", "Here's the red boat:"), ("The winner is the code. Stop.", "The winner is the Coder, stopped by rain")):
            self.assertFalse(ear.check(heard, said) or ear.check(heard, said), heard)

    def test_drowned_out_by_the_user(self):
        for heard, cut in (("Wait.", True), ("Skip that and play some music.", True), ("Thank you.", False)):
            ear = Interruption()
            self.assertFalse(ear.check("Firefox is open on", SAID))
            self.assertEqual(ear.check(heard, SAID), cut, heard)
        self.assertFalse(Interruption().check("He is the author.", SAID))     # nothing clear to compare it with yet

    def test_a_misheard_word_is_not_an_answer(self):
        said = "Here's the first sonata on piano, played by Anna Jackson."
        self.assertTrue(is_echo("Here's the first sonata on piano, played by banana necks.", said, sure=False))
        self.assertFalse(is_echo("Here's the first sonata on piano, played by Anna Jackson. Yes.", said, sure=False))
        self.assertFalse(is_echo("Here's the first sonata on piano, played by Anna Jackson. Louder, please.", said, sure=False))

    def voice(self):
        events, v = [], Voice(lambda e: events.append(e))
        v._start, v._send = (lambda: None), (lambda o: None)
        v.say("One is here. Two is a longer sentence. Three.", "x", 1)
        v._event({"ev": "start", "text": "One is here.", "secs": 1})
        v._event({"ev": "start", "text": "Two is a longer sentence.", "secs": 1})
        now = time.monotonic()
        v.played = [(now - 1.5, now - 0.5, "One is here."), (now - 0.5, now + 0.5, "Two is a longer sentence.")]
        return v

    def test_a_late_start_cannot_replace_the_next_reply(self):
        v = self.voice()
        old = v.n
        v.stop()
        v.say("New reply.", "x", 1)
        v._event({"ev": "start", "n": old, "text": "Old reply.", "secs": 2})
        v._event({"ev": "done", "n": old})
        self.assertTrue(v.speaking)
        self.assertEqual(v.next, 0)
        v._event({"ev": "start", "n": v.n, "text": "New reply.", "secs": 2})
        self.assertEqual(v.played[-1][2], "New reply.")

    def test_it_knows_how_far_it_got(self):
        v = self.voice()
        v.stop(hold=True)
        self.assertEqual(v.cut, ("One is here. Two is a", ["longer sentence. Three."]))
        v.say("Four.", "x", 1)                  # held back: the user is talking
        self.assertFalse(v.speaking)
        self.assertEqual(v.rest(), "longer sentence. Three. Four.")
        self.assertEqual((v.hold, v.rest()), (False, ""))

    def test_it_picks_up_at_the_word(self):
        """By the times of the words: here the first one is drawn out."""
        for t, heard, rest in ((0.3, "", "Well, that is a story."), (1.2, "Well, that", "is a story."), (1.39, "Well, that is a", "story."), (1.97, "Well, that is a story.", "")):
            v = self.voice()
            v.text, v.next = "Well, that is a story. Bye.", 22
            v.at, v.marks = 0, [[0, 0], [0.9, 6], [1.0, 11], [1.3, 14], [1.4, 16]]
            v.played = [(time.monotonic() - t - 0.1, time.monotonic() - t + 1.9, "Well, that is a story.")]
            v.stop(hold=True)
            self.assertEqual((v.cut[0], v.rest()), (heard, f"{rest} Bye.".strip()))

    def test_a_yes_is_an_answer_only_once_it_asks(self):
        v, now = self.voice(), time.monotonic()
        self.assertFalse(v.answering(now, True))            # "Three." is to come
        v.text = "One is here. Two is a longer sentence."
        self.assertEqual([v.answering(now - 1, True), v.answering(now, True), v.answering(now, False)], [False, True, False])
        v.text = "One is here. Two is a longer sentence?"
        self.assertTrue(v.answering(now, False))

    def test_a_yes_counts_once_the_action_was_read_out(self):
        asked = "I'll send Sam a message saying the build is fixed, with how to check it."
        v = Voice(lambda e: None)
        v._start, v._send = (lambda: None), (lambda o: None)
        v.say("Here is the draft. " + asked, "x", 1)
        v._event({"ev": "start", "text": "Here is the draft.", "secs": 1.0})
        now = time.monotonic()
        self.assertFalse(v.answers(now + 9, asked))                 # it has not come to the question
        words = [m.start() for m in __import__("re").finditer(r"\S+", asked)]
        v._event({"ev": "start", "text": asked, "secs": 5.0, "marks": [[i * 0.3, at] for i, at in enumerate(words)]})
        now = time.monotonic()
        self.assertEqual([v.answers(now + t, asked) for t in (0.3, 1.0, 2.2, 4.0)], [False, False, True, True])
        v.stop(True)                                                # cut off at once: it cannot have been heard later
        self.assertFalse(v.answers(now + 4, asked))

    def test_it_waits_while_the_user_talks(self):
        v = Voice(lambda e: None)
        v._start, v._send = (lambda: None), (lambda o: None)
        v.wait()
        v.say("Here you are.", "x", 1)
        self.assertEqual((v.speaking, v.unheard, v.cut), (False, True, ("", ["Here you are."])))
        self.assertEqual((v.rest(), v.hold), ("Here you are.", False))

    def test_murmurs_and_phantoms_do_not_stop_it(self):
        for heard in ("Yeah.", "Mm-hm.", "Uh-huh.", "Okay.", "Yeah, yeah, yeah.", "Mm.", "Ha ha ha.", "Thank you.", "Oh, nice.", "All right", "Got it.", "you", "You. You."):
            self.assertTrue(murmur(heard) or phantom(heard), heard)
            ear = Interruption()
            for text in ("Firefox is open on", heard, heard, "results page " + heard, "results page " + heard):
                self.assertFalse(ear.check(text, SAID), text)
        for heard in ("No.", "Wait.", "Yeah, but not there", "Okay, go back", "Right here, look", "Could you", "Hello?"):
            self.assertFalse(murmur(heard) or phantom(heard), heard)
            ear = Interruption()
            ear.check(heard, SAID)
            self.assertTrue(ear.check(heard, SAID), heard)

    def test_it_waits_longer_after_half_a_sentence(self):
        for text in ("Yes.", "Stop.", "no", "Scroll down."):
            self.assertEqual(actions.patience(text), actions.QUICK, text)
        for text in ("Go to the settings page.", "Is the kettle on?", "You look great in that hat."):
            self.assertEqual(actions.patience(text), actions.NORMAL, text)
        for text in ("Where is the, uh...", "Then you have to walk to", "And the.", "It is nearly right, but.", "Scroll down and then go to the blue folder"):
            self.assertEqual(actions.patience(text), actions.UNFINISHED, text)

    def test_the_wait_is_a_setting(self):
        self.assertEqual(parse_setting("wait=800"), ("wait", 800))
        for bad in ("wait=200", "wait=3500", "wait=fast", "wait=1.5"):
            with self.assertRaisesRegex(ValueError, "milliseconds", msg=bad):
                parse_setting(bad)
        for normal in (0.3, 0.5, 1.1, 2.5):
            self.assertAlmostEqual(actions.patience("Is the kettle on?", normal), normal)
            self.assertAlmostEqual(actions.patience("Then you have to walk to", normal), normal + actions.LONGER)
            self.assertAlmostEqual(actions.patience("Yes.", normal), min(actions.QUICK, normal))

    def test_the_workers_start_as_scripts(self):
        """As the app starts them: from inside peregrine/, where they must find the backend and Python's own modules."""
        folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "peregrine")
        for worker, call in (("stt_worker", "print(w.audio.microphone())"), ("tts_worker", "print(w.audio.tts_providers())")):
            code = (f"import sys; sys.path.insert(0, {folder!r}); "       # where Python puts a script's own folder
                    f"import {worker} as w, platform; platform.system(); " + call)
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd="/", env={**os.environ, "PEREGRINE_BACKEND": "fake"})
            if "No module named 'numpy'" in out.stderr:
                self.skipTest("this Python has no numpy; the workers' own Python does")
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("fake" if worker == "stt_worker" else "CPUExecutionProvider", out.stdout)

    def test_events_from_two_threads_stay_whole_lines(self):
        """The speech worker answered "wait" on one thread as it said "ready" on another, and the two came on one line:
        the app stopped reading it, and speech stayed "loading" until Peregrine was started again."""
        folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "peregrine")
        for worker in ("stt_worker", "tts_worker"):
            code = (f"import sys, threading; sys.path.insert(0, {folder!r}); import {worker} as w\n"
                    "def burst(ev):\n    for _ in range(3000): w.emit(ev, ms=900)\n"
                    "ts = [threading.Thread(target=burst, args=(e,)) for e in ('wait', 'ready', 'start')]\n"
                    "[t.start() for t in ts]; [t.join() for t in ts]")
            out = subprocess.run([sys.executable, "-u", "-c", code], capture_output=True, text=True, cwd="/",
                                 env={**os.environ, "PEREGRINE_BACKEND": "fake"})       # -u: as the app starts them
            if "No module named 'numpy'" in out.stderr:
                self.skipTest("this Python has no numpy; the workers' own Python does")
            self.assertEqual(out.returncode, 0, out.stderr)
            lines = out.stdout.splitlines()
            self.assertEqual(len(lines), 9000, worker)
            self.assertEqual([len(events(line)) for line in lines], [1] * 9000, worker)
            self.assertTrue(all(line.startswith('{"ev": ') and line.endswith("}") for line in lines), worker)

    def test_the_end_of_what_was_stopped_is_not_the_end_of_what_came_next(self):
        heard, sent = [], []
        v = Voice(heard.append)
        v._start, v._send = lambda: None, sent.append
        v.say("One.", "bm_george", 1)
        v.stop()
        v.say("Two.", "bm_george", 1)
        numbers = [o["n"] for o in sent if "say" in o]
        v._event({"ev": "done", "n": numbers[0]})
        self.assertEqual((v.speaking, heard), (True, []))
        v._event({"ev": "done", "n": numbers[1]})
        self.assertEqual((v.speaking, len(heard)), (False, 1))

    def test_a_merged_line_still_gives_its_events(self):
        self.assertEqual(events('{"ev": "ready"}\n'), [{"ev": "ready"}])
        self.assertEqual(events('{"ev": "wait", "ms": 900}{"ev": "ready"}\n'), [{"ev": "wait", "ms": 900}, {"ev": "ready"}])
        self.assertEqual(events("\n"), [])
        self.assertEqual(events('{"ev": "done"} not json\n'), [{"ev": "done"}])      # printed, not raised
        self.assertEqual(events("[1, 2]\n"), [])


    def test_the_speech_worker_takes_the_wait(self):
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "peregrine"))
        try:
            import stt_worker
        except ImportError as e:            # it needs the speech libraries of .venv only to run, not to be imported
            self.skipTest(str(e))
        out = []
        stt_worker.emit = lambda ev, **kw: out.append((ev, kw))
        for line, ms in (("wait 800\n", 800), ("wait 50", 300), ("wait 9000", 3000)):
            stt_worker.command(line)
            self.assertEqual((stt_worker.wait[0], out[-1]), (ms / 1000, ("wait", {"ms": ms})))
        stt_worker.command("cut")
        self.assertTrue(stt_worker.cut.is_set())

    def test_only_words_spoken_lately_can_be_its_own(self):
        v = self.voice()
        self.assertNotIn("Three", v.recent(time.monotonic() - 1))
        self.assertIn("One is here", v.recent(time.monotonic() - 3))
        v.stop()
        self.assertNotIn("sentence", v.recent(time.monotonic() - 3))
        self.assertEqual(v.recent(time.monotonic() + 2), "")

    def test_a_late_transcript_is_still_its_own(self):
        """It must not answer itself when the text comes more than 1.5 s after the end."""
        v, now = Voice(lambda e: None), time.monotonic()
        said = "Moved it to the other folder. Let's hope that nobody misses it before the weekend."
        v.played, v.ended = [(now - 8, now - 4, said)], now - 4
        self.assertTrue(is_echo("Move it to the other folder. Let's hope that nobody misses it before the weekend.", v.recent(now - 8.3)))

    def test_wake(self):
        self.assertEqual(WAKE.match("Hey Peregrine, open Firefox.")[1], "open Firefox.")
        self.assertEqual(WAKE.match("Perry?")[1], "")
        self.assertIsNone(WAKE.match("I saw a peregrine today"))

    def test_switching_listening(self):
        for text in ("Stop listening.", "Peregrine, stop listening for a while", "Turn your listening off, please", "turn off the mic", "Go to sleep"):
            self.assertEqual(switch(text), "pause", text)
        for text in ("Start listening.", "Hey Peregrine, start listening again", "Okay, Perrin, resume listening", "turn listening back on", "Wake up!"):
            self.assertEqual(switch(text), "resume", text)
        for text in ("stop", "Hey Peregrine", "I told her to start listening", "start listening to the podcast", "stop listening to music", "turn listening", "", "listening"):
            self.assertIsNone(switch(text), text)

    def test_settings(self):
        self.assertEqual(parse_setting("voice=off"), ("voice", False))
        self.assertEqual(parse_setting("voice_speed=1.3"), ("voice_speed", 1.3))
        self.assertEqual(parse_setting("effort=high"), ("effort", "high"))
        for bad in ("effort=huge", "effort=", "voice=maybe", "model=x", "nope=on", "voice_speed=9"):
            with self.assertRaises(ValueError):
                parse_setting(bad)


if __name__ == "__main__":
    unittest.main()
