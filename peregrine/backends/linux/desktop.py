"""Screen frames and input through the desktop portal, windows through KWin, the peregrine command over D-Bus."""
from functools import lru_cache
import json, os, secrets, subprocess, tempfile, threading, time
import gi
gi.require_version("Gst", "1.0")
gi.require_version("GstVideo", "1.0")
from gi.repository import Gio, GLib, Gst, GstVideo
from ... import actions, sight
from ...monitors import spoken
from . import keys, system
from .audio import CLEAN
from .nested import Nested
from .clipboard import Paster
from .still import Watcher

PORTAL, PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
TOKEN_FILE = os.path.expanduser("~/.local/state/peregrine/portal-token")         # with "-own" for a desktop of its own
WORK = (PORTAL, "org.kde.KWin", "org.kde.klipper")      # what belongs to the desktop worked on, not always the user's
FPS, IDLE = 10, 1                           # frames a second kept from the screen while pictures are wanted, and otherwise
WANTED = 5.0                                # seconds after the last picture asked for that FPS goes on
STALE = 2.0                                 # without a frame for this long, a screenshot first checks that the screen still sends

QUALITY, GLIMPSE = 85, 160                  # JPEG quality (text suffers below), and the longest side of a glimpse
BUS, OBJ = "io.github.peregrine.App", "/app"
KLIPPER = "org.kde.klipper", "/klipper", "org.kde.klipper.klipper"
MPRIS = "org.mpris.MediaPlayer2."          # how the names of media players on the bus begin
NOTES = "org.freedesktop.Notifications", "/org/freedesktop/Notifications"
# What keeps the computer awake: idle sleep and hibernation, and the screen locking (and turning off).
HOLDS = {"sleep": ("org.freedesktop.PowerManagement", "/org/freedesktop/PowerManagement/Inhibit", "org.freedesktop.PowerManagement.Inhibit"),
         "lock": ("org.freedesktop.ScreenSaver", "/ScreenSaver", "org.freedesktop.ScreenSaver")}
SERVICE = f"""<node><interface name="{BUS}">
<method name="Ask"><arg type="s" direction="in"/></method>
<method name="Use"><arg type="s" direction="in"/></method><method name="Set"><arg type="s" direction="in"/></method><method name="Toggle"/><method name="Window"/><method name="ClearHistory"/><method name="Stop"/><method name="Quit"/>
<method name="Reply"><arg type="s" direction="in"/><arg type="s" direction="in"/></method>
<method name="Pointer"><arg type="s" direction="in"/></method>
<method name="Moved"><arg type="s" direction="in"/></method>
<signal name="Status"><arg type="s"/><arg type="s"/></signal>
</interface></node>"""
BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112}
META_SPACE = 0x10000000 | 0x20
V = GLib.Variant
ERRORS = (GLib.Error,)
OWN_DESKTOP = True                          # see Desktop.move_to


@lru_cache(maxsize=2)
def motion_prefix(session, node):
    """The immutable part of every absolute move, scoped to the current portal stream."""
    return V.new_object_path(session), V("a{sv}", {}), V.new_uint32(node)


class Frame:
    """A frame of the screen, copied out of the stream's buffer: its pixels (BGRx), size and row layout."""
    __slots__ = ("data", "width", "height", "stride", "offset")

    def __init__(self, sample):
        buf, caps = sample.get_buffer(), sample.get_caps().get_structure(0)
        self.width, self.height = caps.get_value("width"), caps.get_value("height")
        meta = GstVideo.buffer_get_video_meta(buf)
        self.stride, self.offset = (meta.stride[0], meta.offset[0]) if meta else (self.width * 4, 0)
        ok, info = buf.map(Gst.MapFlags.READ)
        if not ok:
            raise RuntimeError("a frame of the screen could not be read")
        try:
            self.data = bytes(info.data)
        finally:
            buf.unmap(info)


def parent(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return int(f.read().rpartition(")")[2].split()[1])
    except OSError:
        return None


@lru_cache
def categories(entry):
    """What kinds of program a menu entry says it is, by its file name."""
    return {k for app in Gio.AppInfo.get_all() if app.get_id() == entry for k in (app.get_categories() or "").split(";")}


class Desktop:
    shortcuts = system.SHORTCUTS
    blind = ""                              # see _again
    monitor, own, far = "", None, None      # the monitor its own desktop is on, that desktop, and its bus
    monitor_geometry = None                 # that monitor on the user's desktop: (name, x, y, w, h)
    called = "the monitor"                  # what a person calls it: "the right monitor"

    def __init__(self, handlers):
        """handlers: {"Ask": fn(text), "Toggle": fn(), "Stop": fn(), "Quit": fn(), "takeover": fn()}"""
        self.bus, self.handlers = Gio.bus_get_sync(Gio.BusType.SESSION), handlers
        self.replies, self.session, self.node, self.watching = {}, None, None, None
        self.expected, self.moved_at, self.frame_at = None, 0.0, 0.0
        self.on_move, self.following, self.follow_lock = None, None, threading.Lock()
        self.size = self.frame_size = (0, 0)
        self.origin, self.sink = (0, 0), None
        self._frames()
        self.rect = (0, 0, 0, 0)            # the view: what the screenshots show, on the desktop
        self.made, self.made_lock = None, threading.Lock()     # the last screenshot made: (what it was made of, JPEG)
        self.still = Watcher(lambda: self.newest(check=False), self.front, lambda: (self.origin, self.size))
        self.holds, self.hold_lock = {}, threading.Lock()      # what: (cookie, why)
        self.paster = Paster(lambda: self._call(*KLIPPER, "getClipboardContents")[0],
                             lambda text: self._call(*KLIPPER, "setClipboardContents", V("(s)", (text,))))
        self.connect_lock, self.tries, self.refused = threading.RLock(), 0, ""     # see connect
        self.move_lock, self.script_lock, self.scripts = threading.Lock(), threading.RLock(), {}
        if not self._claim(self.bus):
            raise RuntimeError("Peregrine is already running")

    def _claim(self, bus):
        """Offer the peregrine command's service on a bus. KWin's scripts answer to it too."""
        info = Gio.DBusNodeInfo.new_for_xml(SERVICE).interfaces[0]
        bus.register_object(OBJ, info, self._method, None, None)
        return bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "RequestName",
                             V("(su)", (BUS, 4)), None, 0, 5000, None).unpack()[0] == 1

    @property
    def at(self):
        """The bus of the desktop worked on."""
        return self.far or self.bus

    def _call(self, dest, path, iface, method, args=None, timeout=5000, bus=None):
        bus = bus or (self.at if dest in WORK else self.bus)
        return bus.call_sync(dest, path, iface, method, args, None, 0, timeout, None).unpack()

    def _method(self, _c, _s, _p, _i, name, params, invocation):
        args = params.unpack()
        invocation.return_value(None)
        if name == "Reply":
            if args[0] in self.replies:
                self.replies[args[0]][1] = args[1]
                self.replies[args[0]][0].set()
        elif name == "Pointer":
            self._pointer(*map(float, args[0].split(",")))
        elif name == "Moved":
            on_move = self.on_move
            if on_move:
                on_move(*map(float, args[0].split(",")))
        else:
            self.handlers[name](*args)

    def status(self, state, text):
        self.bus.emit_signal(None, OBJ, BUS, "Status", V("(ss)", (state, text)))

    @property
    def connected(self):
        return bool(self.session)

    # ---- where it works: the user's desktop, or one of its own on a monitor of theirs ----
    def move_to(self, monitor):
        """See the contract."""
        with self.move_lock:
            if self.watching:
                self.watch_pointer(False)
            self.close()
            if monitor:
                self.monitor = monitor      # kept if it fails: connect() then tries again, and never takes the user's mouse
                return self._own_up()
            own = self.own or Nested()
            if own.alive():
                try:
                    if not self.far or self.far.is_closed():
                        self.far = self._reach(own)
                    left = self._empty()    # its KWin asks the windows to close
                except GLib.Error:
                    left = []               # it does not answer any more
                if left:
                    if not self.monitor:
                        self.far = None     # one left from before, while this Peregrine works on the user's desktop
                    raise RuntimeError(f"Peregrine's own desktop stays open, as “{left[0]}” did not close. Close it there, then try again")
                own.stop()
            self.monitor, self.own, self.monitor_geometry, self.far = "", None, None, None

    def _reach(self, own):
        bus = Gio.DBusConnection.new_for_address_sync(
            own.address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        bus.set_exit_on_close(False)
        self._claim(bus)
        return bus

    def _own_up(self):
        """Its own desktop runs, is full screen on its monitor, and can be reached."""
        found = json.loads(self._kwin("reply(JSON.stringify(workspace.screens.map(s=>[s.name,s.geometry.x,s.geometry.y,"
                                      "s.geometry.width,s.geometry.height])));", bus=self.bus) or "[]")
        self.monitor_geometry = next((tuple(s) for s in found if s[0] == self.monitor), None)
        if not self.monitor_geometry:
            raise RuntimeError(f"the monitor {self.monitor}, where Peregrine's own desktop goes, is not connected")
        own = self.own = self.own or Nested()
        self.called = spoken(self.monitor, found)
        if not own.start([round(n) for n in self.monitor_geometry[3:]], self._show_own):
            self._show_own(own.pids["kwin"])
        self._visible(own.pids["kwin"])
        if not self.far or self.far.is_closed():
            self.far = self._reach(own)

    def _show_own(self, pid):
        """Its window full screen on its monitor, on every virtual desktop, over the panel there, also when it was minimized,
        as by a window rule of the user's for nested sessions. What the user was working in keeps the keyboard."""
        name = self._load(f"const pid={pid},name={json.dumps(self.monitor)},before=workspace.activeWindow;" + """
            const put=w=>{if(w.pid!==pid||!w.normalWindow)return;
              workspace.sendClientToScreen(w,workspace.screens.find(s=>s.name===name));
              w.minimized=false;w.fullScreen=true;w.onAllDesktops=true;w.keepAbove=true;
              w.skipSwitcher=true;w.skipTaskbar=true;w.skipPager=true;
              if(before&&before!==w&&workspace.activeWindow===w)workspace.activeWindow=before};
            workspace.windowList().forEach(put); workspace.windowAdded.connect(put);
            const began=Date.now();
            workspace.windowActivated.connect(w=>{if(w&&w.pid===pid&&before&&before!==w&&Date.now()-began<4000)workspace.activeWindow=before});""", self.bus)
        threading.Timer(35, self._unload, (name, self.bus)).start()

    def _visible(self, pid, seconds=5):
        """The user must see its desktop, or they could not answer what it asks there. No answer from KWin is no proof against it."""
        end = time.monotonic() + seconds
        while True:
            seen = self._kwin(f"const pid={pid},name={json.dumps(self.monitor)};" + """
                const w=workspace.windowList().find(w=>w.pid===pid&&w.normalWindow);
                reply(!w?"it did not open":w.minimized?"it is minimized, perhaps by a window rule in System Settings":
                      w.output.name!==name?"it opened on another monitor":"");""", bus=self.bus)
            if not seen:
                return
            if time.monotonic() > end:
                raise RuntimeError(f"Peregrine's own desktop cannot be seen on {self.called}: {seen}")
            time.sleep(0.1)

    def _empty(self, seconds=6):
        """Ask every window on its own desktop to close. Returns the titles of those that did not. An answer that does
        not come counts as a window: nothing unsaved may be lost."""
        end = time.monotonic() + seconds
        self._kwin("workspace.windowList().filter(w=>w.normalWindow).forEach(w=>w.closeWindow());reply('')")
        while True:
            found = self._kwin("reply(JSON.stringify(workspace.windowList().filter(w=>w.normalWindow||w.dialog).map(w=>w.caption)))")
            left = ["a window"] if found is None else json.loads(found)
            if not left or time.monotonic() > end:
                return left
            time.sleep(0.2)

    def monitors(self):
        return [(self.monitor, *self.origin, *self.size)] if self.monitor else []

    def shown(self):
        place = self.place()
        if not (self.monitor and self.monitor_geometry):
            return place
        dx, dy = self.monitor_geometry[1] - self.origin[0], self.monitor_geometry[2] - self.origin[1]
        return {**place, "origin": (place["origin"][0] + dx, place["origin"][1] + dy), "stream": (self.monitor_geometry[1:3], self.monitor_geometry[3:])}

    # ---- portal session: one approval covers the screen, mouse and keyboard ----
    def _request(self, iface, method, sig, args, options, timeout=300):
        token = "w" + secrets.token_hex(6)
        path = f"{PATH}/request/{self.at.get_unique_name()[1:].replace('.', '_')}/{token}"
        done, box, bus = threading.Event(), [], self.at
        sub = bus.signal_subscribe(PORTAL, "org.freedesktop.portal.Request", "Response", path, None, 0,
                                        lambda *a: (box.append(a[5].unpack()), done.set()))
        try:
            self._call(PORTAL, PATH, f"org.freedesktop.portal.{iface}", method,
                       V(sig, (*args, {**options, "handle_token": V("s", token)})), timeout=30000 if self.monitor else 5000)
            if method == "Start" and self.monitor and not done.wait(4):
                self._show_own(self.own.pids["kwin"])       # in case it was minimized or covered since
                self._kwin("""workspace.windowList().filter(w=>String(w.resourceClass).includes(".portal.")).forEach(w=>{
                    w.minimized=false;w.keepAbove=true;workspace.activeWindow=w});reply('')""")
                self.handlers.get("notice", print)(f"Please move your mouse to {self.called} and approve the request there, "
                                                   "so that I can use my own desktop. KDE normally asks this only once")
            if not done.wait(timeout):
                self._end(bus, path, "Request")     # its window goes too: a late yes would share the screen unasked
                raise RuntimeError("the permission window was not answered")
        finally:
            bus.signal_unsubscribe(sub)
        code, result = box[0]
        if code:
            raise RuntimeError(f"KDE did not allow {method}: " + ("you cancelled it" if code == 1 else f"it failed (code {code})"))
        return result

    def _end(self, bus, path, what):
        """Close a "Session" or "Request" of the portal's, if it is still there."""
        try:
            self._call(PORTAL, path, f"org.freedesktop.portal.{what}", "Close", bus=bus)
        except GLib.Error:
            pass

    def connect(self):
        """See the contract. When it wakes, its listening and the request both come here at once: one of them asks, and
        the other waits and shares what came of it, the session or the refusal. Until 0.17.1 each asked for a session of
        its own, and the one not used stayed open."""
        tries = self.tries
        with self.connect_lock:
            if self.tries != tries and self.refused:
                raise RuntimeError(self.refused)
            try:
                self.refused = ""
                self._connect()
            except Exception as e:
                self.refused = str(e) or repr(e)
                raise
            finally:
                self.tries += 1

    def _connect(self):
        if self.session:
            if not self.monitor or self.own and self.own.alive():
                return
            self._unshare()                 # its own desktop has ended: a new one
        if self.monitor and not (self.own and self.own.alive() and self.far and not self.far.is_closed()):
            with self.move_lock:
                self.far = None
                self._own_up()
        # The session's path is known beforehand, so that it can be closed even if the answer to CreateSession is lost.
        bus, token = self.at, "w" + secrets.token_hex(6)
        s = f"{PATH}/session/{bus.get_unique_name()[1:].replace('.', '_')}/{token}"
        try:
            self._share(s, token)
        except Exception:
            self._unshare()
            self._end(bus, s, "Session")
            raise

    def _share(self, s, token):
        """Open the session s, and the screen's pipeline on it."""
        token_file = TOKEN_FILE + ("-own" if self.monitor else "")
        self._request("RemoteDesktop", "CreateSession", "(a{sv})", (), {"session_handle_token": V("s", token)})
        options = {"types": V("u", 3), "persist_mode": V("u", 2)}
        if os.path.exists(token_file):
            options["restore_token"] = V("s", open(token_file).read())
        self._request("RemoteDesktop", "SelectDevices", "(oa{sv})", (s,), options)
        self._request("ScreenCast", "SelectSources", "(oa{sv})", (s,), {
            "types": V("u", 1), "multiple": V("b", False), "cursor_mode": V("u", 2)})
        r = self._request("RemoteDesktop", "Start", "(osa{sv})", (s, ""), {})
        if r.get("devices", 0) & 3 != 3 or not r.get("streams"):
            raise RuntimeError("Peregrine needs the screen, mouse and keyboard; not all were allowed")
        if r.get("restore_token"):
            os.makedirs(os.path.dirname(token_file), exist_ok=True)
            with open(os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                f.write(r["restore_token"])
        self.node, props = r["streams"][0]
        self.size, self.origin = props["size"], props.get("position", (0, 0))
        self.rect, self.frame_size = (*self.origin, *self.size), sight.fit(*self.size, sight.OTHER[0])
        out, fds = self.at.call_with_unix_fd_list_sync(
            PORTAL, PATH, "org.freedesktop.portal.ScreenCast", "OpenPipeWireRemote",
            V("(oa{sv})", (s, {})), None, 0, 5000, None, None)
        self.fd = fds.get(out.unpack()[0])
        self.source = f"pipewiresrc fd={self.fd} path={self.node}"
        self._play(self.source)
        self.session = s
        if not self._arrives(5):
            self.paster.finish()
            raise RuntimeError("no picture arrived from the screen")

    # ---- the screen's frames ----
    # The screen's stream lends Peregrine three buffers, and sends no frame while it has none free. Until 0.7.2 the
    # newest frame was kept in its buffer, and a recording kept one more: with two of three held, the stream stopped,
    # and as a held buffer was let go only for a newer frame, it stopped for good (seen on 2026-12-23, and made to
    # happen by keeping two frames). Now every frame kept is copied out at once, and the buffer goes back; the newest
    # frame not yet copied waits in its buffer for at most a second.
    def _frames(self):
        self.preparing = threading.Lock()
        self.raw = None                     # the newest frame kept: a Frame, a copy in Peregrine's own memory
        self.heard = 0.0                    # when the screen last sent a frame, kept or not
        self.pending, self.kept_at, self.wanted_at = None, 0.0, 0.0     # a frame not yet copied, in the stream's buffer
        self.frame_lock, self.again_lock = threading.Condition(), threading.Lock()
        self.blind = ""                     # why the screen cannot be seen, after trying again; "" when it can

    def _play(self, source):
        """Like OBS: the screen's frames as they come. Nothing is converted or encoded until a picture is wanted."""
        Gst.init(None)
        self.pipe = Gst.parse_launch(
            f"{source} ! videoconvert ! video/x-raw,format=BGRx ! "
            "appsink name=sink emit-signals=true max-buffers=1 drop=true sync=false enable-last-sample=false")
        self.sink = self.pipe.get_by_name("sink")
        self.sink.connect("new-sample", self._frame)
        _, first = self.pipe.iterate_sources().next()      # the screen itself
        first.get_static_pad("src").add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, self._format)
        self.formats = 0
        with self.frame_lock:
            self.raw = self.pending = None
            self.heard = 0.0
        if not getattr(self, "keeper", None) or not self.keeper.is_alive():
            self.keeper = threading.Thread(target=self._keep, daemon=True, name="frame keeper")
            self.keeper.start()
        self.pipe.set_state(Gst.State.PLAYING)

    def _arrives(self, seconds):
        """Whether a frame comes within seconds."""
        end = time.monotonic() + seconds
        with self.frame_lock:
            while self.raw is None and self.pending is None:
                if not self.frame_lock.wait(max(0, end - time.monotonic())) and time.monotonic() >= end:
                    return False
        return True

    def _format(self, pad, info):
        """Say in the log each time the screen's stream sets up its format, as that is when it went wrong before."""
        event = info.get_event()
        if event.type == Gst.EventType.CAPS:
            self.formats += 1
            caps = event.parse_caps().get_structure(0)
            print(f"screen stream {'set up' if self.formats == 1 else 'set up again'}: "
                  f"{caps.get_value('width')}x{caps.get_value('height')}", flush=True)
        return Gst.PadProbeReturn.OK

    def _frame(self, sink):
        """Each frame from the screen: copied and kept if it is time for one, else left waiting (and the one waiting
        before it let go). Timed by this computer's clock, never by the stream's."""
        sample = sink.emit("pull-sample")
        now = time.monotonic()
        with self.frame_lock:
            self.heard = self.frame_at = now
            if now - self.kept_at >= self._every(now):
                self.pending = None
                self._take(sample, now)
            else:
                self.pending = sample
            self.frame_lock.notify_all()
        return Gst.FlowReturn.OK

    def _every(self, now):
        return 1 / (FPS if now - self.wanted_at < WANTED else IDLE)

    def _take(self, sample, now):
        """Keep a copy of the frame (frame_lock held). Its buffer goes back when sample is let go."""
        self.raw, self.kept_at = Frame(sample), now

    def _keep(self):
        """Copy a frame that waits, once it is due, so that its buffer goes back within a second at most."""
        while True:
            with self.frame_lock:
                if self.pending is None:
                    self.frame_lock.wait(1)
                    continue
                now = time.monotonic()
                due = self.kept_at + self._every(now)
                if now < due:
                    self.frame_lock.wait(due - now)
                    continue
                sample, self.pending = self.pending, None
                self._take(sample, now)

    def newest(self, check=True):
        """The newest frame, copied now if one waits. With check, a screen silent for STALE seconds is first asked
        again; if it still sends nothing, the capture is reopened. None when the screen cannot be seen."""
        now = time.monotonic()
        with self.frame_lock:
            self.wanted_at = now
            if self.pending is not None:
                sample, self.pending = self.pending, None
                self._take(sample, now)
            if not check or (self.raw is not None and now - self.heard < STALE):
                return self.raw
        return self._again()

    def _again(self):
        """Ask the screen again: the pipeline anew (a tenth of a second), then the whole screen share. Says in the log
        what it did, and sets blind if neither brought a frame."""
        with self.again_lock:
            if self.raw is not None and time.monotonic() - self.heard < STALE:
                return self.newest(check=False)         # another thread just did it
            return self._reopen()

    def _reopen(self):
        silent = f"{time.monotonic() - self.heard:.0f} s" if self.heard else "ever"
        if self.sink:
            self.pipe.set_state(Gst.State.NULL)
        self._play(self.source)
        if self._arrives(1.5):
            self.blind = ""
            return self.newest(check=False)
        print(f"no frame from the screen for {silent}, even with the stream opened again: sharing the screen anew", flush=True)
        try:
            with self.connect_lock:         # not in the middle of another part's connecting
                self._unshare()
                self.connect()
            self.blind = ""
            print("the screen is seen again", flush=True)
            return self.newest(check=False)
        except Exception as e:
            self.blind = f"no picture comes from the screen, even after opening the screen share again ({e})"
            print(f"cannot see the screen: {self.blind}", flush=True)
            return None

    @property
    def jpeg(self):
        return self._snapshot()[0]

    def prefetch(self):
        """Prepare one local view while the user or planner is still busy. Never reopen a share."""
        if not getattr(self, "source", None) or not self.preparing.acquire(False):
            return
        def prepare():
            try:
                # Allow the compositor to present the effect of a just-issued action.
                time.sleep(0.04)
                self._snapshot(check=False)
            except Exception:
                pass  # capture/recovery belongs to the foreground request
            finally:
                self.preparing.release()
        threading.Thread(target=prepare, daemon=True).start()

    def _snapshot(self, check=True):
        """Reuse encoded pixels across identical frames. Always return the current frame for safety checks."""
        if not getattr(self, "source", None):
            return None, None
        sample = self.newest(check=check)
        if sample is None:
            return None, None
        with self.made_lock:
            rect, size = self.rect, self.frame_size
            view = (rect, size, self.origin, self.size)
            if self.made and self.made[1] == view:
                old, _, picture = self.made
                if old is sample or ((old.width, old.height, old.stride, old.offset) ==
                                     (sample.width, sample.height, sample.stride, sample.offset)
                                     and old.data == sample.data):
                    self.made = sample, view, picture
                    return picture, sample
            picture = self._cut(sample, rect, size)
            if view != (self.rect, self.frame_size, self.origin, self.size):
                return None, None
            self.made = sample, view, picture
            return picture, sample

    def picture(self):
        where = self.still.seen()
        jpeg, sample = self._snapshot()
        return jpeg, (where, sample) if jpeg else None

    def matches(self, seen, what="all"):
        if not isinstance(what, str):
            (vx, vy, vw, vh), (fw, fh) = self.rect, self.frame_size
            what = vx + what[0] * vw / fw, vy + what[1] * vh / fh
        return self.still.matches(seen, what)

    def stroke_safe(self, seen, stroke, drawn):
        (x, y, w, h), (fw, fh) = self.rect, self.frame_size
        def points(row):
            return [(x + a*w/fw, y + b*h/fh) for a, b in zip(row[::2], row[1::2])]
        return self.still.stroke_safe(seen, points(stroke), map(points, drawn))

    def early(self, ms, cancelled):
        return self.still.early(min(ms, 3000) / 1000, cancelled)

    def _cut(self, frame, rect, size, quality=QUALITY):
        """A JPEG of rect (on the desktop) of a frame, at size. Only the rows that are needed are used: a frame of two
        monitors is 30 MB."""
        from PySide6 import QtCore, QtGui
        data, width, height, stride, start = frame.data, frame.width, frame.height, frame.stride, frame.offset
        kx, ky = width / self.size[0], height / self.size[1]          # the frame's pixels for each unit of the desktop
        x = max(0, min(width - 1, round((rect[0] - self.origin[0]) * kx)))
        y = max(0, min(height - 1, round((rect[1] - self.origin[1]) * ky)))
        w, h = max(1, min(width - x, round(rect[2] * kx))), max(1, min(height - y, round(rect[3] * ky)))
        step = max(1, h // (2 * size[1]))   # rows to skip: twice as many as the picture has are kept, then smoothed
        # Wrap the immutable frame for the duration of scaling/encoding. Qt needs
        # a full stride even after the last row, including on cropped views.
        offset, pitch = start + y * stride + x * 4, step * stride
        height = (h + step - 1) // step
        if pitch > 0 and offset % 4 == 0 and offset + height * pitch <= len(data):
            rows = memoryview(data)[offset:offset + height * pitch]
        else:
            rows = b"".join(data[start + r * stride + x * 4:start + r * stride + (x + w) * 4] for r in range(y, y + h, step))
            pitch = w * 4
        image = QtGui.QImage(rows, w, height, pitch, QtGui.QImage.Format_RGB32)
        if (image.width(), image.height()) != tuple(size):
            image = image.scaled(*size, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)
        out = QtCore.QBuffer()
        out.open(QtCore.QIODevice.WriteOnly)
        image.save(out, "JPG", quality)
        return out.data().data()

    def view(self, rect, frame):
        ox, oy, (sw, sh) = *self.origin, self.size
        if rect is None:
            rect = (ox, oy, sw, sh)
        x, y = max(ox, rect[0]), max(oy, rect[1])
        right, bottom = min(ox + sw, rect[0] + rect[2]), min(oy + sh, rect[1] + rect[3])
        if right - x < 8 or bottom - y < 8:
            raise ValueError(f"{tuple(rect)} is not a part of the screen")
        self.rect, self.frame_size = (x, y, right - x, bottom - y), tuple(frame)

    def _area(self, area):
        """An area (x, y, w, h) in screenshot pixels of the view, on the desktop."""
        if not area:
            return self.rect
        if isinstance(area, sight.Spot):
            return tuple(area)
        (x, y, w, h), (fw, fh), (vx, vy, vw, vh) = area, self.frame_size, self.rect
        x, y, right, bottom = max(0, x), max(0, y), min(fw, x + w), min(fh, y + h)
        if right - x < 8 or bottom - y < 8:
            raise ValueError(f"{area} is not a part of the screen")
        return vx + x * vw / fw, vy + y * vh / fh, (right - x) * vw / fw, (bottom - y) * vh / fh

    def spot(self, area):
        return sight.Spot(self._area(area))

    def glimpse(self, area):
        rect = self._area(area)
        size = sight.fit(rect[2], rect[3], GLIMPSE)
        frame = self.newest(check=time.monotonic() - self.heard > 10 * STALE)     # live mode looks for long: ask now and then
        return self._cut(frame, rect, size, 60) if frame else None

    def watch(self, seconds, area, cancelled):
        """Record the view, or the area (x, y, w, h) of it. Returns [(seconds, JPEG)], with None for a picture that
        is the same as the one before. It is only ever in memory."""
        rect = self._area(area)
        frame = self.newest()
        if frame is None:
            return []
        kx = frame.width / self.size[0]
        size = sight.fit(rect[2] * kx, rect[3] * kx, sight.CLIP_EDGE)
        clip, last = [], None
        time.sleep(0.15)                    # the sign that it is recording shows first
        start = time.monotonic()
        for t in sight.times(seconds):
            while time.monotonic() < start + t:
                if cancelled():
                    return []
                time.sleep(0.005)
            sample, at = self.newest(check=False), time.monotonic() - start
            if sample is last:              # nothing on the screen changed since
                clip.append((at, None))
                continue
            clip.append((at, self._cut(sample, rect, size, 80)))
            last = sample
        return clip

    def active(self):
        found = self._kwin("""const w=workspace.activeWindow;
            reply(w&&!w.desktopWindow?JSON.stringify([w.caption,w.frameGeometry.x,w.frameGeometry.y,
                                                       w.frameGeometry.width,w.frameGeometry.height]):"");""")
        if not found:
            return None
        title, *rect = json.loads(found)
        return (title, *rect)

    def place(self):
        """Where the screenshots come from: the view's position and size on the desktop, the screenshots' size, and the
        whole of what is shared."""
        x, y, w, h = self.rect
        return {"origin": (x, y), "size": (w, h), "frame": tuple(self.frame_size),
                "stream": (tuple(self.origin), tuple(self.size))}

    def settle(self, cancelled, start=0.12, still=0.12, most=1.0):
        """Wait until the window in use stops changing, but never long."""
        self.still.settle(cancelled, start, still, most)

    def front(self):
        """The window in use, with its menus, for Watcher: its id, title and place, and what does not count there (covers):
        Peregrine's own signs (own) and the pointer."""
        js = """const w=workspace.activeWindow, box=g=>[g.x,g.y,g.width,g.height], at=workspace.cursorPos, menus=[];
            const own=[];
            const seen=workspace.stackingOrder.filter(o=>!o.minimized&&o!==w);
            for(const o of seen){if(/peregrine/i.test(o.resourceClass))own.push(box(o.frameGeometry));
              else if(o.popupWindow&&!o.tooltip)menus.push(box(o.frameGeometry))}
            reply(JSON.stringify([w&&!w.desktopWindow?[String(w.internalId),w.caption,box(w.frameGeometry)]:null,menus,own,[at.x,at.y]]));"""
        try:
            found = self._kwin(js, 0.3)
        except GLib.Error:                  # KWin starts anew, or its own desktop has ended
            found = None
        if not found:
            return None
        window, menus, own, (x, y) = json.loads(found)
        covers = [[x - 32, y - 64, 144, 160], *own]         # the pointer: KWin lets an icon bounce there while an app starts
        pointer = x, y
        if window:
            boxes = [window[2], *menus]
            x, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
            rect = x, y, max(b[0] + b[2] for b in boxes) - x, max(b[1] + b[3] for b in boxes) - y
        else:
            window, rect = ("", ""), (*self.origin, *self.size)
        return {"id": window[0], "title": window[1], "rect": rect, "covers": covers, "own": own, "pointer": pointer}

    def close(self):
        self.paster.finish()
        self._unshare()

    def _unshare(self):
        """End the screen share: its pipeline and its portal session."""
        if self.sink:
            self.pipe.set_state(Gst.State.NULL)
            self.sink = None
            with self.frame_lock:
                self.raw = self.pending = None
        if self.session:
            session, self.session = self.session, None
            self._end(self.at, session, "Session")

    # ---- input ----
    def _notify(self, what, sig, *args):
        if what == "PointerMotionAbsolute":
            node, x, y = args
            parameters = V.new_tuple(*motion_prefix(self.session, node), V.new_double(x), V.new_double(y))
        else:
            parameters = V(f"(oa{{sv}}{sig})", (self.session, {}, *args))
        self._call(PORTAL, PATH, "org.freedesktop.portal.RemoteDesktop", "Notify" + what, parameters)

    def _move(self, x, y):
        (vx, vy, vw, vh), (fw, fh) = self.rect, self.frame_size
        if not (0 <= x < fw and 0 <= y < fh):
            raise ValueError(f"{x} {y} is outside the screenshot")
        dx, dy = vx + x * vw / fw, vy + y * vh / fh             # on the desktop
        self.expected, self.moved_at = (dx, dy), time.monotonic()
        self._notify("PointerMotionAbsolute", "udd", self.node, dx - self.origin[0], dy - self.origin[1])

    def _button(self, code, down):
        self._notify("PointerButton", "iu", code, int(down))

    def _key(self, code, down):
        self._notify("KeyboardKeycode", "iu", code, int(down))

    def _chord(self, codes):
        pressed = []
        try:
            for c in codes:
                self._key(c, True)
                pressed.append(c)
        finally:
            for c in reversed(pressed):
                self._key(c, False)

    def run(self, verb, args, cancelled):
        if verb not in ("wait", "move"):
            self.still.mark(pointer=verb in ("click", "drag"))
        if verb == "press":
            names = actions.chord(args[0])
            if {"ctrl", "v"} <= set(names) or {"shift", "insert"} <= set(names):
                self.paster.finish()        # a paste the user asked for: of their own text, not of ours
            self._chord(keys.codes(names))
        elif verb == "type":
            self._type(args[0], cancelled)
        elif verb == "open":
            self.open(args[0])
        elif verb == "wait":
            self.still.wait(min(args[0], 3000) / 1000, cancelled)
        elif verb == "wheel":
            self._notify("PointerAxisDiscrete", "ui", 0, args[0])
        elif verb == "scroll":
            self._move(*args[:2])
            self._notify("PointerAxisDiscrete", "ui", 0, max(-30, min(30, args[2])))
        elif verb == "move":
            self._move(*args)
        elif verb == "click":
            self._move(*args[:2])
            button = BUTTONS[next((a for a in args[2:] if a in BUTTONS), "left")]
            for _ in range(next((int(a[1]) for a in args[2:] if a[0] == "x"), 1)):
                self._button(button, True)
                self._button(button, False)
        elif verb == "drag":
            points = list(zip(args[::2], args[1::2]))
            fw, fh = self.frame_size
            for x, y in points:             # reject the entire stroke before pressing
                if not (0 <= x < fw and 0 <= y < fh):
                    raise ValueError(f"{x} {y} is outside the screenshot")
            if cancelled():
                return
            self._move(*points[0])
            self._button(BUTTONS["left"], True)
            try:
                for (x, y), (end_x, end_y) in zip(points, points[1:]):
                    dx, dy = end_x - x, end_y - y
                    # Cross the toolkit drag threshold progressively, even for
                    # a short stroke. Keep a little time at each corner.
                    steps = min(12, max(4, 1 + max(abs(dx), abs(dy)) // 40))
                    for i in range(1, steps + 1):
                        if cancelled():
                            return
                        self._move(x + dx * i / steps, y + dy * i / steps)
                        time.sleep(0.003)
            finally:
                self._button(BUTTONS["left"], False)

    def _type(self, text, cancelled):
        strokes = keys.keystrokes(text)
        if strokes is None:                 # accents, emoji: paste through Klipper
            self.paster.paste(text, lambda: self._chord([29, 47]))
            time.sleep(0.15)
            return
        for code, shift in strokes:
            if cancelled():
                return
            self._chord([42, code] if shift else [code])

    # ---- apps and windows ----
    def find_app(self, name):
        want, loose = actions.plain(name), None
        for app in Gio.AppInfo.get_all():
            if not app.should_show():
                continue
            names = {actions.plain(n) for n in (app.get_name(), app.get_display_name(),
                                                (app.get_id() or "").removesuffix(".desktop").split(".")[-1]) if n}
            if want in names:
                return app
            if len(want) > 3 and any(want in n.split() for n in names):
                loose = loose or app
        return loose

    def open(self, name):
        app = self.find_app(name)
        if app is None:
            raise ValueError(f"no app called {name}")
        ids = {app.get_id().removesuffix(".desktop").lower(), os.path.basename(app.get_executable() or "").lower(),
               (app.get_startup_wm_class() or "").lower()} - {""}
        match = f"const ids={json.dumps(sorted(ids))}; const hit=w=>w.normalWindow&&" \
                "(ids.includes(String(w.desktopFileName).toLowerCase())||ids.includes(String(w.resourceClass).toLowerCase()));"
        found = self._kwin(match + "const w=workspace.stackingOrder.filter(hit).pop();"
                           "if(w){w.minimized=false;workspace.activeWindow=w} reply(w?'yes':'no');")
        self.still.opened = "there" if found == "yes" else "new"
        if found != "yes":
            # Focus the new window even if KWin would hold it back.
            name_ = self._load(match + "workspace.windowAdded.connect(w=>{if(hit(w))workspace.activeWindow=w});")
            threading.Timer(15, self._unload, (name_, self.at)).start()
            if self.monitor:                # in its environment; "gio launch" asks its bus, not the user's, for the app
                self.own.launch(["gio", "launch", self._entry(app)])
            else:
                app.launch([], None)

    def _entry(self, app):
        """The menu entry for an app on its own desktop: browsers and snaps have changed ones there."""
        changed = os.path.join(self.own.home, "data", "applications", app.get_id())
        return changed if os.path.exists(changed) else app.get_filename()

    def window(self, name):
        """The window best matching the name (its title or app), on top first, as (title, x, y, w, h) in desktop
        pixels, or None."""
        want = actions.plain(name)
        found = self._kwin(f"const want={json.dumps(want)};" + r"""
            const clean=s=>String(s||"").toLowerCase().replace(/[^\w\s']/g,"");
            const ws=workspace.stackingOrder.filter(w=>w.normalWindow&&!w.minimized&&!w.skipTaskbar);
            const score=w=>{const t=clean(w.caption),c=clean(w.resourceClass)+" "+clean(w.desktopFileName);
              return (c.split(/\s+/).includes(want)?3:0)+(t.includes(want)?2:0)+(c.includes(want)?1:0)};
            let best=null,top=0; for(const w of ws){const n=score(w); if(n>0&&n>=top){best=w;top=n}}
            reply(best?JSON.stringify([best.caption,best.frameGeometry.x,best.frameGeometry.y,
                                       best.frameGeometry.width,best.frameGeometry.height]):"");""")
        if not found:
            return None
        title, *rect = json.loads(found)
        short = title.rsplit(" — ", 1)[-1].rsplit(" - ", 1)[-1].strip() or name     # "page — Mozilla Firefox": the app
        return (short, *rect)

    # KWin numbers a script by how many are loaded, so once an earlier one is unloaded, a new one can get the number of
    # one that still runs, and is then never run itself. Until 0.13.0 a question to KWin got no answer then, for a second.
    # Now a script that would share a number is loaded once more, which gives it the next number.
    script_lock, scripts = threading.RLock(), {}        # scripts: {name: number} of ours that are loaded

    def _load(self, js, bus=None):
        bus, spare = bus or self.at, []
        load = lambda name: self._call("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "loadScript",
                                       V("(ss)", (f.name, name)), bus=bus)[0]
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(js)
        try:
            with self.script_lock:
                while True:
                    name = "peregrine-" + secrets.token_hex(4)
                    n = load(name)
                    if (id(bus), n) not in self.scripts.values() or len(spare) > 20:
                        break
                    spare.append(name)
                self.scripts[name] = id(bus), n
                self._call("org.kde.KWin", f"/Scripting/Script{n}", "org.kde.kwin.Script", "run", bus=bus)
                for other in spare:
                    self._unload(other, bus)
        finally:
            os.unlink(f.name)
        return name

    def _unload(self, name, bus=None):
        bus = bus or self.at
        with self.script_lock:              # one loaded meanwhile could get its number, and would go with it
            self.scripts.pop(name, None)
            try:
                self._call("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "unloadScript", V("(s)", (name,)), bus=bus)
            except GLib.Error:
                if bus is self.bus:
                    raise                   # else its own desktop has ended, and the script with it

    def _kwin(self, js, timeout=1.0, bus=None):
        """Run a KWin script and return what it passes to reply(). bus: the user's KWin, instead of the one worked on."""
        key = secrets.token_hex(4)
        self.replies[key] = [threading.Event(), None]
        name = self._load(f"const reply=v=>callDBus('{BUS}','{OBJ}','{BUS}','Reply','{key}',String(v));" + js, bus)
        self.replies[key][0].wait(timeout)
        self._unload(name, bus)
        return self.replies.pop(key)[1]

    # ---- speaking up unasked ----
    def engaged(self, own):
        """Do Not Disturb is on, or another app uses a microphone, as in a call. own: the process that listens for us."""
        try:
            if self._call(*NOTES, "org.freedesktop.DBus.Properties", "Get", V("(ss)", (NOTES[0], "Inhibited")))[0]:
                return True
        except GLib.Error:
            pass                            # not KDE's
        return self.recording(own)

    def recording(self, own):
        try:
            get = lambda what: json.loads(subprocess.check_output(["pactl", "-f", "json", "list", what], timeout=5))
            mics = {s["index"] for s in get("sources") if not s.get("monitor_source")}
            return any(s["source"] in mics and not s.get("corked") and
                       not s.get("properties", {}).get("node.name", "").startswith(CLEAN) and       # our echo canceller
                       (not own or parent(s.get("properties", {}).get("application.process.id")) != own) for s in get("source-outputs"))
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return False

    def video(self):
        """From what browsers and players tell the desktop's media controls (MPRIS), on the user's desktop and on its own. They do not say
        whether it is a video, so what has an album, and programs that are for sound only, count as music."""
        return any(self._plays_video(bus) for bus in (self.bus, self.far) if bus)

    def _plays_video(self, bus):
        ask = lambda name, iface, what: self._call(name, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties", "Get",
                                                   V("(ss)", (iface, what)), timeout=300, bus=bus)[0]
        try:
            found = self._call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames", timeout=300, bus=bus)[0]
        except GLib.Error:
            return False                    # its own desktop has ended
        for name in found:
            if not name.startswith(MPRIS) or name.startswith(MPRIS + "kdeconnect"):         # what plays on the phone
                continue
            try:
                if ask(name, MPRIS[:-1] + ".Player", "PlaybackStatus") == "Playing" and \
                        not ask(name, MPRIS[:-1] + ".Player", "Metadata").get("xesam:album") and not self._sound_only(ask, name):
                    return True
            except GLib.Error:
                continue                    # it has just ended, or does not answer
        return False

    @staticmethod
    def _sound_only(ask, name):
        """Whether the menu lists that player as one for sound, and not for video."""
        try:
            entry = ask(name, MPRIS[:-1], "DesktopEntry") + ".desktop"
        except GLib.Error:                  # it does not say
            return False
        kinds = categories(entry)
        return bool(kinds & {"Audio", "Music"}) and "Video" not in kinds

    def notify(self, text):
        self._call(*NOTES, NOTES[0], "Notify", V("(susssasa{sv}i)", (
            "Peregrine", 0, "peregrine", "Peregrine", GLib.markup_escape_text(text), [], {"desktop-entry": V("s", "peregrine")}, 0)))

    # ---- staying awake for scheduled tasks ----
    def hold(self, what, why):
        """Keep the computer from sleeping ("sleep") or the screen from locking ("lock") for this reason; none lets go.
        KDE lets go by itself when Peregrine ends."""
        dest, path, iface = HOLDS[what]
        with self.hold_lock:
            cookie, now = self.holds.get(what, (None, ""))
            if now == why:
                return
            try:
                if cookie is not None:
                    self._call(dest, path, iface, "UnInhibit", V("(u)", (cookie,)))
                self.holds.pop(what, None)
                if why:
                    self.holds[what] = self._call(dest, path, iface, "Inhibit", V("(ss)", ("Peregrine", why)))[0], why
                print(f"{what}: " + (f"held off, {why}" if why else "allowed"), flush=True)
            except GLib.Error as e:
                print(f"could not {'hold off' if why else 'allow'} {what}: {e.message}", flush=True)

    def locked(self):
        try:
            return self._call(*HOLDS["lock"], "GetActive")[0]
        except GLib.Error:
            return False

    # ---- the user's own mouse takes over ----
    def watch_pointer(self, on):
        if on and not self.watching:
            self.expected = None
            self.watching = self._load(
                "let last=0;workspace.cursorPosChanged.connect(()=>{const n=Date.now();if(n-last<40)return;last=n;"
                f"const p=workspace.cursorPos;callDBus('{BUS}','{OBJ}','{BUS}','Pointer',p.x+','+p.y)}});")
        elif not on and self.watching:
            name, self.watching = self.watching, None
            self._unload(name)

    def follow_pointer(self, on_move):
        """X11 programs learn of the pointer only while it is over their own windows, so KWin tells."""
        with self.follow_lock:
            self.on_move = on_move
            if on_move and not self.following:
                self.following = self._load(
                    f"const tell=()=>{{const p=workspace.cursorPos;callDBus('{BUS}','{OBJ}','{BUS}','Moved',"
                    "p.x+','+p.y+','+workspace.virtualScreenSize.width)};const t=new QTimer();t.singleShot=true;t.interval=16;"
                    "t.timeout.connect(tell);workspace.cursorPosChanged.connect(()=>{if(!t.active)t.start()});tell();", self.bus)
            elif not on_move and self.following:
                name, self.following = self.following, None
                self._unload(name, self.bus)

    def _pointer(self, x, y):
        if not self.watching:
            return
        if self.expected is None:
            self.expected = (x, y)
        elif time.monotonic() - self.moved_at > 0.25 and \
                abs(x - self.expected[0]) + abs(y - self.expected[1]) > 60:
            self.handlers["takeover"]()


def register_shortcut(desktop, label, on_press):
    """A global shortcut (Meta+Space) through KDE's own service; change it in System Settings."""
    bus, keys = desktop.bus, META_SPACE
    action = ["peregrine", "toggle", "Peregrine", label]
    args = ("org.kde.kglobalaccel", "/kglobalaccel", "org.kde.KGlobalAccel")
    call = lambda m, v: bus.call_sync(*args, m, v, None, 0, 5000, None).unpack()
    call("doRegister", V("(as)", (action,)))
    call("setShortcut", V("(asaiu)", (action, [keys], 2)))      # 2: active; keeps a key the user changed
    path = call("getComponent", V("(s)", ("peregrine",)))[0]
    bus.signal_subscribe("org.kde.kglobalaccel", "org.kde.kglobalaccel.Component", "globalShortcutPressed", path,
                         None, 0, lambda *a: on_press())


class Link:
    """The peregrine command's side of the D-Bus service that Desktop offers."""
    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)

    def running(self):
        return self.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner",
                                  V("(s)", (BUS,)), None, 0, 3000, None).unpack()[0]

    def send(self, method, *args):
        self.bus.call_sync(BUS, OBJ, BUS, method, V("(s)", args) if args else None, None,
                           Gio.DBusCallFlags.NO_AUTO_START, 5000, None)

    def follow(self, on_status, on_gone, begin):
        loop = GLib.MainLoop()
        self.bus.signal_subscribe(BUS, BUS, "Status", OBJ, None, 0,
                                  lambda *a: loop.quit() if on_status(*a[5].unpack()) else None)
        self.watch_name = Gio.bus_watch_name_on_connection(self.bus, BUS, 0, None, lambda *_: (on_gone(), loop.quit()))
        begin()
        loop.run()


def background(command, log):
    return command, {}


def start():
    """GLib's loop, which D-Bus and GStreamer need, in a thread of its own beside Qt's."""
    threading.Thread(target=GLib.MainLoop().run, daemon=True).start()


def application():
    os.environ["QT_NO_GLIB"] = "1"          # GLib runs in its own thread: see start()
    from PySide6 import QtWidgets
    # X11 (XWayland) lets the pill sit on top without ever taking the focus.
    app = QtWidgets.QApplication(["peregrine", "-platform", "xcb"])
    del os.environ["QT_NO_GLIB"]            # apps we launch must not inherit it
    app.setApplicationName("peregrine")
    app.setApplicationDisplayName("Peregrine")
    app.setDesktopFileName("peregrine")
    return app


def prepare_window(widget, kind):
    pass                                    # Qt's flags are enough on X11


def to_front(widget):
    pass
