"""Facts, the keyring and running programs, all in memory. Tests set TABLE, LOGS, ENDED and RECORDS."""
import os
from ..contract import KEY_NAMES

FACTS = {"system": "test", "computer": "test", "shortcut": "F12", "example_keys": "meta+l, return",
         "address_key": "meta+l", "read_key": "from the test keyring", "keyring": "the test keyring"}
SHORTCUTS = {"new_tab": "meta+t", "next_tab": "meta+tab", "previous_tab": "meta+shift+tab", "back": "meta+left",
             "zoom_in": "meta+=", "zoom_out": "meta+-", "undo": "meta+z", "redo": "meta+shift+z", "copy": "meta+c",
             "paste": "meta+v", "save": "meta+s", "select_all": "meta+a", "restore_tab": "meta+shift+t"}
SECRETS = {}
TABLE = {}                                  # pid: (parent pid, start, [argv])
LOGS = {}                                   # pid: path
ENDED = {}                                  # "pid start": "ended" or "ended N"
RECORDS = {}                                # name: text


def reset():
    for d in (SECRETS, TABLE, LOGS, ENDED, RECORDS):
        d.clear()


def key_codes(names):
    order = sorted(KEY_NAMES)
    if any(n not in KEY_NAMES for n in names):
        raise KeyError(next(n for n in names if n not in KEY_NAMES))
    return [order.index(n) for n in names]


def secret_get(vendor):
    return SECRETS.get(vendor)


def secret_set(vendor, key):
    if key:
        SECRETS[vendor] = key
    else:
        SECRETS.pop(vendor, None)


def processes():
    return dict(TABLE)


def alive(pid):
    return pid in TABLE or pid == os.getpid()     # the tests' own process is always there


def log_of(pid):
    return LOGS.get(pid, "")


def records(since, until):
    return dict(RECORDS)


class Holds:
    def __init__(self):
        self.held = set()

    def hold(self, key):
        pid, _, start = key.partition(" ")
        if key not in self.held and (int(pid) not in TABLE or TABLE[int(pid)][1] != start):
            return False
        self.held.add(key)
        return True

    def state(self, key):
        if not self.hold(key):
            return "ended"
        return ENDED.get(key, "running")

    def let_go(self, key):
        self.held.discard(key)
