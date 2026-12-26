"""Equal agents, each of which does everything. The one at the front hears the user, and does what they ask itself, at once.

When a job takes more than one reply, the agent keeps it as its own, and the next one, already warm, steps to the front. All read one
journal: see journal.py. Crew stands in for them all, as duo.Talker does for its pair; screen turns, questions and the list of jobs
are the same.

The jobs are also the user's list of tasks: every wish is on it from the moment it is given, it outlives a restart, free agents take the
next one by themselves, and the live view shows it."""
import json, os, re, threading, time
from . import actions, duo
from .agent import Agent, Job
from .journal import SECRETS

OWN = ("pass", "stop", "hand", "take", "resume", "maybe", "keep", "panel")
OPEN = ("waiting", "running", "paused", "needs", "watching", "maybe")     # needs: the user; watching: a lookout of it is on
MAYBES, OVER_KEPT, OVER_TOLD, SHOWN_FOR = 8, 30, 6, 900   # maybes kept; finished tasks kept, and told to the front; seconds the view shows them
GOES_ON = re.compile(r"\s*(?:and|or|but|then|with|for|to|in|at|on|from|because|so that|which|who)\b")     # not the start of a sentence
THINKS = 2.5                                # seconds after its last step that the view says an agent works out the next one
SLOW = ("watch", "live", "lookup", "teach")     # commands that take their time: the front is free for others meanwhile
WINDOWS = 14                                # open windows named to an agent when its job begins
VOICE = 60                                  # seconds that a report waits for the voice to finish something else, at most
LATE = ("watch", "filmed", "brief", "paused")   # what may make the report of a running job untrue; at the front, everything weighty may


def parse(line):
    """A command that only a crew has -> (verb, args). Raises ValueError."""
    verb, _, rest = line.strip().partition(" ")
    rest, texts = rest.strip(), []
    number = re.match(r'"?(\d+)"?(?:\s+|$)', rest)
    if verb == "resume":
        return verb, []
    if verb == "keep" and number and number.end() == len(rest):
        return verb, [int(number[1])]
    if verb == "panel" and rest.strip('" '):
        return verb, [rest.strip('" ').lower()]
    if verb == "stop":
        which = rest.strip('" ').lower()
        if not (which == "all" or which.isdigit()):
            raise ValueError(f"stop needs the number of a job, or all: {line}")
        return verb, [int(which) if which.isdigit() else None]
    left = rest[number.end():] if verb == "pass" and number else rest
    try:
        while left:
            text, end = json.JSONDecoder(strict=False).raw_decode(left)
            texts, left = [*texts, text], left[end:].lstrip()
    except ValueError:
        texts = [left.strip('"')] if verb not in ("hand", "maybe") else []
    texts = [t.strip() for t in texts if isinstance(t, str) and t.strip()]
    if verb == "pass" and number and len(texts) == 1:
        return verb, [int(number[1]), texts[0]]
    if verb in ("hand", "maybe") and len(texts) in (1, 2):
        return verb, [texts[0] if len(texts) == 2 else "", texts[-1]]
    if verb == "take" and texts:
        return verb, [texts[0]]
    raise ValueError({"pass": "pass needs the number of the job and the words in quotes", "take": "take needs the subject in quotes",
                      "keep": "keep needs the number of a maybe", "panel": "panel needs show, hide or a place in quotes"}.get(
        verb, f"{verb} needs the subject and the job, each in quotes") + f": {line}")


def _hidden(x):
    """The same, without the passwords."""
    return [_hidden(v) for v in x] if isinstance(x, list) else {k: _hidden(v) for k, v in x.items()} if isinstance(x, dict) else \
        SECRETS.hide(x) if isinstance(x, str) else x


class Task(duo.Work):
    """One job, whoever does it, and one line of the list of tasks."""
    need = ""                               # the question that only the user can answer
    asleep = False                          # paused only until Peregrine listens again
    made = 0.0                              # when it came onto the list, on the clock

    def saved(self):
        return {"n": self.n, "subject": self.subject, "text": self.text, "raw": self.said, "state": self.state, "why": self.why,
                "need": self.need, "added": self.added, "reports": self.reports[-3:], "made": self.made, "ended": self.ended_at}

    @property
    def said(self):
        return self.words if self.words else self.raw or ""

    words, ended_at = "", 0.0               # the user's words before a restart: they approve nothing any more

    @property
    def screenless(self):
        """It has done nothing on the screen so far."""
        return bool(self.worker and not self.worker.desktop.used)

    def brief(self, others=(), goes_on=False):
        added = ("\n[Added:\n" + "\n".join(self.added) + "]") if self.added else ""
        asked = f"\n[You had asked the user: {json.dumps(self.need)}]" if self.need else ""
        if goes_on:
            return f"[Your job {self.n}, {self.subject}, goes on.]{asked}{added}"
        talk = "\n".join(self.lines)
        return (f"[Job {self.n}, {self.subject}, is yours. The agent at the front opened it, after the user said: {json.dumps(self.said)}]\n"
                f"The job: {self.text}" + (f"\n[The talk just before:\n{talk}]" if talk else "") +
                ("\n[Reported in this job before: " + " ".join(self.reports)[-1500:] + "]" if self.reports else "") + asked + added)

    def told(self):
        now = time.monotonic()
        how = {"waiting": "waits for a free agent", "maybe": "a maybe: the user has yet to say whether they want it",
               "needs": f"needs the user, who was asked: {json.dumps(self.need)}", "watching": "its work goes on elsewhere, with a lookout on it", "running": f"in hand for {now - self.start:.0f} s",
               "paused": "paused" + (f": {self.why}" if self.why else "")}.get(
            self.state, f"{self.state} {now - self.end:.0f} s ago" + (f": {self.why}" if self.why else ""))
        return f"job {self.n} ({self.subject}), {how}. The job: {duo.schedule.short(self.text, 160)}" + \
            (f". Now: {self.doing[:100]}" if self.doing and self.state == "running" else "") + \
            (f". It reported: {duo.schedule.short(self.reports[-1], 200)}" if self.reports else "")


class Member(duo.Worker):
    """One of the agents. work: the job that is its own; without one it is at the front, or next to be."""
    barred = ()
    beyond = "\nAnother agent has heard this too, and does whatever they ask beyond this job. Do your part of it only. When this job still waits " \
        "for their word, end it with say and a question that names what waits, then done: it stays on the list for them."
    team = None
    since = 0                               # where the journal was when its present request began

    # ---- what the one at the front has besides ----
    @property
    def reports(self):
        return self.team.reports if self.team and not self.work else None

    @reports.setter
    def reports(self, value):
        pass

    def begin(self, job):
        with self.lock:
            self.job = job
            self.jobs.put(job)

    def scheduled(self, task, finish):
        return Agent.scheduled(self, task, finish)

    def _work(self, job):
        # until it does something it looks at the screen as the user has it, without waiting for a turn
        self.since = self.journal.n
        self.desktop.begin(job.cancelled.is_set, peek=not (self.work and self.desktop.used))
        if job.instant:
            self.desktop.loose = True
            return Agent._work(self, job)
        self.desktop.connect()
        self._plan(job, job.cancelled.is_set)

    def _look(self):
        if not self.desktop.peeking:
            return super()._look()
        self.window, self.blank = "", not self.teaches()
        try:
            told = Agent._look(self)
        finally:
            self.blank = False
        self.desktop.capture()
        return told

    # ---- the journal ----
    def news(self, prompt, job):
        got, self.read = self.journal.since(self.read, self, self.heard)
        self.heard = [*self.heard[-5:], job.raw or ""]
        jobs = "" if self.work else self.team.listed()
        if job.first:
            jobs += self._windows()
        return (f"[Journal, since your last reply:\n{self.journal.text(got, 3 if self.work else 8)}]\n" if got else "") + jobs + prompt

    def _windows(self):
        try:
            found = [title for _, title in self.desktop.windows()][:WINDOWS] if hasattr(self.desktop.screen.desktop, "windows") else []
        except Exception as e:              # KWin may be restarting
            print(f"windows not listed: {e!r}", flush=True)
            return ""
        return "[Windows that are open, the one in front first; open with a title brings that one up: " + \
            ", ".join(json.dumps(t[:80], ensure_ascii=False) for t in found) + "]\n" if found else ""

    def late(self):
        """At the front all that matters counts. A report on a job of its own does not depend on how the others fare."""
        return self.journal.text([e for e in self.journal.weighty(self.read, self) if not self.work or e.kind in LATE])

    # ---- its own job ----
    def wrote(self, verb, args):
        if verb in SLOW:
            self.team.keep(self, self.job)
        super().wrote(verb, args)

    def step(self, turn, job, cancelled):
        again, job.again = job.again, False
        if turn:
            job.first = False
            if job.acted and not again:
                self.team.keep(self, job)

    def goes_on(self, job, verb):
        if verb in ("confirm", "schedule"):
            self.team.keep(self, job)

    def _question(self, what, job=None):
        """Without an answer the job waits for the user, on the list, and the others go on."""
        w = self.work
        if not w:
            return super()._question(what, job)
        w.need = what
        self.journal.add("needs", f"needs the user: {what}", self, w, True)
        answer, early = super()._question(what, job)
        if (not answer or early == "talking") and self.team.waits(self, w):
            return "", "talking"
        w.need = ""
        return answer, early

    def own(self, line, job):
        verb = line.split(" ", 1)[0]
        if verb == "next" and not self.reports:
            raise ValueError("the agent at the front tells the next report")
        if verb not in OWN:
            return ""
        if job.auto:
            raise ValueError("a scheduled task is done by one agent, alone")
        self.team.command(self, job, *parse(line))
        return "go on" if verb == "take" else "told"


class Crew(duo.Talker):
    kind, equal, open_states = Task, True, OPEN

    def __init__(self, desktop, hire, show, recall=lambda query: "[Nothing is saved]", speaking=lambda: "", most=lambda: 5,
                 efforts=lambda: ("low", "low")):
        """hire(screen) -> a new Member. efforts() -> how much they think at the front, and in a job of their own."""
        self.front, self.efforts, self.outdated = None, efforts, False
        self.file = lambda: None            # where the list is kept, or None if nothing may be saved
        self.view = lambda rows: None       # draws the live view
        self.outside = {}                   # what runs without any of the agents, such as a scheduled script: {name: when it began}
        self.stir, self.written = threading.Event(), None
        super().__init__(desktop, hire, None, show, recall, speaking, most=most)
        self.front = self._hire()
        self.journal.changed = self.stir.set
        threading.Thread(target=self._keep_up, daemon=True).start()

    # ---- the agents ----
    def _hire(self):
        member = super()._hire()
        member.team, member.heard = self, []
        member.speaking = lambda: "" if member.work else self.speaking()
        member.lost = lambda: not member.work and self.lost()
        return member

    def _take(self):
        member = super()._take()
        member.planner.think(self.efforts()[1])
        return member

    def _next(self):
        """The spare steps to the front."""
        self.front, self.spare = self.spare, self._hire()
        self.front.planner.stale, self.outdated = True, False

    def fresh(self):
        with self.lock:
            super().fresh()
            if self.front.job:
                self.outdated = True
            else:
                self._leave(self.front)
                self._next()

    def keep(self, member, job, subject=""):
        """This job takes more than one reply: it is that agent's own from now on, and another one steps to the front."""
        with self.lock:
            if member.work or not job or job.cancelled.is_set() or job.event or job.auto or job.instant:
                return
            self.count += 1
            w = self.kind(self.count, job.text, False, job, self.lines[-7:], subject)
            w.state, w.worker, w.job, w.made = "running", member, job, time.time()
            w.start = job.start
            member.work, member.about = w, w.subject
            self.works.append(w)
            if self.job is job:
                self.job = None
            if member is self.front:
                self._next()
        self.journal.claim(member.since, member, w)
        print(f"job {w.n}, {w.subject}: {job.text}", flush=True)
        self.journal.add("opened", f"opened: {job.text}", member, w)
        member.planner.think(self.efforts()[1])

    # ---- all as one, for the app ----
    @property
    def planner(self):
        return self.front.planner

    @planner.setter
    def planner(self, value):
        pass

    @property
    def told(self):
        return self.front.told if self.front else ""

    @told.setter
    def told(self, value):
        if self.front:
            self.front.told = value

    def overheard(self, text):
        self.journal.add("note", text)

    def on_screen(self):
        return any(x.acting or x.job and x.desktop.used for x in self.crew)

    def maybe(self, text):
        """Plan ahead only for a whole sentence, because a picture goes along."""
        with self.lock:
            if text and actions.patience(text) > actions.NORMAL:
                return self.resume()
            if text and not self.question:
                self._make_way(text)
            super().maybe(text)

    def _make_way(self, text):
        """The user has said something more while the front is busy with what they said before. Each gets an agent of its own, and nothing
        said is dropped. Only the rest of a sentence joins what it belongs to, if nothing has come of that yet."""
        job = self.job
        if not job or not job.go.is_set() or job.event or job.instant or actions.STOP.fullmatch(actions.plain(text)):
            return
        if job.handed and not job.acted:    # it is still writing down what they want
            self.job = None
            self._next()
        elif job.begun or not (GOES_ON.match(text) or actions.patience(job.raw) > actions.NORMAL):
            job.light = not job.acted
            self.keep(self.front, job)

    def final(self, text, early=False):
        with self.lock:
            if text and not self.question:
                self._make_way(text)
            super().final(text, early)
            self.missed.clear()             # all of that is in the journal

    def _cancel(self, note):
        if self.job:
            self.job.cancel(note)
            self.job, self.front.dropped = None, note

    def _start(self, text, committed, raw=None, early=False):
        if self.job and not self.job.go.is_set():
            self._cancel("Disregard that partial request.")
        job = Job(text, committed, raw)
        job.early, job.offer, job.instant = early, self.offered(), bool(self._instant(text))
        self._begin(job)

    def _begin(self, job):
        self.job = job
        self.front.begin(job)

    def _strayed(self, member, what, answer):
        w = member.work
        with self.lock:
            if not w or self.job:
                return
            job = Job(f"{answer}\n[They said this when job {w.n}, {w.subject}, asked them: {json.dumps(what)}. Job {w.n} has heard it and acts on "
                      "what it means for that job. Do what it asks beyond that job. When all of it is for that job, write done.]", True, answer)
            job.title = answer
            self._begin(job)

    def stop(self, why, sides=True):
        """End everything; without sides, only the talking and what uses the screen."""
        with self.lock:
            on = [w for w in self.works if w.state in ("waiting", "running")]
            kept = [] if sides else [w for w in on if w.state == "running" and w.screenless]
            self.news = [] if sides else [x for x in self.news if x[0].screenless]
            for w in on:
                if w in kept:
                    continue
                if sides and w.state == "running":
                    self._end(w, "stopped", "the user stopped it")
                else:                       # it stays on the list
                    w.state, w.asleep = "paused", not sides
                    w.why = "until the user says to go on" if sides else "until you listen again"
        for member in self.crew:
            if member.job and (not member.work or member.work not in kept):
                member.stop("")
        Agent.stop(self, why)

    def takeover(self):
        with self.lock:
            if self.job and self.front.acting and not self.question and not self.job.instant:
                self.keep(self.front, self.job)     # so that it can go on later
        super().takeover()

    def wake(self):
        """It listens again: what was paused for that goes on, and so does the list of the run before."""
        self._resume(lambda w: w.asleep, False)

    def _resume(self, which=lambda w: True, must=True):
        with self.lock:
            paused = [w for w in self.works if w.state == "paused" and which(w)]
            if must and not paused:
                raise ValueError("no job is paused")
            for w in paused:
                if w.job or w.worker:
                    w.added = [*w.added, "It was paused. Go on from where you were: look first, things may have changed."]
                w.state, w.asleep, w.why = "waiting", False, ""
        if paused:
            self._start_next()

    # ---- the list ----
    def give(self, text, side, job, subject="", state="waiting"):
        with self.lock:
            self.count += 1
            w = self.kind(self.count, text, side, job, self.lines[-7:], subject)
            w.state, w.made = state, time.time()
            self.works.append(w)
            maybes = [x for x in self.works if x.state == "maybe"]
            for x in maybes[:-MAYBES]:
                self.works.remove(x)
        print(f"job {w.n}{', maybe' if state == 'maybe' else ''}, {w.subject}: {text}", flush=True)
        self.journal.add("opened", ("on the list as a maybe: " if state == "maybe" else "" if state != "waiting" else "on the list: ") + text, self, w)
        self._start_next()
        return w

    def waits(self, member, w):
        """Its question got no answer: it waits for the user. Whether it does."""
        with self.lock:
            if w.state != "running" or w.job.cancelled.is_set():
                return False
            w.state, w.end = "needs", time.monotonic()
            w.job.cancel("It waits for the user's answer")
        print(f"job {w.n} waits for the user: {w.need}", flush=True)
        return True

    def _watched(self, w):
        watcher = w.worker.watcher if w.worker else self.spare.watcher
        return [x["label"] for x in list(watcher.list if watcher else ()) if w.subject in (x.get("for") or "").split(" and ")]

    def _end(self, w, state, why=""):
        if state == "done" and w.job and w.job.asks and w.reports:
            w.state, w.need, w.end = "needs", w.reports[-1], time.monotonic()
            return self.journal.add("needs", "waits for what the user says to that", w.worker, w)
        if state == "done" and w.state == "running" and self._watched(w):
            w.state, w.end = "watching", time.monotonic()
            return None
        w.need, w.ended_at = "", time.time()
        return super()._end(w, state, why)

    def _tidy(self):
        with self.lock:
            idle = [w for w in self.works if w.state != "running" and w.worker and not w.worker.job and not w.worker.teaches()]
            for w in sorted(idle, key=lambda w: w.end)[:-duo.TALKS]:
                self._leave(w.worker)
                w.worker = None
            for w in [w for w in self.works if w.state in duo.OVER and not w.worker][:-OVER_KEPT]:
                self.works.remove(w)

    def restore(self):
        """The list as it was before a restart. What was not over goes on once it listens: see wake()."""
        try:
            with open(self.file() or os.devnull) as f:
                old = json.load(f)
        except (OSError, ValueError):
            return
        with self.lock:
            for x in old:
                w = Task(x["n"], x["text"], False, Job("", True), [], x["subject"])
                w.raw, w.words, w.state, w.why, w.need = "", x["raw"], x["state"], x["why"], x["need"]
                w.added, w.reports, w.made, w.ended_at = x["added"], x["reports"], x["made"], x["ended"]
                if w.state in ("running", "waiting", "paused"):
                    if w.state == "running":
                        w.added = [*w.added, "You were restarted in the middle of this. Look first how far it is, and do only what is still open."]
                    w.asleep = w.state != "paused" or w.why == "until you listen again"
                    w.state, w.why = "paused", "until you listen again" if w.asleep else w.why
                self.works.append(w)
                self.count = max(self.count, w.n)

    def _keep_up(self):
        """Save the list and draw the live view, as soon as anything has changed."""
        rows = None
        while True:
            self.stir.wait(0.4)
            self.stir.clear()
            try:
                for w in [w for w in list(self.works) if w.state == "watching" and not self._watched(w)]:
                    self._end(w, "done")
                self._save()
                new = self.overview()
                if new != rows:
                    rows = new
                    self.view(rows)
            except Exception as e:          # the work goes on without it
                print(f"live view: {e!r}", flush=True)
            time.sleep(0.05)

    def _save(self):
        with self.lock:
            now = json.dumps(_hidden([w.saved() for w in self.works]))
        file = self.file()
        if not file or now == self.written:
            return
        with os.fdopen(os.open(file + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(now)
        os.replace(file + ".new", file)
        self.written = now

    def overview(self):
        """For the live view, straight from the journal and the list: [{"n", "subject", "state", "now", "before"}], what runs first."""
        def row(n, subject, state, steps=(), now=""):
            steps = [t for t, _, _ in steps]
            return {"n": n, "subject": SECRETS.hide(subject), "state": state, "now": now or (steps.pop() if steps else ""), "before": steps[-2:]}

        def doing(n, subject, steps):
            idle = not steps or steps[-1][1] > THINKS and steps[-1][2] not in (*SLOW, "tool")
            return row(n, subject, "in work", steps, "getting started" if not steps else "working out the next step" if idle else "")
        out = []
        for m in list(self.crew):
            if m.job and not m.work and not m.job.instant and (m.job.acted or m.job.auto):
                out.append(doing(0, duo.schedule.short(m.job.raw if m.job else "", 40), self.journal.steps(who=m, after=m.since)))
        out += [row(0, name, "in work", now="running by itself, away from the screen") for name in list(self.outside)]
        works = list(self.works)
        for w in works:
            if w.state == "running" and not (w.job.light and not w.job.acted):
                out.append(row(w.n, w.subject, "needs you", now=w.need) if w.need else doing(w.n, w.subject, self.journal.steps(w)))
        out += [row(w.n, w.subject, "in work", self.journal.steps(w, most=2), "waiting for " + ", ".join(self._watched(w))) for w in works if w.state == "watching"]
        out += [row(w.n, w.subject, "needs you", now=w.need) for w in works if w.state == "needs"]
        out += [row(w.n, w.subject, w.state) for state in ("waiting", "paused", "maybe") for w in works if w.state == state]
        late = [w for w in works if w.state in duo.OVER and time.time() - w.ended_at < SHOWN_FOR]
        return out + [row(w.n, w.subject, w.state) for w in sorted(late, key=lambda w: w.ended_at)[-3:]]

    # ---- jobs ----
    def listed(self):
        with self.lock:
            on = [w.told() for w in self.works if w.state not in duo.OVER]
            over = [w.told() for w in self.works if w.state in duo.OVER][-OVER_TOLD:]
            of = self.boards["of"]
            board = self.boards["board"] and (f"by job {of.work.n}: what the user says about it goes there" if of and of.work else "by you")
        return ("[The list, in hand now:\n" + "\n".join(on) + "]\n" if on else "") + ("[The list, over:\n" + "\n".join(over) + "]\n" if over else "") + \
            (f"[A board is up, put there {board}.]\n" if board else "")

    def command(self, member, job, verb, args):
        # the user's own words go along only while they are what this agent is dealing with
        users = not job.event and (job.first or not job.acted)
        job.handed = job.handed or verb in ("pass", "hand", "maybe", "keep")
        if verb == "pass":
            self._pass(member, job, *args, users)
        elif verb == "stop":
            self._halt(member, *args, users)
        elif verb == "keep":
            with self.lock:
                w = next((w for w in self.works if w.n == args[0] and w.state in ("maybe", "paused")), None)
                if not w:
                    raise ValueError(f"job {args[0]} is no maybe")
                w.state, w.asleep, w.why = "waiting", False, ""
            self.journal.add("kept", "is wanted: it waits for a free agent", member, w)
            self._start_next()
        elif verb == "panel":
            self.setting({"hide": "panel=off", "show": "panel=on"}.get(args[0], f"panel_place={args[0]}"))
            self.journal.add("panel", f"the live view: {args[0]}", member)
        elif verb == "maybe":
            self.give(args[1], False, job, args[0], "maybe")
        elif verb == "hand":
            subject, text = args
            same = next((w for w in list(self.works) if subject and w.subject.lower() == subject.lower() and w.state not in duo.OVER), None)
            if same:
                raise ValueError(f"job {same.n} has that in hand: what is new goes there with pass")
            self.give(text, False, job, subject)
        elif verb == "take":
            self.keep(member, job, *args)
            if member.work:
                member.work.subject = member.about = " ".join(args[0].split())[:60]
        else:
            self._resume()

    def _pass(self, member, job, n, words, users):
        with self.lock:
            w = next((w for w in self.works if w.n == n), None)
            if not w:
                raise ValueError(f"there is no job {n} any more: do it yourself, as a new wish")
            if w.worker is member:
                raise ValueError(f"job {n} is your own: act on the words yourself")
            note = f"{words} (the user's exact words: {job.raw})" if users else f"{words} (from another agent; the user has not said this)"
            if users:                       # their latest words are what can approve something now
                w.raw, w.early, w.offer = job.raw, job.early, w.need or job.offer
            if w.state == "running":
                w.job.raw, w.job.early, w.job.offer = w.raw or " ", w.early, w.offer
                w.job.notes = [*w.job.notes, note]
            else:
                w.added = [*w.added, note]
                if w.state in (*duo.OVER, "needs", "maybe", "watching"):
                    w.state, w.why = "waiting", ""
        print(f"passed on to job {n}: {words}", flush=True)
        self.journal.add("passed", f"passed on to job {n}: {words}", member)
        self._start_next()

    def _halt(self, member, n, users):
        if member.work and n == member.work.n:
            raise ValueError(f"job {n} is your own: write done to end it")
        if not users:
            raise ValueError("only the user's words end the job of another agent")
        with self.lock:
            found = [w for w in self.works if n in (None, w.n) and w.state not in duo.OVER and w.worker is not member]
            if not found:
                raise ValueError(f"job {n} is not in hand" if n else "no job is in hand")
        for w in found:
            self._drop(w.n)

    def _ended(self, member, job):
        with self.lock:
            if self.job is job:
                self.job = None
            front = member is self.front
            if not member.work and not job.event and not job.auto and not job.instant and not job.cancelled.is_set() and (job.acted or job.failed):
                # done within one reply, or it failed before anything was done: on the list all the same
                self.count += 1
                w = self.kind(self.count, job.text, False, job, [])
                w.state = "maybe" if job.failed and not job.acted else "failed" if job.failed else "done"
                w.why, w.made, w.ended_at, w.end = job.failed, time.time(), time.time(), time.monotonic()
                self.works.append(w)
                self.journal.claim(member.since, member, w)
                self.stir.set()
        long = getattr(member.planner, "count", 0) >= getattr(member.planner, "recycle", 25)
        if not front:
            super()._ended(member, job)
            with self.lock:
                w = member.work
                if w and job.light and not job.acted and w.state == "done":
                    self.works = [x for x in self.works if x is not w]      # it was only an answer: nothing for the list
                    self._leave(member)
                    return
                if w and w.state in duo.OVER and (long or member.renew) and w.worker is member and not member.teaches():
                    self._leave(member)     # should more be added, a new one reads what was done
                    w.worker = None
            return
        with self.lock:
            member.desktop.release() if member.job else member.desktop.end()
            if job.due and not job.spoken:
                if not job.cancelled.is_set():
                    self._speak(" ".join(t for _, t in job.due))
                elif not job.why.startswith("The user stopped"):
                    self.news = job.due + self.news
            if (long or member.renew or self.outdated) and not member.job:
                self._leave(member)
                self._next()

    # ---- the voice ----
    def _from_worker(self, member, state, text):
        w = member.work
        if state == "say" and not w and member.job:
            member.job.spoken = True
        if state == "say" and w and not (member.teaches() and not member.board["aside"]):
            self.journal.add("report", f"has this for the user, who has not heard it yet: {text}", member, w, True)
        if state == "error" and not w and member.job:
            member.job.failed = text
        super()._from_worker(member, state, text)

    def _speak(self, text):
        self.told_user(text)
        self.show("say", text)

    def _tell(self):
        """The turn for the voice: a report is spoken as its agent wrote it, as soon as nobody is talking. Several that came in
        meanwhile are told as one, by the agent at the front."""
        since = None
        while True:
            time.sleep(0.05)
            if not self._due() or self.job or self.question or not self.front:
                since = None
                continue
            since = since or time.monotonic()
            if self.talking() and time.monotonic() - since < (duo.CALM if self.user_talking() else VOICE):
                continue
            with self.lock:
                due = self._due()
                if not due or self.job or self.question:
                    continue
                self.news = [x for x in self.news if x not in due]
                if len({w.n for w, _ in due}) == 1:
                    self._speak(" ".join(t for _, t in due))
                else:
                    job = Job("[The user has said nothing new. These reports came in together, and they have heard none of them:\n" +
                              "\n".join(f"job {w.n} ({w.subject}): {t}" for w, t in due) + "\nTell them all in one say of a sentence or two: the "
                              "outcome of each in a few plain words, and at the end ask whether they want more on any. Then done.]", True, " ")
                    job.event, job.due, job.title = True, due, "Several reports"
                    self._begin(job)
            since = None
