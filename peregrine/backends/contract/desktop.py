"""The desktop part: the screen, input, apps and windows, and the link to the peregrine command."""

ERRORS: tuple = ()                          # what a failed call to the link or the keyring raises on this system
OWN_DESKTOP: bool = False                   # whether Desktop.move_to can give Peregrine a desktop of its own


class Desktop:
    """What the agent drives. One per running Peregrine."""
    shortcuts: dict                         # contract.MEANINGS -> keys, such as "ctrl+t"
    jpeg: bytes                             # a screenshot of the view, made when asked for, or None before connect() and
                                            # when the screen cannot be seen: never an old picture
    blind: str                              # why the screen cannot be seen now, or "": set when jpeg is None
    frame_size: tuple                       # the screenshots' size in pixels
    frame_at: float                         # time.monotonic() when the screen last changed
    connected: bool                         # connect() has succeeded and close() has not been called since

    def __init__(self, handlers):
        """handlers: a function for each of contract.LINK_METHODS (the first three take one text), and "takeover"; perhaps
        "notice", which takes a text to tell the user.
        Claims to be the only Peregrine: raises RuntimeError("Peregrine is already running") if another is."""

    def connect(self):
        """Get the screen and input ready, asking the user for permission if needed; nothing if already done.
        Raises RuntimeError, in words for the user, if permission is missing or no picture arrives."""

    def place(self):
        """{"origin": (x, y), "size": (w, h), "frame": (w, h), "stream": ((x, y), (w, h))}: the view's position and size
        on the desktop in the units the screen is shared in, the screenshots' size, and all that is shared."""

    def move_to(self, monitor):
        """Work on a desktop of its own, shown full screen on the user's monitor of this name, with its own mouse, keyboard
        focus and clipboard; "" for the user's desktop, as at first. Takes seconds. Lets go of the screen and input, as
        close() does. Raises RuntimeError, in words for the user, if it cannot, or if a window there did not close."""

    def monitors(self):
        """The monitors of its own desktop as (name, x, y, w, h) in the units of place(), or [] on the user's desktop."""

    def shown(self):
        """As place(), but where that is on the user's desktop: there marks are drawn."""

    def view(self, rect, frame):
        """Show rect (x, y, w, h), in the units of place(), in the screenshots from now on, at frame (w, h) pixels; rect
        None: all that is shared. Coordinates in screenshot pixels count in it from then on. Raises ValueError if rect
        is not a part of what is shared."""

    def active(self):
        """The window in use as (title, x, y, w, h) in the units of place(), or None."""

    def spot(self, area):
        """The view as it is now, or the area (x, y, w, h) of it in screenshot pixels, as something to give glimpse and watch for an area: it
        stays the same place on the screen whatever view is chosen later. Raises ValueError if the area is not a part of the view."""

    def glimpse(self, area):
        """A small JPEG of the view, or of the area (x, y, w, h) of it in screenshot pixels, made now: to tell whether
        it changes, cheaply. None when the screen cannot be seen."""

    def watch(self, seconds, area, cancelled):
        """Record the view, or the area (x, y, w, h) of it in screenshot pixels, at the times sight.times gives: in
        memory only. Returns [(seconds, JPEG or None if the same as the one before)], or [] if cancelled() became true.
        Raises ValueError if the area is not a part of the view."""

    def picture(self):
        """(jpeg, seen): a screenshot, as jpeg, and what the screen was like in it, for matches(). seen is None if jpeg is."""

    def matches(self, seen, what="all"):
        """Whether the screen still shows what it did in that screenshot. what: "all" (the window in use and all that is in it), "most" (a
        small part of it may go on moving), "window" (only which window is in use), or a place (x, y) in screenshot pixels: only what is
        around it counts. A system that cannot tell says True."""

    def stroke_safe(self, seen, stroke, drawn):
        """Check a stroke against the canvas, allowing for previous strokes in this batch."""

    def early(self, ms, cancelled):
        """A wait, as in run(), that ends a reply. Returns, as soon as the model can be given the next screenshot although the wait is not over,
        something that watches on: start(seen) begins that, ready() is None while the wait goes on, then whether the screen still matches;
        changed is true once it does not, over once the wait has ended, calm while the window rests, anew() gives another for a new screenshot,
        and end() ends the watching. If the wait is over first, or the
        system cannot do this, returns whether the window is at rest."""

    def settle(self, cancelled, start=0.12, still=0.12, most=1.0):
        """Wait until the window in use stops changing, but never longer than most seconds. A system that cannot tell windows apart goes by
        the whole screen."""

    def run(self, verb, args, cancelled):
        """Carry out press, type, open, wait, wheel, scroll, move, click or drag. wait takes the most milliseconds, and ends as soon as the last
        action shows in the window in use and that is at rest; a system that cannot tell takes all of them. Coordinates are screenshot
        pixels; press takes key names joined by "+". Raises ValueError for a place outside the screen."""

    def find_app(self, name):
        """An installed app by the name a person would say, or None."""

    def open(self, name):
        """Bring the app's window to the front, or start it. Raises ValueError if there is no such app."""

    def window(self, name):
        """The window best matching the name, on top first: (title, x, y, w, h) in desktop units, or None."""

    def watch_pointer(self, on):
        """While on, call handlers["takeover"] when the user moves the mouse themselves."""

    def follow_pointer(self, on_move):
        """Until it is called with None: call on_move(x, y, wide) from any thread with where the pointer is on the user's own
        desktop, now and as it moves. wide: the width of all monitors together in the same units, or 0 if those are Qt's."""

    def recording(self, own):
        """Another program is using the microphone."""

    def engaged(self, own):
        """Do Not Disturb is on, or another program uses a microphone. own: the process that listens for us."""

    def video(self):
        """Whether a video plays for the user now, as far as can be told; music does not count. Quick, as it is asked before Peregrine
        speaks. A system that cannot tell says False."""

    def notify(self, text):
        """Show a notification."""

    def hold(self, what, why):
        """Keep the computer from sleeping ("sleep") or the screen from locking ("lock") for this reason; "" lets go."""

    def locked(self):
        """Whether the screen is locked."""

    def status(self, state, text):
        """Tell every peregrine command that follows us what is happening."""

    def close(self):
        """Let go of the screen and input. connect() gets them back."""


class Link:
    """The peregrine command's side: talks to the running Peregrine."""

    def running(self):
        """Whether a Peregrine is running."""

    def send(self, method, *args):
        """Call one of contract.LINK_METHODS on the running Peregrine."""

    def follow(self, on_status, on_gone, begin):
        """Call begin() once every status will be heard, then block, calling on_status(state, text) for each, until
        it returns true. on_gone() is called if Peregrine quits meanwhile (or is not running), and ends it too."""


def background(command, log):
    """How to run a command that starts Peregrine in the background: (the command to run instead, what to add to its
    environment). It must go on until Peregrine quits, and what Peregrine prints must end up in the file log."""


def start():
    """Start what this system needs running beside Qt, before the window opens."""


def application():
    """Make the QApplication, the way this system needs it made."""


def prepare_window(widget, kind):
    """Make a window (kind: pill, subtitles, overlay, sign, board) stay on top without taking focus, as far as
    Qt's own flags do not. Called at the end of its constructor."""


def to_front(widget):
    """The user asked for this window, which Qt has just shown and raised: put it before other apps' windows, with the
    keyboard, as far as Qt does not."""


def register_shortcut(desktop, label, on_press):
    """Call on_press when the user presses the global shortcut (FACTS["shortcut"] by default). Call it from Qt's
    thread, once the QApplication exists."""
