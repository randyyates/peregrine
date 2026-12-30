"""What the model is shown of the screen: the view (a monitor, an area, or the whole desktop), at what size, and whether it
changed. Shared by every system: the backends only cut and scale the pictures."""
import math, re

STANDARD = (1568, 1568)                     # longest side, and visual tokens (28 x 28 pixels each), older Claude models take
OTHER = (1536, None)                        # what Peregrine always sent other models
ASTRA = (1600, None)                        # GPT-6: a size at which OpenAI says it clicks well. For small text there is view
HIGH = (2576, 4784)                         # the same for Claude 4.7 and later
CLIP_EDGE = 768                             # longest side of a recording's pictures
FPS, MOST = 10, 30                          # a recording's pictures a second, and at most this many in all
LARGER = 2                                  # a small area is shown up to this many times its real size


class Spot(tuple):
    """A place (x, y, w, h) on the desktop, in the units of Desktop.place(), where an area of the view would otherwise be given."""


def limits(model):
    """(longest side, visual tokens or None) of the pictures the model takes, from its name in Peregrine's settings."""
    vendor, _, name = (model or "").partition(":")
    if vendor not in ("claude", "anthropic"):
        return ASTRA if vendor in ("openai", "chatgpt") and name.startswith("gpt-6") else OTHER
    m = re.search(r"(\d+)(?:[-.](\d{1,2})(?!\d))?", name)
    if not m:
        return HIGH                         # an alias such as "sonnet" is the newest of its kind
    return HIGH if (int(m[1]), int(m[2] or 0)) >= (4, 7) else STANDARD


def tokens(w, h):
    return math.ceil(w / 28) * math.ceil(h / 28)


def fit(w, h, edge, most=None, larger=1.0):
    """The largest size, at w by h's shape, that the model takes as it is: no side over edge, and at most most visual
    tokens (Claude counts both in whole patches of 28 pixels). Never above larger times the real size. Even numbers, as
    video wants."""
    def ok(a, b):
        if most is None:
            return max(a, b) <= edge
        return math.ceil(a / 28) * 28 <= edge and math.ceil(b / 28) * 28 <= edge and tokens(a, b) <= most
    def size(n):                            # n pixels along the longer side
        return (n, max(1, round(n * h / w))) if w >= h else (max(1, round(n * w / h)), n)
    lo, hi = 1, int(max(w, h) * larger)
    if ok(*size(hi)):
        lo = hi
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if ok(*size(mid)) else (lo, mid)
    a, b = size(lo)
    return max(2, a // 2 * 2), max(2, b // 2 * 2)


def frame(rect, limit, area=False):
    """The screenshots' size for a view of rect (x, y, w, h). area: a part the model asked for, which may be enlarged."""
    edge, most = limit
    larger = LARGER if area and max(rect[2], rect[3]) * LARGER <= edge else 1.0
    return fit(rect[2], rect[3], edge, most, larger)


def times(seconds):
    """When to take a recording's pictures: FPS a second, or MOST spread over a longer time. Two more come straight
    after the middle one: evenly spaced pictures alone can hide flicker, or take it for movement."""
    n = min(MOST - 2, max(4, round(seconds * FPS)))
    out = [seconds * i / n for i in range(n)]
    return sorted(out + [out[n // 2] + 0.035, out[n // 2] + 0.07])


def monitor_of(rect, screens):
    """The monitor (name, x, y, w, h) that holds most of rect, or None."""
    def shared(s):
        w = min(rect[0] + rect[2], s[1] + s[3]) - max(rect[0], s[1])
        h = min(rect[1] + rect[3], s[2] + s[4]) - max(rect[1], s[2])
        return max(0, w) * max(0, h)
    best = max(screens, key=shared, default=None)
    return best if best and shared(best) else None


def whole(screens):
    left, top = min(s[1] for s in screens), min(s[2] for s in screens)
    return left, top, max(s[1] + s[3] for s in screens) - left, max(s[2] + s[4] for s in screens) - top


SIDES = {"left": lambda s: (s[1], s[2]), "right": lambda s: (-s[1] - s[3], s[2]), "top": lambda s: (s[2], s[1]),
         "bottom": lambda s: (-s[2] - s[4], s[1])}


def pick(where, screens):
    """A monitor from words such as "left", "right", "DP-2" or "2" (the second from the left), or None."""
    said = where.lower().strip()
    named = next((s for s in screens if s[0].lower() == said), None)
    if named:
        return named
    side = next((k for k in SIDES if re.search(rf"\b{k}", said)), None)
    if side and screens:
        return min(screens, key=SIDES[side])
    if said.isdigit() and 0 < int(said) <= len(screens):
        return sorted(screens, key=lambda s: (s[1], s[2]))[int(said) - 1]
    return None


def changed(a, b, pixels=0.002, step=24):
    """Whether two glimpses (small pictures, see Desktop.glimpse) differ: more than a share of their pixels by more than
    step in brightness. A blinking cursor or a ticking clock alone is not enough."""
    if a is None or b is None:
        return a is not b
    if a == b:
        return False
    from PySide6 import QtCore, QtGui

    def small(data):
        image = QtGui.QImage.fromData(data)
        if max(image.width(), image.height()) > 160:
            image = image.scaled(160, 160, QtCore.Qt.KeepAspectRatio, QtCore.Qt.FastTransformation)
        return image.convertToFormat(QtGui.QImage.Format_Grayscale8)
    x, y = small(a), small(b)
    if x.size() != y.size():
        return True
    w, h, differ = x.width(), x.height(), 0
    for row in range(h):
        p, q = bytes(x.constScanLine(row))[:w], bytes(y.constScanLine(row))[:w]
        differ += sum(abs(i - j) > step for i, j in zip(p, q))
    return differ > max(1, pixels * w * h)


def describe(view, screens):
    """The view in words for the model: which monitor or what part of the desktop."""
    if view is None:
        return "the whole desktop"
    mon = monitor_of(view, screens)
    if mon and tuple(mon[1:]) == tuple(view):
        side = ""
        if len(screens) > 1:
            side = next((k for k, key in SIDES.items() if min(screens, key=key) == mon and k in ("left", "right")), "")
        return f"the {side + ' ' if side else ''}monitor {mon[0]}".replace("  ", " ")
    return f"part of the desktop, {view[2]}x{view[3]} at {view[0]} {view[1]}"
