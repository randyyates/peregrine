"""Linux: what the texts call things, the keyring, running programs. Imports only the standard library when loaded."""
import fcntl, json, os, select, struct, subprocess, time
from . import keys

FACTS = {"system": "Linux (KDE Plasma)", "computer": "a Linux computer", "shortcut": "Meta+Space",
         "example_keys": "ctrl+l, return, alt+tab, escape, meta", "address_key": "ctrl+l",
         "read_key": "from the desktop keyring with secret-tool", "keyring": "the desktop keyring"}
SHORTCUTS = {"new_tab": "ctrl+t", "next_tab": "ctrl+tab", "previous_tab": "ctrl+shift+tab", "back": "alt+left",
             "zoom_in": "ctrl+=", "zoom_out": "ctrl+-", "undo": "ctrl+z", "redo": "ctrl+shift+z", "copy": "ctrl+c",
             "paste": "ctrl+v", "save": "ctrl+s", "select_all": "ctrl+a", "restore_tab": "ctrl+shift+t"}


def key_codes(names):
    return keys.codes(names)


# ---- the keyring: KWallet or GNOME Keyring, through libsecret ----
def _secret():
    import gi
    gi.require_version("Secret", "1")
    from gi.repository import Secret
    return Secret, Secret.Schema.new("io.github.peregrine", Secret.SchemaFlags.NONE,
                                     {"vendor": Secret.SchemaAttributeType.STRING})


def secret_get(vendor):
    Secret, schema = _secret()
    return Secret.password_lookup_sync(schema, {"vendor": vendor}, None)


def secret_set(vendor, key):
    Secret, schema = _secret()
    if not key:
        return Secret.password_clear_sync(schema, {"vendor": vendor}, None)
    Secret.password_store_sync(schema, {"vendor": vendor}, Secret.COLLECTION_DEFAULT, f"Peregrine: {vendor}", key, None)


# ---- running programs, from /proc ----
def processes():
    out = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if os.stat(f"/proc/{pid}").st_uid != os.getuid():
                continue
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().decode(errors="replace").split("\0")
            with open(f"/proc/{pid}/stat") as f:
                stat = f.read().rpartition(")")[2].split()
        except OSError:
            continue
        if args[0] and stat[0] != "Z":
            out[int(pid)] = int(stat[1]), stat[19], args[:-1] if not args[-1] else args
    return out


def alive(pid):
    return os.path.exists(f"/proc/{pid}")


def log_of(pid):
    for fd in (1, 2):
        try:
            path = os.readlink(f"/proc/{pid}/fd/{fd}")
        except OSError:
            continue
        if os.path.isfile(path):
            return path
    return ""


# ---- the journal: Peregrine's own units, and the parts of the desktop it works through ----
JOURNALS = {"peregrine": ("peregrine",), "kwin": ("kwin",), "xdg-desktop-portal": ("xdg-desktop-portal",),
            "pipewire": ("pipewire", "wireplumber")}        # name: words in the unit or the program's name
MOST = 200000                               # entries read; PipeWire alone can write 20000 in a day


def _line(entry):
    text = entry.get("MESSAGE", "")
    if isinstance(text, list):              # not UTF-8: the journal gives the bytes
        text = bytes(text).decode(errors="replace")
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(entry["__REALTIME_TIMESTAMP"]) / 1e6))
    unit = entry.get("_SYSTEMD_USER_UNIT") or entry.get("USER_UNIT") or entry.get("_SYSTEMD_UNIT", "")
    return (f"{when}.{int(entry['__REALTIME_TIMESTAMP']) % 1000000:06d} {entry.get('SYSLOG_IDENTIFIER', '?')}"
            f"[{entry.get('_PID', '')}] ({unit}): {text}")


def records(since, until):
    try:
        out = subprocess.run(["journalctl", "--user", "--no-pager", "-q", "-o", "json", "-n", str(MOST),
                              f"--since=@{since:.0f}", f"--until=@{until + 1:.0f}"], capture_output=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    found = {name: [] for name in JOURNALS}
    for raw in out.splitlines():
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        unit = " ".join(str(entry.get(k, "")) for k in ("_SYSTEMD_USER_UNIT", "USER_UNIT", "SYSLOG_IDENTIFIER", "_COMM")).lower()
        for name, words in JOURNALS.items():
            if any(w in unit for w in words):
                found[name].append(_line(entry))
                break
    return {name: "".join(line + "\n" for line in lines) for name, lines in found.items()}


class Holds:
    """Linux tells how a program ended, even though it is not ours, as long as we held on to it."""
    INFO, EXITED = (3 << 30) | (64 << 16) | (0xFF << 8) | 11, 8        # PIDFD_GET_INFO, PIDFD_INFO_EXIT: Linux 6.15

    def __init__(self):
        self.held = {}                      # key: pidfd

    def _fd(self, key):
        """The program's pidfd, or None if it is gone: its number may be another program's by now."""
        if key not in self.held:
            pid, start = key.split()
            try:
                fd = os.pidfd_open(int(pid))
            except OSError:
                return None
            try:
                with open(f"/proc/{pid}/stat") as f:
                    same = f.read().rpartition(")")[2].split()[19] == start
            except OSError:
                same = False
            if not same:
                os.close(fd)
                return None
            self.held[key] = fd
        return self.held[key]

    def hold(self, key):
        return self._fd(key) is not None

    def state(self, key):
        fd = self._fd(key)
        if fd is None:
            return "ended"
        if not select.select([fd], [], [], 0)[0]:
            return "running"
        info = bytearray(struct.pack("=QQ12I", self.EXITED, 0, *[0] * 12))
        try:
            fcntl.ioctl(fd, self.INFO, info)
        except OSError:
            return "ended"                  # an older Linux
        mask, status = struct.unpack("=Q52xi", info)
        return f"ended {os.waitstatus_to_exitcode(status)}" if mask & self.EXITED else "ended"

    def let_go(self, key):
        if key in self.held:
            os.close(self.held.pop(key))
