"""What a person calls a monitor: "the left monitor". Its connector's name, "DP-3", means nothing to most."""


def spoken(name, screens):
    """The monitor with that name in words. screens: (name, x, y, width, height) of each that is connected."""
    if len(screens) == 2 and name in [s[0] for s in screens]:
        (first, x, y, w, h), (_, x2, y2, w2, h2) = sorted(screens, key=lambda s: s[0] != name)
        if x + w <= x2 or x2 + w2 <= x:
            return "the left monitor" if x < x2 else "the right monitor"
        if y + h <= y2 or y2 + h2 <= y:
            return "the upper monitor" if y < y2 else "the lower monitor"
    return f"the monitor {name}"
