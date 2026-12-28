"""The contract: what every backend offers. desktop.py, system.py and audio.py beside this file name each part's
functions and classes with their arguments and say what they mean; nothing in them runs. tests/test_contract.py
compares every backend with them, name by name, and runs one set of tests against each backend."""

# Keys, as shared code names them. A backend turns each into its own code.
KEY_NAMES = frozenset(
    "escape backspace tab return ctrl shift alt space capslock home up pageup left right end down pagedown insert "
    "delete meta plus minus print".split() + [f"f{i}" for i in range(1, 13)] + list("1234567890-=qwertyuiop[]asdfghjkl;'`\\zxcvbnm,./"))
# Other spellings. "meta" is the system's own key: Super on Linux, Command on a Mac, the Windows key.
ALIASES = {"esc": "escape", "enter": "return", "control": "ctrl", "del": "delete", "super": "meta", "win": "meta", "cmd": "meta",
           " ": "space", "\n": "return", "\t": "tab"}
# Shortcuts the user can ask for by what they do; a backend's SHORTCUTS gives the keys for each.
MEANINGS = ("new_tab", "next_tab", "previous_tab", "back", "zoom_in", "zoom_out", "undo", "redo", "copy", "paste", "save", "select_all", "restore_tab")
# Key presses that delete for good, on one system or another: never without the user's word.
RISKY_KEYS = (frozenset({"shift", "delete"}), frozenset({"meta", "shift", "backspace"}), frozenset({"meta", "alt", "backspace"}),
              frozenset({"meta", "alt", "delete"}))
# What the peregrine command can ask of the running Peregrine. The first three take one text.
LINK_METHODS = ("Ask", "Use", "Set", "Toggle", "Window", "ClearHistory", "Stop", "Quit")
# What a backend's FACTS says in words, for the texts the model and the user read.
# Texts name a fact as [[key]]; fill() puts the backend's words there.
FACT_KEYS = ("system", "computer", "shortcut", "example_keys", "address_key", "read_key", "keyring")


def fill(text, facts):
    """The text with each [[key]] replaced by the backend's word for it."""
    for key in FACT_KEYS:
        text = text.replace(f"[[{key}]]", facts[key])
    return text
