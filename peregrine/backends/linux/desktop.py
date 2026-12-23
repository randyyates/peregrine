"""Screen frames and input through the desktop portal, windows through KWin, the peregrine command over D-Bus."""
import json, os, secrets, subprocess, tempfile, threading, time
import gi
gi.require_version("Gst", "1.0")
gi.require_version("GstVideo", "1.0")
from gi.repository import Gio, GLib, Gst, GstVideo
from ... import actions
from . import keys, system
from .clipboard import Paster

PORTAL, PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
TOKEN_FILE = os.path.expanduser("~/.local/state/peregrine/portal-token")
EDGE = 1536                                 # longest side of the frames Claude sees
CLIP, CLIP_EDGE = 12, 768                   # pictures in a recording, and their longest side: about 5000 tokens in all
BUS, OBJ = "io.github.peregrine.App", "/app"
KLIPPER = "org.kde.klipper", "/klipper", "org.kde.klipper.klipper"
NOTES = "org.freedesktop.Notifications", "/org/freedesktop/Notifications"
# What keeps the computer awake: idle sleep and hibernation, and the screen locking (and turning off).
HOLDS = {"sleep": ("org.freedesktop.PowerManagement", "/org/freedesktop/PowerManagement/Inhibit", "org.freedesktop.PowerManagement.Inhibit"),
         "lock": ("org.freedesktop.ScreenSaver", "/ScreenSaver", "org.freedesktop.ScreenSaver")}
SERVICE = f"""<node><interface name="{BUS}">
<method name="Ask"><arg type="s" direction="in"/></method>
<method name="Use"><arg type="s" direction="in"/></method><method name="Set"><arg type="s" direction="in"/></method><method name="Toggle"/><method name="Window"/><method name="ClearHistory"/><method name="Stop"/><method name="Quit"/>
<method name="Reply"><arg type="s" direction="in"/><arg type="s" direction="in"/></method>
<method name="Pointer"><arg type="s" direction="in"/></method>
<signal name="Status"><arg type="s"/><arg type="s"/></signal>
</interface></node>"""
BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112}
META_SPACE = 0x10000000 | 0x20
V = GLib.Variant
ERRORS = (GLib.Error,)


def _no_reconfigure(pad, info):
    return Gst.PadProbeReturn.DROP if info.get_event().type == Gst.EventType.RECONFIGURE else Gst.PadProbeReturn.OK


def parent(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return int(f.read().rpartition(")")[2].split()[1])
    except OSError:
        return None


class Desktop:
    shortcuts = system.SHORTCUTS

    def __init__(self, handlers):
        """handlers: {"Ask": fn(text), "Toggle": fn(), "Stop": fn(), "Quit": fn(), "takeover": fn()}"""
        self.bus, self.handlers = Gio.bus_get_sync(Gio.BusType.SESSION), handlers
        self.replies, self.session, self.node, self.watching = {}, None, None, None
        self.expected, self.moved_at, self.frame_at = None, 0.0, 0.0
        self.size = self.frame_size = (0, 0)
        self.origin, self.sink = (0, 0), None
        self.raw = None                     # while recording: the newest picture, at full size
        self.holds, self.hold_lock = {}, threading.Lock()      # what: (cookie, why)
        self.paster = Paster(lambda: self._call(*KLIPPER, "getClipboardContents")[0],
                             lambda text: self._call(*KLIPPER, "setClipboardContents", V("(s)", (text,))))
        info = Gio.DBusNodeInfo.new_for_xml(SERVICE).interfaces[0]
        self.bus.register_object(OBJ, info, self._method, None, None)
        got = self._call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "RequestName",
                         V("(su)", (BUS, 4)))[0]
        if got != 1:
            raise RuntimeError("Peregrine is already running")

    def _call(self, dest, path, iface, method, args=None, timeout=5000):
        return self.bus.call_sync(dest, path, iface, method, args, None, 0, timeout, None).unpack()

    def _method(self, _c, _s, _p, _i, name, params, invocation):
        args = params.unpack()
        invocation.return_value(None)
        if name == "Reply":
            if args[0] in self.replies:
                self.replies[args[0]][1] = args[1]
                self.replies[args[0]][0].set()
        elif name == "Pointer":
            self._pointer(*map(float, args[0].split(",")))
        else:
            self.handlers[name](*args)

    def status(self, state, text):
        self.bus.emit_signal(None, OBJ, BUS, "Status", V("(ss)", (state, text)))

    @property
    def connected(self):
        return bool(self.session)

    # ---- portal session: one approval covers the screen, mouse and keyboard ----
    def _request(self, iface, method, sig, args, options, timeout=300):
        token = "w" + secrets.token_hex(6)
        path = f"{PATH}/request/{self.bus.get_unique_name()[1:].replace('.', '_')}/{token}"
        done, box = threading.Event(), []
        sub = self.bus.signal_subscribe(PORTAL, "org.freedesktop.portal.Request", "Response", path, None, 0,
                                        lambda *a: (box.append(a[5].unpack()), done.set()))
        try:
            self._call(PORTAL, PATH, f"org.freedesktop.portal.{iface}", method,
                       V(sig, (*args, {**options, "handle_token": V("s", token)})))
            if not done.wait(timeout):
                raise RuntimeError("the permission window was not answered")
        finally:
            self.bus.signal_unsubscribe(sub)
        code, result = box[0]
        if code:
            raise RuntimeError(f"KDE did not allow {method}: " + ("you cancelled it" if code == 1 else f"it failed (code {code})"))
        return result

    def connect(self):
        if self.session:
            return
        s = self._request("RemoteDesktop", "CreateSession", "(a{sv})", (),
                          {"session_handle_token": V("s", "w" + secrets.token_hex(6))})["session_handle"]
        options = {"types": V("u", 3), "persist_mode": V("u", 2)}
        if os.path.exists(TOKEN_FILE):
            options["restore_token"] = V("s", open(TOKEN_FILE).read())
        self._request("RemoteDesktop", "SelectDevices", "(oa{sv})", (s,), options)
        self._request("ScreenCast", "SelectSources", "(oa{sv})", (s,), {
            "types": V("u", 1), "multiple": V("b", False), "cursor_mode": V("u", 2)})
        r = self._request("RemoteDesktop", "Start", "(osa{sv})", (s, ""), {})
        if r.get("devices", 0) & 3 != 3 or not r.get("streams"):
            raise RuntimeError("Peregrine needs the screen, mouse and keyboard; not all were allowed")
        if r.get("restore_token"):
            os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
            with open(os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                f.write(r["restore_token"])
        self.node, props = r["streams"][0]
        self.size, self.origin = props["size"], props.get("position", (0, 0))
        scale = min(1, EDGE / max(self.size))
        self.frame_size = tuple(round(n * scale) // 2 * 2 for n in self.size)
        out, fds = self.bus.call_with_unix_fd_list_sync(
            PORTAL, PATH, "org.freedesktop.portal.ScreenCast", "OpenPipeWireRemote",
            V("(oa{sv})", (s, {})), None, 0, 5000, None, None)
        self.fd = fds.get(out.unpack()[0])
        self._play(f"pipewiresrc fd={self.fd} path={self.node} do-timestamp=true")
        self.session = s
        end = time.monotonic() + 5
        while self.jpeg is None:
            if time.monotonic() > end:
                self.close()
                raise RuntimeError("no picture arrived from the screen")
            time.sleep(0.02)

    def _play(self, source):
        Gst.init(None)
        w, h = self.frame_size
        self.pipe = Gst.parse_launch(
            f"{source} ! tee name=t ! videorate drop-only=true max-rate=20 ! "
            f"videoconvert ! videoscale ! video/x-raw,width={w},height={h} ! videoconvert ! jpegenc quality=75 ! "
            "appsink name=sink emit-signals=true max-buffers=1 drop=true sync=false "
            "t. ! valve name=tap drop=true ! videoconvert ! video/x-raw,format=BGRx ! "     # open only while recording
            "appsink name=raw emit-signals=true max-buffers=1 drop=true sync=false async=false enable-last-sample=false")
        self.sink = self.pipe.get_by_name("sink")
        self.sink.connect("new-sample", self._frame)
        self.pipe.get_by_name("raw").connect("new-sample", self._full)
        # Opening or closing the tap asks the source to negotiate again, and pipewiresrc does that by leaving the
        # screen's stream and joining it anew, twice a recording. Sometimes it never streamed again: the pictures
        # stopped at the moment of a recording, or crept along a minute behind. The format never changes, so the
        # tap's request goes no further.
        self.pipe.get_by_name("tap").get_static_pad("sink").add_probe(Gst.PadProbeType.EVENT_UPSTREAM, _no_reconfigure)
        source = self.pipe.get_by_name("t").get_static_pad("sink").get_peer()
        source.add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, self._format)
        self.formats, self.jpeg = 0, None
        self.pipe.set_state(Gst.State.PLAYING)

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
        buf = sink.emit("pull-sample").get_buffer()
        self.jpeg = buf.extract_dup(0, buf.get_size())
        self.frame_at = time.monotonic()
        return Gst.FlowReturn.OK

    def _full(self, sink):
        sample = sink.emit("pull-sample")
        self.raw = None if self.pipe.get_by_name("tap").get_property("drop") else sample    # may come just too late
        return Gst.FlowReturn.OK

    def watch(self, seconds, area, cancelled):
        """Record the screen, or the area (x, y, w, h) of it. Returns [(seconds, JPEG)], with None for a picture that
        is the same as the one before. It is only ever in memory."""
        if area:
            (x, y, w, h), (fw, fh) = area, self.frame_size
            x, y, right, bottom = max(0, x), max(0, y), min(fw, x + w), min(fh, y + h)
            if right - x < 8 or bottom - y < 8:
                raise ValueError(f"{area} is not a part of the screen")
            area = x / fw, y / fh, (right - x) / fw, (bottom - y) / fh
        even = CLIP - 2
        times = [seconds * i / (even - 1) for i in range(even)]
        # Two more straight after the middle one. Evenly spaced pictures alone can hide flicker, or take it for movement.
        times = sorted(times + [times[even // 2] + 0.035, times[even // 2] + 0.07])
        tap, clip, last = self.pipe.get_by_name("tap"), [], None
        tap.set_property("drop", False)
        try:
            time.sleep(0.15)                # the sign that it is recording shows first
            start = time.monotonic()
            for t in times:
                while time.monotonic() < start + t:
                    if cancelled():
                        return []
                    time.sleep(0.005)
                at, jpeg = time.monotonic() - start, self._picture(area)
                clip.append((at, None if jpeg == last else jpeg))
                last = jpeg
            return clip
        finally:
            tap.set_property("drop", True)
            self.raw = None

    def _picture(self, area):
        from PySide6 import QtCore, QtGui
        sample = self.raw
        if sample:
            buf, caps = sample.get_buffer(), sample.get_caps().get_structure(0)
            w, h = caps.get_value("width"), caps.get_value("height")
            meta = GstVideo.buffer_get_video_meta(buf)
            data = buf.extract_dup(0, buf.get_size())       # the image does not copy it: keep it until the end
            image = QtGui.QImage(data, w, h, meta.stride[0] if meta else w * 4, QtGui.QImage.Format_RGB32)
        else:                               # nothing has changed on the screen since the start
            image = QtGui.QImage.fromData(self.jpeg)
        if area:
            w, h = image.width(), image.height()
            image = image.copy(*(round(a * n) for a, n in zip(area, (w, h, w, h))))
        if max(image.width(), image.height()) > CLIP_EDGE:
            image = image.scaled(CLIP_EDGE, CLIP_EDGE, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        out = QtCore.QBuffer()
        out.open(QtCore.QIODevice.WriteOnly)
        image.save(out, "JPG", 80)
        return out.data().data()

    def place(self):
        """Where the screenshots come from: the monitor's position and size on the desktop, and the screenshots' size."""
        return {"origin": tuple(self.origin), "size": tuple(self.size), "frame": tuple(self.frame_size)}

    def settle(self, cancelled, start=0.12, still=0.12, most=1.0):
        """Wait until the screen stops changing, but never long."""
        begin = time.monotonic()
        while not cancelled():
            now = time.monotonic()
            if now - begin >= most or (now - begin >= start and now - self.frame_at >= still):
                return
            time.sleep(0.01)

    def close(self):
        self.paster.finish()
        if self.sink:
            self.pipe.set_state(Gst.State.NULL)
            self.sink = None
        if self.session:
            try:
                self._call(PORTAL, self.session, "org.freedesktop.portal.Session", "Close")
            except GLib.Error:
                pass
            self.session = None

    # ---- input ----
    def _notify(self, what, sig, *args):
        self._call(PORTAL, PATH, "org.freedesktop.portal.RemoteDesktop", "Notify" + what,
                   V(f"(oa{{sv}}{sig})", (self.session, {}, *args)))

    def _move(self, x, y):
        fx, fy = x * self.size[0] / self.frame_size[0], y * self.size[1] / self.frame_size[1]
        if not (0 <= fx < self.size[0] and 0 <= fy < self.size[1]):
            raise ValueError(f"{x} {y} is outside the screen")
        self.expected, self.moved_at = (self.origin[0] + fx, self.origin[1] + fy), time.monotonic()
        self._notify("PointerMotionAbsolute", "udd", self.node, fx, fy)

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
            end = time.monotonic() + min(args[0], 3000) / 1000
            while time.monotonic() < end and not cancelled():
                time.sleep(0.02)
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
            x1, y1, x2, y2 = args
            self._move(x1, y1)
            self._button(BUTTONS["left"], True)
            try:
                for i in range(1, 9):       # toolkits ignore a drag that jumps
                    self._move(x1 + (x2 - x1) * i / 8, y1 + (y2 - y1) * i / 8)
                    time.sleep(0.012)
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
        if found != "yes":
            # Focus the new window even if KWin would hold it back.
            name_ = self._load(match + "workspace.windowAdded.connect(w=>{if(hit(w))workspace.activeWindow=w});")
            threading.Timer(15, self._unload, (name_,)).start()
            app.launch([], None)

    def window(self, name):
        """The window best matching the name (its title or app), on top first, as (title, x, y, w, h) in desktop
        pixels, or None."""
        want = actions.plain(name)
        found = self._kwin(f"const want={json.dumps(want)};" + """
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

    def _load(self, js):
        name = "peregrine-" + secrets.token_hex(4)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(js)
        try:
            n = self._call("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "loadScript",
                           V("(ss)", (f.name, name)))[0]
            self._call("org.kde.KWin", f"/Scripting/Script{n}", "org.kde.kwin.Script", "run")
        finally:
            os.unlink(f.name)
        return name

    def _unload(self, name):
        self._call("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "unloadScript", V("(s)", (name,)))

    def _kwin(self, js, timeout=1.0):
        """Run a KWin script and return what it passes to reply()."""
        key = secrets.token_hex(4)
        self.replies[key] = [threading.Event(), None]
        name = self._load(f"const reply=v=>callDBus('{BUS}','{OBJ}','{BUS}','Reply','{key}',String(v));" + js)
        self.replies[key][0].wait(timeout)
        self._unload(name)
        return self.replies.pop(key)[1]

    # ---- speaking up unasked ----
    def engaged(self, own):
        """Do Not Disturb is on, or another app uses a microphone, as in a call. own: the process that listens for us."""
        try:
            if self._call(*NOTES, "org.freedesktop.DBus.Properties", "Get", V("(ss)", (NOTES[0], "Inhibited")))[0]:
                return True
        except GLib.Error:
            pass                            # not KDE's
        try:
            get = lambda what: json.loads(subprocess.check_output(["pactl", "-f", "json", "list", what], timeout=5))
            mics = {s["index"] for s in get("sources") if not s.get("monitor_source")}
            return any(s["source"] in mics and not s.get("corked") and
                       (not own or parent(s.get("properties", {}).get("application.process.id")) != own) for s in get("source-outputs"))
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return False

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
