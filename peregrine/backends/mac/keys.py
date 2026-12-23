"""macOS virtual key codes, for a US keyboard."""

NAMED = {**dict(zip("asdfhgzxcv", range(10))), **dict(zip("bqweryt", range(11, 18))),
         "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30,
         "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "return": 36, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42,
         ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50, "backspace": 51, "escape": 53,
         "meta": 55, "shift": 56, "capslock": 57, "alt": 58, "ctrl": 59, "plus": 24, "minus": 27,
         "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103,
         "f12": 111, "insert": 114, "home": 115, "pageup": 116, "delete": 117, "end": 119, "pagedown": 121, "print": 105,
         "left": 123, "right": 124, "down": 125, "up": 126}         # insert is a Mac's Help key, print its F13


def codes(names):
    """Key names, as actions.chord gives them, to key codes."""
    return [NAMED[n] for n in names]
