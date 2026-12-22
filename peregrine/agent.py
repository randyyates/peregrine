"""Turns speech into actions: instant commands, early planning, steering, stopping."""
import json, queue, re, sys, threading, time
from . import actions

MAX_TURNS = 25


class Job:
    """One request being worked on. Planning may start before it is committed."""
    def __init__(self, text, committed, raw=None, auto=None):
        self.raw, self.begun = raw or text, False       # what was just said; whether the user has noticed anything
        self.auto = auto                    # a scheduled task, carried out with nobody there: see Agent.scheduled
        self.why = ""                       # why it was cancelled
        self.text, self.cancelled, self.go = text, threading.Event(), threading.Event()
        self.start = time.monotonic()
        if committed:
            self.go.set()

    def cancel(self, why=""):
        self.why = self.why or why
        self.cancelled.set()
        self.go.set()


class Agent:
    def __init__(self, desktop, planner, show, recall=lambda query: "[Nothing is saved]", phrases=None, speaking=lambda: "", hints=lambda text: "", remember=lambda name, fact: None, watcher=None, aside=None, draw=lambda mark: None,
                 screens=lambda: [], lessons=None, setting=lambda text: None):
        self.desktop, self.planner, self.show, self.recall = desktop, planner, show, recall
        self.draw = draw                    # marks on the screen: see mark()
        self.marked = None                  # the job whose marks are on the screen now
        self.screens = screens              # the monitors, as (name, x, y, w, h): see Overlay.named
        self.board = None                   # the board, while it is open: {"name", "rect", "glass", "aside"}
        self.lessons = lessons              # teaching guides: see lessons.py
        self.setting = setting              # changes one of the user's settings, as "name=value"
        self.hints, self.remember = hints, remember     # lasting notes on apps
        self.watcher = watcher              # keeps an eye on things while this is idle
        self.scheduler = None               # tasks it has set itself for later
        self.aside = aside or (lambda text: show("say", text))     # what a scheduled task says: for the window, not aloud
        self.speaking = speaking            # a note on a reply that is being read out, or that the user cut off
        self.open = None                    # (question, command, time, answer) of the last thing held back and not approved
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
            if self.job and self.job.auto:      # the user comes first
                self._cancel("The user began to talk.")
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
            if self.acting or self.job and (self.job.begun or self.job.auto):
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
                if self.job and self.job.auto:
                    self.job.why = "took"       # tried again later
                    return self.stop("You took over. I'll try the scheduled task again later")
                self.stop("You took over. Say “continue” to carry on")

    def scheduled(self, task, finish):
        """Carry out a scheduled task, if nothing else is going on. Returns why not, else None. finish(outcome) follows."""
        with self.lock:
            if self.job or self.acting or self.question:
                return "you were busy with me"
            self.job = Job(task["text"], True, auto={"task": task, "finish": finish, "said": [], "held": None, "failed": None})
            self.jobs.put(self.job)

    def mark(self, verb, args, job=None):
        """Draw on the screen, or clear it. The first mark of a new request takes away those of the one before, except on
        the board, where everything stays until it is cleared."""
        if verb == "clear":
            self.marked = None
            return self.draw({"kind": "clear"})
        place = self.desktop.place()
        if job is not self.marked and not self.board:
            self.draw({"kind": "clear"})
        self.marked = job
        if self.board:
            self.board["aside"] = False     # drawing on it brings it back
        self.draw({"kind": verb, "numbers": args[:-2], "label": args[-2], "style": args[-1], **place})

    def stay(self, on):
        """Keep listening until told otherwise (on), or go back to stopping after two quiet minutes. A setting: it lasts."""
        self.setting(f"sleep={'off' if on else 'on'}")
        self.show("acting", "I'll keep listening until you say I can stop by myself" if on else
                  "I'll stop listening by myself after two quiet minutes again")

    def open_board(self, where, glass):
        """Put up the board, or close it, put it aside or bring it back. Returns what the model should know, or None."""
        if where in ("off", "aside", "back"):
            if self.board:
                if where == "off":
                    self.board = None
                else:
                    self.board["aside"] = where == "aside"
                self.draw({"kind": f"board-{where}"})
            return None
        from . import board
        window = None
        if re.search(r"\bwindow\b", where, re.I) or not re.search(
                r"\b(?:monitor|screen|display|both|all|left|right|top|bottom|primary|main|first|second|third|whole|everything)\b|-\d",
                where, re.I):
            name = re.sub(r"\b(?:the|window|app)\b", " ", where, flags=re.I).strip()
            window = name and self.desktop.window(name)
            if not window:
                raise ValueError(f"I can't find a window for “{name or where}” on the screen")
        place = self.desktop.place()
        rect, name = board.area(where, self.screens(), place, window)
        self.board = {"name": name, "rect": rect, "glass": glass, "aside": False}
        self.draw({"kind": "board", "rect": rect, "name": name, "glass": glass, **place})
        return f"The board is up over {name}, at {rect[0]} {rect[1]} {rect[2]} {rect[3]} (X Y W H) in the screenshot" + \
            (", see-through over what is there" if glass else "") + ". Write and draw inside it: what you put there stays " \
            "until you clear it or close the board."

    def _aside_for(self, verb):
        """The board hides the apps below it: put it aside before using them. The model brings it back."""
        if self.board and not self.board["glass"] and not self.board["aside"] and verb in self.HIDDEN_BY_BOARD:
            self.board["aside"] = True
            self.draw({"kind": "board-aside"})
            time.sleep(0.2)                 # gone from the screen before anything is clicked
            return True
        return False

    HIDDEN_BY_BOARD = ("click", "move", "drag", "scroll", "type", "press", "open")

    def _simple(self, text):
        return actions.STOP.fullmatch(actions.plain(text)) or actions.instant(text, self.desktop.find_app, self.desktop.shortcuts)

    def _cancel(self, note):
        if self.job:
            self.job.cancel(note)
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
                if job.auto:
                    job.auto["failed"] = str(e)
            finally:
                with self.lock:
                    self.acting = False
                    if self.job is job:
                        self.job = None
                self.desktop.watch_pointer(False)
                self.show("finished", "")
                if job.auto:
                    self._report(job)
            if self.jobs.empty():
                self.planner.recycle_if_long()

    def _report(self, job):
        a = job.auto
        if job.cancelled.is_set():
            stopped = job.why.startswith("The user stopped") and job.why != "took"
            outcome = {"stopped": True} if stopped else {"retry": True}     # the user wanted the computer
        else:
            outcome = {"text": " ".join(a["said"]), "held": a["held"], "failed": a["failed"]}
        try:
            a["finish"](outcome)
        except Exception as e:
            print(f"schedule: {e!r}", file=sys.stderr, flush=True)

    def _work(self, job):
        cancelled = job.cancelled.is_set
        self.desktop.connect()
        lines = actions.instant(job.text, self.desktop.find_app, self.desktop.shortcuts)
        if lines:
            job.go.wait()
            if cancelled():
                return
            for line in lines:
                verb, args = ("wheel", [int(line.split()[1])]) if line.startswith("wheel") else actions.parse(line)
                if verb in actions.DRAW:
                    self.mark(verb, args)
                    continue
                if verb == "board":
                    self.open_board(*args)
                    continue
                if verb == "stay":
                    self.stay(*args)
                    continue
                if actions.risky(verb, args):
                    break
                self.desktop.run(verb, args, cancelled)
            else:
                self.missed.append(f"The user said: {job.text} (done already)")
                return self.show("idle", f"{job.text}  ·  {(time.monotonic() - job.start) * 1000:.0f} ms")
        self._plan(job, cancelled)

    def _plan(self, job, cancelled):
        auto = job.auto
        approved = bool(auto and auto["task"]["approved"])
        prompt, allowed = f"[Now: {time.strftime('%A %Y-%m-%d %H:%M')}]\n{self.hints(job.text)}The user said: {job.text}", False
        if auto:
            prompt = f"[Now: {time.strftime('%A %Y-%m-%d %H:%M')}]\n{self.hints(job.text)}[A task you scheduled earlier is due now. " \
                "The user is probably not here: never ask them anything, and never schedule anything. " + \
                ("They approved in advance everything this task needs, sending, buying and deleting included: do it, without confirm. "
                 if approved else "You may not do anything that needs their approval: when you come to it, write confirm for it, "
                 "which ends the task and tells them what is waiting. ") + \
                f"Finish with a short say on what you did or found; it is passed on to them.]\nThe task: {job.text}"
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
                    if verb in ("schedule", "unschedule") and auto:
                        raise ValueError("a scheduled task cannot change the schedule")
                    if verb == "schedule" and args[3]:
                        state["end"] = (verb, args)         # the user must confirm a full approval
                        return False
                    if verb == "schedule":
                        task = self.scheduler.add(*args)
                        return self.show("acting", f"Scheduled {self.scheduler.describe(task)}: {task['text']}")
                    if verb == "unschedule":
                        n = self.scheduler.remove(*args)
                        return self.show("acting", f"Cancelled {n} scheduled task{'s' if n != 1 else ''}")
                    if verb in ("done", "ignore", "confirm", "recall", "watch", "lookouts", "schedules"):
                        state["end"] = (verb, args)
                        return False
                    if verb == "remember":
                        return self.remember(*args)
                    if verb in actions.DRAW:            # changes nothing on the screen below: no new screenshot needed
                        state["drew"] = True
                        return self.mark(verb, args, job)
                    if verb == "stay":
                        return self.stay(*args)
                    if verb == "board" and args[0] in ("off", "aside", "back"):
                        self.open_board(*args)
                        state["did"] += args[0] != "off"     # the screen changes: look again
                        return None
                    if verb in ("board", "teach"):
                        state["end"] = (verb, args)
                        return False
                    if verb == "lookout":
                        return self.show("acting", f"Keeping an eye on {self.watcher.add(*args)}")
                    if verb == "forget":
                        self.watcher.forget(*args)
                        return self.show("acting", "No longer keeping an eye on " + (args[0] or "anything"))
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
                        if auto:
                            auto["said"].append(args[0])
                            return self.aside(args[0])
                        return self.show("say", args[0])
                    if actions.risky(verb, args) and not allowed and not approved:
                        state["end"] = ("confirm", ["", line])
                        return False
                    if not self.acting:
                        self.acting = True
                        self.desktop.watch_pointer(True)
                        print(f"first action after {time.monotonic() - job.start:.2f}s", flush=True)
                    if self._aside_for(verb):
                        state["aside"] = True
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
            if end and end[0] == "confirm" and auto:
                if approved:
                    prompt = "Approved in advance: do it now, without asking."
                    continue
                auto["held"] = self._plainly(end[1][1], cancelled) if len(end[1]) > 1 and end[1][1] else end[1][0]
                self.show("held", f"Waiting for your approval: {auto['held']}")
                return
            if end and end[0] == "schedule":
                when, text = end[1][:2]
                try:
                    task = self.scheduler.make(when, text, end[1][2], False)    # checked first; added only on a yes
                except ValueError as e:
                    prompt = f"Nothing was scheduled: {e}. Continue: {job.text}"
                    continue
                said = self.scheduler.describe(task)
                yes = self._confirm(f"Shall I {text}, {said}, all on my own? I won't ask you first, even before sending, buying "
                                    "or deleting something.", cancelled=cancelled)
                if cancelled():
                    return
                if yes:
                    task = self.scheduler.add(when, text, end[1][2], True)
                    self.show("acting", f"Scheduled {self.scheduler.describe(task)}, fully approved: {task['text']}")
                    prompt = f"The user said yes; it is scheduled, fully approved. Their words: {self.answer}\nSay so briefly, then done."
                else:
                    prompt = f"The user did not approve it fully, so nothing was scheduled. They said: {self.answer or 'nothing'}\n" \
                        "Go by what they mean: they may want it without approval, or not at all."
                continue
            if end and end[0] == "schedules":
                prompt = f"[{self.scheduler.told()}]\nNow answer or continue: {job.text}"
                continue
            if end and end[0] == "confirm":
                allowed = self._confirm(*end[1], cancelled=cancelled)
                if cancelled():
                    return
                answered = True
                held = end[1][1] if len(end[1]) > 1 else None
                if allowed and held:        # exactly what was approved, and only that
                    allowed = False
                    self.acting = job.begun = True
                    self.desktop.watch_pointer(True)
                    self.show("acting", held)
                    self.desktop.run(*actions.parse(held), cancelled)
                    self.desktop.settle(cancelled)
                    prompt = f"The user said yes, and this has been done: {held}\nTheir words: {self.answer}\nNew screenshot. Continue the task, or write done."
                else:
                    prompt = f"The user said yes. Do it now, without asking again. Their words: {self.answer}" if allowed else \
                        f"The user did not agree. They said: {self.answer or 'nothing'}\nGo by what they mean. Do not ask for the same thing " \
                        "again unless they bring it up."
                continue
            if end and end[0] == "board":
                try:
                    told = self.open_board(*end[1])
                except ValueError as e:
                    prompt = f"No board: {e}. Tell the user, or continue: {job.text}"
                    continue
                self.show("acting", f"Board on {self.board['name']}")
                self.desktop.settle(cancelled)
                prompt = f"[{told}]\nNew screenshot. Now continue: {job.text}"
                continue
            if end and end[0] == "teach":
                if not self.lessons:
                    prompt = f"There are no teaching guides here. Teach from what you know: {job.text}"
                    continue
                try:
                    name, guide, new = self.lessons.guide(end[1][0], lambda text: self.show("idle", text))
                except (ValueError, RuntimeError, OSError) as e:
                    prompt = f"The teaching guide could not be loaded ({e}). Teach from what you know: {job.text}"
                    continue
                if cancelled():
                    return
                self.show("acting", f"{'Wrote' if new else 'Using'} the teaching guide for {name}")
                prompt = f"[Your teaching guide for {name}, from the user's notes. Follow it; the user may have changed it.\n" \
                    f"{guide}]\nNow teach: {job.text}"
                continue
            if end and end[0] == "recall":
                prompt = f"{self.recall(*end[1])}\nNow answer or continue: {job.text}"
                continue
            if end and end[0] == "lookouts":
                prompt = f"[{self.watcher.told()}]\nNow answer or continue: {job.text}"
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
            if not state["did"] and not state["errors"] and (shown["say"] or state.get("drew")):
                return                      # an answer, a question back, or something pointed out
            self.desktop.settle(cancelled)
            if state.get("aside"):
                prompt = "[The board is put aside while you use the apps. Write board \"back\" when you want it again.]\n"
            else:
                prompt = ""
            prompt += "New screenshot. Continue the task, or write done." + \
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

    def _confirm(self, what, line=None, cancelled=lambda: False):
        """Ask, and work out from the meaning of the answer whether it is a yes. line: what was held back, if the model did
        not ask by itself. An approval of it that comes a moment later, in other words, counts without asking again."""
        old = self.open if self.open and line and self.open[1] == line and time.monotonic() - self.open[2] < 120 else None
        job = self.job
        if old and job and job.start < old[2] and old[3] != "other":
            return False                    # refused during this very task: do not nag
        if old and job and job.start >= old[2] and self._meaning(old[0], job.raw, cancelled, True) == "yes":
            self.answer, self.open = job.raw, None
            return True
        if cancelled():
            return False
        if line:
            self.show("held", f"Waiting for your approval: {line}")       # to be read, not heard
        if line or actions.RAW.search(what):
            what = old[0] if old else self._plainly(line or what, cancelled)
        grave, self.open = bool(line or actions.GRAVE.search(what)), None
        self.answer, early = self._question(what)
        meaning = "unsure" if self.answer and grave and early else self._meaning(what, self.answer, cancelled, grave)
        if meaning == "unsure" and not cancelled():
            again = "I didn't catch whether that was a yes. Shall I go ahead?"
            self.missed.append(f"You asked: {again}")
            first = self.answer
            self.answer, early = self._question(again)      # short: it may still be reading out the question
            meaning = "unsure" if grave and early else self._meaning(f"{what} {again}", self.answer, cancelled, grave)
            self.answer = self.answer or first
        if cancelled():
            return False
        if meaning != "yes" and line:
            self.open = (what, line, time.monotonic(), meaning)
        return meaning == "yes"

    def _plainly(self, line, cancelled):
        """One sentence, fit to be heard, for a command that needs approval."""
        lines = []
        self.planner.ask(
            f"This was held back, because the user must approve it first: {line}\nAsk them. Reply with one command and nothing else: "
            'confirm "one short, plain sentence that says what will happen and what it changes or deletes". It is spoken aloud: no command '
            "names, options, paths or symbols.", None, lines.append, cancelled)
        try:
            verb, args = actions.parse(lines[0])
            if verb == "confirm" and args[0].strip() and not actions.RAW.search(args[0]):
                return args[0]
        except (IndexError, ValueError):
            pass
        return "I'm about to run a command that could change things on your computer. Shall I?"

    def _question(self, what):
        q = self.question = [threading.Event(), "", False]
        self.show("confirm", what)
        q[0].wait(30)
        self.question = None
        return q[1], q[2]

    def _meaning(self, what, answer, cancelled, grave=False):
        """yes, no, other (a question back, or something else: the model answers it) or unsure. The plainest answers are
        known; the model judges the rest, in the light of the conversation and of how this user has put things before."""
        said = actions.plain(answer)
        if not said or cancelled():
            return "no"
        if actions.NEGATIVE.fullmatch(said):
            return "no"
        if actions.POSITIVE.fullmatch(said):
            return "yes"
        before = self.phrases.get(said)
        lines = []
        self.planner.ask(
            f"You asked the user for approval: {json.dumps(what)}. They said: {json.dumps(answer)}. What do they mean? Go by the sense of it "
            "in this conversation, not by particular words; speech recognition may have got words wrong."
            + (f" When they said this before, it meant {before}." if before else "") +
            "\nReply with one word and no command:\nyes: in whatever words, they want it done, as asked\nno: they do not want it, or not now\n"
            "other: they ask something, want it done differently or on a condition, or talk about something else\n"
            "unsure: it truly could be either", None, lines.append, cancelled)
        word = actions.plain(lines[0]) if len(lines) == 1 else ""
        if cancelled() or word not in ("yes", "no", "other"):
            return "unsure"
        if word == "yes" and grave and actions.DOUBT.search(said):
            return "unsure"                 # something risky is not done on the strength of a guess
        if word != "other":
            self._learn(said, word)
        return word

    def _learn(self, said, meaning):
        if len(said.split()) <= 6 and self.phrases.get(said) != meaning:     # longer ones belong to their question
            print(f"learned: {said!r} means {meaning}", flush=True)
            self.phrases[said] = meaning
