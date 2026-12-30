"""Watching the screen for a change, in the background: the live command. The user can talk to Peregrine meanwhile, and what comes of a watch
is a request of its own, at a quiet moment: see Agent.tell. Until 0.30.0 the request itself waited for the change, up to an hour, and as
requests are served one after the other, nothing that the user said was answered."""
import itertools, sys, threading, time
from . import sight

EVERY = 0.25                                # seconds between looks
CHECKS = 30                                 # times a watch may show the model a change and go on
MOST = 3                                    # watches at a time: each look costs some computing
BLIND = 30                                  # seconds without a picture of the screen after which a watch gives up
LEAST = 5                                   # seconds left for which going on is worth while
NUMBERS = itertools.count(1)


class Live:
    """One watch on the view as it is now, or on an area of it. Raises ValueError if that is not a part of the screen.
    task: the number of the user's task that it is for. request: what the user had asked. checks: how often it has gone on already."""
    def __init__(self, desktop, seconds, what, area=(), request="", task=None, checks=0):
        self.id, self.desktop, self.seconds, self.what = str(next(NUMBERS)), desktop, seconds, what
        self.request, self.task, self.checks = request, task, checks
        self.spot = desktop.spot(tuple(area) or None)       # the view may be another one soon
        self.start, self.over = time.monotonic(), threading.Event()
        self.before = desktop.glimpse(self.spot)
        self.outcome, self.took, self.frames = "", 0, []    # "changed", "nothing", "blind" or what went wrong

    @property
    def label(self):
        return f"the screen, for {self.what}"

    def left(self):
        return max(0, self.start + self.seconds - time.monotonic())

    def begin(self, busy, ended):
        """Watch in a thread. busy(): Peregrine itself is changing the screen. ended(self): called unless it was cancelled."""
        def work():
            try:
                self.run(self.over.is_set, busy)
            except Exception as e:          # the user was promised to hear of it, whatever happens
                print(f"live: {e!r}", file=sys.stderr, flush=True)
                self.outcome = self.outcome or str(e) or type(e).__name__
            if not self.over.is_set():
                ended(self)
        threading.Thread(target=work, daemon=True, name="live").start()

    def run(self, cancelled, busy=lambda: False):
        """Look until something changes, the time is up or cancelled(). What Peregrine does itself meanwhile is looked at once it is done."""
        seen = time.monotonic()
        while not cancelled():
            left = self.left()
            self.over.wait(min(EVERY, left) if left else 0)
            if cancelled():
                return
            if busy() and self.left():
                seen = time.monotonic()
                continue
            now = self.desktop.glimpse(self.spot)
            if now is None:                 # never taken for a change: the screen cannot be seen
                if time.monotonic() - seen > BLIND or not self.left():
                    self.outcome = "blind"
                    return
                continue
            seen = time.monotonic()
            if self.before is None:
                self.before = now
            elif sight.changed(self.before, now):
                self.took = time.monotonic() - self.start
                self.outcome = "changed"
                self.frames = self.desktop.watch(1.0, self.spot, cancelled)      # the change as it goes on
                return
            if not self.left():
                self.outcome = "nothing"
                return

    def told(self):
        """What came of it, for the model."""
        if self.outcome == "nothing":
            return f"Nothing changed in the {self.seconds:g} seconds you watched for {self.what}. Tell the user, or go on with what they asked."
        if self.outcome != "changed":
            why = "the screen could not be seen any more" if self.outcome == "blind" else self.outcome
            return f"Your watch for {self.what} ended early: {why}. Tell the user, or watch again if that makes sense."
        left = self.left()
        return f"Live: the screen changed {self.took:.0f} s into your watch for {self.what}. " + \
            ("Those are the frames of the change, in order, and then the screenshot now. " if self.frames else "") + \
            "If it is what you watch for, act on it or tell the user. " + \
            (f'If not, write live {left:.0f} "{self.what}" again (with its area in this screenshot, if you gave one) and nothing else, to go on '
             "watching." if left >= LEAST else "If not, tell them that it has not come, as the time is up.")
