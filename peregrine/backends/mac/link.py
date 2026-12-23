"""The link between the peregrine command and the running Peregrine: a Unix socket that carries JSON lines.

{"call": "Ask", "args": ["open Safari"]}    answered by {"ok": true}, or {"error": "why not"}
{"follow": true}                            answered by {"ok": true}, then {"status": ["thinking", "…"]} for each status"""
import fcntl, json, os, socket, struct, threading, traceback
from ..contract import LINK_METHODS

PATH = os.path.expanduser("~/.local/state/peregrine/link.sock")
TEXT = LINK_METHODS[:3]                     # these take one text, the others nothing
PATIENCE = 5                                # seconds for the other side to say what it wants
MOST = 1 << 20                              # bytes in that
SLOW = 0.2                                  # seconds that a follower may keep us waiting before it is dropped


def line(message):
    return json.dumps(message).encode() + b"\n"


class Server:
    """The running Peregrine's end. Whoever holds the lock file is the one; it is let go even by a crash."""
    def __init__(self, handlers, path=None):
        path = path or PATH
        self.handlers, self.followers, self.lock = handlers, [], threading.Lock()
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        self.claim = os.open(path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self.claim, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self.claim)
            raise RuntimeError("Peregrine is already running") from None
        if os.path.exists(path):
            os.unlink(path)                 # left behind by a crash: nobody else has the lock
        self.path, self.socket = path, socket.socket(socket.AF_UNIX)
        old = os.umask(0o177)
        try:
            self.socket.bind(path)
        finally:
            os.umask(old)
        self.socket.listen(16)
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                s, _ = self.socket.accept()
            except OSError:
                return                      # closed
            threading.Thread(target=self._serve, args=(s,), daemon=True).start()

    def _serve(self, s):
        try:
            with s.makefile("rb") as f:
                s.settimeout(PATIENCE)
                try:
                    message = json.loads(f.readline(MOST))
                    follow = isinstance(message, dict) and message.get("follow") is True
                    name, args = (None, []) if follow else self._call(message)
                except (ValueError, KeyError, TypeError, TimeoutError) as e:
                    return s.sendall(line({"error": f"not understood: {e}"}))
                s.settimeout(None)
                if follow:
                    with self.lock:         # no status may come before the answer
                        # For sending only: it may well say nothing for minutes.
                        s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack("@qq", 0, int(SLOW * 1e6)))
                        s.sendall(line({"ok": True}))
                        self.followers.append(s)
                    f.read()                # until the other side hangs up
                    return
                s.sendall(line({"ok": True}))
            try:
                self.handlers[name](*args)
            except Exception:
                traceback.print_exc()
        except OSError:
            pass                            # the other side is gone
        finally:
            with self.lock:
                if s in self.followers:
                    self.followers.remove(s)
            s.close()

    @staticmethod
    def _call(message):
        name, args = message["call"], message.get("args", [])
        if name not in LINK_METHODS:
            raise ValueError(f"no method {name!r}")
        if not isinstance(args, list) or len(args) != (name in TEXT) or not all(isinstance(a, str) for a in args):
            raise ValueError(f"{name} takes {'one text' if name in TEXT else 'nothing'}")
        return name, args

    def status(self, state, text):
        with self.lock:
            for s in list(self.followers):
                try:
                    s.sendall(line({"status": [state, text]}))
                except OSError:             # gone, or it does not read
                    self.followers.remove(s)
                    self._hang_up(s)

    @staticmethod
    def _hang_up(s):
        try:
            s.shutdown(socket.SHUT_RDWR)    # its thread, waiting to read, wakes and closes it
        except OSError:
            pass

    def close(self):
        if self.claim is None:
            return
        self._hang_up(self.socket)
        self.socket.close()
        with self.lock:
            for s in self.followers:
                self._hang_up(s)
        try:
            os.unlink(self.path)
        except OSError:
            pass
        os.close(self.claim)                # last: only now may another one start
        self.claim = None


class Client:
    """The peregrine command's end."""
    def __init__(self, path=None):
        self.path = path or PATH

    def _connect(self):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(5)
        try:
            s.connect(self.path)
        except OSError:
            s.close()
            raise
        return s

    def running(self):
        try:
            self._connect().close()
        except OSError:
            return False
        return True

    def _ask(self, s, f, message):
        s.sendall(line(message))
        answer = json.loads(f.readline() or b'{"error": "Peregrine quit"}')
        if "error" in answer:
            raise OSError(answer["error"])

    def send(self, method, *args):
        with self._connect() as s, s.makefile("rb") as f:
            self._ask(s, f, {"call": method, "args": list(args)})

    def follow(self, on_status, on_gone, begin):
        try:
            s = self._connect()
        except OSError:
            return on_gone()
        with s, s.makefile("rb") as f:
            self._ask(s, f, {"follow": True})
            s.settimeout(None)              # it may think for a long time
            begin()
            while True:
                try:
                    got = json.loads(f.readline())["status"]
                except (ValueError, OSError):       # the end, perhaps in the middle of a line
                    break
                if on_status(*got):
                    return
        on_gone()
