"""When the window in use has come to rest, so that Peregrine goes on at once instead of waiting a fixed time.

What the other monitor or another window shows does not count, nor do a blinking cursor, the mouse pointer and Peregrine's own signs. The
screen sends a frame only when something on it changes; of each, a grid of pixels of that window is compared.

The model gets its next screenshot as soon as the window first comes to rest, and thinks while the wait goes on: see Watcher.early and Ahead.
What it answers is used only if the screen still matches that screenshot: see Watcher.matches."""
import threading, time

STEP = 4                                    # one pixel in so many is compared, across and down
LARGE = 0.02                                # the part of the window that differs once an action has shown its effect
SMALL, BUSY = 0.005, 0.4                    # movement of less than this part, as of a spinner, holds a screenshot up for only so many seconds
REST, NEW = 0.4, 0.6                        # seconds without any movement that end a wait; the same in a window that has just opened
LONG = 1.0                                  # the same when only something small has changed: more may be on its way
FIRST, FIRST_NEW = 0.12, 0.3                # the same before an early screenshot, once the action has shown; and in a new window
NOTHING = 1.5                               # seconds without any effect after which the model may begin to look at the window as it is
NEAR, LIKE = (40, 24), 0.05                 # what is compared around a place, to each side of it on the desktop, and the part that may differ
EVERY, ASK = 0.04, 0.15                     # seconds between two looks, and at least between two questions to KWin while things move


def grid(frame, rect, covers, origin, size, step=STEP, large=None):
    """The compared pixels of rect (x, y, w, h on the desktop), row by row, without those under covers. origin, size: what the frame shows.
    large: a cover of that area or more is the board, which is what is looked at; half of rect if not given."""
    kx, ky = frame.width / size[0], frame.height / size[1]
    put = lambda v, most: max(0, min(most, round(v)))
    left, right = put((rect[0] - origin[0]) * kx, frame.width), put((rect[0] + rect[2] - origin[0]) * kx, frame.width)
    top, bottom = put((rect[1] - origin[1]) * ky, frame.height), put((rect[1] + rect[3] - origin[1]) * ky, frame.height)
    hidden = [((x - origin[0]) * kx, (y - origin[1]) * ky, (x + w - origin[0]) * kx, (y + h - origin[1]) * ky)
              for x, y, w, h in covers if w * h < (large or rect[2] * rect[3] / 2)]
    rows = []
    for y in range(top, bottom, step):
        at = frame.offset + y * frame.stride
        row = frame.data[at + left * 4 + 1:at + right * 4:4 * step]             # green
        for x1, y1, x2, y2 in hidden:
            if y1 - step <= y <= y2 + step:
                a, b = (put((x - left) / step + d, len(row)) for x, d in ((x1, -1), (x2, 1)))
                row = row[:a] + bytes(max(0, b - a)) + row[max(a, b):]
        rows.append(row)
    return rows


def differs(old, new, enough=LARGE):
    """Which part of the window has changed, 0 to 1; it stops counting above enough. A text cursor, narrower than two compared pixels, is no change."""
    if len(old) != len(new) or old and len(old[0]) != len(new[0]):
        return 1.0
    n, left, right, all_ = 0, 1 << 30, -1, sum(map(len, new)) or 1
    for a, b in zip(old, new):
        if a != b:
            spots = [i for i, (p, q) in enumerate(zip(a, b)) if p != q]
            n, left, right = n + len(spots), min(left, spots[0]), max(right, spots[-1])
            if n > enough * all_:
                break
    return n / all_ if right - left > 1 else 0.0


class Effect:
    """What the last action has done to the window so far, and whether a wait for it is over."""
    def __init__(self, before, opened):
        self.before, self.opened, self.done, self.little = before, opened, False, False
        self.rest = NEW if opened == "new" else REST

    def over(self, moved, where, seen):
        """moved: seconds without movement; where, seen: the window now, and its grid."""
        if self.before is None:
            self.before = where, seen
        if not self.done:
            old, pixels = self.before
            part = differs(pixels, seen) if seen and self.opened != "new" else 0.0
            self.little = part > 0
            self.done = self.opened == "there" or where["id"] != old["id"] or self.opened != "new" and bool(seen) and \
                (where["title"] != old["title"] or where["rect"] != old["rect"] or part > LARGE)
        return self.done and moved >= self.rest or self.little and moved >= LONG


class Ahead:
    """The model has a screenshot already while the wait goes on. over: the wait has ended, as it would have without that. changed: the
    screen no longer matches the screenshot, so what the model makes of it is not to be used. calm: the window rests at this moment."""
    def __init__(self, watcher, effect, begin, seconds):
        self.watcher, self.effect, self.begin, self.seconds = watcher, effect, begin, seconds
        self.seen, self.over, self.changed, self.calm, self.ended = None, False, False, False, threading.Event()

    def start(self, seen):
        """seen: what the screenshot shows, from Desktop.picture()."""
        self.seen = seen
        threading.Thread(target=self.watch, daemon=True, name="looking ahead").start()

    def watch(self):
        frame = where = None
        for now, moved, much, there, pixels in self.watcher._changes(self.ended.is_set, float("inf")):
            self.calm = much >= FIRST and moved >= FIRST
            self.over = self.over or self.effect.over(moved, there, pixels) or now - self.begin >= self.seconds
            new = self.watcher.look()
            if not self.changed and (new is not frame or there is not where):
                frame, where = new, there
                self.changed = not self.watcher.matches(self.seen, "all")
                if self.changed:
                    # Many pages paint in two waves. On the next wait in this
                    # window, allow that second paint without waiting a full settle.
                    self.watcher.late = (there["id"], min(0.6, now - self.begin + EVERY))

    def ready(self):
        """Whether the answer may be used now: None while the wait goes on, False if the screen has changed. The last look is taken here."""
        if self.changed:
            return False
        if not self.over:
            return None
        self.changed = not self.watcher.matches(self.seen, "all")
        return not self.changed

    def anew(self):
        """The same for another screenshot, while the wait still goes on."""
        return Ahead(self.watcher, self.effect, self.begin, self.seconds)

    def end(self):
        self.ended.set()


class Watcher:
    """look() gives the newest frame, or None. front() gives {"id", "title", "rect", "covers"} of the window in use, or None if that is
    unknown. shown() gives what a frame shows: (origin, size)."""
    def __init__(self, look, front, shown, clock=time.monotonic, sleep=time.sleep):
        self.look, self.front, self.shown, self.clock, self.sleep = look, front, shown, clock, sleep
        self.late = None
        self.marked_at = 0.0
        self.before = None                  # (window, frame, geometry) from just before the last action; see mark()
        self.opened = None                  # the last action opened an app: "new", or "there" when its window was open already

    def _where(self):
        return self.front() or {"id": None, "title": "", "rect": (*self.shown()[0], *self.shown()[1]), "covers": []}

    def seen(self):
        """The window in use, to go with a screenshot made right after this. The frame is made later on purpose: a window that comes up in
        between then counts as a change."""
        return self._where()

    def matches(self, seen, what="all"):
        """Whether the screen still shows what a screenshot did. seen: (window, frame) of it. what: "all" (the window in use, and all that is
        in it), "most" (the same, but a part of it may go on moving), "window" (only which window is in use), or a place (x, y) on the desktop:
        then only what is around that counts, in whatever window it is."""
        (old, before), new = seen, self.look()
        if before is None or new is None:
            return False
        if isinstance(what, str):
            now = self._where()
            if now["id"] != old["id"]:
                return False
            if what == "window":
                return True
            if tuple(now["rect"]) != tuple(old["rect"]):
                return False
            covers = [*old["covers"], *now["covers"]]
            part = differs(*(grid(f, old["rect"], covers, *self.shown()) for f in (before, new))) if new is not before else 0.0
            return part <= (SMALL if what == "all" else LARGE)
        if new is before:
            return True
        x, y = what
        rect = (x - NEAR[0], y - NEAR[1], 2 * NEAR[0], 2 * NEAR[1])
        origin, size = self.shown()
        # Unchanged pixels need no KWin script to locate cursor and overlay masks.
        if grid(before, rect, (), origin, size, step=2) == grid(new, rect, (), origin, size, step=2):
            return True
        now = self._where()
        spots = [w["pointer"] for w in (old, now) if w.get("pointer")]          # the arrow itself, there or gone
        covers = [*old.get("own", ()), *now.get("own", ()), *([px - 6, py - 6, 30, 34] for px, py in spots)]
        w, h = size
        a, b = (grid(f, rect, covers, origin, size, step=2, large=w * h / 8) for f in (before, new))
        return differs(a, b, LIKE) <= LIKE

    def stroke_safe(self, seen, points, drawn):
        """One fresh KWin query per stroke. Only painted corridors may differ."""
        old, before = seen
        now = self._where()
        new = self.look()
        if (new is None or before is None or not old["id"] or old["id"] != now["id"]
                or tuple(old["rect"]) != tuple(now["rect"])):
            return False
        left, top, width, height = now["rect"]
        if any(not (left <= x < left+width and top <= y < top+height) for x, y in points):
            return False
        if before is new:
            return True
        def samples(path, spacing):
            yield path[0]
            for (x, y), (u, v) in zip(path, path[1:]):
                n = int(max(abs(u-x), abs(v-y)) / spacing) + 1
                for i in range(1, n+1):
                    yield x + (u-x)*i/n, y + (v-y)*i/n
        origin, size = self.shown()
        # Compare the complete upcoming path, including between its vertices.
        # Ignore only differences near pixels already touched by this batch.
        masks = None
        cursor = [(x-6, y-6, 30, 34) for w in (old, now) if w.get("pointer") for x, y in [w["pointer"]]]
        for x, y in samples(points, 24):
            rect = (x-40, y-24, 80, 48)
            # Most strokes start on untouched canvas. Only intersecting paths
            # need to trace where earlier ink landed.
            if grid(before, rect, (), origin, size, step=2) == grid(new, rect, (), origin, size, step=2):
                continue
            if masks is None:
                masks = {(round(u/6), round(v/6)): (u-8, v-8, 16, 16)
                         for path in drawn for u, v in samples(path, 6)}
            covers = cursor + [box for box in masks.values() if abs(box[0]+8-x)<50 and abs(box[1]+8-y)<34]
            a, b = (grid(f, rect, covers, origin, size, step=2, large=size[0]*size[1]/8) for f in (before, new))
            if differs(a, b, LIKE) > LIKE:
                return False
        return True

    def _grid(self, frame, where):
        return grid(frame, where["rect"], where["covers"], *self.shown())

    def mark(self, pointer=False):
        """An action comes now: what it changes is told from how things are before it."""
        frame, self.opened = self.look(), None
        # Only the baseline for a possible wait can be shared in a burst.
        # Every target has its own fresh matches() check before dispatch.
        now = self.clock()
        if pointer and self.before and frame is self.before[1] and now - self.marked_at < EVERY:
            return
        self.marked_at = now
        where = self._where()
        # Most commands are followed by another action, not a wait. Keep the
        # immutable frame and sample the whole window only if a wait uses it.
        self.before = (where, frame, self.shown()) if frame else None

    def _effect(self):
        before = None
        if self.before:
            where, frame, shown = self.before
            before = where, grid(frame, where["rect"], where["covers"], *shown)
        effect = Effect(before, self.opened)
        self.before = self.opened = None
        return effect

    def _changes(self, cancelled, most):
        """Yields (now, seconds without movement, without more than a little, window, grid) every EVERY seconds, for most seconds."""
        begin = moved = much = self.clock()
        frame, where, asked = self.look(), self._where(), begin
        last, unasked = self._grid(frame, where) if frame else [], False
        while not cancelled() and (now := self.clock()) - begin < most:
            new = self.look()
            unasked = unasked or new is not frame
            if unasked and now - asked >= ASK:          # another window may have come up
                there, asked, unasked = self._where(), now, False
                if (there["id"], there["rect"]) != (where["id"], where["rect"]):
                    last, moved, much = [], now, now
                where = there
            if new is not None and (new is not frame or not last):
                seen = self._grid(new, where)
                part, last, frame = differs(last, seen), seen, new
                moved, much = now if part else moved, now if part > SMALL else much
            if not unasked:
                yield now, now - moved, now - much, where, last
            self.sleep(EVERY)

    def settle(self, cancelled, start, still, most):
        """Before a screenshot: until the window is at rest, but never longer than most seconds."""
        self.before = self.opened = None    # the model sees the screen now: a wait that it writes next is for something new
        begin = self.clock()
        for now, moved, much, _, _ in self._changes(cancelled, most):
            if now - begin >= start and much >= still and (moved >= still or now - begin >= BUSY):
                return

    def early(self, seconds, cancelled):
        """The wait at the end of a reply, seconds at most. Returns an Ahead as soon as the model can be given the next screenshot: the action
        shows and the window has come to rest for a moment, or nothing has happened for a little while. If the wait is over before that,
        returns whether the window is at rest."""
        begin, effect = self.clock(), self._effect()
        new = effect.opened == "new"
        late, self.late = self.late, None
        for now, moved, much, where, seen in self._changes(cancelled, seconds):
            if effect.over(moved, where, seen):
                print(f"waited {now - begin:.2f}s of {seconds:g}s: the window is ready", flush=True)
                return True
            if late and where["id"] == late[0] and now - begin < late[1]:
                continue
            first = FIRST_NEW if new else FIRST
            calm = much >= first and (moved >= first or now - begin >= BUSY)
            if calm and (effect.done or not new and now - begin >= NOTHING):
                print(f"looking ahead {now - begin:.2f}s into {seconds:g}s", flush=True)
                return Ahead(self, effect, begin, seconds)
        if not cancelled():
            print(f"waited {seconds:g}s", flush=True)
        return False

    def wait(self, seconds, cancelled):
        """Until what the last action did to the window shows, and the window is at rest; seconds at most. If nothing changes, it takes all of
        them: whatever is waited for has not come yet."""
        begin, effect = self.clock(), self._effect()
        for now, moved, _, where, seen in self._changes(cancelled, seconds):
            if effect.over(moved, where, seen):
                print(f"waited {now - begin:.2f}s of {seconds:g}s: the window is ready", flush=True)
                return
        if not cancelled():
            print(f"waited {seconds:g}s", flush=True)
