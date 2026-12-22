"""A desktop that only notes what it was asked to do. One may be "running" at a time, as on a real system."""
import queue, threading, time
from .system import SHORTCUTS

ERRORS = (ConnectionError,)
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

    def place(self):
        return {"origin": (0, 0), "size": (2560, 1440), "frame": self.frame_size}

    def watch(self, seconds, area, cancelled):
        self.watched = seconds, *area
        while getattr(self, "slow", False) and not cancelled():
            time.sleep(0.005)
        if area == (9, 9, 9, 9):
            raise ValueError("not a part of the screen")
        return [] if cancelled() else [(0.0, b"a"), (0.5, None), (1.0, b"b")]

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

    def engaged(self, own):
        return False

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


def start():
    pass


def application():
    from PySide6 import QtWidgets
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication(["peregrine"])


def prepare_window(widget, kind):
    pass


def register_shortcut(desktop, label, on_press):
    desktop.shortcut = on_press
