"""The mouse and the keyboard, as events that macOS takes for the real ones. Needs the Accessibility permission."""
import time, unicodedata
import Quartz
from ... import actions
from . import keys

FLAGS = {"ctrl": Quartz.kCGEventFlagMaskControl, "shift": Quartz.kCGEventFlagMaskShift,
         "alt": Quartz.kCGEventFlagMaskAlternate, "meta": Quartz.kCGEventFlagMaskCommand}
BUTTONS = {"left": (Quartz.kCGMouseButtonLeft, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp),
           "right": (Quartz.kCGMouseButtonRight, Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp),
           "middle": (Quartz.kCGMouseButtonCenter, Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp)}
LINES = 3                                   # that one step of the wheel scrolls
PIECE = 16                                  # UTF-16 units of text in one event; macOS cuts off what is over 20
TICK = 0.02                                 # seconds between two steps of the wheel: macOS drops some that come faster
GAP = 0.012                                 # seconds between the moves of a drag
REST = 0.01                                 # seconds between two pieces of text, and after a move before a click


def pieces(text):
    """The text in pieces that fit in one event, none ending inside a character; a line break or a tab alone."""
    out, size = [""], 0
    for c in text:
        units = 1 if ord(c) < 0x10000 else 2
        joined = unicodedata.combining(c) or c in "\u200d\ufe0f" or "\U0001f3fb" <= c <= "\U0001f3ff" or out[-1][-1:] == "\u200d"
        if c in "\n\t" or out[-1] in ("\n", "\t") or size + units > (20 if joined else PIECE):
            out.append("")
            size = 0
        out[-1] += c
        size += units
    return [p for p in out if p]


class Input:
    def __init__(self, place, post=None):
        """place(): as Desktop.place(). post(event) sends one."""
        self.place = place
        self.post = post or (lambda e: Quartz.CGEventPost(Quartz.kCGHIDEventTap, e))
        self.source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)     # keys the user holds stay out of it
        self.expected, self.moved_at = None, 0.0        # where we put the pointer, and when

    @staticmethod
    def where():
        at = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return at.x, at.y

    def point(self, x, y):
        """A screenshot pixel as a place on the desktop."""
        place = self.place()
        (ox, oy), (w, h), (fw, fh) = place["origin"], place["size"], place["frame"]
        px, py = x * w / fw, y * h / fh
        if not (0 <= px < w and 0 <= py < h):
            raise ValueError(f"{x} {y} is outside the screen")
        return ox + px, oy + py

    def _mouse(self, kind, at, button=Quartz.kCGMouseButtonLeft, count=0):
        e = Quartz.CGEventCreateMouseEvent(self.source, kind, at, button)
        if count:
            Quartz.CGEventSetIntegerValueField(e, Quartz.kCGMouseEventClickState, count)
        self.post(e)

    def _move(self, at, kind=Quartz.kCGEventMouseMoved):
        self.expected, self.moved_at = at, time.monotonic()
        self._mouse(kind, at)

    def _key(self, code, down, flags):
        e = Quartz.CGEventCreateKeyboardEvent(self.source, code, down)
        every = sum(FLAGS.values())         # what the key brings itself, as arrows do, stays
        Quartz.CGEventSetFlags(e, Quartz.CGEventGetFlags(e) & ~every | flags)
        self.post(e)

    def _chord(self, names):
        pressed, flags = [], 0
        try:
            for name, code in zip(names, keys.codes(names)):
                flags |= FLAGS.get(name, 0)
                self._key(code, True, flags)
                pressed.append((name, code))
        finally:
            for name, code in reversed(pressed):
                flags &= ~FLAGS.get(name, 0)
                self._key(code, False, flags)

    def _type(self, text, cancelled):
        for piece in pieces(text):
            if cancelled():
                return
            if piece in "\n\t":
                self._chord(["return" if piece == "\n" else "tab"])
            else:
                for down in (True, False):
                    e = Quartz.CGEventCreateKeyboardEvent(self.source, 0, down)
                    Quartz.CGEventSetFlags(e, 0)
                    Quartz.CGEventKeyboardSetUnicodeString(e, len(piece.encode("utf-16-le")) // 2, piece)
                    self.post(e)
            time.sleep(REST)

    def _wheel(self, steps, cancelled):
        way = -1 if steps > 0 else 1        # macOS counts up as positive
        for _ in range(abs(steps)):
            if cancelled():
                return
            self.post(Quartz.CGEventCreateScrollWheelEvent(self.source, Quartz.kCGScrollEventUnitLine, 1, way * LINES))
            time.sleep(TICK)

    def _drag(self, points, cancelled):
        start = points[0]
        self._move(start)
        time.sleep(REST)
        at = start
        self._mouse(Quartz.kCGEventLeftMouseDown, at, count=1)
        try:
            for start, end in zip(points, points[1:]):
                for i in range(1, 11):      # apps ignore a drag that jumps
                    if cancelled():
                        return
                    at = tuple(a + (b - a) * i / 10 for a, b in zip(start, end))
                    self._move(at, Quartz.kCGEventLeftMouseDragged)
                    time.sleep(GAP)
        finally:
            self._mouse(Quartz.kCGEventLeftMouseUp, at, count=1)

    def run(self, verb, args, cancelled):
        """Carry out press, type, wheel, scroll, move, click or drag. False: another verb."""
        if verb == "press":
            self._chord(actions.chord(args[0]))
        elif verb == "type":
            self._type(args[0], cancelled)
        elif verb == "wheel":
            self._wheel(args[0], cancelled)
        elif verb == "scroll":
            self._move(self.point(*args[:2]))
            time.sleep(REST)
            self._wheel(max(-30, min(30, args[2])), cancelled)
        elif verb == "move":
            self._move(self.point(*args))
        elif verb == "click":
            at = self.point(*args[:2])
            button, down, up = BUTTONS[next((a for a in args[2:] if a in BUTTONS), "left")]
            self._move(at)
            time.sleep(REST)
            for n in range(1, next((int(a[1]) for a in args[2:] if a[0] == "x"), 1) + 1):
                self._mouse(down, at, button, n)
                self._mouse(up, at, button, n)
        elif verb == "drag":
            points = [self.point(x, y) for x, y in zip(args[::2], args[1::2])]
            self._drag(points, cancelled)
        else:
            return False
        return True
