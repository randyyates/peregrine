"""Turns speech into actions: instant commands, early planning, steering, stopping."""
import json, queue, re, sys, threading, time, traceback
from . import actions, drawing, names, sight
from .carry import Exchanges
from .live import CHECKS, MOST, Live
from .rules import usage, WINS
from .silence import OVERHEARD
from .watcher import squash

MAX_TURNS = 25
RESTARTS = 2                                # early screenshots in one request that may come too soon, and one more for each that was in time:
                                            # after that it waits until the window is at rest
OFFER = 120                                 # seconds in which "go ahead" can be the yes to what was said last
SILENCE, QUESTION_MOST = 30, 180            # how long a question waits once all is quiet, and at most
MEMORY = re.compile(r"\b(?:memory|context|tokens?|remember(?:ing)?|conversation|carry(?:ing)?)\b", re.I)      # then it is told how much it carries
COURTESY = re.compile(r"\b(?:any|some)thing else\b|\bwhat(?:'s| is)? (?:else|next)\b", re.I)       # a question that no task waits for


# Only self-contained requests qualify. Ambiguous references and instructions
# always need the full conversation and command policy.
POINT = re.compile(r"(?:please )?(?:move (?:the )?(?:mouse|pointer|cursor) to|hover over) ([\w -]{1,55})[.?!]?", re.I)
GENERAL = re.compile(r"(?:what (?:is|are) (?:the (?:capital|plural|opposite|meaning) of |an? )|define |how do you spell |"
                     r"what does |who was |explain (?:a |the )?|"
                     r"how many (?:seconds|minutes|hours|days|inches|feet|meters|kilometers|grams) (?:are )?in )"
                     r"([a-zA-Z][a-zA-Z -]{0,55})[.?!]?", re.I)
OVERVIEW = re.compile(r"what (?:app(?:lication)?|window|program) (?:is (?:open|active|in focus)|am I (?:using|in))(?: right now)?[.?!]?", re.I)
DEPENDENT = re.compile(r"\b(?:and|then|this|that|it|here|there|my|our|previous|last|these|those|you|your)\b", re.I)


class Job:
    """One request being worked on. Planning may start before it is committed."""
    def __init__(self, text, committed, raw=None, auto=None):
        self.raw, self.begun = raw or text, False       # what was just said; whether the user has noticed anything
        self.quiet = False                  # the user wanted silence, or was not talking to Peregrine: no reply to a report
        self.asks = False                   # its last words were a question to the user
        self.auto = auto                    # a scheduled task, carried out with nobody there: see Agent.scheduled
        self.why = ""                       # why it was cancelled
        self.text, self.cancelled, self.go = text, threading.Event(), threading.Event()
        self.early = False                  # said before the user can have heard what Peregrine said last
        self.offer = ""                     # what the user had been told just before
        self.start, self.at = time.monotonic(), time.time()
        self.did = []                       # the lines it wrote, and what the user answered: see carry.py
        self.before = ""                    # what the user had said just before, joined to this
        self.item = None                    # the number of the task on the user's list that this request is for: see Agent.go_on
        self.live = None                    # the live watch whose outcome this request brings: see Agent.tell
        self.task = None                    # the number of the task that it is at
        self.listing = self.yields = False  # it has done nothing yet but write tasks down; nor will it, the user has gone on talking
        self.told_list = True               # the model knows the numbers of the tasks it has written down
        self.answered = self.briefed = self.finished = self.nudged = False      # the user has answered it; it gave work to another agent; done
        self.planned = False               # only a full planner call needs a conversation reset
        self.preview = False               # heard while speech was still in progress
        self.worked = False                 # it has done more than talk and write things down
        self.preparing = False              # putting an approval question into words
        self.granted = None                 # a command that the user has approved, but that could not be done as the screen had changed
        self.failed = self.last = ""        # why it failed; the last thing it said
        if committed:
            self.go.set()

    @property
    def own(self):
        """Peregrine began it by itself, with the user there: they come first, and its words are not theirs."""
        return bool(self.item or self.live)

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
        self.board = None                   # the board, while it is open: {"name", "rect", "glass", "aside", "view"}
        self.screen = None
        self.screen_changed = lambda: None
        self.chosen = None                  # the view the model asked for in this request: see _look. None: the monitor in use
        self.renew = False                  # the model wrote afresh: only the last exchange is carried on from this request
        self.seen = None                    # what the screen was like in the last screenshot: see Desktop.matches
        self.shown = None                   # the view the model was last told of: (where, frame)
        self.lessons = lessons              # teaching guides: see lessons.py
        self.setting = setting              # changes one of the user's settings, as "name=value"
        self.sequences = lambda: None
        self.hints, self.remember = hints, remember     # lasting notes on apps
        self.watcher = watcher              # keeps an eye on things while this is idle
        self.recollection = None            # what was said earlier and bears on this: see recollect.py
        self.recent = Exchanges()           # the last few exchanges, which every request carries: see carry.py
        self.rules = None                   # the user's standing rules, which the planner always carries: see rules.py
        self.reports = None                 # what waits to be told unasked, in turn: see watcher.Reporter
        self.fit = lambda: None             # looks whether the scheduled tasks fit the rules: see Scheduler.refit
        self.talking = lambda: False        # whether Peregrine or the user is talking now
        self.offer = ("", 0.0)              # what the user was told last, which a "yes" may answer, and when
        self.asking = self.answer = ""      # the last question for approval, and what the user said to it
        self.scheduler = None               # tasks it has set itself for later
        self.tasks = None                   # what the user gave it to do: see tasks.py
        self.owed = ("", 0.0)               # words of a request that was dropped because more was to follow, and when
        self.aside = aside or (lambda text: show("say", text))     # what a scheduled task says: for the window, not aloud
        self.speaking = speaking            # a note on a reply that is being read out, or that the user cut off
        self.lost = lambda: False           # whether that note is on a reply that was not heard at all
        self.open = None                    # (question, command, time, answer) of the last thing held back and not approved
        self.told, self.missed = "", []     # the last such note given; what was said on both sides without the model
        self.phrases = {} if phrases is None else phrases   # replies to questions, and whether they meant yes
        # The worker owns the planner. Give it new words between turns or as a new
        # request if this one ends first. Never borrow a scheduled task's approval.
        self.followups = []
        self.working = lambda on: None
        self.job, self.question, self.lock = None, None, threading.RLock()
        self.waits = lambda: (SILENCE, QUESTION_MOST)   # how long a question waits: longer while the user is away, at the phone
        self.unasked = lambda: None         # told when a question no longer waits
        self.running = None                 # the request that is being worked on. While the user talks, self.job may be the next one already
        self.lives, self.news = [], []      # live watches that go on; those that are over, whose outcome waits for its turn: see live.py
        self.watching = lambda: None        # called when self.lives has changed
        self.jobs = queue.Queue()
        self.dropped = ""                   # what the model must be told about its last reply
        self.acting = False
        threading.Thread(target=self._loop, daemon=True).start()

    # ---- what the user says ----
    def _observe(self):
        prepare = getattr(self.desktop, "prefetch", None)
        if prepare:
            prepare()

    def preview(self, text):
        """While the speaker is still talking, prepare simple requests only.
        Do not interrupt an active job, open screen sharing or start a full conversation."""
        with self.lock:
            self.discard_preview(unless=text)
            if (self.job or self.acting or self.question or self.owed[0] or self.board
                    or self.offered().rstrip().endswith("?") or self.speaking() or self.tasks and self.tasks.next()):
                return False
            general = GENERAL.fullmatch(text)
            if not general:
                self._observe()
            visual = POINT.fullmatch(text) or OVERVIEW.fullmatch(text)
            if not (general or visual) or len(text.split()) < 4 or not getattr(self.planner, "brief_spec", None):
                return False
            if visual and not getattr(self.desktop, "connected", False):
                return False
            if not text.endswith((".", "?", "!")) or actions.HANGING.search(actions.plain(text)):
                return False
            if general and DEPENDENT.search(general[1]):
                return False
            self._start(text, committed=False, raw=text, preview=True)
            # A lost microphone or a filtered final transcript must not leave a waiting job.
            expiry = threading.Timer(8, self.discard_preview, kwargs={"job": self.job})
            expiry.daemon = True
            expiry.start()
            return True

    def discard_preview(self, unless=None, job=None):
        with self.lock:
            if (self.job and self.job.preview and not self.job.go.is_set() and self.job.raw != unless
                    and (job is None or job is self.job)):
                self._cancel("Disregard that partial request.")

    def interrupt(self, text):
        """Act on recognized words without waiting for the end of the utterance."""
        said = actions.plain(text)
        with self.lock:
            if self.job and self.job.go.is_set() and (names.fits(actions.STOP, said) or
                    not self.question and names.fits(actions.CORRECTION, said)):
                self.stop("Stopped", talking=True)
                return True
        return False

    def maybe(self, text):
        """The speaker paused. Start planning, but do nothing yet."""
        with self.lock:
            self.discard_preview(unless=text)
            if self.job and self.job.preview:
                self.job.preview = False
                return
            if self.interrupt(text):
                return
            if self.job and self.job.begun and not (self.job.listing or self.job.preparing):
                return
            if self.job and (self.job.auto or self.job.own and not (self.acting or self.question)):      # the user comes first
                self._cancel(self._cut() if self.job.own else "The user began to talk.")
            if text and self.job and self.job.listing and self.job.go.is_set() and not self.acting:
                self._yield()
            if text and not self.acting and not self.question and not self._simple(text) and not (self.tasks and names.fits(actions.LIST, actions.plain(text))):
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
            if names.fits(actions.STOP, said):
                self.missed.append(f"The user said: {text}")
                if self.reports:
                    self.reports.hush()
                return self.stop("Stopped", talking=bool(early))
            if names.fits(actions.UNWATCH, said) and not self.question and (self.lives or self.news):       # whatever else it is at goes on
                if self.job and not self.job.go.is_set():
                    self._cancel("Disregard that partial request.")
                self.missed.append(f"The user said: {text} (done already)")
                self.end_live()
                self.told_user("I've stopped watching.")
                return self.show("say", "I've stopped watching.")
            wish = self.tasks and names.fits(actions.LIST, said)
            if wish and not self.question:  # whatever it is at goes on
                if self.job and not self.job.go.is_set():
                    self._cancel("Disregard that partial request.")
                self.missed.append(f"The user said: {text} (done already)")
                self.show("task-list", "on" if wish[1] else "off")
                return self.show("idle", "Here is the task list" if wish[1] else "The task list is hidden")
            if self.question and early == "unheard":
                self.question[0].set()
                self._cancel("The user went on talking before your question could be heard. It was not asked.")
            elif self.question:
                self.question[1:] = text, early
                return self.question[0].set()
            if self.job and self.job.begun and not self.job.listing and not self.interrupt(text):
                self.followups.append((text, early))
                return
            if self.job and self.job.raw == text and not self.job.go.is_set():
                self.job.early, self.job.offer = early, self.offered()
                before = self._overtaken()
                if before:                  # it must not go on unseen, out of reach of all that is said from now on
                    note = self._cut(before)
                    before.cancel(note)
                    self.dropped = note
                return self.job.go.set()    # planned already: act now
            if self.job and not self.job.go.is_set():
                self._cancel("Disregard that partial request.")
            if self.job and self.job.listing and not self.acting:
                self._yield()
            elif self.acting or self.job and (self.job.begun or self.job.auto or self.job.own):
                self._cancel(self._cut())
            self._start(self._whole(text), committed=True, raw=text, early=early)

    def offered(self):
        """What the user was told last, if that is not long ago."""
        text, at = self.offer
        return text if time.monotonic() - at < OFFER else ""

    def told_user(self, text):
        self.offer = text, time.monotonic()

    def _whole(self, text):
        """A pause in the middle of a sentence makes two requests of it. Join them while the first has had no effect."""
        if self.job and not self.job.go.is_set():
            self._cancel("Disregard that partial request.")
        job, (owed, at), self.owed = self.job, self.owed, ("", 0.0)
        if owed and time.monotonic() - at < OFFER:
            text = f"{owed} {text}"
        if not job or job.begun or job.own or self.acting or self.question:
            return text
        self._cancel("The user went on speaking. Disregard that partial request.")
        return f"{job.text} {text}"

    def _overtaken(self):
        """The request that is still being worked on when maybe() has put the next one in its place. Not one that only writes tasks down."""
        job = self.running
        return job if job and job is not self.job and job.begun and not job.cancelled.is_set() and not job.yields else None

    def _cut(self, job=None):
        job = job or self.job
        if not (self.tasks and job and (job.task or job.item)):
            return "The user spoke while you were working. If it was not for you, carry on with the task."
        return f"The user spoke while you were at task {job.task or job.item}. If it is about that task, act on it and go on with the " \
               "task. Otherwise see to what they say now: the task then goes on by itself."

    def _yield(self):
        """The user goes on talking while their tasks were being written down. All of them get onto the list, and nothing else is done."""
        self.job.yields, self.job = True, None
        self.dropped = "The user went on speaking before you began. The tasks you wrote down are on the list; nothing else of that reply was carried out."

    # ---- the user's list of tasks: see tasks.py ----
    def go_on(self):
        """Begin the next task on the list, as a request of its own, if nothing else is going on. Returns whether it did."""
        with self.lock:
            t = self.tasks.next() if self.tasks and not (self.job or self.acting or self.question) else None
            if not t:
                return False
            job = Job(t["name"] + (f". {t['details']}" if t["details"] else ""), True)
            job.raw = ""                    # its words approve nothing
            job.item = job.task = t["n"]
            job.again, job.said = t["begun"], t["said"]
            self.tasks.set(t["n"], "now")
            self.job = job
            self.jobs.put(job)
            return True

    def take_off(self, n):
        """The user took a task off the list in the window."""
        with self.lock:
            self.tasks.remove(n)
            for task in [w.task for w in [*self.lives, *self.news] if w.task and n in ("all", w.task)]:
                self.end_live(task=task)
            if self.job and n in ("all", self.job.item, self.job.task):
                if self.question:
                    self.question[0].set()
                self._cancel("The user took that task off the list: leave it.")

    def _list(self, verb, args, job):
        """A command about the list."""
        if not self.tasks or job.auto:
            raise ValueError("a scheduled task leaves the user's task list alone" if job.auto else "there is no task list here")
        if verb == "tasks":
            if args[0] == "go":
                self.tasks.go()
                return self.show("acting", "Going on with the task list")
            return self.show("task-list", "on" if args[0] == "show" else "off")
        n, state, texts = args
        if not n and not state:
            if job.own and not job.answered:
                raise ValueError("only the user's own words make a task. Go on with the one at hand, and tell them what else you found")
            others = self.tasks.next()
            t, new = self.tasks.add(*texts, *[""] * (2 - len(texts)), job.raw or "")
            job.told_list = False
            if not job.task and (t["state"] == "now" or new and not others):
                job.task = t["n"]
                self.tasks.set(t["n"], "now")
            if not new:
                return None
            return self.show("acting", f"On the list: {t['name']}")
        going = self.tasks.next()
        n = n or job.task or going and going["state"] == "now" and going["n"]
        if not n:
            raise ValueError("give the number of the task")
        if not state:
            return self.tasks.reword(n, *texts)
        if state == "gone":
            self.tasks.remove(n)
            for task in [w.task for w in [*self.lives, *self.news] if w.task and n in ("all", w.task)]:
                self.end_live(task=task)
            return None
        if state == "first":
            return self.tasks.move(n)
        self.tasks.set(n, state, *texts)
        if state == "now":
            job.task = n
        return self.show("acting", {"now": "Beginning with", "done": "Finished", "needs": "Needs you", "waiting": "For later",
                                    "handed": "Handed over"}[state] + (f": {self.tasks.get(n)['name']}" if n != "all" else ": all tasks"))

    def _at(self, job):
        """The task that this request is at, if it is on the list as in progress."""
        t = self.tasks.get(job.task) if self.tasks and job.task else None
        return t if t and t["state"] == "now" else None

    def _settle(self, job):
        """A request has ended: what has become of its tasks. One that Peregrine took from the list by itself is always settled here, so
        that nothing is tried again and again."""
        if not self.tasks or job.auto or job.cancelled.is_set() or job.yields:
            return                          # cut off: it goes on after what the user says now
        for n in {job.item, job.task} - {None}:
            t = self.tasks.get(n)
            if not t or t["state"] != "now" and not (t["state"] == "waiting" and n == job.item):
                continue                    # the model has said how it stands
            if job.failed:
                self.tasks.set(n, "needs", job.failed)
            elif job.asks and not COURTESY.search(job.last):
                self.tasks.set(n, "needs", job.last)
            elif t["state"] == "waiting":
                self.tasks.set(n, "needs", t["note"] or "I put it off. Tell me when to go on")
            elif job.finished and not (job.worked or job.item):
                continue                    # so far only promised: its turn comes next
            elif job.finished:
                self.tasks.set(n, "handed" if job.briefed else "done", "another agent" if job.briefed else "")
            elif job.item or job.nudged:
                self.tasks.set(n, "needs", "I could not finish it")
        if not job.own and not job.quiet:
            self.tasks.spoken()

    def stop(self, why, talking=False):
        """End what is going on. A live watch goes on if there was something else to stop, such as Peregrine's talking. Without a why Peregrine
        is switched off, or to something else: then it ends too."""
        with self.lock:
            if not why or not (self.job or self.acting or self.question or talking):
                gone = self.end_live()
                if gone:
                    self.missed.append(f"Your live watch for {' and '.join(w.what for w in gone)} was ended")
                    why = why and "Stopped watching"
            if self.question:
                self.question[0].set()
            if self.job and not self.job.go.is_set():
                self._cancel("Disregard that partial request.")
            self._cancel("The user stopped you. Remaining commands were dropped. Do not assume success or continue unless asked.")
            self.followups.clear()
            self.owed = ("", 0.0)
            if self.tasks:
                self.tasks.pause("you took over the mouse" if why.startswith("You took") else "you said stop") if why else self.tasks.rest()
            self.show("idle", why)

    # ---- live watches, in the background: see live.py ----
    def watch_live(self, args, job):
        """The live command. The request goes on, and so does the talking. Raises ValueError, in words for the model."""
        seconds, what, *area = args
        checks = job.live.checks + 1 if job.live else 0
        if checks >= CHECKS:
            raise ValueError(f"you have looked often enough: tell the user that you stopped watching for {what}")
        w = Live(self.desktop, seconds, what, area, job.live.request if job.live else job.text, checks=checks)
        if w.before is None:
            raise ValueError("the screen cannot be seen now, so nothing is watched")
        with self.lock:
            if job.cancelled.is_set():
                return
            old = [o for o in [*self.lives, *self.news] if squash(o.what) == squash(what)]      # the same again takes its place
            if sum(o not in old for o in self.lives) >= MOST:
                raise ValueError(f"already watching for {MOST} things: end one first with forget")
            w.task = job.task if self._at(job) else next((o.task for o in old if self._waits(o)), None)
            for o in old:
                o.over.set()
            self.lives, self.news = [*(o for o in self.lives if o not in old), w], [o for o in self.news if o not in old]
            if w.task:                      # it is not done with this request, and is not begun anew meanwhile
                self.tasks.follow(w.task, w.label, ("live", w.id))
        w.begin(lambda: self.acting, self._seen)
        self.watching()
        self.show("acting", f"Watching for {what}")

    def _waits(self, w):
        """Whether the user's task that this watch is for still waits for it."""
        t = self.tasks.get(w.task) if self.tasks and w.task else None
        return bool(t and t["state"] == "handed" and t["watch"] == ["live", w.id])

    def _seen(self, w):
        """A watch is over, and not because anyone ended it."""
        with self.lock:
            if w.over.is_set() or w not in self.lives:
                return
            self.lives.remove(w)
            self.news.append(w)
        print(f"live: {w.outcome} after {time.monotonic() - w.start:.0f} s: {w.what}", flush=True)
        self.watching()

    def end_live(self, name="", task=None):
        """End the live watches that fit the name, or are for that task; all of them without either. Returns them."""
        want = squash(name)
        with self.lock:
            now = self.running.live if self.running else None       # its outcome is just being told: at least it does not come back
            gone = [w for w in [*self.lives, *self.news, *([now] if now else [])]
                    if (w.task == task if task else not want or want in squash(w.label) or squash(w.what) in want)]
            for w in gone:
                w.over.set()
                if self._waits(w):
                    self.tasks.set(w.task, "needs", f"I stopped watching for {w.what}. Shall I go on?")
            self.lives, self.news = [w for w in self.lives if w not in gone], [w for w in self.news if w not in gone]
        if gone:
            self.watching()
        return gone

    def tell(self):
        """What came of a live watch, as a request of its own, if nothing else is going on. Returns whether there was one."""
        with self.lock:
            if not self.news or self.job or self.acting or self.question:
                return False
            w = self.news.pop(0)
            job = Job(w.request, True)
            job.raw, job.live = "", w       # nothing that the user says now: it approves nothing
            if self._waits(w):
                job.task = w.task
                self.tasks.set(w.task, "now")
            self.job = job
            self.jobs.put(job)
            return True

    def _put_back(self, job):
        """The user began to talk before anything had come of telling this: it is told later."""
        w = job.live
        if not w or job.begun or not job.cancelled.is_set() or w.over.is_set() or job.why.startswith("The user stopped"):
            return
        with self.lock:
            self.news.insert(0, w)
            if self._at(job):
                self.tasks.follow(job.task, w.label, ("live", w.id))

    def _watched(self):
        """For the model: what it is watching, with each request."""
        with self.lock:
            lines = [f'"{w.what}", for up to {w.left():.0f} s more' for w in self.lives] + \
                [f'"{w.what}": that is over, and what came of it reaches you next, by itself' for w in self.news]
        return "[You are watching the screen live, in the background, for:\n" + "\n".join(lines) + \
            '\nYou are told when it changes: never wait for it. forget "what" ends one.]\n' if lines else ""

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
        place = self.desktop.shown()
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

    def pace(self, how):
        """Speak faster or slower from now on: one of actions.PACES, or a number. A setting: it lasts."""
        self.setting(f"voice_speed={how}")
        self.show("acting", f"My speaking speed: {how}")

    def theme(self, name):
        """How the window looks: one of actions.THEMES. A setting: it lasts."""
        self.setting(f"theme={name}")
        self.show("acting", "My window follows the system" if name == "system" else f"My window is {name}")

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
        self.chosen = "whole"               # find it on all that is shared, then show the model only its monitor
        self._look()
        place = self.desktop.place()
        rect, name = board.area(where, self.screens(), place, window)
        (ox, oy), (vw, vh), (fw, fh) = place["origin"], place["size"], place["frame"]
        on = (ox + rect[0] * vw / fw, oy + rect[1] * vh / fh, rect[2] * vw / fw, rect[3] * vh / fh)
        monitor = sight.monitor_of(on, self._monitors(place))
        inside = monitor and on[0] >= monitor[1] - 2 and on[1] >= monitor[2] - 2 and \
            on[0] + on[2] <= monitor[1] + monitor[3] + 2 and on[1] + on[3] <= monitor[2] + monitor[4] + 2
        view = ("monitor", tuple(monitor[1:])) if inside else "whole"
        if view != "whole":
            self.chosen = view
            self._look()
            place = self.desktop.place()
            rect, name = board.area(where, self.screens(), place, window)
        self.board = {"name": name, "rect": rect, "glass": glass, "aside": False, "view": view}
        self.draw({"kind": "board", "rect": rect, "name": name, "glass": glass, **self.desktop.shown()})
        return f"The board is up over {name}, at {rect[0]} {rect[1]} {rect[2]} {rect[3]} (X Y W H) in the screenshot" + \
            (", see-through over what is there" if glass else "") + ". Write and draw inside it: what you put there stays " \
            "until you clear it or close the board."

    def _monitors(self, place):
        """The monitors as (name, x, y, w, h) in the units of place(): the screen is shared in those, Qt counts in its own."""
        from .board import scale_for
        (sx, sy), (sw, sh) = place.get("stream", (place["origin"], place["size"]))
        screens = list(self.screens())
        k = scale_for([g[1:] for g in screens], (sx, sy), (sw, sh)) or 1.0
        out = []
        for name, x, y, w, h in screens:
            x, y, w, h = x / k, y / k, w / k, h / k
            left, top = max(x, sx), max(y, sy)
            right, bottom = min(x + w, sx + sw), min(y + h, sy + sh)
            if right - left >= 8 and bottom - top >= 8:
                out.append((name, round(left), round(top), round(right - left), round(bottom - top)))
        return out

    def _look(self, overview=False):
        """Point the view before a screenshot goes to the model: what it asked for, else the board while it is up, else
        the monitor with the window in use. Returns what to tell the model about it, or "" if nothing changed."""
        desktop = self.desktop
        place = desktop.place()
        (sx, sy), (sw, sh) = place.get("stream", (place["origin"], place["size"]))
        screens = self._monitors(place)
        chosen = self.chosen or (self.board["view"] if self.board and not self.board["aside"] else None)
        rect, area = None, False
        if chosen is None and len(screens) > 1:
            try:
                window = desktop.active()
            except Exception:               # KWin may be restarting: the whole desktop will do
                window = None
            monitor = window and sight.monitor_of(window[1:], screens)
            rect = tuple(monitor[1:]) if monitor else None
        elif isinstance(chosen, tuple):
            rect, area = chosen[1], chosen[0] == "area"
        limit = getattr(self.planner, "limits", sight.OTHER)
        if overview and not chosen and limit[0] > sight.STANDARD[0]:
            limit = sight.STANDARD
        try:
            desktop.view(rect, sight.frame(rect or (sx, sy, sw, sh), limit, area))
        except ValueError:                  # gone, or this system shows only all of it
            rect = None
            desktop.view(None, sight.frame((sx, sy, sw, sh), limit))
        # A cropped area can span two monitors. Only anchor the button on a single screen.
        x, y, w, h = rect or (sx, sy, sw, sh)
        screen = None if chosen == "whole" else next((name for name, left, top, width, height in screens
            if left <= x and top <= y and x + w <= left + width and y + h <= top + height), None)
        if screen != self.screen:
            self.screen = screen
            self.screen_changed()
        frame = tuple(desktop.frame_size)
        if (rect, frame) == self.shown:
            return ""
        first, self.shown = self.shown is None, (rect, frame)
        if first and rect is None and len(screens) < 2:
            return ""                       # one screen, all of it: nothing to tell
        where = sight.describe(rect, screens) if len(screens) > 1 or rect else "the whole screen"
        names = ", ".join(f'"{s[0]}"' for s in screens)
        return f"[The screenshot shows {where}, at {frame[0]}x{frame[1]}" + (
            f'. To see another part, write view "left", "right", "whole", a monitor ({names}), or X Y W H' if len(screens) > 1
            else ". To see a part of it larger, write view X Y W H") + ".]"

    def _choose(self, args):
        """The view the model asked for: words, or an area of the screenshot it has. Raises ValueError."""
        place = self.desktop.place()
        screens = self._monitors(place)
        if len(args) == 4:
            (ox, oy), (vw, vh), (fw, fh) = place["origin"], place["size"], place["frame"]
            x, y, w, h = args
            rect = (round(ox + x * vw / fw), round(oy + y * vh / fh), max(8, round(w * vw / fw)), max(8, round(h * vh / fh)))
            self.chosen = ("area", rect)
            return
        word = args[0]
        if word in ("auto", "in use", "active"):
            self.chosen = None
        elif word in ("whole", "all", "both", "everything", "desktop"):
            self.chosen = "whole"
        else:
            monitor = sight.pick(word, screens)
            if not monitor:
                raise ValueError(f"there is no monitor “{word}”: there are {', '.join(s[0] for s in screens) or 'none to choose'}")
            self.chosen = ("monitor", tuple(monitor[1:]))

    def _live(self, seconds, what, area, job, checks, cancelled):
        """A live watch for a scheduled task, which waits for it: nobody is there, and as soon as the user speaks the task gives way, to be
        tried again later. Returns the watch, or None if the task was cancelled."""
        w = Live(self.desktop, seconds, what, area, job.text, checks=checks)
        self.acting = True
        self.desktop.watch_pointer(False)
        self.show("acting", f"Watching for {what}")
        try:
            w.run(cancelled)
        finally:
            self.acting = False
        return None if cancelled() else w

    def _pictures(self, frames):
        now, self.seen = self.desktop.picture()
        return [(f"Frame {i + 1} of {len(frames)}, at {t:.2f} s" + (":" if jpeg else ": no change since the frame before"), jpeg)
                for i, (t, jpeg) in enumerate(frames)] + [("The screenshot now:", now)]

    def _aside_for(self, verb):
        """The board hides the apps below it: put it aside before using them. The model brings it back."""
        if self.board and not self.board["glass"] and not self.board["aside"] and verb in self.HIDDEN_BY_BOARD:
            self.board["aside"] = True
            hidden = threading.Event()
            self.draw({"kind": "board-aside", "hidden": hidden})
            hidden.wait(0.2)                # older front ends may not acknowledge the hide
            return True
        return False

    HIDDEN_BY_BOARD = ("click", "move", "drag", "scroll", "type", "press", "open")

    def _simple(self, text):
        said = actions.plain(text)
        return (names.fits(actions.STOP, said) or actions.SEQUENCE.fullmatch(said)
                or names.fits(actions.UNWATCH, said) and (self.lives or self.news)
                or actions.instant(text, self.desktop.find_app, self.desktop.shortcuts))

    def _cancel(self, note):
        if self.job:
            planned = not self.job.go.is_set()
            if self.job.before and planned:
                self.owed = self.job.before, time.monotonic()       # said and complete: only what followed it was not
            self.job.cancel(note)
            if self.job.begun or self.question or not planned and note.startswith("The user stopped"):
                self.dropped = note
            self.job = None
            if planned:                     # what was going on before it still is
                self.job = self._overtaken()

    def _start(self, text, committed, raw=None, early=False, preview=False):
        self.job = Job(text, committed, raw)
        self.job.preview = preview
        self.job.before = text.removesuffix(raw or text).strip()
        self.job.early, self.job.offer = early, self.offered()
        self.jobs.put(self.job)

    # ---- doing it ----
    def _loop(self):
        while True:
            job = self.jobs.get()
            with self.lock:
                self.running = None if job.cancelled.is_set() else job
            if not self.running:
                self._put_back(job)
                continue
            try:
                self.working(True)
                self._work(job)
            except Exception as e:
                print(f"error: {e!r}", file=sys.stderr, flush=True)
                traceback.print_exc()
                self.show("error", str(e))
                job.failed = f"It failed: {e}"
                self.missed.append(f"Request {job.text!r} failed: {e}. Remaining commands were dropped. Do not report success.")
                if self.tasks and job.item:
                    self.tasks.pause("something went wrong")        # the next one would most likely fail too
                if job.auto:
                    job.auto["failed"] = str(e)
            finally:
                with self.lock:
                    self._put_back(job)
                    self._settle(job)
                    self._keep(job)
                    self.acting, self.running = False, None
                    if self.job is job:
                        self.job = None
                        if self.followups:
                            text, early = self.followups.pop(0)
                            self._start(text, committed=True, raw=text, early=early)
                self.desktop.watch_pointer(False)
                self.working(False)
                self.show("finished", "")
                if job.auto:
                    self._report(job)
                elif self.reports and not job.cancelled.is_set() and not job.quiet and not job.own:
                    self.reports.served(job.asks)
            if self.jobs.empty():
                if self.renew:
                    self.renew = False
                    self.recent.aside()
                if job.planned:
                    threading.Thread(target=self.planner.rest, daemon=True).start()

    def _keep(self, job):
        """Carry what was said and done in this request to the next ones. Not what the user had not finished saying: the next request has it."""
        if not job.begun and (not job.go.is_set() or "Disregard that partial request" in job.why or not job.cancelled.is_set() and not job.did):
            return
        ended = job.failed if not job.cancelled.is_set() else "the user stopped it there" if job.why.startswith("The user stopped") else \
            "cut off there by what the user said next"
        who = "What came of your live watch, for this request" if job.live else "A scheduled task" if job.auto else f"Task {job.item} on the list, by itself" if job.item else "The user"
        self.recent.add(job.text, job.did, ended, job.at, who)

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

    def _quick_answer(self, job, cancelled):
        p = self.planner
        point = POINT.fullmatch(job.text)
        if point and re.search(r"\b(?:and|then|click|press|drag|type|send|delete)\b", point[1], re.I):
            return False
        visual = point or OVERVIEW.fullmatch(job.text)
        general = GENERAL.fullmatch(job.text)
        if not visual and (not general or DEPENDENT.search(general[1])):
            return False
        if (not getattr(p, "brief_spec", None) or job.item or job.auto or job.text != job.raw or
                self.board or self.missed or self.dropped or self.lost() or self.speaking() or
                self.tasks and any(row["state"] != "done" for row in self.tasks.rows()) or self.reports and self.reports.note()):
            return False
        self.show("thinking", job.text)
        try:
            shot = None
            if visual:
                if job.preview:
                    if not self.desktop.connected:
                        return False
                else:
                    self.desktop.connect()
                self.chosen = self.shown = None
                self._look(overview=True)
                shot, seen = self.desktop.picture()
                if not shot:
                    return False
            if point:
                answer = p.locate(job.text, shot, cancelled)
            else:
                answer = p.short_answer(job.text, shot, cancelled)
            if cancelled():
                return True
            if not answer:
                return False
            job.go.wait()
            if cancelled():
                return True
            if visual and not self.desktop.matches(seen, "most"):
                return False
            if point:
                x, y = answer
                w, h = self.desktop.frame_size
                if not (0 <= x < w and 0 <= y < h and self.desktop.matches(seen, (x, y))):
                    return False
        except Exception as exc:
            print(f"short answer deferred: {exc}", file=sys.stderr, flush=True)
            return cancelled()
        with self.lock:
            if cancelled() or job.yields or self.planner is not p:
                return cancelled() or job.yields
            if point:
                self.desktop.run("move", [x, y], cancelled)
                job.begun = job.finished = job.worked = True
                job.did.append(f"move {x} {y}")
                self.show("acting", job.did[-1])
                return True
            job.begun = job.finished = True
            job.last = answer
            job.did.append("say " + json.dumps(answer, ensure_ascii=False))
            self.told_user(answer)
            self.show("say", answer)
        return True

    def _work(self, job):
        cancelled = job.cancelled.is_set
        if self._quick_answer(job, cancelled) or cancelled():
            return
        if job.preview:
            job.go.wait()
            if cancelled():
                return
        sequence = not (job.own or job.auto) and actions.SEQUENCE.fullmatch(actions.plain(job.text))
        if sequence:
            job.go.wait()
            if cancelled():
                return
            lines, answer = actions.sequence(sequence, self.desktop.shortcuts, self.sequences())
            if answer:
                job.begun = job.finished = True
                job.did.append("say " + json.dumps(answer))
                self.told_user(answer)
                return self.show("say", answer)
        self.desktop.connect()
        if not sequence:
            lines = None if job.own else actions.instant(job.text, self.desktop.find_app, self.desktop.shortcuts)
        if lines:
            job.go.wait()
            if cancelled():
                return
            job.begun = True
            for line in lines:
                if cancelled():
                    return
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
                if cancelled():
                    return
            else:
                if self.lost() and self.speaking() != self.told:        # they still need the reply before this
                    job.begun, job.text = True, f"{job.text} (done already, do not do it again)"
                    return self._plan(job, cancelled)
                print(f"local command completed in {(time.monotonic() - job.start)*1000:.0f} ms", flush=True)
                self.show("local", "")
                self.missed.append(f"The user said: {job.text} (done already)")
                return self.show("idle", f"{job.text}  ·  {(time.monotonic() - job.start) * 1000:.0f} ms")
        self._plan(job, cancelled)

    def _plan(self, job, cancelled):
        auto = job.auto
        approved = bool(auto and auto["task"]["approved"])
        shown_rules = self.rules.all() if self.rules else []        # as numbered in this request, whatever changes meanwhile
        reports = self.reports.note() if self.reports and not (auto or job.own) else ""
        listed = self.tasks.note() if self.tasks and not auto else ""
        going = self.tasks.next() if listed and not job.own else None
        if going and going["state"] == "now":
            listed += f"[Task {going['n']} comes back to you by itself after this request, so see to this one and write done. If this is about task " \
                f"{going['n']}, write task {going['n']} now, and go on with it.]\n"
        if not auto:
            listed += self._watched()
        prompt, allowed = f"[Now: {time.strftime('%A %Y-%m-%d %H:%M')}]\n{reports}{listed}{self.hints(job.text)}The user said: {job.text}", False
        if job.live:
            prompt = f"[Now: {time.strftime('%A %Y-%m-%d %H:%M')}]\n{listed}{self.hints(job.text)}[This comes from your live watch, by itself. The user " \
                f"says nothing now, and may have moved on since.]\n{job.live.told()}" + \
                (f" It is for task {job.task} on their list: write done once that is finished." if job.task else "") + \
                f"\nThe request it was for: {job.text}"
        if job.item:
            prompt = f"[Now: {time.strftime('%A %Y-%m-%d %H:%M')}]\n{listed}{self.hints(job.text)}[It is the turn of task {job.item} on the user's list. " + \
                ("You were at it before: look how far it is, and go on from there. " if job.again else "") + \
                "Do this one, with the same approvals as ever, then write done; the others follow by themselves. When it cannot go on without the " \
                "user, write task needs \"what you need\" and ask them with say." + \
                (f" They gave it to you in these words, which may hold more than this task: {json.dumps(job.said, ensure_ascii=False)}" if job.said else "") + \
                f"]\nTask {job.item}: {job.text}"
        if auto:
            prompt = f"[Now: {time.strftime('%A %Y-%m-%d %H:%M')}]\n{self.hints(job.text)}[A task you scheduled earlier is due now. " \
                "The user is probably not here: never ask them anything, and never schedule anything. " + \
                ("They approved in advance everything this task needs, sending, buying and deleting included: do it, without confirm. "
                 if approved else "You may not do anything that needs their approval: when you come to it, write confirm for it, "
                 "which ends the task and tells them what is waiting. ") + \
                f"{WINS if self.rules else ''} To end a task that repeats, when its own words say so, write unschedule \"this\". " \
                f"Finish with a short say on what you did or found; it is passed on to them.]\nThe task: {job.text}"
        ahead, restarts, timely = None, 0, 0            # the screenshot is sent before the wait is over: see Desktop.early; how often too soon
        previous_shot = None
        last_failure, repeats = None, 0
        pause_video = bool(re.search(r"\bpause (?:the |this )?video\b", actions.plain(job.text)))
        unverified = None
        moving = False                      # the window in use changes by itself, so that keys need not wait until it does not
        answered = fresh = False            # the user just replied to a question; it was told what they had not heard
        shown, clip = {"say": False}, None
        self.chosen, checks, turn = None, 0, -1             # each request starts on the monitor in use
        job.planned = True
        self.planner.begin()                # a clean page: what it needs from before, the prompt brings
        self.shown = None                   # so it has not been told of the view either
        if self.recollection:
            self.recollection.fresh()
        carried = "" if auto else self.recent.note(job.text)
        missed, dropped = [*self.missed], self.dropped          # these stay until the model has read them
        while turn < MAX_TURNS - 1:
            turn += 1
            state = {"end": None, "did": 0, "errors": [], "used": False, "acted": False, "wait": None}

            def on_line(line):
                nonlocal unverified
                if ahead and not state["used"]:         # nothing of the reply counts until the wait is over and the screenshot still holds
                    while (ready := ahead.ready()) is None and not cancelled():
                        time.sleep(0.01)
                    if not ready or cancelled():
                        return False
                state["used"] = True
                if state["wait"]:
                    held, state["wait"] = state["wait"], None
                    self.desktop.run("wait", held, cancelled)
                print(f"  {line}", flush=True)
                if not job.go.is_set():
                    job.go.wait()
                with self.lock:
                    adds = line.startswith('task "')
                    if cancelled() or job.yields and not adds:
                        return False
                    job.listing = adds and (job.listing or not job.begun) and not job.item
                    job.begun = True
                    job.did.append(line)
                    if line.split(" ")[0] in ("task", "tasks"):         # here, so that a request that is dropped writes nothing down any more
                        try:
                            return self._list(*actions.parse(line), job)
                        except ValueError as e:
                            state["errors"].append(str(e))
                            return False
                try:
                    verb, args = actions.parse(line)
                    job.worked = job.worked or verb not in ("say", "done", "ignore", "remember", "rule", "hush", "continue")
                    if verb == "paint":
                        if state["blind"] or state["did"] or not self.seen or self.board and not self.board["aside"]:
                            raise ValueError("Use paint alone on a fresh, unobstructed screenshot")
                        state["end"] = (verb, args)
                        return False
                    if getattr(self.planner, "grid", False):
                        args = actions.from_grid(verb, args, self.desktop.frame_size)
                    if verb == "unschedule" and auto:
                        self.scheduler.end(auto["task"], *args)
                        return self.show("acting", "This task will not run again")
                    if verb == "schedule" and auto:
                        raise ValueError("a scheduled task cannot change the schedule")
                    if verb in ("rule", "unrule", "next", "unreport") and (auto or job.own and not job.answered):
                        raise ValueError(f"a {'scheduled ' if auto else ''}task cannot change the user's rules, or speak for them")
                    if verb == "rule":
                        which, text, items = args
                        try:
                            text = self.rules.change(which, text, items, shown_rules) if which else self.rules.add(text, items)
                        except ValueError as e:
                            self.show("acting", f"Rule {e}" if str(e).startswith("not saved") else str(e))
                            raise
                        self.fit()
                        return self.show("acting", f"Rule {'changed' if which else 'saved'}: {text} ({usage(self.rules.texts())})")
                    if verb == "unrule":
                        gone = self.rules.drop(*args, shown_rules)
                        self.fit()
                        return self.show("acting", f"Rule dropped: {gone} ({usage(self.rules.texts())})")
                    if verb == "next":
                        return self.reports.next()
                    if verb == "unreport":
                        n = self.reports.drop(*args)
                        return self.show("acting", f"Cleared {n} waiting report{'s' if n != 1 else ''}")
                    if verb == "schedule" and args[3]:
                        state["end"] = (verb, args)         # the user must confirm a full approval
                        return False
                    if verb == "schedule":
                        task = self.scheduler.add(*args)
                        self.fit()
                        return self.show("acting", f"Scheduled {self.scheduler.describe(task)}: {task['text']}")
                    if verb == "unschedule":
                        n = self.scheduler.remove(*args)
                        return self.show("acting", f"Cancelled {n} scheduled task{'s' if n != 1 else ''}" if n else "Nothing of that is scheduled any more")
                    if verb in ("say", "done") and (unverified or pause_video and self.desktop.video()):
                        # A later screenshot can reflect the user's own intervention.
                        # A failed dispatch cannot establish that we did the work.
                        reason = unverified or "Playback is still active."
                        if verb == "done":
                            job.failed = reason
                            if auto:
                                auto["failed"] = reason
                            return False
                        if not re.search(r"\b(could not|couldn.t|unable|failed|can.t|cannot|didn.t|still playing)\b", args[0], re.I):
                            raise ValueError(f"{reason} Do not claim success. Retry safely or explain the failure.")
                    if verb in ("done", "ignore", "confirm", "recall", "watch", "lookouts", "schedules", "view") or verb == "live" and auto:
                        state["end"] = (verb, args)
                        return False
                    if verb == "live":
                        self.watch_live(args, job)
                        state["live"] = args[1]
                        return None
                    if verb == "remember" and self.rules and not auto and actions.HABIT.search(args[1]):
                        raise ValueError("not saved: a note on an app is only a hint. What the user wants of you is a rule: write rule, unless "
                                         "one of the rules says it already")
                    if verb == "remember":
                        return self.remember(*args)
                    if verb in actions.DRAW:            # changes nothing on the screen below: no new screenshot needed
                        state["drew"] = True
                        return self.mark(verb, args, job)
                    if verb == "stay":
                        return self.stay(*args)
                    if verb == "pace":
                        return self.pace(*args)
                    if verb == "theme":
                        return self.theme(*args)
                    if verb == "board" and args[0] in ("off", "aside", "back"):
                        self.open_board(*args)
                        state["did"] += args[0] != "off"     # the screen changes: look again
                        return None
                    if verb in ("board", "teach"):
                        state["end"] = (verb, args)
                        return False
                    if verb == "lookout":
                        label = self.watcher.add(*args)
                        tied = self.tasks and not auto and self.watcher.tie(label)
                        if tied:            # the task is with that session now, and is finished when it is
                            self.tasks.follow(self._at(job) and job.task, label, tied)
                        return self.show("acting", f"Keeping an eye on {label}")
                    if verb == "forget":
                        ended = self.end_live(*args)
                        try:
                            self.watcher.forget(*args)
                        except ValueError:
                            if not ended:   # nor any lookout of that name
                                raise
                        return self.show("acting", "No longer keeping an eye on " + (args[0] or "anything"))
                    if verb == "afresh":
                        self.renew = True
                        return self.show("acting", "I put aside what was said before")
                    if verb == "hush":
                        job.quiet = shown["say"] = state["hushed"] = True
                        if self.reports:
                            self.reports.hush()
                        return self.show("hush", "")
                    if verb == "continue":
                        shown["say"] = True
                        return self.show("continue", "")
                    if verb == "pause":
                        shown["say"], state["end"] = True, (verb, args)
                        self.show("pause", "")
                        return False
                    if verb == "silent":
                        shown["say"], state["end"] = True, (verb, args)
                        self.show("silent-mode", "on" if args[0] else "off")
                        return False
                    if verb == "say" and self.followups and not auto:
                        self.missed.append(f"Not spoken because the user cut in: {line}")
                        return
                    if verb == "say" and state.get("hushed"):
                        return None         # told to be quiet: the app has said the only words to that
                    if verb == "say":
                        shown["say"], job.asks, job.last = True, args[0].rstrip().endswith("?"), args[0]
                        if auto:
                            auto["said"].append(args[0])
                            return self.aside(args[0])
                        self.told_user(args[0])
                        if self.reports:
                            self.reports.heard(args[0])         # maybe the news of one that waits
                        return self.show("say", args[0])
                    if verb == "type" and actions.PROMPTED.search(args[0]):
                        raise ValueError("start claude or codex by its name alone, then give it its prompt with brief")
                    if actions.risky("type" if verb == "brief" else verb, args) and not (allowed or approved or line == job.granted):
                        state["end"] = ("confirm", ["", line])
                        return False
                    self._check(verb, args, state, moving)
                    if ahead:
                        ahead.end()         # from here on it is Peregrine itself that changes the screen
                    if not self.acting:
                        self.acting = True
                        self.desktop.watch_pointer(True)
                        print(f"first action after {time.monotonic() - job.start:.2f}s", flush=True)
                    if self._aside_for(verb):
                        state["aside"] = True
                    self.show("acting", line)
                    if verb == "wait":      # done when the next line comes. If none does, the next screenshot need not wait for all of it
                        state["wait"] = args
                    else:
                        state["acted"] = state["acted"] or verb != "move"
                        began = time.monotonic()
                        if cancelled():
                            return False
                        self.desktop.run(*self._given(verb, args), cancelled)
                        if cancelled():
                            self.missed.append(f"Interrupted during {line!r}. Its effect is unconfirmed. Later commands were dropped.")
                            return False
                        if verb != "move":
                            unverified = None
                        if verb in ("open", "press", "click", "scroll"):
                            self._observe()
                        if verb in ("click", "drag", "move"):
                            print(f"pointer {verb}: {(time.monotonic() - began)*1000:.1f} ms", flush=True)
                        job.granted = None if line == job.granted else job.granted
                    state["did"] += 1
                    job.briefed = job.briefed or verb == "brief"
                except ValueError as e:
                    state["errors"].append(str(e))
                    if line.split(" ", 1)[0] in ("click", "drag", "move"):
                        print(f"pointer rejected: {e}", flush=True)
                    state["failed_line"] = line
                    if line.split(" ", 1)[0] in ("click", "drag", "press", "type", "scroll", "brief", "open"):
                        unverified = f"{line!r} was not done."
                    self.missed.append(f"Command {line!r} was not done: {e}. Later commands were skipped. "
                                       "Verify the result before reporting success.")
                    job.did.append("(that was not done)")
                    return False

            note = self.speaking() if turn == 0 or answered else ""
            if note and note != self.told:
                fresh = True
                prompt = f"[{note}]\n{prompt}"
            size = self.planner.context() if turn == 0 and MEMORY.search(job.text) else ""
            if size:
                prompt = f"{size}\n{prompt}"
            if turn:
                with self.lock:
                    if self.followups and not auto:
                        prompt += "\nThe user also said while you worked. Address this and continue the current task:\n" + "\n".join(
                            text for text, _ in self.followups)
                        self.followups.clear()
                missed, dropped = [*self.missed], self.dropped
            if dropped:
                prompt = f"[{dropped}]\n{prompt}"
            if missed:
                prompt = "[Also said since your last reply:\n" + "\n".join(missed) + f"]\n{prompt}"
            if turn == 0:
                prompt = carried + prompt
            if turn == 0:
                self.show("thinking", job.text)
            elif not job.told_list:         # what it wrote down has numbers now
                prompt, job.told_list = self.tasks.note() + prompt, True
            if cancelled():
                return
            capture = time.monotonic()
            seen = self._look()
            if seen:
                prompt = f"{seen}\n{prompt}"
            shot = clip
            if job.live and job.live.frames and not turn:
                shot = self._pictures(job.live.frames)
                shot = shot if self.seen else None
            elif not clip:
                shot, self.seen = self.desktop.picture()
                print(f"picture: {(time.monotonic()-capture)*1000:.0f} ms, {len(shot or b'')} bytes", flush=True)
            recollected = self.recollection.take(turn > 0) if self.recollection and not auto else ""
            prompt = recollected + prompt
            if cancelled():
                return
            if shot is None:                # never an old picture: the model is told, and tells the user
                why = getattr(self.desktop, "blind", "") or "no picture came from the screen"
                print(f"no screenshot: {why}", flush=True)
                prompt = (f"[You cannot see the screen now: {why}. Do not click, type or point at anything you saw "
                          "before. Tell the user that you cannot see the screen, and do only what needs no screen.]\n" + prompt)
            state["blind"] = shot is None
            stale, again = lambda: bool(ahead and ahead.changed and not state["used"]), 0
            try:
                while True:
                    if ahead and self.seen:
                        ahead.start(self.seen)
                    elif ahead:
                        ahead.end()
                        ahead = None
                    # Only reuse a byte-identical image in the same model conversation.
                    # The fresh frame remains the reference for all desktop checks.
                    if (not again and not seen and isinstance(shot, bytes) and shot and
                            shot == previous_shot and (getattr(self.planner, "messages", None) or
                            getattr(self.planner, "retains_image", lambda: False)())):
                        first = self.planner.ask("[Fresh capture identical to the previous screenshot.]\n" + prompt,
                                                 None, on_line, lambda: cancelled() or stale())
                    else:
                        first = self.planner.ask(prompt, shot, on_line, lambda: cancelled() or stale())
                    if cancelled() or not stale():
                        break
                    restarts, again = restarts + (not again), again + 1
                    print(f"turn {turn + 1}: started over, the window changed after the early screenshot", flush=True)
                    while not (ahead.over or ahead.calm and again < 2 or cancelled()):
                        time.sleep(0.01)
                    old, ahead = ahead, None
                    old.end()
                    if not old.over:        # it rests again already, and the wait goes on: ahead once more
                        ahead = old.anew()
                    else:
                        self.desktop.settle(cancelled)
                    seen, (shot, self.seen) = self._look(), self.desktop.picture()
                    state["blind"] = shot is None
                    if cancelled():
                        return
                    if again == 1:
                        prompt = "[The window changed after the last screenshot, before you had answered: leave that screenshot out of account, and " \
                            f"go by this new one.]\n{prompt}"
                    if seen:
                        prompt = f"{seen}\n{prompt}"
                timely += bool(ahead) and not again
            finally:
                if ahead:
                    ahead.end()
                ahead = None
            previous_shot = shot if isinstance(shot, bytes) and first is not None else None
            clip = None                     # the recording is gone once the model has had it
            used, spent = getattr(self.planner, "used", None), self.planner.spent()
            print(f"turn {turn + 1}: first text {first or 0:.2f}s, {state['did']} actions" +
                  (f", conversation {used:,} tokens" if isinstance(used, int) else "") + (f" ({spent})" if spent else ""), flush=True)
            if not cancelled() or job.begun:    # it has read them
                if note and note != self.told and not note.startswith("You are still"):
                    self.recent.amend("(the user did not hear all of this reply)")
                for text in missed:
                    if not text.startswith(OVERHEARD):      # what others said in a call is told once, and not kept
                        self.recent.put(text, job.at)
                self.missed = [m for m in self.missed if not any(m is text for text in missed)]
                missed = []
                self.dropped = "" if self.dropped == dropped else self.dropped
                dropped = ""
            if cancelled() or job.yields:
                return
            if job.failed:
                self.show("error", job.failed)
                return
            if recollected:
                self.recollection.gave()
            self.told, answered = note or self.told, False
            end = state["end"]
            if end and end[0] == "paint":
                return self._paint(job, end[1][0], cancelled)
            if end and end[0] == "confirm" and auto:
                if approved:
                    prompt = "Approved in advance: do it now, without asking."
                    continue
                what, held = end[1][0], end[1][1] if len(end[1]) > 1 else None
                if self._ruled(what, held, cancelled):
                    if held:
                        prompt = self._do(held, job, cancelled, "One of the user's rules approves this")
                    else:
                        allowed, prompt = True, "One of the user's rules approves this. Do it now, and nothing more than that, without asking."
                    continue
                if cancelled():
                    return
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
                self.asking = ""
                yes = self._confirm(f"Shall I {text}, {said}, all on my own? I won't ask you first, even before sending, buying "
                                    "or deleting something. Is that right?", cancelled=cancelled, job=job, ruled=False)
                if cancelled():
                    return
                job.did.append(self._asked(yes))
                if yes:
                    task = self.scheduler.add(when, text, end[1][2], True)
                    self.fit()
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
                self.asking = ""
                allowed = self._confirm(*end[1], cancelled=cancelled, job=job)
                if cancelled():
                    return
                answered = True
                job.did.append(self._asked(allowed))
                job.answered = job.answered or bool(self.answer)
                if not allowed and not self.answer and self._at(job):   # nobody answered
                    self.tasks.set(job.task, "needs", self.asking or end[1][0])
                held = end[1][1] if len(end[1]) > 1 else None
                if allowed and held:        # exactly what was approved, and only that
                    allowed = False
                    prompt = self._do(held, job, cancelled, f"The user said yes (their words: {self.answer})")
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
                    topic = end[1][0]
                    result = self._unless(lambda: cancelled() or self.followups and not auto,
                                          lambda: self.lessons.guide(topic, lambda text: self.show("idle", text)))
                    if not result:
                        prompt = f"The guide for {topic} is still being prepared. Answer the user meanwhile."
                        continue
                    name, guide, new = result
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
                prompt = f"[{self.watcher.told()}]\n{self._watched()}Now answer or continue: {job.text}"
                continue
            if end and end[0] == "view":
                try:
                    self._choose(end[1])
                except ValueError as e:
                    prompt = f"The view did not change: {e}. Continue: {job.text}"
                    continue
                prompt = f"New screenshot. Continue: {job.text}"
                continue
            if end and end[0] == "live":
                seconds, what, *area = end[1]
                if checks >= CHECKS:
                    prompt = f"You have looked often enough. Tell the user that you stopped watching for {what}, then done."
                    continue
                try:
                    found = self._live(seconds, what, area, job, checks, cancelled)
                except ValueError as e:
                    prompt = f"Nothing was watched: {e}. Continue: {job.text}"
                    continue
                if not found:
                    return
                checks += 1
                turn -= 1                   # watching is not a step of the task
                clip = self._pictures(found.frames) if found.frames else None
                prompt = f"{found.told()} The request: {job.text}"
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
                job.finished = end[0] == "done"
                job.quiet = job.quiet or end[0] in ("ignore", "pause", "silent")
                if not shown["say"]:
                    self.show("idle", "Not for me" if end[0] == "ignore" else f"Watching for {state['live']}" if state.get("live") else "Done")
                    if end[0] == "ignore" and fresh and self.lost():
                        self.show("continue", "")       # nothing has changed: say it after all
                return
            if state.get("live") and not state["did"] and not state["errors"]:
                if not shown["say"]:
                    self.show("idle", f"Watching for {state['live']}")
                return                      # the rest comes with the change
            if not state["did"] and not state["errors"] and (shown["say"] or state.get("drew")):
                if (job.item or turn) and self._at(job) and not job.asks and not job.nudged:
                    job.nudged = True       # it has only spoken: is that the end of the task?
                    prompt = f"Task {job.task} is still in progress on the list. If it is finished, write done and nothing else. If it needs the user, " \
                        "write task needs \"what\". Otherwise go on with it."
                    continue
                return                      # an answer, a question back, or something pointed out
            failed = state.get("failed_line")
            repeats = repeats + 1 if failed and not state["did"] and failed == last_failure else 1
            last_failure = failed
            if repeats >= 3:
                job.failed = "The same command failed three times. " + state["errors"][-1]
                self.show("error", job.failed)
                return
            rested = False
            if state["wait"] and restarts < RESTARTS + timely:
                ahead = self.desktop.early(state["wait"][0], cancelled)
                rested = bool(ahead)
                ahead = None if ahead is True or not ahead else ahead
            elif state["wait"]:
                self.desktop.run("wait", state["wait"], cancelled)
            if not rested:
                self._observe()
                self.desktop.settle(cancelled)
            moving = moving or bool(state.get("moved"))
            if state.get("aside"):
                prompt = "[The board is put aside while you use the apps. Write board \"back\" when you want it again.]\n"
            else:
                prompt = ""
            prompt += "New screenshot. Continue the task, or write done." + \
                "".join(f"\nThat failed, and later lines were skipped: {e}" for e in state["errors"])
        job.failed = f"Not finished after {MAX_TURNS} steps"
        self.show("error", f"Gave up after {MAX_TURNS} steps")

    @staticmethod
    def _unless(cancelled, work):
        """What work() returns, or None as soon as the request is dropped: work, which may take a minute, then ends by itself, and nothing that
        the user says waits for it."""
        box, over = [], threading.Event()

        def run():
            try:
                box.append((work(), None))
            except Exception as e:
                box.append((None, e))
            over.set()
        threading.Thread(target=run, daemon=True).start()
        while not over.wait(0.05):
            if cancelled():
                return None
        if box[0][1]:
            raise box[0][1]
        return box[0][0]

    def _record(self, seconds, *area, cancelled):
        """The pictures for the model: the frames with their times, then the screen as it is now."""
        self.acting = True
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
        return self._pictures(frames)

    def _given(self, verb, args):
        """What a command does on the desktop. A prompt for another agent is typed on one line: a line break would send half of it."""
        if verb != "brief":
            return verb, args
        text, end = args[0].rstrip("\n"), "\n" if args[0].endswith("\n") else ""
        return "type", [" ".join(text.split()) + end]

    def _paint(self, job, payload, cancelled):
        desk, model = self.desktop, self.planner
        grid = getattr(model, "grid", False)
        size, place = desk.frame_size, desk.place()
        canvas, strokes = drawing.plan(payload, size, grid)
        # Keep the summary, not thousands of coordinates, in later requests.
        job.did[-1] = f"paint {len(strokes)} strokes"
        self.acting = True
        desk.watch_pointer(True)
        drawing.paint(desk, self.seen, strokes, cancelled, self.show)
        if cancelled():
            return
        self._observe()
        desk.settle(cancelled)
        shot, seen = desk.picture()
        if cancelled():
            return
        if (not shot or not seen or desk.place() != place or not desk.matches(self.seen, "window")
                or not desk.matches(seen, "window")):
            raise ValueError("Cannot verify the drawing because the canvas changed")
        lines = []
        model.ask(drawing.REVIEW, shot, lines.append, cancelled)
        if cancelled():
            return
        if len(lines) != 1:
            raise ValueError("Expected one drawing review")
        if lines[0].startswith("fix "):
            _, fixes = drawing.plan(lines[0][4:], size, grid, canvas)
            if desk.place() != place:
                raise ValueError("The drawing view changed during review")
            drawing.paint(desk, seen, fixes, cancelled, self.show)
            if cancelled():
                return
            job.did.append(f"applied {len(fixes)} correction strokes")
        elif lines[0] != "done":
            raise ValueError(lines[0][8:][:240] if lines[0].startswith("blocked ") else "Invalid drawing review")
        job.finished = True
        self.show("idle", "Drawing corrected" if lines[0] != "done" else "Drawing checked")

    def _check(self, verb, args, state, moving):
        """Raises ValueError if the screen no longer matches the screenshot where this command acts: around the place that it clicks, and for
        keys in the window in use, unless Peregrine itself has changed that since. moving: that window never rests, which has held up a
        command already: then it only has to be the same one."""
        places = list(zip(args[::2], args[1::2])) if verb == "drag" else [tuple(args[:2])] if verb == "click" else []
        if places and state["blind"]:
            raise ValueError("you have no screenshot, so you cannot know what is there")
        if state["blind"]:
            return
        for point in places:
            if not self.desktop.matches(self.seen, point):
                raise ValueError(f"{verb} was not done, because the screen has changed there since your screenshot. "
                                 f"Check {point} in the new screenshot. If that place never stays as it is, use keys, or tell the user")
        if verb in ("type", "brief", "press", "scroll") and not state["acted"] and not self.desktop.matches(self.seen, "window" if moving else "most"):
            state["moved"] = True
            raise ValueError(f"{verb} was not done, because the window in use has changed since your screenshot. Go by the new one")

    def _do(self, held, job, cancelled, why):
        """Exactly what was held back, now that it is approved. Returns what to tell the model."""
        if self.seen and not self.desktop.matches(self.seen, "window"):
            job.granted = held              # the approval stands
            return f"{why}, but it has not been done: another window is in use now than in your screenshot. New screenshot. If it is right here, or " \
                f"once it is, write exactly this again, which needs no new approval: {held}"
        self.acting = job.begun = True
        job.briefed = job.briefed or held.startswith("brief ")
        self.desktop.watch_pointer(True)
        self.show("acting", held)
        self.desktop.run(*self._given(*actions.parse(held)), cancelled)
        self.desktop.settle(cancelled)
        return f"{why}, and this has been done: {held}\nNew screenshot. Continue the task, or write done."

    def _word(self, prompt, cancelled):
        """The model's answer of one word, or ""."""
        lines = []
        self.planner.ask(prompt, None, lines.append, cancelled)
        return actions.plain(lines[0]) if len(lines) == 1 and not cancelled() else ""

    def _ruled(self, what, line, cancelled):
        """Whether a standing rule that says to do something without asking approves exactly this."""
        rules = self.rules.permits() if self.rules else ""
        if not rules or actions.OWN_YES.search(f"{what} {line or ''}"):
            return False
        word = self._word(f"This needs the user's approval: {json.dumps(what or line)}" + (f", by this command: {line}" if line and what else "") +
                          f"\nThese standing rules of the user say to do something without asking:\n{rules}\nDoes one of them approve exactly this, "
                          "all of it, within every limit that the rule sets? If it does more than the rule says, or you cannot tell, it does not.\n"
                          "Reply with one word and no command: the number of that rule, or none.", cancelled)
        if not re.search(rf"^{re.escape(word)}\. ", rules, re.M) or not word.isdigit():
            return False
        print(f"approved by rule {word}: {line or what}", flush=True)
        return True

    def _agreed(self, what, line, job, cancelled):
        """Whether the words that began this request were already the user's yes to exactly this, such as "go ahead" after "say the word
        and I'll merge it". On 2026-12-25 only an answer to confirm counted, and they had to say it five times."""
        said, about = actions.plain(job.raw), f"{what} {line or ''}"
        if job.auto or job.own or not any(map(actions.ASSENT.match, names.readings(said))) or actions.NO.search(said) or actions.DOUBT.search(said):
            return False
        if not actions.deeds(said) & actions.deeds(about) and (job.early or not job.offer):
            return False                    # a bare "yes" before they can have heard what it would be for
        word = self._word(f"You are about to do this, which needs the user's approval: {json.dumps(what or line)}" +
                          (f", by this command: {line}" if line and what else "") + f"\nTheir last words were: {json.dumps(job.raw)}." +
                          (f" Just before, you had told them: {json.dumps(job.offer)}." if job.offer else "") +
                          " Were those words already their yes to exactly this? Yes only if you had offered or announced it to them, or told them that it "
                          "waits for their word, or they named it themselves, and all that it sends, changes or deletes was clear from that. If it does "
                          "more, or something else, or you are not sure: no.\nReply with one word and no command: yes or no.", cancelled)
        if word != "yes":
            return False
        print(f"approved already, by {job.raw!r}: {line or what}", flush=True)
        return True

    def _confirm(self, what, line=None, cancelled=lambda: False, job=None, ruled=True):
        """Ask, and work out from the meaning of the answer whether it is a yes. line: what was held back, if the model did
        not ask by itself. An approval of it that comes a moment later, in other words, counts without asking again."""
        old = self.open if self.open and line and self.open[1] == line and time.monotonic() - self.open[2] < 120 else None
        job = job or self.job
        if old and job and job.start < old[2] and old[3] != "other":
            return False                    # refused during this very task: do not nag
        if old and job and not job.own and job.start >= old[2] and self._meaning(old[0], job.raw, cancelled, True) == "yes":
            self.answer, self.open = job.raw, None
            return True
        if ruled and not cancelled() and self._ruled(what, line, cancelled):
            self.answer = "one of their standing rules says so"
            return True
        if not cancelled() and job and self._agreed(what, line, job, cancelled):
            self.answer, self.open = job.raw, None
            return True
        if cancelled():
            return False
        if line:
            self.show("held", f"Waiting for your approval: {line}")       # to be read, not heard
        if line or actions.RAW.search(what):
            if job:
                job.preparing = True
            try:
                what = old[0] if old else self._plainly(line or what, cancelled)
            finally:
                if job:
                    job.preparing = False
        if not what.rstrip().endswith("?"):
            what = re.sub(r"(?<![.!])$", ".", what.rstrip()) + " Shall I?"      # "I'll merge it" sounds like news: nobody answers that
        grave, self.open = bool(line or actions.GRAVE.search(what)), None
        self.answer, early = self._question(what, job)
        if early == "talking":
            job.cancel("The user went on talking")
            self.dropped = f"The user went on talking before you could ask this, so it was not asked, and they have not refused it: {what}"
            return False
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

    def _asked(self, yes):
        """How an approval went, for the exchanges that the next requests carry. No question: it was approved, or refused, before."""
        if self.asking:
            return f"(asked: {self.asking} They said: {self.answer or 'nothing'})"
        return f"(approved already: {self.answer})" if yes else "(not done: they had refused it)"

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

    def _question(self, what, job=None):
        """(the answer, whether it came too early to be one). Or ("", "talking"), without asking: the user has said something else
        since, and that would be taken for the answer, or lost."""
        q = [threading.Event(), "", False]
        with self.lock:
            if job and (self.job is not job or self.followups):
                return "", "talking"
            self.asking, self.question = what, q
        self.told_user(what)
        self.show("confirm", what)
        start = quiet = time.monotonic()
        while not q[0].wait(0.1):
            silence, most = self.waits()    # asked each time round: the phone may come or go meanwhile
            if time.monotonic() - quiet >= silence or time.monotonic() - start >= most:
                break
            if self.talking():
                quiet = time.monotonic()    # it counts from when the question has been read out, and nobody is talking
        self.question = None
        self.unasked()
        return q[1], q[2]

    def _meaning(self, what, answer, cancelled, grave=False):
        """yes, no, other (a question back, or something else: the model answers it) or unsure. The plainest answers are
        known; the model judges the rest, in the light of the conversation and of how this user has put things before."""
        said = actions.plain(answer)
        if not said or cancelled():
            return "no"
        if names.fits(actions.NEGATIVE, said):
            return "no"
        if names.fits(actions.POSITIVE, said):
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
