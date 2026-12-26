"""One agent talks with the user, and others do the work in the background, one for each job.

Talker holds the conversation and opens a Worker for every job; it starts at once, whatever else is running. They share the screen
in turns: see turns.py. Jobs that need no screen run through Claude Code. The app speaks only to the Talker, which stands in for all."""
import json, re, sys, threading, time
from . import actions, schedule
from .agent import Agent, Job
from .journal import Journal
from .planner import TALKING
from .turns import Gone, Screen, Seat, Taken

TURNS = 5                                   # steps of the talking agent for one request
CALM = 10                                   # seconds that news waits for the user to stop talking, at most
LONG = 15                                   # seconds after which the end of a job is told even if the job reported nothing
KEEP = 6                                    # jobs that are over, without their agent, and still listed
TALKS = 3                                   # jobs that are over whose agents are kept, to go on if more is added
OVER = ("done", "stopped", "failed")


def parse(line):
    """A command of the talking agent -> (verb, args). Raises ValueError on anything else."""
    verb, _, rest = line.strip().partition(" ")
    rest = rest.strip()
    if verb in ("work", "side"):            # its subject and the job, or only the job
        texts, left = [], rest
        try:
            while left and len(texts) < 2:
                text, end = json.JSONDecoder(strict=False).raw_decode(left)
                texts, left = [*texts, text], left[end:].lstrip()
        except ValueError:
            left = left or " "
        if left or not all(isinstance(t, str) for t in texts):
            texts = [rest.strip('"')]
        if not texts or not texts[-1].strip():
            raise ValueError(f"{verb} needs its subject and the job, each in quotes: {line}")
        return verb, [texts[-1].strip(), texts[0].strip() if len(texts) > 1 else ""]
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
    def __init__(self, n, text, side, job, lines, subject=""):
        self.n, self.text, self.side = n, text, side
        self.subject = " ".join((subject or schedule.short(text, 40)).split())[:60]
        self.raw, self.early, self.offer = job.raw, job.early, job.offer       # only these can approve anything: see Agent._agreed
        self.lines = lines                  # the talk just before
        self.state, self.doing, self.job = "waiting", "", None     # waiting, running, paused, done, stopped, failed
        self.worker = None                  # who does it; its conversation is kept for a while when the job is over
        self.added, self.reports, self.why = [], [], ""
        self.gone = threading.Event()       # stopped, for one without the screen
        self.given = self.start = self.end = time.monotonic()

    def brief(self, others=(), goes_on=False):
        """What the work agent gets. goes_on: it knows this job from before."""
        talk, words = "\n".join(self.lines), self.raw or "(nothing: your talking half starts this from what you reported)"
        added = ("\n[Added since:\n" + "\n".join(self.added) + "]") if self.added else ""
        if goes_on:
            return f"{words}\n[Your job {self.n}, {self.subject}, goes on.]{added}"
        return (f"{words}\n[Job {self.n}, {self.subject}, as your talking half understands it: {self.text}]" +
                (f"\n[The talk just before, for what the words refer to:\n{talk}]" if talk else "") +
                ("\n[Done in this job before: " + " ".join(self.reports)[-1500:] + "]" if self.reports else "") + added +
                ("\n[In hand meanwhile, by other work agents: " + "; ".join(others) + "]" if others else ""))

    def told(self):
        now = time.monotonic()
        how = {"waiting": "waits for a free work agent", "running": f"running for {now - self.start:.0f} s",
               "paused": "paused: the user took the mouse"}.get(
            self.state, f"{self.state} {now - self.end:.0f} s ago" + (f": {self.why}" if self.why else ""))
        return f"{self.n}. {self.subject}: {schedule.short(self.text, 160)} ({'without the screen, ' if self.side else ''}{how}" + \
            (f"; now: {self.doing[:100]}" if self.doing and self.state == "running" else "") + ")"


class Worker(Agent):
    """Does one job, with a conversation of its own. What it says goes to the Talker; what it asks is asked as it is."""
    max_turns = 60
    barred = tuple(v for v in TALKING if v not in ("ignore", "afresh"))

    def __init__(self, screen, planner, show, *args, **kw):
        self.calm = lambda: True            # nobody is talking
        self.floor = threading.RLock()      # held by the one whose question the user hears: all share one
        self.strayed = lambda what, answer: None    # told of an answer that was neither yes nor no
        self.boards = {"board": None, "of": None}   # the one board, shared by all
        self.work, self.thought, self.blank, self.read = None, False, False, 0
        self.window = ""                    # the app it has just opened
        super().__init__(Seat(screen), planner, show, *args, **kw)

    # ---- the board: one for all, and it belongs to the lesson that put it up ----
    @property
    def board(self):
        return None if self.blank else self.boards["board"]

    @board.setter
    def board(self, value):
        if value is not self.boards["board"]:
            self.boards.update(board=value, of=self if value else None)

    def teaches(self):
        return bool(self.board and self.boards["of"] is self)

    def _aside_for(self, verb):
        """Another job puts the board aside only if its window is below it."""
        if self.board and not self.teaches() and not self._below():
            return False
        return super()._aside_for(verb)

    def _below(self):
        at, over = self.desktop.at, self.board.get("on")
        return not at or not over or at[2] < over[0] + over[2] and over[0] < at[2] + at[4] and \
            at[3] < over[1] + over[3] and over[1] < at[3] + at[5]

    # ---- the journal ----
    def wrote(self, verb, args):
        if verb == "open":
            self.window = args[0]           # until its next look
        if self.journal:
            self.journal.did(self, verb, args, self.work, self.window or (self.desktop.at[1] if self.desktop.at else ""))

    def news(self, prompt, job):
        """What the others did and the user said since this one's last reply."""
        if not self.journal:
            return prompt
        got, self.read = self.journal.since(self.read, self, (job.raw or "",))
        return f"[Journal, since your last reply:\n{self.journal.text(got, 3)}]\n{prompt}" if got else prompt

    # ---- turns ----
    def begin(self, job):
        with self.lock:
            self.job = job
            self.desktop.begin(job.cancelled.is_set)
            self.jobs.put(job)

    def scheduled(self, task, finish):
        with self.lock:
            why = super().scheduled(task, finish)
            if not why:
                self.desktop.begin(self.job.cancelled.is_set)
            return why

    def leave(self):
        """It is needed no more."""
        self.jobs.put(None)

        def close():
            with self.planner.lock:         # it may just be starting
                self.planner.close()
        threading.Thread(target=close, daemon=True).start()

    def _plan(self, job, cancelled):
        self.thought, self.desktop.loose = True, False
        super()._plan(job, cancelled)

    def _look(self):
        """The look and its screenshot are one turn."""
        self.window = ""
        try:
            self.desktop.enter(False)
        except Gone:
            return ""
        try:
            self.blank = not self.teaches()     # only the lesson looks at the board
            try:
                told = super()._look()
            finally:
                self.blank = False
            self.desktop.capture()
            return told
        except BaseException:
            self.desktop.release()
            raise

    def _live(self, *args):
        self.desktop.release()
        self.desktop.seen = None
        return super()._live(*args)

    def _do(self, held, job, cancelled, why):
        try:
            return super()._do(held, job, cancelled, why)
        except Taken:
            self.granted = held             # it may do exactly this once more, for the right picture
            return f"{why}, to exactly this: {held}\nIt is not done yet, because another job had used the screen meanwhile. New screenshot: " \
                "with your window in front, write exactly that line now, then continue the task."

    def _question(self, what, job=None):
        """One question at a time, and again if the user went on talking before they could hear it: their words went to the Talker."""
        self.desktop.release()
        over = lambda: job and job.cancelled.is_set()
        while not self.floor.acquire(timeout=0.05):
            if over():
                return "", "talking"
        try:
            for _ in range(3):
                end = time.monotonic() + CALM
                while not self.calm() and time.monotonic() < end and not over():
                    time.sleep(0.05)
                answer, early = super()._question(what, job)
                if early != "unheard":
                    return answer, early
            return "", "talking"
        finally:
            self.floor.release()

    def _meaning(self, what, answer, cancelled, grave=False):
        self.desktop.release()
        meaning = super()._meaning(what, answer, cancelled, grave)
        if meaning == "other" and not cancelled():
            self.strayed(what, answer)
        return meaning


class NoScreen:
    """What the Talker has for a desktop."""
    jpeg, shortcuts = None, ()

    def __init__(self, desktop):
        self.find_app, self.shortcuts = desktop.find_app, desktop.shortcuts

    def connect(self): pass
    def watch_pointer(self, on): pass


class Talker(Agent):
    kind, equal = Work, False               # see crew.py
    open_states = ("waiting", "running", "paused")     # the states of a job that is not over

    def __init__(self, desktop, hire, planner, show, recall=lambda query: "[Nothing is saved]", speaking=lambda: "",
                 side=lambda text, cancelled: {"failed": "there is nobody to do it"}, most=lambda: 5):
        """hire(screen) -> a new Worker, with a conversation of its own. side(text, cancelled) -> outcome: does a job without the
        screen, see schedule.background. most() -> how many jobs may run at once."""
        self.hire, self.side, self.most = hire, side, most
        self.screen, self.crew = Screen(desktop), []
        self.floor, self.boards = threading.RLock(), {"board": None, "of": None}
        self.works, self.count = [], 0      # every job that is not long over, oldest first
        self.news = []                      # [(Work, text)]: reported, and not yet told to the user
        self.heard = []                     # the user's latest words, as this one has had them
        self.lines = []                     # the talk so far, both sides, its end
        self.asked = ""                     # the question that is open, as the user heard it
        self.user_talking = lambda: False
        self.hold = lambda w: False         # whether news of this job must wait, as in silent mode
        super().__init__(NoScreen(desktop), planner, show, recall, speaking=speaking)
        self.outer, self.show = show, self._shown
        self.journal, self.read = Journal(), 0
        self.spare = self._hire()           # one is always ready, so that a new job starts at once
        threading.Thread(target=self._tell, daemon=True).start()

    # ---- the work agents ----
    def _hire(self):
        worker = self.hire(self.screen)
        worker.floor, worker.boards = self.floor, self.boards
        worker.journal, worker.read = self.journal, self.journal.start()
        worker.planner.seen_tool = lambda name, given: self._read_up(worker, name, given)
        worker.planner.broken = lambda: bool(worker.job and worker.job.notes)
        worker.show = lambda state, text: self._from_worker(worker, state, text)
        worker.ended = lambda job: self._ended(worker, job)
        worker.calm = lambda: not self.user_talking()
        worker.strayed = lambda what, answer: self._strayed(worker, what, answer)
        self.crew = [*self.crew, worker]
        return worker

    def _read_up(self, worker, name, given):
        """An agent used a tool of its own, one that reads."""
        what = next((str(given[k]) for k in ("query", "url", "file_path", "pattern", "command") if given.get(k)), "")
        does = {"WebSearch": "searched the web for", "WebFetch": "read the page", "Read": "read the file", "Grep": "searched files for",
                "Glob": "looked for files named"}.get(name, f"used {name} on")
        if worker.job:
            worker.job.acted = True
        self.journal.add("tool", f"{does} {what}", worker, worker.work)
        print(f"  ({does} {what[:160]})", flush=True)

    def _shown(self, state, text):
        """What the user hears or reads from the talking side, and what they said."""
        self._note(state, text)
        self._out(state, text)

    def _out(self, state, text):
        self.journal.told.by = True         # written down already: see app.show
        try:
            return self.outer(state, text)
        finally:
            self.journal.told.by = False

    def _note(self, state, text, who=None, w=None):
        if state == "said":
            self.journal.heard(text)
        elif state in ("say", "confirm"):
            self.journal.said(text, who or self, w)
        elif state == "error":
            self.journal.add("failed", f"this went wrong: {text}", who or self, w, True)

    def _take(self):
        """A work agent that has done nothing yet."""
        with self.lock:
            if self.spare.job or self.spare.thought:    # it does an instant command right now
                return self._hire()
            worker, self.spare = self.spare, self._hire()
            worker.planner.stale = True     # what it knows of the talk is from when it was made
            return worker

    def _leave(self, worker):
        self.crew = [x for x in self.crew if x is not worker]
        worker.leave()

    def _tidy(self):
        """Let go of the agents whose jobs are over, but for the latest few: more can be added to those."""
        with self.lock:
            over = [w for w in self.works if w.state in OVER and w.worker and not w.worker.job and not w.worker.teaches()]
            for w in sorted(over, key=lambda w: w.end)[:-TALKS]:
                self._leave(w.worker)
                w.worker = None
            over = [w for w in self.works if w.state in OVER and not w.worker]
            for w in over[:-KEEP]:
                self.works.remove(w)

    def fresh(self):
        """New conversations for the work: another model or effort was chosen, or the user wants all forgotten. A running job goes on as it is."""
        with self.lock:
            for w in self.works:
                if w.worker and not w.worker.job:
                    self._leave(w.worker)
                    w.worker = None
            if not self.spare.job:
                self._leave(self.spare)
                self.spare = self._hire()

    # ---- all as one, for the app ----
    def _asker(self):
        return next((x for x in self.crew if x.question), None)

    @property
    def question(self):
        asker = self._asker()
        return asker and asker.question

    @question.setter
    def question(self, value):
        pass

    @property
    def asking(self):
        return self.asked

    @asking.setter
    def asking(self, value):
        pass

    def on_screen(self):
        """Whether any agent has a job that may use the screen."""
        return any(x.job or x.acting for x in self.crew)

    def busy(self):
        """Whether anything is going on that the screen or the user is needed for."""
        return bool(self.job or self.on_screen() or self.question or self._due() or any(w.state == "waiting" for w in list(self.works)))

    def working(self):
        """Whether a request is not over yet. Takes no lock: it is asked from everywhere."""
        return bool(any(x.job for x in self.crew) or self._due() or any(w.state in ("waiting", "running") for w in list(self.works)))

    def _due(self):
        """The news to be told now."""
        return [x for x in list(self.news) if not self.hold(x[0])]

    def _several(self, work):
        """Whether the user has to be told that this job is meant: there are others in hand."""
        return any(w is not work and w.state in ("waiting", "running", "paused") for w in list(self.works))

    def _unheard(self):
        question = self.question
        if question:
            question[2] = "unheard"         # asked again: see Worker._question
            question[0].set()

    def final(self, text, early=False):
        asker = self._asker()
        if text and asker and early != "unheard" and not actions.STOP.fullmatch(actions.plain(text)):
            self.missed.append(f"The user answered the question of job {asker.work.n if asker.work else '?'}: {text}")
        if text:
            self._line(f"User: {text}")
        super().final(text, early)

    def told_user(self, text):
        super().told_user(text)
        self._line(f"Peregrine: {text}")

    def _line(self, text):
        self.lines = [*self.lines[-9:], text[:400]]

    def _strayed(self, worker, what, answer):
        """The user's answer to a question was something else. That job hears it; it may also be a wish for another one."""
        w = worker.work
        if not w:
            return
        with self.lock:
            if self.job:
                return self.missed.append(f"The user said, when job {w.n} asked: {answer}")
            job = Job(f"{answer}\n[They said this when job {w.n}, {w.subject}, asked them: {json.dumps(what)}. Job {w.n} has heard it and acts "
                      "on what it means for that job. Hand over what it asks for beyond that job, to another job or as a new one. "
                      "When it is all for that job, write done.]", True, answer)
            job.title = answer
            self.job = job
            self.jobs.put(job)

    def stop(self, why, sides=True):
        """End everything; without sides, only the talking and what uses the screen."""
        with self.lock:
            self.news = [x for x in self.news if x[0].side and not sides]
            for w in self.works:
                if w.state in ("waiting", "running", "paused") and (sides or not w.side):
                    self._end(w, "stopped", "the user stopped it")
        for worker in self.crew:
            if worker.job:
                worker.stop("")
        super().stop(why)

    def takeover(self):
        """The user took the mouse: those that use the screen pause. Who only watches, thinks up a question or needs no screen goes on."""
        with self.lock:
            using = [x for x in self.crew if x.acting and not x.question and x.desktop in self.screen.pointers]
            if not using or self.question:
                return
            for w in self.works:            # what is about to begin would only fight for the mouse
                if not w.side and (w.state == "waiting" or w.state == "running" and w.worker in using):
                    w.state = "paused"
                    self.journal.add("paused", "paused, because the user took the mouse", None, w, True)
        for i, worker in enumerate(using):
            worker.takeover() if i == 0 or worker.job and worker.job.auto else worker.stop("")

    def scheduled(self, task, finish):
        if self.job or self._due() or self.on_screen() or any(w.state == "waiting" for w in self.works):
            return "you were busy with me"
        return self._take().scheduled(task, finish)

    def close(self):
        self.planner.close()
        for worker in self.crew:
            worker.planner.close()

    # ---- jobs ----
    def give(self, text, side, job, subject=""):
        with self.lock:
            self.count += 1
            w = self.kind(self.count, text, side, job, self.lines[-7:], subject)
            self.works.append(w)
        print(f"job {w.n}{', without the screen' if side else ''}, {w.subject}: {text}", flush=True)
        self.journal.add("opened", f"opened: {text}", self, w)
        self._start_next()
        return w

    def _start_next(self):
        """Begin every job that waits, as long as there is room."""
        with self.lock:
            for w in [w for w in self.works if w.state == "waiting"]:
                autos = [x for x in self.crew if x.job and x.job.auto]
                if sum(x.state == "running" for x in self.works) + len(autos) >= max(1, self.most()):
                    if autos:               # a scheduled task gives way, and is tried again later
                        with autos[0].lock:
                            autos[0]._cancel("The user needs you now.")
                    return                  # _ended() comes back here
                w.state, w.start, w.why = "running", time.monotonic(), ""
                w.gone.clear()
                if w.side:
                    threading.Thread(target=self._aside, args=(w,), daemon=True).start()
                    continue
                again = w.worker is not None
                if not again:
                    w.worker = self._take()
                    w.worker.work, w.worker.about = w, w.subject
                others = [f"{x.n}. {x.subject}" for x in self.works if x.state == "running" and x is not w]
                w.job = Job(w.brief(others, again), True, w.raw or " ")
                w.job.early, w.job.offer, w.job.title = w.early, w.offer, w.subject if again else w.text
                w.job.event = self.equal    # no words of the user begin it
                w.added = []
                w.worker.begin(w.job)

    def _end(self, w, state, why=""):
        self.journal.add("over", {"done": "done", "stopped": "stopped"}.get(state, state) + (f": {why}" if why else ""), w.worker, w, True)
        w.state, w.why, w.end = state, why, time.monotonic()
        w.gone.set()

    def _ended(self, worker, job):
        """A work agent is through: with a job, a scheduled task or an instant command."""
        worker.desktop.release() if worker.job else worker.desktop.end()       # it may go on already
        w = worker.work
        with self.lock:
            if not w:
                if worker is self.spare:
                    if worker.thought:      # it has a conversation now
                        self.spare = self._hire()
                        self._leave(worker)
                    else:
                        worker.desktop = Seat(self.screen)
                else:
                    self._leave(worker)
            elif w.job is job and w.state == "running":
                if job.cancelled.is_set():
                    self._end(w, "stopped", job.why)
                elif w.why:                 # it showed an error
                    self._end(w, "failed", w.why)
                    self.news.append((w, f"This failed: {w.why}"))
                elif job.notes:             # added in its last moment
                    w.added += job.notes
                    w.state = "waiting"
                else:
                    self._end(w, "done")
                    if not w.reports and time.monotonic() - w.start > LONG:
                        self.news.append((w, "This is done."))
            if w and w.state in OVER:
                print(f"job {w.n} {w.state} after {time.monotonic() - w.start:.1f} s", flush=True)
        self._tidy()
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
                      f"needs the user's approval: {got['held']}\nGet that with confirm, do it, and report on the whole.", False, job, w.subject)
            break
        print(f"job {w.n} {w.state} after {time.monotonic() - w.start:.1f} s", flush=True)
        self._tidy()
        self._start_next()
        if not self.job and not self.working():
            self.show("finished", "")

    def _add(self, n, words):
        """More for a job: at once if it runs, or else it goes on with this, with what it knows."""
        with self.lock:
            w = next((w for w in self.works if w.n == n), None)
            if not w:
                raise ValueError(f"there is no job {n} any more. Hand it over as a new job")
            note = f"{words} (the user's exact words: {self.job.raw if self.job else ''})"
            if self.job:                    # their latest words are what can approve something now
                w.raw, w.early, w.offer = self.job.raw or w.raw, self.job.early, self.job.offer
            if w.state == "running" and not w.side:
                w.job.raw, w.job.early, w.job.offer = w.raw or " ", w.early, w.offer
                w.job.notes = [*w.job.notes, note]
                return
            w.added = [*w.added, note]
            if w.state in OVER:
                w.state = "waiting"
                print(f"job {w.n} goes on: {words}", flush=True)
        self._start_next()

    def _drop(self, n):
        with self.lock:
            found = [w for w in self.works if n in (None, w.n) and w.state in self.open_states]
            if n is not None and not found:
                raise ValueError(f"job {n} is not in hand")
            running = [w.worker for w in found if w.worker and w.worker.job is w.job and w.job]
            for w in found:
                self._end(w, "stopped", "the user dropped it")
            self.news = [x for x in self.news if x[0] not in found]
        for worker in running:
            worker.stop("")
        for w in found:
            if w.worker and w.worker.watcher:
                w.worker.watcher.drop(w.subject)
        self._start_next()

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

    def _from_worker(self, worker, state, text):
        """What a work agent shows. What it says is for the Talker to tell; the rest the user sees or hears as it is."""
        w, several = worker.work, self._several(worker.work)
        if state == "say":
            if w:
                w.reports.append(text)
            if worker.teaches() and not worker.board["aside"] or not w:       # a lesson: its words belong to what it draws
                self.told_user(text)
                self._note(state, text, worker, w)
                return self._out("say", text)
            print(f"job {w.n} reports: {text}", flush=True)
            self.news.append((w, text))
            return None
        if state == "error" and w:
            w.why = text
            return print(f"job {w.n} error: {text}", flush=True)
        if state == "confirm":
            text = f"About {w.subject}: {text}" if w and several else text
            self.asked = text
            self.told_user(text)
        self._note(state, text, worker, w)
        if state in ("acting", "recording") and w:
            w.doing = text
        if state != "idle" or text:
            self._out(state, f"{w.subject}: {text}" if w and several and state in ("acting", "held") else text)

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

    def _instant(self, text):
        """An instant command that may be done now. While work agents use the screen, only what cannot disturb them: what is in front may be theirs."""
        lines = actions.instant(text, self.desktop.find_app, self.desktop.shortcuts)
        return lines if lines and (not self.on_screen() or all(
            l.startswith(("wheel", "press page", "open", "clear", "board", "stay")) for l in lines)) else None

    def _simple(self, text):
        return actions.STOP.fullmatch(actions.plain(text)) or self._instant(text)

    def _work(self, job):
        if not getattr(job, "news", False) and self._instant(job.text):
            job.go.wait()
            if job.cancelled.is_set():
                return
            with self.lock:
                worker = self.spare if not self.spare.job else self._hire()
                worker.desktop.loose = True
                worker.begin(Job(job.text, True))
            self.missed.append(f"The user said: {job.text} (done already)")
            if not (self.lost() and self.speaking() != self.told):
                return
            job.text = f"{job.text} (done already)"       # they still need the reply before this
        self._talk(job, job.cancelled.is_set)

    def _journal(self):
        got, self.read = self.journal.since(self.read, self, self.heard)
        return "[Journal: everything that you, all of you together, did and heard since your last reply. It is what happened: answer from it.\n" + \
            self.journal.text(got) + "]\n" if got else ""

    def _status(self):
        with self.lock:
            works = [w.told() for w in self.works]
            for w, _ in self.news:
                works.append(f"(News of job {w.n} has just come in. You get it, and tell it, right after this reply.)")
            of = self.boards["of"]
            board = self.boards["board"] and (f" by job {of.work.n}" if of and of.work else "")
        return ("[Jobs:\n" + "\n".join(dict.fromkeys(works)) + "]\n" if works else "") + \
            (f"[A board is up{board}: what the user says about it goes there with add.]\n" if board is not None else "")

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
        told = "".join(f"[News of job {w.n}, {w.subject}: {text}]\n" for w, text in news)
        prompt = f"[Now: {time.strftime('%A %Y-%m-%d %H:%M')}]\n{rules}{reports}{self._journal()}{self._status()}{told}" + \
            ("[The user has said nothing new. Tell them the news now, with say" +
             (", and name its subject, because other jobs are in hand" if news and self._several(news[0][0]) else "") + ".]" if event else f"The user said: {job.text}")
        self.heard = [*self.heard[-5:], job.raw or ""]
        note = self.speaking()
        fresh = bool(note and note != self.told)
        if fresh:
            prompt = f"[{note}]\n{prompt}"
        if self.dropped:
            prompt, self.dropped = f"[{self.dropped}]\n{prompt}", ""
        if self.missed:
            prompt, self.missed = "[Also said since your last reply:\n" + "\n".join(self.missed) + f"]\n{prompt}", []
        if not event:
            self.show("thinking", job.title or job.text)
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
                            self.give(args[0], verb == "side", job, args[1])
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
                    text = (f"About {news[0][0].subject}: " if self._several(news[0][0]) else "") + " ".join(t for _, t in news)
                    self.told_user(text)
                    self.show("say", text)
                elif not job.why.startswith("The user stopped"):
                    with self.lock:
                        self.news = news + self.news
