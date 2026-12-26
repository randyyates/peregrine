"""One screen, mouse and keyboard, and several work agents: they take turns.

Screen says whose turn it is. Seat is what each work agent has for a desktop: it takes a turn for a look, or for the commands of
one reply, and lets go while the model thinks. When its next turn comes it puts its window back in front. If another agent used that
window since, or it looks different, the commands were written for a picture that is no longer true: they are not carried out, and the
model gets a new one."""
import threading, time
from collections import deque
from . import sight

PAUSE = 4                                   # seconds without a command after which others may take the turn
THINK = 25                                  # the same for one that looks and acts within one turn, see MISSES
MISSES = 2                                  # times in a row that others were in the way, before it may do that
LET_GO = 0.5                                # seconds: others come in while it waits longer than this
PEEK = 5                                    # seconds between looks at a window that another agent's window covers
APPEARS = 2.0                               # seconds that a new window gets to come up


class Taken(ValueError):
    def __init__(self):
        super().__init__("another job had used the screen since your screenshot, so this was not done. It is your turn again, with "
                         "your window in front if it is still there: go by the new screenshot")


class Gone(Exception):
    """The job was ended while it waited for its turn."""


class Screen:
    def __init__(self, desktop):
        self.desktop, self.cond = desktop, threading.Condition()
        self.holder, self.running, self.until, self.queue = None, False, 0.0, deque()
        self.last = None                    # whose window and view are on the screen
        self.n, self.uses = 0, deque(maxlen=300)        # (number, Seat, (id, title, x, y, w, h)): windows in which commands were done
        self.active = set()                 # the Seats with a job
        self.pointers, self.pointer_lock, self.connecting = set(), threading.Lock(), threading.Lock()

    def crowded(self):
        return len(self.active) > 1

    def take(self, seat, cancelled):
        """Wait for the turn, in the order asked. From here to rest() or release() nobody else gets it."""
        with self.cond:
            self.queue.append(seat)
            try:
                while not (self.queue[0] is seat and (self.holder in (None, seat) or not self.running and time.monotonic() > self.until)):
                    if cancelled():
                        raise Gone
                    self.cond.wait(0.05)
                self.holder, self.running = seat, True
            finally:
                self.queue.remove(seat)
                self.cond.notify_all()
        if self.last not in (None, seat):
            try:
                self.note(self.last)
            except Exception as e:          # then its next commands are checked as if anything may have changed
                print(f"window not noted: {e!r}", flush=True)

    def mine(self, seat):
        """Whether it is this one's turn still; if so, keep it."""
        with self.cond:
            if self.holder is seat:
                self.running = True
            return self.holder is seat

    def rest(self, seat, seconds=PAUSE):
        """Between two commands of a turn."""
        with self.cond:
            if self.holder is seat:
                self.running, self.until = False, time.monotonic() + seconds

    def release(self, seat):
        if not self.mine(seat):
            return
        try:
            self.note(seat)                 # at once: the user may go elsewhere, or a new agent look at the same window
        finally:
            with self.cond:
                self.holder, self.running = None, False
                self.cond.notify_all()

    def note(self, seat):
        """Remember the window that one leaves, and what it looks like."""
        if seat.noted:
            return
        before, seat.noted = seat.at, True
        seat.at = self.desktop.front()
        if seat.dirty:
            windows = {w[0]: w for w in (before if seat.worked else None, seat.at) if w}
            for w in windows.values() or [None]:
                self.used(seat, w)
            seat.dirty = seat.worked = False
        if seat.untouched:
            seat.ref = seat.look_of()

    def used(self, seat, window):
        self.n += 1
        self.uses.append((self.n, seat, window))


class Seat:
    def __init__(self, screen):
        self.screen, self.cancelled = screen, lambda: False
        self.loose = False                  # it works in whatever is in front, as the user's own "scroll down" does
        self.at = self.ref = None           # its window as Desktop.front() gives it; what that looked like in the last screenshot
        self.shows = self.spot = self.picture = None    # its view; the place and the picture of the last screenshot
        self.stamp, self.misses, self.noted = 0, 0, True
        self.untouched = False              # it did nothing since the last screenshot
        self.dirty = self.worked = False    # it did something since its window was noted; and that was in the window
        self.used = False                   # it did something on the screen for this job
        self.peeking = self.unset = False   # its looks take no turn: see peek(); that view is not the one of the screen yet
        self.seen, self.peeked = None, 0.0  # what glimpse() gave last, and when it looked at a covered window

    def __getattr__(self, name):            # what needs no turn: apps, windows, shortcuts
        return getattr(self.screen.desktop, name)

    # ---- the turn ----
    def enter(self, check):
        """Get the turn, with this one's window in front and its view. check: what follows was written for the last screenshot.
        Raises Taken if that is no longer true. None: what follows brings a window to the front itself."""
        if self.screen.mine(self):
            return
        if not getattr(self.screen.desktop, "connected", True):
            self.connect()                  # it was closed meanwhile, as when the user let it stop listening
        self.screen.take(self, self.cancelled)
        try:
            self._back(check)
        except BaseException:
            self.screen.rest(self)          # after Taken it keeps the turn for the new screenshot
            raise

    def _back(self, check):
        s, d = self.screen, self.screen.desktop
        if self.unset and self.shows:
            self.unset = False
            d.view(*self.shows)
        others, s.last = s.last not in (None, self), self
        if self.loose or not others:
            return
        used = [w for n, seat, w in s.uses if n > self.stamp and seat is not self]
        if self.shows:
            try:
                d.view(*self.shows)
            except ValueError:              # that part is no longer shared
                self.shows = None
        if check is None:
            return
        now = d.front()
        there = (now and now[0]) == (self.at and self.at[0])
        if self.at and not there and d.raise_window(self.at[0]):
            there = True
            d.settle(self.cancelled)
        if not check:
            return
        if not there or any(w is None or not self.at or w[0] == self.at[0] for w in used) or \
                self.ref is not None and sight.changed(self.ref, self.look_of()):
            self.misses += 1
            raise Taken
        self.stamp = s.n

    def release(self):
        self.screen.release(self)

    def look_of(self):
        """A small picture of its window, as far as the view shows it."""
        d = self.screen.desktop
        area = None
        if self.at:
            p = d.place()
            (ox, oy), (vw, vh), (fw, fh) = p["origin"], p["size"], p["frame"]
            _, _, x, y, w, h = self.at
            area = tuple(round(a) for a in ((x - ox) * fw / vw, (y - oy) * fh / vh, w * fw / vw, h * fh / vh))
        try:
            return d.glimpse(area)
        except ValueError:                  # it is elsewhere
            return d.glimpse(None)

    # ---- what the agent uses ----
    def connect(self):
        with self.screen.connecting:        # one question about sharing the screen is enough
            self.screen.desktop.connect()

    def begin(self, cancelled, peek=False):
        """A job begins. peek: it looks at the screen as the user has it, without waiting for a turn, until it does something."""
        self.cancelled, self.misses, self.shows = cancelled, 0, None
        self.peeking = peek and hasattr(self.screen.desktop, "picture")
        if peek:
            self.at = self.ref = self.spot = None
            self.used = self.loose = False
        self.screen.active.add(self)

    def end(self):
        self.release()
        self.screen.active.discard(self)

    def capture(self):
        """The screenshot for the model, made in its turn. Then it lets go, unless others were in the way again and again."""
        d, s = self.screen.desktop, self.screen
        if self.peeking:
            self.at, self.stamp, self.noted, self.ref = d.front(), s.n, True, None
            return
        self.picture, self.spot, self.stamp = d.jpeg, d.place(), s.n
        self.noted, self.ref, self.untouched = False, None, True
        s.rest(self, THINK) if self.misses >= MISSES else self.release()

    @property
    def jpeg(self):
        return self.picture

    def _place(self):
        return self.screen.desktop.place() if self.screen.holder is self or not self.spot else self.spot

    def place(self):
        return self._place()

    @property
    def frame_size(self):
        return tuple(self._place()["frame"])

    def view(self, rect, frame):
        if self.peeking:
            self.picture, self.spot = self.screen.desktop.picture(rect, frame)
            self.unset = True
        else:
            self.screen.desktop.view(rect, frame)
        self.shows = rect, frame

    def settle(self, cancelled, *times):
        if self.screen.mine(self):
            self.screen.desktop.settle(cancelled, *times)
            self.screen.rest(self)

    def run(self, verb, args, cancelled):
        d, s = self.screen.desktop, self.screen
        if verb == "wait":
            return self._wait(min(args[0], 3000) / 1000, cancelled)
        self.peeking, self.used = False, True
        try:
            self.enter(None if verb == "open" else True)
        except Gone:
            return
        before = d.front() if verb == "open" and s.crowded() else None
        if verb == "open" and self.worked:  # it goes to another window
            s.used(self, self.at)
        self.dirty, self.worked, self.noted, self.ref, self.untouched = True, verb != "open", False, None, False
        try:
            self._open(args[0]) if verb == "open" and hasattr(d, "windows") else d.run(verb, args, cancelled)
            self.misses = 0
            if before:                      # nobody types into a window that is about to come up
                end = time.monotonic() + APPEARS
                while time.monotonic() < end and not cancelled() and str(args[0]).lower() not in before[1].lower():
                    now = d.front()
                    if now and now[0] != before[0]:
                        break
                    time.sleep(0.1)
                self.at = d.front()
        finally:
            s.rest(self)

    def _open(self, name):
        """An app, or a window by its title as it was named to the model."""
        window = next((i for i, title in self.screen.desktop.windows() if title[:80] == name), None)
        if not window or not self.screen.desktop.raise_window(window):
            self.screen.desktop.run("open", [name], self.cancelled)

    def _wait(self, seconds, cancelled):
        end = time.monotonic() + seconds
        held = self.screen.mine(self)
        while (left := end - time.monotonic()) > 0 and not cancelled():
            if held and left > LET_GO and self.screen.queue:
                self.release()
                held = False
            time.sleep(min(0.02, left))
        if held:
            self.screen.rest(self)

    def watch(self, seconds, area, cancelled):
        self.peeking = False
        try:
            self.enter(False)
        except Gone:
            return []
        try:
            return self.screen.desktop.watch(seconds, area, cancelled)
        finally:
            self.picture = self.screen.desktop.jpeg
            self.release()

    def covered(self):
        """Whether another agent has used a window over this one's since it was last in front."""
        if self.screen.last in (None, self):
            return False
        if not self.at:
            return True
        x, y, w, h = self.at[2:]
        return any(n > self.stamp and seat is not self and (not o or o[2] < x + w and x < o[2] + o[4] and o[3] < y + h and y < o[3] + o[5])
                   for n, seat, o in self.screen.uses)

    def glimpse(self, area):
        """For a live watch. While others work it looks when it can: at once if its window is in sight, else now and then."""
        s, now, self.peeking = self.screen, time.monotonic(), False
        if self.seen is not None and self.covered() and now - self.peeked < PEEK:
            return self.seen
        with s.cond:
            if self.seen is not None and s.holder not in (None, self):
                return self.seen
        in_sight = self.at and s.last not in (None, self) and not self.covered()
        try:
            if not in_sight:
                self.enter(False)
                self.peeked, self.stamp = now, s.n
                self.seen = s.desktop.glimpse(area)
                return self.seen
            s.take(self, self.cancelled)    # the other's window stays in front, elsewhere on the screen
            if self.shows:
                s.desktop.view(*self.shows)
            self.seen = s.desktop.glimpse(area)
            if s.last.shows:
                s.desktop.view(*s.last.shows)
            return self.seen
        except Gone:
            return self.seen
        finally:
            self.release()

    def watch_pointer(self, on):
        """The user's own mouse is watched for as long as any agent uses the screen."""
        s = self.screen
        with s.pointer_lock:
            (s.pointers.add if on else s.pointers.discard)(self)
            s.desktop.watch_pointer(bool(s.pointers))
