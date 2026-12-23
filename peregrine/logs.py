"""Before Peregrine starts again, what the run before it wrote is kept: starting again empties its log, and that log
is the evidence when something went wrong, such as the screen view freezing on 2026-12-22.

Each start puts the old log aside, which takes no time, and a program of its own copies it, with the system's
records of the same time, into a folder in FOLDER, laid out like this:
  files/local/state/peregrine/peregrine.log    the run's log (with the time at the start of each line)
  journal/<name>.log                           the system's records: Peregrine, KWin, the screen sharing, PipeWire
  MANIFEST.txt, NOTE.txt                       what was copied, and when
Keys and tokens are taken out of everything copied. Only the newest KEEP folders stay. Clearing the history takes
them all away, as they hold the words too."""
import os, re, shutil, subprocess, sys, time
from . import backends, paths

FOLDER = os.path.expanduser("~/peregrine-logs")
KEEP = 20
NAME = "peregrine-restart-"                 # then the time it started again, such as 2026-12-22-184806
STARTED = os.path.expanduser("~/.local/state/peregrine/started")     # when the run whose log it is began
EXTRA = [os.path.expanduser("~/.local/state/peregrine/peregrine.log.old")]
# Keys and tokens as vendors write them, and anything given as a password, key, token or secret.
SECRETS = re.compile(r"sk-ant-[\w-]{10,}|sk-(?:proj-)?[\w-]{20,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|AIza[\w-]{30,}|xox[abpr]-[\w-]{10,}"
                     r"|(?i:bearer)\s+[\w.~+/=-]{16,}"
                     r"|(?i:(?:api[_-]?key|token|password|passwd|secret)[\"']?\s*[:=]\s*[\"']?)[^\s\"',;]{8,}")


def scrub(text):
    """The text with keys and tokens taken out, and how many."""
    count = 0

    def out(m):
        nonlocal count
        count += 1
        word = re.match(r"(?i)(?:api[_-]?key|token|password|passwd|secret)[\"']?\s*[:=]\s*[\"']?|bearer\s+", m.group(0))
        return (word.group(0) if word else "") + "[removed]"
    return SECRETS.sub(out, text), count


def set_aside(log, now=None, spawn=None):
    """Put the log of the run before aside and start keeping it in the background; returns the folder it goes to, or
    None if there is nothing to keep. Never raises: starting Peregrine matters more."""
    now = time.time() if now is None else now
    try:
        since = float(open(STARTED).read())
    except (OSError, ValueError):
        since = now - 3600                  # the first time: the hour before
    try:
        os.makedirs(os.path.dirname(STARTED), exist_ok=True)
        with open(STARTED, "w") as f:
            f.write(f"{now:.3f}")
        if not os.path.exists(log) or not os.path.getsize(log):
            return None
        stamp = time.strftime("%Y-%m-%d-%H%M%S", time.localtime(now))
        aside = f"{log}.{stamp}"
        os.rename(log, aside)               # a program it started may still write to it: that goes along
        folder = os.path.join(FOLDER, NAME + stamp)
        (spawn or _spawn)([sys.executable, "-c", "import sys; from peregrine import logs; logs.keep(*sys.argv[1:])",
                           folder, aside, f"{since:.3f}", f"{now:.3f}"])
        return folder
    except OSError as e:
        print(f"could not keep the last run's log: {e}", file=sys.stderr, flush=True)
        return None


def _spawn(argv):
    subprocess.Popen(argv, cwd=paths.ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def keep(folder, aside, since, until, records=None):
    """Copy the log put aside, the other logs and the system's records into the folder, then remove what was put
    aside. Writes into a folder of another name first, so a folder that is there is complete."""
    since, until = float(since), float(until)
    if records is None:
        try:
            records = backends.load("system").records(since, until)
        except Exception:                   # a backend without records, or one that failed: the log still matters
            records = {}
    part = folder + ".part"
    shutil.rmtree(part, ignore_errors=True)
    manifest, home = [], os.path.expanduser("~")
    log = aside.rsplit(".", 1)[0]
    for source, shown in [(aside, log)] + [(p, p) for p in EXTRA if os.path.exists(p)]:
        place = os.path.join("files", os.path.relpath(shown, home).removeprefix("."))
        manifest.append(_copy(source, os.path.join(part, place), place,
                              f"from ~/{os.path.relpath(shown, home)}, {os.path.getsize(source)} bytes, last written "
                              f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(os.path.getmtime(source)))}"))
    for name, text in records.items():
        place = os.path.join("journal", name + ".log")
        manifest.append(_write(os.path.join(part, place), text, place,
                               f"from the system's records since {_when(since)}, {len(text.splitlines())} entries"))
    left_out = os.path.expanduser("~/.local/state/peregrine/portal-token")
    if os.path.exists(left_out):
        manifest.append("Left out, as it may hold a secret: ~/.local/state/peregrine/portal-token")
    _write(os.path.join(part, "MANIFEST.txt"), "\n".join(manifest) + "\n", clean=False)
    _write(os.path.join(part, "NOTE.txt"),
           f"Peregrine started again on {_when(until)}. These are the logs of the run before it, which started on "
           f"{_when(since)}. They were kept by themselves: nothing has to be wrong.\n", clean=False)
    os.replace(part, folder)
    os.unlink(aside)
    prune()


def _when(t):
    return time.strftime("%Y-%m-%d at %H:%M:%S", time.localtime(t))


def _copy(source, target, place, what):
    with open(source, errors="replace") as f:
        return _write(target, f.read(), place, what)


def _write(target, text, place=None, what="", clean=True):
    text, removed = scrub(text) if clean else (text, 0)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(text)
    return f"{place}\n  {what}, {removed} secret{'' if removed == 1 else 's'} removed"


def saved():
    """The folders kept, oldest first."""
    try:
        return sorted(os.path.join(FOLDER, n) for n in os.listdir(FOLDER) if n.startswith(NAME) and not n.endswith(".part"))
    except OSError:
        return []


def prune(keep=KEEP):
    old = saved()
    for old in old[:max(0, len(old) - keep)]:
        shutil.rmtree(old, ignore_errors=True)


def forget():
    """Take every kept folder away (clearing the history), and anything still being kept."""
    prune(0)
    for n in (os.listdir(FOLDER) if os.path.isdir(FOLDER) else []):
        if n.startswith(NAME) and n.endswith(".part"):
            shutil.rmtree(os.path.join(FOLDER, n), ignore_errors=True)
