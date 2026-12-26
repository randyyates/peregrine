"""Two agents: one talks with the user, the other does the work in the background.

Talker holds the conversation and hands over every job. Worker does them: those on the screen one after the other, by itself,
and those that need no screen alongside, through Claude Code. The app speaks only to the Talker, which stands in for both."""
import json, re, sys, threading, time
from . import actions, schedule
from .agent import Agent, Job
from .planner import TALKING

SIDES = 3                                   # jobs without the screen at once
TURNS = 5                                   # steps of the talking agent for one request
CALM = 10                                   # seconds that news waits for the user to stop talking, at most
LONG = 15                                   # seconds after which the end of a job is told even if the job reported nothing
KEEP = 6                                    # jobs that are over and still listed


def parse(line):
    """A command of the talking agent -> (verb, args). Raises ValueError on anything else."""
    verb, _, rest = line.strip().partition(" ")
    rest = rest.strip()
    if verb in ("work", "side"):
        try:
            text = json.loads(rest, strict=False)
        except ValueError:
            text = rest.strip('"')
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{verb} needs the job in quotes: {line}")
        return verb, [text.strip()]
    if verb == "add":
        m = re.fullmatch(r'"?(\d+)"?\s+(.+)', rest, re.S)
        if not m:
            raise ValueError(f"add needs the number of the job and the words in quotes: {line}")
        return verb, [int(m[1]), parse("work " + m[2])[1][0]]
    if verb == "drop":
        which = rest.strip('" ').lower()
        if which not in ("", "all") and not which.isdigit():
            raise ValueError(f"drop needs the number of a job, or all: {line}")
        return verb, [int(which) if which.isdigit() else None]
    if verb == "resume":
        return verb, []
    if verb in ("say", "recall", "done", *TALKING) and verb != "afresh":
        return actions.parse(line)
    raise ValueError(f'"{verb}" is the work agent\'s: hand the job over with work')


class Work:
    """One job that was handed over."""
    def __init__(self, n, text, side, job, lines):
        self.n, self.text, self.side = n, text, side
        self.raw, self.early, self.offer = job.raw, job.early, job.offer       # only these can approve anything: see Agent._agreed
        self.lines = lines                  # the talk just before
        self.state, self.doing, self.job = "waiting", "", None     # waiting, running, paused, done, stopped, failed
        self.added, self.reports, self.why = [], [], ""
        self.gone = threading.Event()       # stopped, for one without the screen
        self.given = self.start = self.end = time.monotonic()

    def brief(self):
        """What the work agent gets."""
        talk = "\n".join(self.lines)
        return (f"{self.raw or '(nothing: your talking half starts this from what you reported)'}\n"
                f"[Job {self.n}, as your talking half understands it: {self.text}]" +
                (f"\n[The talk just before, for what the words refer to:\n{talk}]" if talk else "") +
                ("\n[Added since:\n" + "\n".join(self.added) + "]" if self.added else ""))

    def told(self):
        now = time.monotonic()
        how = {"waiting": "waits its turn", "running": f"running for {now - self.start:.0f} s", "paused": "paused: the user took the mouse"}.get(
            self.state, f"{self.state} {now - self.end:.0f} s ago" + (f": {self.why}" if self.why else ""))
        return f"{self.n}. {schedule.short(self.text, 160)} ({'without the screen, ' if self.side else ''}{how}" + \
            (f"; now: {self.doing[:100]}" if self.doing and self.state == "running" else "") + ")"


class Worker(Agent):
    """Does the jobs that need the screen. What it says goes to the Talker; what it asks is asked as it is."""
    max_turns = 60
    barred = tuple(v for v in TALKING if v not in ("ignore", "afresh"))

    def __init__(self, desktop, planner, show, *args, **kw):
        self.calm = lambda: True            # nobody is talking
        super().__init__(desktop, planner, show, *args, **kw)

    def _question(self, what, job=None):
        """Ask again if the user went on talking before they could hear it: their words went to the Talker."""
        for _ in range(3):
            end = time.monotonic() + CALM
            while not self.calm() and time.monotonic() < end and not (job and job.cancelled.is_set()):
                time.sleep(0.05)
            answer, early = super()._question(what, job)
            if early != "unheard":
                return answer, early
        return "", "talking"


class NoScreen:
    """What the Talker has for a desktop."""
    jpeg, shortcuts = None, ()

    def __init__(self, desktop):
        self.find_app, self.shortcuts = desktop.find_app, desktop.shortcuts

    def connect(self): pass
    def watch_pointer(self, on): pass


class Talker(Agent):
    def __init__(self, worker, planner, show, recall=lambda query: "[Nothing is saved]", speaking=lambda: "",
                 side=lambda text, cancelled: {"failed": "there is nobody to do it"}):
        """side(text, cancelled) -> outcome: does a job without the screen. See schedule.background."""
        self.worker, self.side = worker, side
        self.works, self.count = [], 0      # every job that is not long over, oldest first
        self.news = []                      # [(Work, text)]: reported, and not yet told to the user
        self.lines = []                     # the talk so far, both sides, its end
        self.user_talking = lambda: False
        self.hold = lambda w: False         # whether news of this job must wait, as in silent mode
        self.now = None                     # the Work on the screen
        super().__init__(NoScreen(worker.desktop), planner, show, recall, speaking=speaking)
        self.worker_show, worker.show = worker.show, self._from_worker
        worker.ended, worker.calm = self._ended, lambda: not self.user_talking()
        threading.Thread(target=self._tell, daemon=True).start()

    # ---- both as one, for the app ----
    question = property(lambda self: self.worker.question, lambda self, value: None)
    asking = property(lambda self: getattr(self.worker, "asking", ""), lambda self, value: None)

    def busy(self):
        """Whether anything is going on that the screen or the user is needed for."""
        return bool(self.job or self.worker.job or self.worker.acting or self.question or self._due() or self._next())

    def working(self):
        """Whether a request is not over yet. Takes no lock: it is asked from everywhere."""
        return bool(self.worker.job or self._due() or any(w.state in ("waiting", "running") for w in list(self.works)))

    def _due(self):
        """The news to be told now."""
        return [x for x in list(self.news) if not self.hold(x[0])]

    def _unheard(self):
        self.question[2] = "unheard"        # asked again: see Worker._question
        self.question[0].set()

    def final(self, text, early=False):
        if text and self.question and early != "unheard" and not actions.STOP.fullmatch(actions.plain(text)):
            self.missed.append(f"The user answered the work agent: {text}")
        if text:
            self._line(f"User: {text}")
        super().final(text, early)

    def told_user(self, text):
        super().told_user(text)
        self._line(f"Peregrine: {text}")

    def _line(self, text):
        self.lines = [*self.lines[-9:], text[:400]]

    def stop(self, why, sides=True):
        """End everything; without sides, only the talking and what uses the screen."""
        with self.lock:
            self.news = [x for x in self.news if x[0].side and not sides]
            for w in self.works:
                if w.state in ("waiting", "running", "paused") and (sides or not w.side):
                    self._end(w, "stopped", "the user stopped it")
        self.worker.stop("")
        super().stop(why)

    def takeover(self):
        with self.lock:
            if not self.worker.acting or self.question:
                return
            for w in self.works:            # what waits for the screen would only fight for the mouse
                if not w.side and w.state in ("waiting", "running"):
                    w.state = "paused"
        self.worker.takeover()

    def scheduled(self, task, finish):
        if self.job or self._due() or self.now or self._next():
            return "you were busy with me"
        return self.worker.scheduled(task, finish)

    def close(self):
        self.planner.close()
        self.worker.planner.close()

    # ---- jobs ----
    def give(self, text, side, job):
        with self.lock:
            self.count += 1
            w = Work(self.count, text, side, job, self.lines[-7:])
            self.works.append(w)
            over = [x for x in self.works if x.state in ("done", "stopped", "failed")]
            for x in over[:-KEEP]:
                self.works.remove(x)
        print(f"job {w.n}{', without the screen' if side else ''}: {text}", flush=True)
        self._start_next()
        return w

    def _next(self):
        return next((w for w in list(self.works) if w.state == "waiting" and not w.side), None)

    def _start_next(self):
        with self.lock:
            for w in self.works:
                if w.side and w.state == "waiting" and sum(x.side and x.state == "running" for x in self.works) < SIDES:
                    w.state, w.start = "running", time.monotonic()
                    threading.Thread(target=self._aside, args=(w,), daemon=True).start()
            w = self._next()
            if not w or self.now:
                return
            with self.worker.lock:
                if self.worker.job:
                    if self.worker.job.auto:        # a scheduled task gives way, and is tried again later
                        self.worker._cancel("The user needs the screen now.")
                    return                  # _ended() comes back here
                self.now, w.state, w.start = w, "running", time.monotonic()
                w.job = Job(w.brief(), True, w.raw or " ")
                w.job.early, w.job.offer, w.job.title = w.early, w.offer, w.text
                self.worker.job = w.job
                self.worker.jobs.put(w.job)

    def _end(self, w, state, why=""):
        w.state, w.why, w.end = state, why, time.monotonic()
        w.gone.set()

    def _ended(self, job):
        """The worker is through with a job, one of ours or a scheduled task."""
        with self.lock:
            w, again = self.now, False
            if w and w.job is job:
                self.now = None
                if w.state == "running":
                    if job.cancelled.is_set():
                        self._end(w, "stopped", job.why)
                    elif w.why:             # it showed an error
                        self._end(w, "failed", w.why)
                        self.news.append((w, f"This failed: {w.why}"))
                    elif job.notes:         # added in its last moment
                        w.added += job.notes
                        w.state, again = "waiting", True
                    else:
                        self._end(w, "done")
                        if not w.reports and time.monotonic() - w.start > LONG:
                            self.news.append((w, "This is done."))
                    if not again:
                        print(f"job {w.n} {w.state} after {time.monotonic() - w.start:.1f} s", flush=True)
        self._start_next()

    def _aside(self, w):
        """One job without the screen."""
        while True:
            told = len(w.added)
            try:
                got = self.side(w.brief(), lambda: w.gone.is_set() or len(w.added) > told)
            except Exception as e:
                got = {"failed": str(e)}
            if w.gone.is_set():
                break
            if len(w.added) > told:         # it cannot be told on the way: it begins again with what was added
                continue
            with self.lock:
                if got.get("failed"):
                    self._end(w, "failed", got["failed"])
                    self.news.append((w, f"This failed: {got['failed']}"))
                    break
                self._end(w, "done")
                said = got.get("text") or "This is done."
                if not got.get("held"):
                    w.reports.append(said)
                    self.news.append((w, said))
                    break
            job = Job(w.text, True, w.raw or " ")
            job.early, job.offer = w.early, w.offer
            self.give(f"{w.text}\nThis was begun without the screen, by a helper that may only read. It reports: {said}\nLeft for you, because it "
                      f"needs the user's approval: {got['held']}\nGet that with confirm, do it, and report on the whole.", False, job)
            break
        print(f"job {w.n} {w.state} after {time.monotonic() - w.start:.1f} s", flush=True)
        self._start_next()
        if not self.job and not self.working():
            self.show("finished", "")

    def _add(self, n, words):
        with self.lock:
            w = next((w for w in self.works if w.n == n), None)
            if not w or w.state not in ("waiting", "running", "paused"):
                raise ValueError(f"job {n} is not in hand" + (f": it is {w.state}" if w else "") + ". Hand it over as a new job")
            note = f"{words} (the user's exact words: {self.job.raw if self.job else ''})"
            if self.job:                    # their latest words are what can approve something now
                w.raw, w.early, w.offer = self.job.raw or w.raw, self.job.early, self.job.offer
            if w.state == "running" and not w.side:
                w.job.raw, w.job.early, w.job.offer = w.raw or " ", w.early, w.offer
                w.job.notes = [*w.job.notes, note]
            else:
                w.added = [*w.added, note]

    def _drop(self, n):
        with self.lock:
            found = [w for w in self.works if n in (None, w.n) and w.state in ("waiting", "running", "paused")]
            if n is not None and not found:
                raise ValueError(f"job {n} is not in hand")
            running = self.now in found
            for w in found:
                self._end(w, "stopped", "the user dropped it")
            self.news = [x for x in self.news if x[0] not in found]
        if running:
            self.worker.stop("")

    def _resume(self):
        with self.lock:
            paused = [w for w in self.works if w.state == "paused"]
            if not paused:
                raise ValueError("no job is paused")
            for w in paused:
                w.state = "waiting"
                if w.job:
                    w.added = [*w.added, "The user had taken the mouse, and now wants you to carry on from where you were."]
        self._start_next()

    def _from_worker(self, state, text):
        """What the worker shows. What it says is for the Talker to tell; the rest the user sees or hears as it is."""
        w = self.now
        if state == "say":
            board = self.worker.board
            if w:
                w.reports.append(text)
            if board and not board["aside"] or not w:       # a lesson: its words belong to what it draws
                self.missed.append(f"You said, about the work: {text}")
                self.told_user(text)
                return self.show("say", text)
            print(f"job {w.n} reports: {text}", flush=True)
            self.news.append((w, text))
            return None
        if state == "error" and w:
            w.why = text
            return print(f"job {w.n} error: {text}", flush=True)
        if state == "confirm":
            self.missed.append(f"You asked the user, for job {w.n if w else '?'}: {text}")
            self.told_user(text)
        if state == "acting" and w:
            w.doing = text
        if state != "idle" or text:
            self.worker_show(state, text)

    # ---- talking ----
    def _tell(self):
        """See that news is told as soon as nobody is talking."""
        since, last = None, 0.0
        while True:
            time.sleep(0.05)
            if not self._due() or self.job or self.question:
                since = None
                continue
            since = since or time.monotonic()
            # the first at once; what comes right after another piece of news waits until that has been heard
            talking = self.talking() if time.monotonic() - last < 2 * CALM else self.user_talking()
            if talking and time.monotonic() - since < CALM:
                continue
            with self.lock:
                if self._due() and not self.job and not self.question:
                    job = Job("", True)
                    job.news, self.job, last = True, job, time.monotonic()
                    self.jobs.put(job)
            since = None

    def _simple(self, text):
        """Instant commands use the screen: only while the worker does not."""
        return actions.STOP.fullmatch(actions.plain(text)) or not self.worker.job and super()._simple(text)

    def _work(self, job):
        if not getattr(job, "news", False) and not self.worker.job and not self._next() and \
                actions.instant(job.text, self.desktop.find_app, self.desktop.shortcuts):
            job.go.wait()
            if job.cancelled.is_set():
                return
            with self.lock, self.worker.lock:
                free = not self.worker.job
                if free:
                    self.worker._start(job.text, True)
            if not free:                    # one began meanwhile
                return self._talk(job, job.cancelled.is_set)
            self.missed.append(f"The user said: {job.text} (done already)")
            if not (self.lost() and self.speaking() != self.told):
                return
            job.text = f"{job.text} (done already)"       # they still need the reply before this
        self._talk(job, job.cancelled.is_set)

    def _status(self):
        with self.lock:
            works = [w.told() for w in self.works]
            for w, _ in self.news:
                works.append(f"(News of job {w.n} has just come in. You get it, and tell it, right after this reply.)")
        board = self.worker.board
        return ("[Jobs:\n" + "\n".join(dict.fromkeys(works)) + "]\n" if works else "") + \
            ("[A board is up: what the user says about it goes to the work agent.]\n" if board else "")

    def _talk(self, job, cancelled):
        event, news = getattr(job, "news", False), []
        if event:                           # of one job at a time
            with self.lock:
                due = self._due()
                news = [x for x in due if x[0] is due[0][0]]
                self.news = [x for x in self.news if x not in news]
            if not news:
                return
        rules = self.rules.note() if self.rules else ""
        reports = self.reports.note() if self.reports and not event else ""
        told = "".join(f"[News of job {w.n}, {schedule.short(w.text, 80)}: {text}]\n" for w, text in news)
        prompt = f"[Now: {time.strftime('%A %Y-%m-%d %H:%M')}]\n{rules}{reports}{self._status()}{told}" + \
            ("[The user has said nothing new. Tell them the news now, with say.]" if event else f"The user said: {job.text}")
        note = self.speaking()
        fresh = bool(note and note != self.told)
        if fresh:
            prompt = f"[{note}]\n{prompt}"
        if self.dropped:
            prompt, self.dropped = f"[{self.dropped}]\n{prompt}", ""
        if self.missed:
            prompt, self.missed = "[Also said since your last reply:\n" + "\n".join(self.missed) + f"]\n{prompt}", []
        if not event:
            self.show("thinking", job.text)
        said = acted = False
        try:
            for turn in range(TURNS):
                state = {"end": None, "error": None, "stray": None, "any": False}

                def on_line(line):
                    nonlocal said, acted
                    print(f"  {line}", flush=True)
                    if not job.go.is_set():
                        job.go.wait()
                    with self.lock:
                        if cancelled():
                            return False
                        job.begun = True
                    try:
                        if re.match(r"[A-Z][\w']* [\w']", line):     # it thinks aloud: that is for nobody
                            state["stray"] = line
                            return None
                        verb, args = parse(line)
                        state["any"] = True
                        if verb in ("work", "side"):
                            self.give(args[0], verb == "side", job)
                        elif verb == "add":
                            self._add(*args)
                        elif verb == "drop":
                            self._drop(*args)
                        elif verb == "resume":
                            self._resume()
                        elif verb == "say":
                            said, job.asks = True, args[0].rstrip().endswith("?")
                            self.told_user(args[0])
                            return self.show("say", args[0])
                        elif verb == "next":
                            self.reports.next()
                        elif verb == "stay":
                            self.stay(*args)
                        elif verb == "hush":
                            job.quiet = True
                            if self.reports:
                                self.reports.hush()
                            self.show("hush", "")
                        elif verb == "continue":
                            self.show("continue", "")
                        elif verb in ("pause", "silent"):
                            state["end"] = (verb, args)
                            self.show(*(("pause", "") if verb == "pause" else ("silent-mode", "on" if args[0] else "off")))
                            acted = True
                            return False
                        else:               # recall, ignore, done
                            state["end"] = (verb, args)
                            return False
                        acted = True
                    except ValueError as e:
                        state["error"] = str(e)
                        return False

                first = self.planner.ask(prompt, None, on_line, cancelled)
                print(f"talking, turn {turn + 1}: first text {first or 0:.2f}s", flush=True)
                if cancelled():
                    return
                self.told = note or self.told
                end = state["end"]
                if state["error"]:
                    prompt = f"That failed, and later lines were skipped: {state['error']}"
                elif state["stray"] and not state["any"]:
                    prompt = "That was no command, so nobody heard it. Reply with command lines, such as work or say."
                elif end and end[0] == "recall":
                    prompt = f"{self.recall(*end[1])}\nNow answer or continue: {job.text}"
                else:
                    break
            job.quiet = bool(job.quiet or end and end[0] in ("ignore", "pause", "silent"))
            if not said and not acted and not event:
                self.show("idle", "Not for me" if end and end[0] == "ignore" else "Done")
                if end and end[0] == "ignore" and fresh and self.lost():
                    self.show("continue", "")           # nothing has changed: say it after all
        finally:
            if news and not said:
                if not cancelled():         # it must reach the user, whatever became of the telling
                    text = " ".join(t for _, t in news)
                    self.told_user(text)
                    self.show("say", text)
                elif not job.why.startswith("The user stopped"):
                    with self.lock:
                        self.news = news + self.news
