"""When the window in use has come to rest, so that Peregrine goes on at once instead of waiting a fixed time.

What the other monitor or another window shows does not count, nor do a blinking cursor, the mouse pointer and Peregrine's own signs. The
screen sends a frame only when something on it changes; of each, a grid of pixels of that window is compared."""
import time

STEP = 4                                    # one pixel in so many is compared, across and down
LARGE = 0.02                                # the part of the window that differs once an action has shown its effect
SMALL, BUSY = 0.005, 0.4                    # movement of less than this part, as of a spinner, holds a screenshot up for only so many seconds
REST, NEW = 0.4, 0.6                        # seconds without any movement that end a wait; the same in a window that has just opened
LONG = 1.0                                  # the same when only something small has changed: more may be on its way
EVERY, ASK = 0.04, 0.15                     # seconds between two looks, and at least between two questions to KWin while things move


def grid(frame, rect, covers, origin, size):
    """The compared pixels of rect (x, y, w, h on the desktop), row by row, without those under covers. origin, size: what the frame shows."""
    kx, ky = frame.width / size[0], frame.height / size[1]
    put = lambda v, most: max(0, min(most, round(v)))
    left, right = put((rect[0] - origin[0]) * kx, frame.width), put((rect[0] + rect[2] - origin[0]) * kx, frame.width)
    top, bottom = put((rect[1] - origin[1]) * ky, frame.height), put((rect[1] + rect[3] - origin[1]) * ky, frame.height)
    hidden = [((x - origin[0]) * kx, (y - origin[1]) * ky, (x + w - origin[0]) * kx, (y + h - origin[1]) * ky)
              for x, y, w, h in covers if w * h < rect[2] * rect[3] / 2]        # not the board, which is what is looked at
    rows = []
    for y in range(top, bottom, STEP):
        at = frame.offset + y * frame.stride
        row = frame.data[at + left * 4 + 1:at + right * 4:4 * STEP]             # green
        for x1, y1, x2, y2 in hidden:
            if y1 - STEP <= y <= y2 + STEP:
                a, b = (put((x - left) / STEP + d, len(row)) for x, d in ((x1, -1), (x2, 1)))
                row = row[:a] + bytes(max(0, b - a)) + row[max(a, b):]
        rows.append(row)
    return rows


def differs(old, new):
    """Which part of the window has changed, 0 to 1. A text cursor, narrower than two compared pixels, is no change."""
    if len(old) != len(new) or old and len(old[0]) != len(new[0]):
        return 1.0
    n, left, right, all_ = 0, 1 << 30, -1, sum(map(len, new)) or 1
    for a, b in zip(old, new):
        if a != b:
            spots = [i for i, (p, q) in enumerate(zip(a, b)) if p != q]
            n, left, right = n + len(spots), min(left, spots[0]), max(right, spots[-1])
            if n > LARGE * all_:
                break
    return n / all_ if right - left > 1 else 0.0


class Watcher:
    """look() gives the newest frame, or None. front() gives {"id", "title", "rect", "covers"} of the window in use, or None if that is
    unknown. shown() gives what a frame shows: (origin, size)."""
    def __init__(self, look, front, shown, clock=time.monotonic, sleep=time.sleep):
        self.look, self.front, self.shown, self.clock, self.sleep = look, front, shown, clock, sleep
        self.before = None                  # (window, grid) from just before the last action; see mark()
        self.opened = None                  # the last action opened an app: "new", or "there" when its window was open already

    def _where(self):
        return self.front() or {"id": None, "title": "", "rect": (*self.shown()[0], *self.shown()[1]), "covers": []}

    def _grid(self, frame, where):
        return grid(frame, where["rect"], where["covers"], *self.shown())

    def mark(self):
        """An action comes now: what it changes is told from how things are before it."""
        frame, self.opened = self.look(), None
        where = self._where()
        self.before = (where, self._grid(frame, where)) if frame else None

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

    def wait(self, seconds, cancelled):
        """Until what the last action did to the window shows, and the window is at rest; seconds at most. If nothing changes, it takes all of
        them: whatever is waited for has not come yet."""
        begin, before, opened, done, little = self.clock(), self.before, self.opened, False, False
        self.before = self.opened = None
        rest = NEW if opened == "new" else REST
        for now, moved, _, where, seen in self._changes(cancelled, seconds):
            if before is None:
                before = where, seen
            if not done:
                old, pixels = before
                part = differs(pixels, seen) if seen and opened != "new" else 0.0
                little = part > 0
                done = opened == "there" or where["id"] != old["id"] or opened != "new" and bool(seen) and \
                    (where["title"] != old["title"] or where["rect"] != old["rect"] or part > LARGE)
            if done and moved >= rest or little and moved >= LONG:
                print(f"waited {now - begin:.2f}s of {seconds:g}s: the window is ready", flush=True)
                return
        if not cancelled():
            print(f"waited {seconds:g}s", flush=True)
