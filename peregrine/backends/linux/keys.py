"""Linux key codes (evdev), for a US keyboard."""

KEYS = {**{c: k for c, k in zip("1234567890-=", range(2, 14))}, **{c: k for c, k in zip("qwertyuiop[]", range(16, 28))},
        **{c: k for c, k in zip("asdfghjkl;'`", range(30, 42))}, **{c: k for c, k in zip("\\zxcvbnm,./", range(43, 54))},
        " ": 57, "\n": 28, "\t": 15}
SHIFTED = dict(zip('!@#$%^&*()_+{}:"~|<>?', "1234567890-=[];'`\\,./"))
NAMED = {"escape": 1, "esc": 1, "backspace": 14, "tab": 15, "return": 28, "enter": 28, "ctrl": 29, "control": 29,
         "shift": 42, "alt": 56, "space": 57, "capslock": 58, "home": 102, "up": 103, "pageup": 104, "left": 105,
         "right": 106, "end": 107, "down": 108, "pagedown": 109, "insert": 110, "delete": 111, "del": 111,
         "meta": 125, "super": 125, "win": 125, "cmd": 125, "plus": 13, "minus": 12, "print": 99,
         **{f"f{i}": 58 + i for i in range(1, 11)}, "f11": 87, "f12": 88}


def codes(names):
    """Key names, as actions.chord gives them, to key codes."""
    return [NAMED[n] if n in NAMED else KEYS[n] for n in names]


def keystrokes(text):
    """(code, shift) for each character, or None if a US keyboard cannot type it."""
    out = []
    for c in text:
        base = SHIFTED.get(c, c.lower())
        if base not in KEYS:
            return None
        out.append((KEYS[base], c in SHIFTED or (c.isascii() and c.isupper())))
    return out
