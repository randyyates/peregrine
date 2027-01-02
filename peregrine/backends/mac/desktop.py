"""macOS: the desktop part. What the running Peregrine needs is loaded when a Desktop is made; the peregrine command,
which only talks to it, stays quick."""
import os, threading, time
from subprocess import DEVNULL, Popen
from . import coreaudio, link, system

ERRORS = (OSError,)
OWN_DESKTOP = False                         # not yet: see the contract
AWAKE = {"sleep": "-i", "lock": "-d"}       # what caffeinate keeps off: idle sleep; the screen going dark, and so locking
SCRIPT = ("on run argv", "display notification (item 2 of argv) with title (item 1 of argv)", "end run")


def by_hand(at, expected, moved_at, now):
    """Whether the pointer is where only the user's own hand can have put it."""
    return now - moved_at > 0.25 and abs(at[0] - expected[0]) + abs(at[1] - expected[1]) > 60


class Desktop:
    shortcuts = system.SHORTCUTS

    def __init__(self, handlers):
        self.handlers, self.link = handlers, link.Server(handlers)      # first: only one Peregrine may go on
        from . import apps, input, screen
        self.apps, self.screen = apps, screen.Screen()
        self.input = input.Input(self.screen.place)
        self.holds, self.hold_lock = {}, threading.Lock()               # what: the caffeinate that holds it off
        self.watching = None                # an Event that ends the watch on the pointer
        self.following = None               # the same for follow_pointer

    # ---- where it works ----
    def move_to(self, monitor):
        if monitor:
            raise RuntimeError("Peregrine cannot have a desktop of its own on this system yet")

    def monitors(self):
        return []

    def shown(self):
        return self.place()

    # ---- the screen ----
    blind = ""                              # the Mac's screen reopens its stream by itself: see screen.Screen

    @property
    def jpeg(self):
        return self.screen.jpeg

    @property
    def frame_size(self):
        return self.screen.frame_size

    @property
    def frame_at(self):
        return self.screen.frame_at

    @property
    def connected(self):
        return self.screen.connected

    def connect(self):
        self.screen.open()

    def close(self):
        self.screen.close()

    def place(self):
        return self.screen.place()

    def watch(self, seconds, area, cancelled):
        return self.screen.watch(seconds, area, cancelled)

    def view(self, rect, frame):
        self.screen.view(rect, frame)

    def active(self):
        return None                         # the view stays on the whole main display here for now

    def spot(self, area):
        return self.screen.spot(area)

    def glimpse(self, area):
        return self.screen.glimpse(area)

    def picture(self):
        jpeg = self.jpeg
        return jpeg, (jpeg, self._front_window()) if jpeg else None

    def _front_window(self):
        import Quartz
        windows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
        return next(((w["kCGWindowNumber"], w["kCGWindowBounds"]) for w in windows if w.get("kCGWindowLayer") == 0), None)

    def stroke_safe(self, seen, stroke, drawn):
        if not seen[1] or seen[1] != self._front_window():
            return False
        box = seen[1][1]
        return all(box["X"] <= x < box["X"] + box["Width"] and box["Y"] <= y < box["Y"] + box["Height"]
                   for x, y in (self.input.point(a, b) for a, b in zip(stroke[::2], stroke[1::2])))

    def matches(self, seen, what="all"):
        if what == "window":
            return bool(seen and seen[1] and seen[1] == self._front_window())
        return True

    def early(self, ms, cancelled):
        self.run("wait", [ms], cancelled)
        return False

    def settle(self, cancelled, start=0.12, still=0.12, most=1.0):
        self.screen.settle(cancelled, start, still, most)

    # ---- input, apps and windows ----
    def run(self, verb, args, cancelled):
        if verb == "open":
            self.open(args[0])
        elif verb == "wait":
            end = time.monotonic() + min(args[0], 3000) / 1000
            while time.monotonic() < end and not cancelled():
                time.sleep(0.02)
        elif not self.connected:            # it would be done blindly
            raise RuntimeError("the screen is no longer shared. Ask again")
        else:
            self.input.run(verb, args, cancelled)

    def find_app(self, name):
        return self.apps.find_app(name)

    def open(self, name):
        self.apps.open_app(name)

    def window(self, name):
        return self.apps.window(name)

    # ---- the user's own mouse takes over ----
    def watch_pointer(self, on):
        if on and not self.watching:
            self.watching = threading.Event()
            self.input.expected = None
            threading.Thread(target=self._watch_pointer, args=(self.watching,), daemon=True).start()
        elif not on and self.watching:
            self.watching.set()
            self.watching = None

    def _watch_pointer(self, over):
        while not over.wait(0.05):
            at, expected = self.input.where(), self.input.expected
            if expected is None:
                self.input.expected = at
            elif by_hand(at, expected, self.input.moved_at, time.monotonic()) and not over.is_set():
                self.input.expected = at
                self.handlers["takeover"]()

    def follow_pointer(self, on_move):
        if self.following:
            self.following.set()
            self.following = None
        if on_move:
            self.following = threading.Event()
            threading.Thread(target=self._follow_pointer, args=(on_move, self.following), daemon=True).start()

    def _follow_pointer(self, on_move, over):
        last = None
        while not over.is_set():
            at = self.input.where()
            if at != last:
                last = at
                on_move(*at, 0)
            over.wait(0.03)

    # ---- speaking up unasked ----
    def recording(self, own):
        """Another program is using the microphone."""
        return self.engaged(own)

    def engaged(self, own):
        return bool(set(coreaudio.recording()) - {own, os.getpid()})    # Do Not Disturb cannot be read

    def video(self):
        return False                        # macOS does not tell other programs what plays

    def notify(self, text):
        Popen(["/usr/bin/osascript", *(word for line in SCRIPT for word in ("-e", line)), "Peregrine", text],
              stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL)

    # ---- staying awake for scheduled tasks ----
    def hold(self, what, why):
        with self.hold_lock:
            if bool(why) == (what in self.holds):
                return
            if why:                         # -w: it ends when we do
                self.holds[what] = Popen(["/usr/bin/caffeinate", AWAKE[what], "-w", str(os.getpid())])
            else:
                p = self.holds.pop(what)
                p.kill()
                p.wait()
            print(f"{what}: " + (f"held off, {why}" if why else "allowed"), flush=True)

    def locked(self):
        import Quartz
        return bool((Quartz.CGSessionCopyCurrentDictionary() or {}).get("CGSSessionScreenIsLocked"))

    def status(self, state, text):
        self.link.status(state, text)


class Link:
    """The peregrine command's side of the socket that Desktop offers."""
    def __init__(self):
        self.client = link.Client()

    def running(self):
        return self.client.running()

    def send(self, method, *args):
        self.client.send(method, *args)

    def follow(self, on_status, on_gone, begin):
        self.client.follow(on_status, on_gone, begin)


def background(command, log):
    """Through Peregrine.app, if it is there for this same checkout: started by macOS itself, it has its own permissions,
    also when the peregrine command is used in a terminal."""
    if os.environ.get("PEREGRINE_PYTHON") or system.app_checkout() != os.path.dirname(command[0]):
        return command, {}
    return ["/usr/bin/open", "-n", "-W", *([] if "--window" in command else ["-g"]), system.APP, "--args", *command[1:]], \
        {"PEREGRINE_LOG": log}


def start():
    pass                                    # Qt runs the main loop, and that is all macOS needs


def application():
    from . import windows
    return windows.application()


def prepare_window(widget, kind):
    from . import windows
    windows.Prepare(widget, kind)


def to_front(widget):
    from . import windows
    windows.to_front()


def register_shortcut(desktop, label, on_press):
    from . import windows
    windows.on_reopen(desktop.handlers["Window"])
    if not windows.register_shortcut(on_press):
        print(f"{system.FACTS['shortcut']} is taken by another app: use the window or the menu bar", flush=True)
