"""A desktop of Peregrine's own: a KDE Plasma session inside the user's, shown full screen on one monitor.

It is a second KWin, which is one window to the user's KWin. It has a message bus of its own, so its own portal,
clipboard and notifications, and its own mouse pointer and keyboard focus. The user's real mouse and keyboard reach it
only while their pointer is on that monitor. If something in it does not want to close, it outlives Peregrine, and is
found again at the next start."""
import json, os, re, shlex, shutil, signal, subprocess, threading, time


def outer():
    """The user's own runtime folder."""
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


RUNTIME = os.path.join(outer(), "peregrine-desktop")
HOME = os.path.expanduser("~/.local/share/peregrine/desktop")
SOCKET, MARK = "peregrine-0", "PEREGRINE_DESKTOP"       # its Wayland socket; what every program in it has in its environment

# What this desktop keeps for itself, by how the names begin. The rest of ~/.config and ~/.local/share is linked, so that
# apps behave as they do on the user's desktop. Two Plasmas, two wallets or two databases on the same files would spoil
# them, and what is saved in the user's wallet stays with their own desktop.
OWN = {"config": ("plasma", "kwin", "kglobalshortcuts", "kscreen", "kactivitymanager", "kded", "ksmserver", "kcminput", "powerdevil",
                  "powermanagement", "session", "autostart", "systemd", "dconf", "ksplash", "klipper", "kwallet", "gtk", "xsettings",
                  "evolution", "goa-", "akonadi", "trolltech", "peregrine"),
       "data": ("klipper", "kactivitymanagerd", "flatpak", "plasma", "kscreen", "kwallet", "keyrings", "applications", "systemd",
                "dbus-1", "user-places", "evolution", "akonadi", "krunner", "baloo", "peregrine")}
COPIED = ("kcminputrc", "plasma-localerc", "plasmarc", "plasma-welcomerc", "gtk-3.0", "gtk-4.0", "gtkrc", "gtkrc-2.0",
          "Trolltech.conf")                 # looks
SHARED = ("pipewire-0", "pipewire-0-manager", "gnupg", "openssh_agent")       # sound, video, ssh and gpg
# Services that act on the whole computer or on the user's settings: one desktop is enough for them.
QUIET = ("device_automounter", "networkmanagement", "bluedevil", "freespacenotifier", "plasma_accentcolor_service", "gtkconfig",
         "browserintegrationreminder", "ktimezoned", "kded_plasma_welcome")
MASKED = ("org.kde.kdeconnect", "org.bluez.obex")       # a second one would answer the user's phone
DROP = ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "SESSION_MANAGER", "XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID", "QT_QPA_PLATFORM",
        "INVOCATION_ID", "JOURNAL_STREAM", "XDG_SESSION_PATH", "GIO_LAUNCHED_DESKTOP_FILE", "GIO_LAUNCHED_DESKTOP_FILE_PID")
# A browser allows one copy for each profile, and hands everything else to that copy: on the user's desktop. So here
# each has a profile of its own.
CHROMES = ("google-chrome", "chromium", "brave", "microsoft-edge", "vivaldi")

BUS = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><keep_umask/><listen>unix:path={bus}</listen><auth>EXTERNAL</auth><standard_session_servicedirs/>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy>
<limit name="max_match_rules_per_connection">50000</limit><limit name="max_replies_per_connection">50000</limit>
</busconfig>
"""
# KWin runs this once it is up, and has put its DISPLAY in the environment by then.
FIRST = """dbus-update-activation-environment WAYLAND_DISPLAY DISPLAY XAUTHORITY QT_QPA_PLATFORM
env -0 > {env}.new && mv {env}.new {env}
exec plasmashell --no-respawn
"""


def farm(real, own, names, copied=()):
    """Make the folder own look like real: a link to each thing in it, except those whose names begin with one of names."""
    os.makedirs(own, mode=0o700, exist_ok=True)
    for name in os.listdir(own):
        path = os.path.join(own, name)
        if os.path.islink(path) and not os.path.exists(path):
            os.unlink(path)                 # the user's is gone
    for name in os.listdir(real) if os.path.isdir(real) else ():
        there, here = os.path.join(real, name), os.path.join(own, name)
        if os.path.lexists(here):
            continue
        if name in copied:
            shutil.copytree(there, here, symlinks=True) if os.path.isdir(there) else shutil.copyfile(there, here)
        elif not name.lower().startswith(names):
            os.symlink(there, here)


def changed(command, profiles):
    """A menu entry's command as this desktop needs it: a browser gets a profile of its own. A snap starts only with the
    user's message bus, where systemd is, so it gets that one; its windows are here all the same."""
    words = command.split(" ")
    at = next((i for i, w in enumerate(words) if w and "=" not in w and os.path.basename(w) != "env"), None)
    if at is None:
        return command
    program, options = words[at].strip('"'), []
    name = os.path.basename(program)
    snap = program.startswith("/snap/")
    if name.startswith(CHROMES):
        kind = next(c for c in CHROMES if name.startswith(c))
        options = [shlex.quote(f"--user-data-dir={profile(kind, snap, profiles)}"), "--no-first-run"]
    elif name in ("firefox", "firefox-esr"):
        options = ["--no-remote", "--profile", shlex.quote(profile("firefox", snap, profiles))]
    before = words[:at] if not snap else [*(words[:at] or ["env"]), f"DBUS_SESSION_BUS_ADDRESS={user_bus()}"]
    return " ".join([*before, words[at], *options, *words[at + 1:]])


def profile(browser, snap, profiles):
    """The folder of a browser's profile. A snap may only write in its own."""
    return os.path.expanduser(f"~/snap/{browser}/common/peregrine") if snap else os.path.join(profiles, browser)


def user_bus():
    return os.environ.get("DBUS_SESSION_BUS_ADDRESS") or f"unix:path={outer()}/bus"


def menu(own, folders, profiles):
    """The menu entries this desktop needs changed: browsers and snaps."""
    shutil.rmtree(own, ignore_errors=True)      # only ever made here
    os.makedirs(own)
    seen = set()
    for folder in folders:
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
            if not name.endswith(".desktop") or name in seen:
                continue
            seen.add(name)                  # the first folder wins, as in the menu itself
            try:
                with open(os.path.join(folder, name)) as f:
                    text = f.read()
            except (OSError, UnicodeDecodeError):
                continue
            new = "\n".join("Exec=" + changed(line[5:], profiles) if line.startswith("Exec=") else line for line in text.split("\n"))
            if new == text:
                continue
            for path in re.findall(r"--(?:user-data-dir=|profile )([^ ']+)", new):
                if path.startswith((profiles, os.path.expanduser("~/snap/"))):
                    os.makedirs(path, mode=0o700, exist_ok=True)
            with open(os.path.join(own, name), "w") as f:
                f.write("\n".join(line for line in new.split("\n") if not line.startswith("DBusActivatable=")))


def start_time(pid):
    """When a program began, or None if it has ended."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            stat = f.read().rpartition(")")[2].split()
        return None if stat[0] == "Z" else stat[19]
    except (OSError, IndexError):
        return None


class Nested:
    """The session itself: its processes and its environment. Desktop talks to it over its bus."""
    def __init__(self, runtime=RUNTIME, home=HOME):
        self.runtime, self.home = runtime, home
        self.state, self.log = os.path.join(runtime, "state.json"), os.path.join(home, "log")
        self.address = f"unix:path={runtime}/bus"
        self.lock = threading.Lock()

    @property
    def pids(self):
        """{"bus": pid, "kwin": pid} of the session that runs, or {}."""
        try:
            with open(self.state) as f:
                kept = json.load(f)
        except (OSError, ValueError):
            return {}
        return {k: pid for k, (pid, began) in kept.items()} if all(start_time(p) == b for p, b in kept.values()) else {}

    def alive(self):
        return bool(self.pids)

    def environment(self):
        real = lambda what, usual: os.environ.get(what) or os.path.expanduser(usual)
        env = {k: v for k, v in os.environ.items() if k not in DROP and not k.startswith(("PEREGRINE_", "CLAUDE"))}
        data = os.path.join(self.home, "data")
        dirs = env.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
        env.setdefault("PULSE_SERVER", f"unix:{outer()}/pulse/native")        # PulseAudio follows no links
        env.update(XDG_RUNTIME_DIR=self.runtime, DBUS_SESSION_BUS_ADDRESS=self.address, XDG_CONFIG_HOME=os.path.join(self.home, "config"),
                   XDG_DATA_HOME=data, XDG_CACHE_HOME=os.path.join(self.home, "cache"), XDG_STATE_HOME=os.path.join(self.home, "state"),
                   XDG_DATA_DIRS=f"{real('XDG_DATA_HOME', '~/.local/share')}:{dirs}", XDG_CURRENT_DESKTOP="KDE", XDG_SESSION_TYPE="wayland",
                   XDG_MENU_PREFIX="plasma-", KDE_FULL_SESSION="true", KDE_SESSION_VERSION="6", **{MARK: self.runtime})
        return env

    def _folders(self, env):
        os.makedirs(self.runtime, mode=0o700, exist_ok=True)
        os.chmod(self.runtime, 0o700)
        for name in SHARED:
            if os.path.exists(os.path.join(outer(), name)) and not os.path.lexists(os.path.join(self.runtime, name)):
                os.symlink(os.path.join(outer(), name), os.path.join(self.runtime, name))
        host = os.path.join(self.runtime, "host")       # the user's desktop, for KWin to show its window on
        if os.path.lexists(host):
            os.unlink(host)
        os.symlink(os.path.join(outer(), os.environ.get("WAYLAND_DISPLAY") or "wayland-0"), host)
        user = {"config": os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                "data": os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")}
        for what in ("config", "data"):
            farm(user[what], os.path.join(self.home, what), OWN[what], COPIED)
        for what in ("cache", "state"):
            os.makedirs(os.path.join(self.home, what), mode=0o700, exist_ok=True)
        menu(os.path.join(self.home, "data", "applications"), [os.path.join(d, "applications") for d in env["XDG_DATA_DIRS"].split(":") if d],
             os.path.join(self.home, "browsers"))
        with open(os.path.join(self.home, "config", "kded6rc"), "w") as f:
            f.write("".join(f"[Module-{m}]\nautoload=false\n" for m in QUIET))
        services = os.path.join(self.home, "data", "dbus-1", "services")
        os.makedirs(services, exist_ok=True)
        for name in MASKED:
            with open(os.path.join(services, name + ".service"), "w") as f:
                f.write(f"[D-BUS Service]\nName={name}\nExec=/bin/false\n")
        with open(os.path.join(self.runtime, "bus.conf"), "w") as f:
            f.write(BUS.format(bus=f"{self.runtime}/bus"))
        with open(os.path.join(self.runtime, "first.sh"), "w") as f:
            f.write(FIRST.format(env=shlex.quote(os.path.join(self.runtime, "env"))))

    def start(self, size, began=lambda pid: None):
        """Start it, in a window of size (w, h) on the user's desktop, unless it runs. began: called with KWin's pid at
        once, to put its window in place. Returns True if it was started. Raises RuntimeError, in words for the user."""
        with self.lock:
            if self.alive():
                return False
            self._sweep()                   # what is left of one that crashed
            env = self.environment()
            self._folders(env)
            for name in ("bus", "env", SOCKET, SOCKET + ".lock"):
                if os.path.lexists(os.path.join(self.runtime, name)):
                    os.unlink(os.path.join(self.runtime, name))
            log = open(os.open(self.log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w")
            run = lambda args, env: subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                                     start_new_session=True, cwd=os.path.expanduser("~"))
            try:
                bus = run(["dbus-daemon", f"--config-file={self.runtime}/bus.conf", "--nofork"],
                          {**env, "WAYLAND_DISPLAY": SOCKET, "QT_QPA_PLATFORM": "wayland"})
                self._until("bus", bus, 5)
                kwin = run(["kwin_wayland", "--socket", SOCKET, "--wayland-display", "host", "--width", str(size[0]), "--height", str(size[1]),
                            "--xwayland", "--no-lockscreen", f"/bin/sh {shlex.quote(self.runtime + '/first.sh')}"], env)
                with open(self.state, "w") as f:
                    json.dump({"bus": (bus.pid, start_time(bus.pid)), "kwin": (kwin.pid, start_time(kwin.pid))}, f)
                for p in (bus, kwin):
                    threading.Thread(target=p.wait, daemon=True).start()        # no zombies
                began(kwin.pid)
                self._until("env", kwin, 30)
            except (OSError, RuntimeError) as e:
                self._sweep()
                raise RuntimeError(f"Peregrine's own desktop did not start: {e}. See {self.log}") from None
            finally:
                log.close()
            return True

    def _until(self, name, process, seconds):
        end = time.monotonic() + seconds
        while not os.path.exists(os.path.join(self.runtime, name)):
            if process.poll() is not None:
                raise RuntimeError(f"{process.args[0]} ended at once (code {process.returncode})")
            if time.monotonic() > end:
                raise RuntimeError(f"{process.args[0]} is not ready after {seconds} seconds")
            time.sleep(0.02)

    def launch(self, args):
        """Start a program in it. Returns its Popen."""
        with open(os.path.join(self.runtime, "env")) as f:
            env = dict(line.split("=", 1) for line in f.read().split("\0") if "=" in line)
        env["QT_QPA_PLATFORM"] = "wayland"
        p = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True, cwd=os.path.expanduser("~"))
        threading.Thread(target=p.wait, daemon=True).start()
        return p

    def _members(self):
        """The programs of this session. KWin itself cannot be read this way, as it has special rights."""
        want, out = f"{MARK}={self.runtime}\0".encode(), []
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                with open(f"/proc/{pid}/environ", "rb") as f:
                    if want in f.read() and int(pid) != os.getpid():
                        out.append(int(pid))
            except OSError:
                continue
        return out

    def _sweep(self):
        """End everything in it: the programs first, as many crash when KWin or the bus goes before them."""
        def end(find, sig, seconds):
            pids, until = find(), time.monotonic() + seconds
            for pid in pids:
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass
            while any(map(start_time, pids)) and time.monotonic() < until:
                time.sleep(0.05)

        base = set(self.pids.values())
        end(lambda: [p for p in self._members() if p not in base], signal.SIGTERM, 1.5)
        end(lambda: {*base, *self._members()}, signal.SIGTERM, 2)
        end(lambda: {*(base & set(self.pids.values())), *self._members()}, signal.SIGKILL, 1)
        if os.path.exists(self.state):
            os.unlink(self.state)

    def stop(self):
        """End it. The caller has had its windows closed first."""
        with self.lock:
            if self.alive():
                self._sweep()
