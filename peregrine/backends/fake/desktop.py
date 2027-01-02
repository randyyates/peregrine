"""A desktop that only notes what it was asked to do. One may be "running" at a time, as on a real system."""
import queue, threading, time
from .system import SHORTCUTS

ERRORS = (ConnectionError,)
OWN_DESKTOP = True
current = [None]                            # the Desktop that claimed to be the running Peregrine
followers = []                              # a queue for each Link.follow going on
followed = threading.Event()                # set once a follower listens: tests wait for it


def reset():
    """No Peregrine is running any more."""
    current[0] = None
    for q in list(followers):
        q.put(None)
    followed.clear()


class Desktop:
    shortcuts = SHORTCUTS
    jpeg = b"x"
    blind = ""
    monitor = ""
    frame_size = (1536, 864)
    frame_at = 0.0
    connected = False

    def __init__(self, handlers):
        """Without handlers ({}) it is only something for an agent to drive, and claims nothing."""
        self.handlers, self.ran = handlers, []
        if handlers:
            if current[0]:
                raise RuntimeError("Peregrine is already running")
            current[0] = self

    def connect(self):
        self.connected = True

    rect = (0, 0, 2560, 1440)               # the view: all of one monitor that is shared
    shared = (0, 0, 2560, 1440)             # all that is shared: two monitors would be (0, 0, 5120, 1440)
    window_in_use = None                    # what active() gives: (title, x, y, w, h)
    seen = b"g"                             # what glimpse() gives: a picture, or a function that makes one

    def place(self):
        return {"origin": self.rect[:2], "size": self.rect[2:], "frame": self.frame_size,
                "stream": (self.shared[:2], self.shared[2:])}

    def move_to(self, monitor):
        if monitor == "gone":
            raise RuntimeError("the monitor gone is not connected")
        self.close()
        self.monitor = monitor

    def monitors(self):
        return [(self.monitor, *self.shared)] if self.monitor else []

    def shown(self):
        x, y = (2560, 0) if self.monitor else (0, 0)
        place = self.place()
        return {**place, "origin": (place["origin"][0] + x, place["origin"][1] + y), "stream": ((x, y), self.shared[2:])}

    def view(self, rect, frame):
        x, y, w, h = self.shared
        rect = rect or self.shared
        if rect[0] >= x + w or rect[1] >= y + h or rect[0] + rect[2] <= x or rect[1] + rect[3] <= y:
            raise ValueError(f"{rect} is not a part of the screen")
        self.rect, self.frame_size = tuple(rect), tuple(frame)
        self.views = getattr(self, "views", []) + [(self.rect, self.frame_size)]

    def active(self):
        return self.window_in_use

    def spot(self, area):
        if area == (9, 9, 9, 9):
            raise ValueError("not a part of the screen")
        return area

    def glimpse(self, area):
        return self.seen() if callable(self.seen) else self.seen

    def watch(self, seconds, area, cancelled):
        self.watched = seconds, *(area or ())
        while getattr(self, "slow", False) and not cancelled():
            time.sleep(0.005)
        if area == (9, 9, 9, 9):
            raise ValueError("not a part of the screen")
        return [] if cancelled() else [(0.0, b"a"), (0.5, None), (1.0, b"b")]

    changed = ()                            # what matches() says no to: "all", "most", "window" or places
    ahead = False                           # what early() gives

    def picture(self):
        return self.jpeg, (self.jpeg,) if self.jpeg else None

    def matches(self, seen, what="all"):
        return what not in self.changed

    def stroke_safe(self, seen, stroke, drawn):
        return self.matches(seen, "window") and all(self.matches(seen, p) for p in zip(stroke[::2], stroke[1::2]))

    def early(self, ms, cancelled):
        self.run("wait", [ms], cancelled)
        return self.ahead.pop(0) if self.ahead else False

    def settle(self, cancelled, start=0.12, still=0.12, most=1.0):
        pass

    def run(self, verb, args, cancelled):
        self.ran.append((verb, *args))

    def find_app(self, name):
        return name in ("firefox", "kate")

    def open(self, name):
        if not self.find_app(name):
            raise ValueError(f"no app called {name}")

    def window(self, name):
        return None

    def watch_pointer(self, on):
        pass

    def follow_pointer(self, on_move):
        self.following = on_move

    def recording(self, own):
        """Another program is using the microphone."""
        return self.recording_audio

    def engaged(self, own):
        return False

    recording_audio = False
    watching_video = False                  # what video() gives

    def video(self):
        return self.watching_video

    def notify(self, text):
        self.notified = text

    def hold(self, what, why):
        pass

    def locked(self):
        return False

    def status(self, state, text):
        for q in list(followers):
            q.put((state, text))

    def close(self):
        self.connected = False


class Link:
    def running(self):
        return current[0] is not None

    def send(self, method, *args):
        if not current[0]:
            raise ConnectionError("Peregrine is not running")
        current[0].handlers[method](*args)

    def follow(self, on_status, on_gone, begin):
        q = queue.Queue()
        followers.append(q)
        followed.set()
        try:
            if not current[0]:
                return on_gone()
            begin()
            while True:
                got = q.get()
                if got is None:
                    return on_gone()
                if on_status(*got):
                    return
        finally:
            followers.remove(q)


def background(command, log):
    return command, {}


def start():
    pass


def application():
    from PySide6 import QtWidgets
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication(["peregrine"])


def prepare_window(widget, kind):
    pass


def to_front(widget):
    pass


def register_shortcut(desktop, label, on_press):
    desktop.shortcut = on_press
