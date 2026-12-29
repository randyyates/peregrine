"""macOS: what the texts call things, the keychain, running programs. Imports only the standard library when loaded."""
import ctypes, os, re, select, struct, subprocess
from . import keys

FACTS = {"system": "macOS", "computer": "a Mac", "shortcut": "Option+Space",
         "example_keys": "cmd+l, return, cmd+tab, escape, cmd+space", "address_key": "cmd+l",
         "read_key": "from the login keychain with the security command", "keyring": "the macOS keychain"}
SHORTCUTS = {"new_tab": "cmd+t", "next_tab": "ctrl+tab", "previous_tab": "ctrl+shift+tab", "back": "cmd+[",
             "zoom_in": "cmd+=", "zoom_out": "cmd+-", "undo": "cmd+z", "redo": "cmd+shift+z", "copy": "cmd+c",
             "paste": "cmd+v", "save": "cmd+s", "select_all": "cmd+a", "restore_tab": "cmd+shift+t"}


APP = os.path.expanduser("~/Applications/Peregrine.app")        # made by install-mac.sh


def app_checkout():
    """The folder whose code Peregrine.app runs, or None if there is no such app."""
    try:
        with open(os.path.join(APP, "Contents", "Resources", "checkout")) as f:
            return f.read().rstrip("\n")
    except OSError:
        return None


def how_to_allow(pane):
    """What the user has to do for a permission. It belongs to Peregrine.app, or else to the terminal it was started in."""
    who = "switch on Peregrine" if os.environ.get("PEREGRINE_APP") else "allow the app you start Peregrine from, such as Terminal"
    again = "quit Peregrine and open it again" if os.environ.get("PEREGRINE_APP") else "quit that app and start Peregrine again"
    return f"In System Settings, Privacy & Security, {pane}, {who}. Then {again}"


def key_codes(names):
    return keys.codes(names)


# ---- the login keychain, through the security command ----
SERVICE, NOT_THERE = "io.github.peregrine", 44


def security(args, input=None):
    """(exit code, what it said)"""
    p = subprocess.run(["/usr/bin/security", *args], input=input, capture_output=True, text=True)
    return p.returncode, p.stdout if p.returncode == 0 else p.stderr.strip()


def _item(vendor):
    if not re.fullmatch(r"[\w.-]+", vendor, re.A):
        raise ValueError(f"not a vendor: {vendor!r}")
    return ["-s", SERVICE, "-a", vendor]


def secret_get(vendor):
    code, said = security(["find-generic-password", *_item(vendor), "-w"])
    if code == NOT_THERE:
        return None
    if code:
        raise RuntimeError(f"could not read the keychain: {said}")
    return said.rstrip("\n")


def secret_set(vendor, key):
    item = _item(vendor)
    if not key:
        code, said = security(["delete-generic-password", *item])
        if code not in (0, NOT_THERE):
            raise RuntimeError(f"could not remove the key from the keychain: {said}")
        return
    if not (key.isascii() and key.isprintable() and len(key) <= 1000):
        # security would give it back as hexadecimal, or cut it off
        raise ValueError("an API key has only plain letters, digits and signs, 1000 at most")
    # Told on its standard input: every program of the user's can read a command line.
    code, said = security(["-i"], f"add-generic-password -U {' '.join(item)} -X {key.encode().hex()}\n")
    if code or security(["find-generic-password", *item])[0]:
        raise RuntimeError(f"could not save the key in the keychain: {said}")


# ---- running programs ----
LIBC = ctypes.CDLL(None)
ARGUMENTS = (1, 49)                         # CTL_KERN, KERN_PROCARGS2
C = {**os.environ, "LC_ALL": "C"}


def _arguments(pid):
    """The program's arguments as it got them, or None: it is gone, or not ours to look at."""
    size = ctypes.c_size_t(1 << 20)
    buf = ctypes.create_string_buffer(size.value)
    if LIBC.sysctl((ctypes.c_int * 3)(*ARGUMENTS, pid), 3, buf, ctypes.byref(size), None, 0) or size.value < 4:
        return None
    raw = buf.raw[:size.value]              # how many, the program's path, zeros, then the arguments
    count, rest = struct.unpack("i", raw[:4])[0], raw[4:].partition(b"\0")[2].lstrip(b"\0")
    return [a.decode(errors="replace") for a in rest.split(b"\0")[:count]]


def _table(*which):
    """{pid: (parent, start)} from ps."""
    said = subprocess.run(["/bin/ps", *which, "-o", "pid=,ppid=,stat=,lstart="], capture_output=True, text=True, env=C).stdout
    rows = (line.split(None, 3) for line in said.splitlines())
    return {int(pid): (int(parent), "-".join(start.split())) for pid, parent, stat, start in rows if stat[0] != "Z"}


def processes():
    out = {}
    for pid, (parent, start) in _table("-x").items():
        args = _arguments(pid)
        if args and args[0]:
            out[pid] = parent, start, args
    return out


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass                                # another user's, but there
    return True


def log_of(pid):
    said = subprocess.run(["/usr/sbin/lsof", "-a", "-p", str(pid), "-d", "1,2", "-Fn"], capture_output=True, text=True).stdout
    return next((line[1:] for line in said.splitlines() if line[:1] == "n" and os.path.isfile(line[1:])), "")


def records(since, until):
    return {}                               # macOS keeps its unified log, but nothing reads it for Peregrine yet


class Holds:
    """macOS tells how a program ended, even though it is not ours, to whoever watched for it."""
    WATCH = select.KQ_NOTE_EXIT | 0x04000000 if hasattr(select, "kqueue") else 0        # NOTE_EXITSTATUS

    def __init__(self):
        self.held = {}                      # key: [kqueue, how it ended or None]

    def hold(self, key):
        if key in self.held:
            return True
        pid, _, start = key.partition(" ")
        queue = select.kqueue()
        try:
            queue.control([select.kevent(int(pid), select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_ONESHOT, self.WATCH)], 0)
            same = _table("-p", pid).get(int(pid), (0, ""))[1] == start      # its number may be another program's by now
        except OSError:
            same = False
        if not same:
            queue.close()
            return False
        self.held[key] = [queue, None]
        return True

    def state(self, key):
        if not self.hold(key):
            return "ended"
        held = self.held[key]
        if held[1] is None:
            got = held[0].control(None, 1, 0)
            if not got:
                return "running"
            held[1] = f"ended {os.waitstatus_to_exitcode(got[0].data)}"
        return held[1]

    def let_go(self, key):
        if key in self.held:
            self.held.pop(key)[0].close()
