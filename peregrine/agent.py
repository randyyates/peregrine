"""Turns speech into actions: instant commands, early planning, steering, stopping."""
import json, queue, sys, threading, time
from . import actions

MAX_TURNS = 25


class Job:
    """One request being worked on. Planning may start before it is committed."""
    def __init__(self, text, committed, raw=None):
        self.raw, self.begun = raw or text, False       # what was just said; whether the user has noticed anything
        self.text, self.cancelled, self.go = text, threading.Event(), threading.Event()
        self.start = time.monotonic()
        if committed:
            self.go.set()

    def cancel(self):
        self.cancelled.set()
        self.go.set()


class Agent:
    def __init__(self, desktop, planner, show, recall=lambda query: "[Nothing is saved]", phrases=None, speaking=lambda: "", hints=lambda text: "", remember=lambda name, fact: None):
        self.desktop, self.planner, self.show, self.recall = desktop, planner, show, recall
        self.hints, self.remember = hints, remember     # lasting notes on apps
        self.speaking = speaking            # a note on a reply that is being read out, or that the user cut off
        self.told, self.missed = "", []     # the last such note given; what was said on both sides without the model
        self.phrases = {} if phrases is None else phrases   # replies to questions, and whether they meant yes
        self.job, self.question, self.lock = None, None, threading.RLock()
        self.jobs = queue.Queue()
        self.dropped = ""                   # what the model must be told about its last reply
        self.acting = False
        threading.Thread(target=self._loop, daemon=True).start()

    # ---- what the user says ----
    def maybe(self, text):
        """The speaker paused. Start planning, but do nothing yet."""
        with self.lock:
            if text and not self.acting and not self.question and not self._simple(text):
                whole = self._whole(text)
                self._start(whole, committed=False, raw=text)

    def resume(self):
        with self.lock:
            if self.job and not self.job.go.is_set():
                self._cancel("The user had not finished speaking. Disregard that partial request.")

    def final(self, text, early=False):
        """early: said while Peregrine was still talking, so maybe not an answer to its question. "unheard": before any
        of that could be heard, so certainly not."""
        with self.lock:
            if not text:
                return
            self.show("said", text)         # before anything it causes
            said = actions.plain(text)
            if actions.STOP.fullmatch(said):
                self.missed.append(f"The user said: {text}")
                return self.stop("Stopped")
            if self.question and early == "unheard":
                self.question[0].set()
                self._cancel("The user went on talking before your question could be heard. It was not asked.")
            elif self.question:
                self.question[1:] = text, early
                return self.question[0].set()
            if self.job and self.job.raw == text and not self.job.go.is_set():
                return self.job.go.set()    # planned already: act now
            if self.acting or self.job and self.job.begun:
                self._cancel("The user spoke while you were working. If it was not for you, carry on with the task.")
            self._start(self._whole(text), committed=True, raw=text)

    def _whole(self, text):
        """A pause in the middle of a sentence makes two requests of it. Join them while the first has had no effect."""
        job = self.job
        if not job or job.begun or not job.go.is_set() or self.acting or self.question:
            return text
        self._cancel("The user went on speaking. Disregard that partial request.")
        return f"{job.text} {text}"

    def stop(self, why):
        with self.lock:
            if self.question:
                self.question[0].set()
            self._cancel("The user stopped you. Do not continue unless asked.")
            self.show("idle", why)

    def takeover(self):
        with self.lock:
            if self.acting and not self.question:
                self.stop("You took over. Say “continue” to carry on")

    def _simple(self, text):
        return actions.STOP.fullmatch(actions.plain(text)) or actions.instant(text, self.desktop.find_app)

    def _cancel(self, note):
        if self.job:
            self.job.cancel()
            self.job, self.dropped = None, note

    def _start(self, text, committed, raw=None):
        if self.job and not self.job.go.is_set():
            self._cancel("Disregard that partial request.")
        self.job = Job(text, committed, raw)
        self.jobs.put(self.job)

    # ---- doing it ----
    def _loop(self):
        while True:
            job = self.jobs.get()
            if job.cancelled.is_set():
                continue
            try:
                self._work(job)
            except Exception as e:
                print(f"error: {e!r}", file=sys.stderr, flush=True)
                self.show("error", str(e))
            finally:
                with self.lock:
                    self.acting = False
                    if self.job is job:
                        self.job = None
                self.desktop.watch_pointer(False)
                self.show("finished", "")
            if self.jobs.empty():
                self.planner.recycle_if_long()

    def _work(self, job):
        cancelled = job.cancelled.is_set
        self.desktop.connect()
        lines = actions.instant(job.text, self.desktop.find_app)
        if lines:
            job.go.wait()
            if cancelled():
                return
            for line in lines:
                verb, args = ("wheel", [int(line.split()[1])]) if line.startswith("wheel") else actions.parse(line)
                if actions.risky(verb, args):
                    break
                self.desktop.run(verb, args, cancelled)
            else:
                self.missed.append(f"The user said: {job.text} (done already)")
                return self.show("idle", f"{job.text}  ·  {(time.monotonic() - job.start) * 1000:.0f} ms")
        self._plan(job, cancelled)

    def _plan(self, job, cancelled):
        prompt, allowed = f"{self.hints(job.text)}The user said: {job.text}", False
        answered = False                    # the user just replied to a question
        shown, clip = {"say": False}, None
        for turn in range(MAX_TURNS):
            state = {"end": None, "did": 0, "errors": []}

            def on_line(line):
                print(f"  {line}", flush=True)
                if not job.go.is_set():
                    job.go.wait()
                with self.lock:
                    if cancelled():
                        return False
                    job.begun = True
                try:
                    verb, args = actions.parse(line)
                    if getattr(self.planner, "grid", False):
                        args = actions.from_grid(verb, args, self.desktop.frame_size)
                    if verb in ("done", "ignore", "confirm", "recall", "watch"):
                        state["end"] = (verb, args)
                        return False
                    if verb == "remember":
                        return self.remember(*args)
                    if verb == "hush":
                        return self.show("hush", "")
                    if verb == "continue":
                        shown["say"] = True
                        return self.show("continue", "")
                    if verb == "pause":
                        shown["say"], state["end"] = True, (verb, args)
                        self.show("pause", "")
                        return False
                    if verb == "say":
                        shown["say"] = True
                        return self.show("say", args[0])
                    if actions.risky(verb, args) and not allowed:
                        state["end"] = ("confirm", [line, "grave"])
                        return False
                    if not self.acting:
                        self.acting = True
                        self.desktop.watch_pointer(True)
                        print(f"first action after {time.monotonic() - job.start:.2f}s", flush=True)
                    self.show("acting", line)
                    self.desktop.run(verb, args, cancelled)
                    state["did"] += 1
                except ValueError as e:
                    state["errors"].append(str(e))
                    return False

            note = self.speaking() if turn == 0 or answered else ""
            if note and note != self.told:
                prompt = f"[{note}]\n{prompt}"
            if self.dropped:
                prompt, self.dropped = f"[{self.dropped}]\n{prompt}", ""
            if self.missed:
                prompt, self.missed = "[Also said since your last reply:\n" + "\n".join(self.missed) + f"]\n{prompt}", []
            if turn == 0:
                self.show("thinking", job.text)
            first = self.planner.ask(prompt, clip or self.desktop.jpeg, on_line, cancelled)
            clip = None                     # the recording is gone once the model has had it
            print(f"turn {turn + 1}: first text {first or 0:.2f}s, {state['did']} actions", flush=True)
            if cancelled():
                return
            self.told, answered = note or self.told, False
            end = state["end"]
            if end and end[0] == "confirm":
                allowed = self._confirm(*end[1], cancelled=cancelled)
                if cancelled():
                    return
                answered = True
                prompt = f"The user said yes. Do it now. Their words: {self.answer}" if allowed else \
                    f"The user did not agree. They said: {self.answer or 'nothing'}"
                continue
            if end and end[0] == "recall":
                prompt = f"{self.recall(*end[1])}\nNow answer or continue: {job.text}"
                continue
            if end and end[0] == "watch":
                try:
                    clip = self._record(*end[1], cancelled=cancelled)
                except ValueError as e:
                    prompt = f"Nothing was recorded: {e}. Continue: {job.text}"
                    continue
                if cancelled():
                    return
                prompt = f"Those are the frames of your recording, in order. Now answer or continue: {job.text}"
                continue
            if end:
                if not shown["say"]:
                    self.show("idle", "Not for me" if end[0] == "ignore" else "Done")
                return
            if not state["did"] and not state["errors"] and shown["say"]:
                return                      # an answer or a question back
            self.desktop.settle(cancelled)
            prompt = "New screenshot. Continue the task, or write done." + \
                "".join(f"\nThat failed, and later lines were skipped: {e}" for e in state["errors"])
        self.show("error", f"Gave up after {MAX_TURNS} steps")

    def _record(self, seconds, *area, cancelled):
        """The pictures for the model: the frames with their times, then the screen as it is now."""
        self.acting = True                  # speech, "stop" and Meta+Space end it
        self.desktop.watch_pointer(False)   # but the user may well be playing what it should look at
        self.show("recording", f"Recording {'part of ' if area else ''}the screen for {seconds:g} seconds")
        try:
            frames = self.desktop.watch(seconds, area, cancelled)
        finally:
            self.acting = False
        if cancelled():
            return None
        print(f"recorded {len(frames)} frames, {sum(len(j or b'') for _, j in frames) // 1024} KB", flush=True)
        self.show("thinking", "Recording finished. Looking at it")
        return [(f"Frame {i + 1} of {len(frames)}, at {t:.2f} s" + (":" if jpeg else ": no change since the frame before"), jpeg)
                for i, (t, jpeg) in enumerate(frames)] + [("The whole screen now:", self.desktop.jpeg)]

    def _confirm(self, what, grave=False, cancelled=lambda: False):
        """Ask, and work out whether the answer is a yes. Only a plain yes allows something grave."""
        grave = grave or bool(actions.GRAVE.search(what))
        self.answer, early = self._question(what)
        said = actions.plain(self.answer)
        if not said or cancelled():
            return False
        clear = bool(actions.YES.fullmatch(said))
        if clear and not (grave and early):
            return True
        if not clear and actions.NO.search(said):
            return False                    # "that works, but..." is for the model to sort out
        if not clear:
            verdict = self.phrases.get(said) or self._judge(what, cancelled)
            if verdict == "other" or cancelled():
                return False                # a question back, or something else: the model answers it
            if verdict == "no" or verdict and not grave:
                self._learn(said, verdict)
                return verdict == "yes"
        self.missed.append("You asked: Just to be sure: is that a yes?")
        again, early = self._question("Just to be sure: is that a yes?")      # short: it may still be reading out the question
        if not actions.YES.fullmatch(actions.plain(again)) or (grave and early):
            self.answer = again or self.answer
            return False
        if not clear:
            self._learn(said, "yes")
        return True

    def _question(self, what):
        q = self.question = [threading.Event(), "", False]
        self.show("confirm", f"{what}  —  say yes or no")
        q[0].wait(30)
        self.question = None
        return q[1], q[2]

    def _judge(self, what, cancelled):
        """Ask the model what an unfamiliar reply means, with how the user has put things before. None: unclear."""
        lines = []
        self.planner.ask(
            f"You asked the user: {json.dumps(what)}. They replied: {json.dumps(self.answer)}. Did they approve? Judge only those "
            f"words, and how this user has spoken before:\n{self.recall(self.answer)}\nReply with one word and no command: yes, no, "
            "other or unsure. Other: a question, or about something else. Anything short of a clear approval of exactly this is unsure.", None, lines.append, cancelled)
        word = actions.plain(lines[0]) if len(lines) == 1 else ""
        return word if word in ("yes", "no", "other") and not cancelled() else None

    def _learn(self, said, meaning):
        if len(said.split()) <= 6 and said not in self.phrases:     # longer ones belong to their question
            print(f"learned: {said!r} means {meaning}", flush=True)
            self.phrases[said] = meaning
