"""The desktop part: the screen, input, apps and windows, and the link to the peregrine command."""

ERRORS: tuple = ()                          # what a failed call to the link or the keyring raises on this system


class Desktop:
    """What the agent drives. One per running Peregrine."""
    shortcuts: dict                         # contract.MEANINGS -> keys, such as "ctrl+t"
    jpeg: bytes                             # the newest screenshot, longest side 1536, or None before connect()
    frame_size: tuple                       # the screenshots' size in pixels
    frame_at: float                         # time.monotonic() when the screen last changed
    connected: bool                         # connect() has succeeded and close() has not been called since

    def __init__(self, handlers):
        """handlers: a function for each of contract.LINK_METHODS (the first three take one text), and "takeover".
        Claims to be the only Peregrine: raises RuntimeError("Peregrine is already running") if another is."""

    def connect(self):
        """Get the screen and input ready, asking the user for permission if needed; nothing if already done.
        Raises RuntimeError, in words for the user, if permission is missing or no picture arrives."""

    def place(self):
        """{"origin": (x, y), "size": (w, h), "frame": (w, h)}: the monitor's position and size on the desktop in
        the units Qt counts in, and the screenshots' size."""

    def watch(self, seconds, area, cancelled):
        """Record the screen, or the area (x, y, w, h) of it in screenshot pixels: 12 pictures, in memory only.
        Returns [(seconds, JPEG or None if the same as the one before)], or [] if cancelled() became true.
        Raises ValueError if the area is not a part of the screen."""

    def settle(self, cancelled, start=0.12, still=0.12, most=1.0):
        """Wait until the screen stops changing, but never longer than most seconds."""

    def run(self, verb, args, cancelled):
        """Carry out press, type, open, wait, wheel, scroll, move, click or drag. Coordinates are screenshot
        pixels; press takes key names joined by "+". Raises ValueError for a place outside the screen."""

    def find_app(self, name):
        """An installed app by the name a person would say, or None."""

    def open(self, name):
        """Bring the app's window to the front, or start it. Raises ValueError if there is no such app."""

    def window(self, name):
        """The window best matching the name, on top first: (title, x, y, w, h) in desktop units, or None."""

    def watch_pointer(self, on):
        """While on, call handlers["takeover"] when the user moves the mouse themselves."""

    def engaged(self, own):
        """Do Not Disturb is on, or another program uses a microphone. own: the process that listens for us."""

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


def start():
    """Start what this system needs running beside Qt, before the window opens."""


def application():
    """Make the QApplication, the way this system needs it made."""


def prepare_window(widget, kind):
    """Make a window (kind: pill, subtitles, overlay, sign, board) stay on top without taking focus, as far as
    Qt's own flags do not. Called at the end of its constructor."""


def register_shortcut(desktop, label, on_press):
    """Call on_press when the user presses the global shortcut (FACTS["shortcut"] by default). Call it from Qt's
    thread, once the QApplication exists."""
