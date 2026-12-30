"""The phone: Randy's iPhone app reaches this Peregrine through a relay, from any network.

The protocol is described in docs/protocol.md of the peregrine-phone repository; tests/data/phone.json holds its test
values. Everything here runs in threads of its own: nothing in Peregrine waits for the network. websockets, cryptography
and segno are imported only when they are needed, so Peregrine starts without them.

  Phone(host)        the connection, the pairing and the conversation, for the running Peregrine
  command(...)       peregrine --phone relay|name|pair|unpair|status|push
"""
import base64, collections, hashlib, json, os, platform, queue, random, re, socket, subprocess, threading, time, uuid
from . import keys, paths

PROTOCOL = 1
FEATURES = ["note"]     # additions to protocol 1 that this side has: see "Several Peregrines" in docs/protocol.md
SOUND = 11000           # bytes of sound in one message: with its two layers of base64 it stays below MOST, and is never cut again
TOPIC = "io.github.randyyates.peregrine.phone"      # the app's bundle identifier, for Apple's notifications
STATUS = os.path.join(paths.DATA, "phone-status.json")

MOST = 30000            # bytes of one message through the relay
PIECE = 15000           # a longer one goes in parts of this size
ALL_MOST = 150000       # bytes of "all", "earlier" or "settings"
PAGE = 80               # messages in "all" and "earlier"
TEXT = 8000             # characters of one message's text
KEEP = 1000             # messages kept in memory
ASK_MOST = 4000         # characters of a request
DONE = 200              # request ids remembered with their results
AHEAD = 64              # later messages kept until their turn
MISSING = 5             # seconds a number may be missing
PAIRING = 600           # seconds a pairing code lasts
PING, PONG = 60, 10     # seconds between pings, and to wait for any answer
RENEW, SPREAD = 110 * 60, 5 * 60
BACKOFF = (1, 2, 5, 10, 30)
REFUSED_WAIT = 300

RELAY, ID, PENDING, PAIRED, PUSH = "phone-relay", "phone-id", "phone-pairing", "phone", "phone-push"


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text):
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]*", text):
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hkdf(key, salt, info):
    from cryptography.hazmat.primitives.hashes import SHA256
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(SHA256(), 32, salt, info.encode()).derive(key)


class Box:
    """ChaCha20-Poly1305 with the message's number as nonce, 12 bytes big-endian. The first message is number 1."""

    def __init__(self, key):
        from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
        self.aead, self.sent = ChaCha20Poly1305(key), 0

    def seal(self, obj):
        self.sent += 1
        return self.sent, b64(self.aead.encrypt(self.sent.to_bytes(12, "big"), json.dumps(obj).encode(), None))

    def open(self, box, n):
        """The message, or ValueError if it does not open with this number and key."""
        from cryptography.exceptions import InvalidTag
        try:
            return json.loads(self.aead.decrypt(int(n).to_bytes(12, "big"), unb64(box), None))
        except (InvalidTag, ValueError, OverflowError, TypeError) as e:
            raise ValueError("the box does not open") from e


def pairing_key(private, public, secret):
    """K = HKDF(X25519 shared secret, salt = secret, info = "peregrine pair")."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    return hkdf(private.exchange(X25519PublicKey.from_public_bytes(public)), secret, "peregrine pair")


# ---- secrets, in the system's keyring ----
_secrets = threading.RLock()


def load(name):
    try:
        text = keys.get_key(name, "")
        return json.loads(text) if text else None
    except (ValueError, RuntimeError):
        return None


def save(name, value):
    keys.set_key(name, json.dumps(value, separators=(",", ":")) if value else "")


def computer_name():
    if platform.system() == "Darwin":
        try:
            name = subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=5).stdout.strip()
            if name:
                return name[:40]
        except (OSError, subprocess.SubprocessError):
            pass
    return socket.gethostname().split(".")[0][:40] or "Peregrine"


def identity():
    """This Peregrine's ID, made once and kept, its name, and rooms that still need a "bye"."""
    with _secrets:
        me = load(ID) or {}
        if not me.get("id"):
            me = {"id": b64(os.urandom(16)), **me}
            save(ID, me)
    return {"name": computer_name(), "bye": [], **me}


def change_identity(**changes):
    with _secrets:
        me = {**identity(), **changes}
        save(ID, me)
        return me


def relay_url_ok(url):
    m = re.fullmatch(r"(wss|ws)://([^/:?#]+)(:\d+)?(/[^?#]*)?", url or "")
    return bool(m) and (m[1] == "wss" or m[2] in ("127.0.0.1", "localhost"))


def write_status(**what):
    """What "peregrine --phone status" shows: no key, token or address."""
    try:
        os.makedirs(paths.DATA, exist_ok=True)
        with open(STATUS + ".new", "w") as f:
            json.dump({**what, "when": int(time.time())}, f)
        os.replace(STATUS + ".new", STATUS)
    except OSError:
        pass


def read_status():
    try:
        with open(STATUS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# ---- one room at the relay ----
def connect(url, key, room, token):
    from websockets.sync.client import connect as ws
    headers = {"X-Relay-Room": room, "X-Relay-Token": token, "X-Relay-Role": "mac", "X-Relay-Key": key}
    # Entered by hand: the connection outlives this function. Older versions of websockets accept this too.
    sock = ws(url, additional_headers=headers, ping_interval=None, open_timeout=15, close_timeout=2, max_size=2 ** 20).__enter__()
    sock.send(json.dumps({"relay": "join"}))
    return sock


def refused(e):
    return "403" in str(getattr(getattr(e, "response", None), "status_code", "")) or " 403" in str(e)


def say_bye(url, key, room, token, wait=5):
    """Deletes a room at the relay. True if the relay confirmed it, or the room is gone already."""
    try:
        sock = connect(url, key, room, token)
    except Exception as e:
        return refused(e)                  # refused: the room's token is not ours any more, so it is no longer ours to delete
    try:
        sock.send(json.dumps({"relay": "bye"}))
        end = time.monotonic() + wait
        while time.monotonic() < end:
            m = json.loads(sock.recv(timeout=max(end - time.monotonic(), 0.01)))
            if m.get("closed") == "gone":
                return True
    except Exception:
        pass
    finally:
        sock.close()
    return False


class Room(threading.Thread):
    """A connection to one room as "mac", kept as protocol 4.4 says: pings, renewal before 2 hours, and connecting again.
    The owner's methods are called on this thread: peer(room, bool), relayed(room, message), tick(room), ended(room, why)."""

    def __init__(self, url, key, room, token, owner):
        super().__init__(daemon=True, name="phone room")
        self.url, self.key, self.room, self.token, self.owner = url, key, room, token, owner
        self.events = queue.Queue()
        self.gen = 0
        self.current = self.renewing = None        # [gen, socket, joined]
        self.turn = {}
        self.stopped = False
        self.why = ""                              # why it is not connected, for the status
        self.failures = 0
        self.kind, self.pending = "paired", None
        self.leaving = None                        # after pairing: when to close at the latest

    def post(self, *event):
        self.events.put(event)

    def stop(self):
        self.stopped = True
        self.post("stop")

    def send(self, obj):
        """Only on this thread. False if there is no joined connection."""
        c = self.current
        if not c or not c[2]:
            return False
        try:
            c[1].send(json.dumps(obj))
            return True
        except Exception:
            return False

    def close_soon(self):
        """Ends the connection, also from the owner's methods: run() then stops."""
        self.stopped = True

    def _open(self):
        self.gen += 1
        gen = self.gen
        sock = connect(self.url, self.key, self.room, self.token)
        threading.Thread(target=self._read, args=(gen, sock), daemon=True, name="phone reader").start()
        return [gen, sock, False]

    def _read(self, gen, sock):
        try:
            for text in sock:
                if isinstance(text, str):
                    self.post("text", gen, text)
        except Exception:
            pass
        self.post("closed", gen)

    def run(self):
        while not self.stopped:
            try:
                self.current = self._open()
                self.why = ""
            except Exception as e:
                if self.stopped:
                    break
                wait = REFUSED_WAIT if refused(e) else BACKOFF[min(self.failures, len(BACKOFF) - 1)]
                self.why = "the relay refused this Peregrine: check its key with peregrine --phone relay" if refused(e) \
                    else "the relay cannot be reached"
                self.owner.peer(self, None)
                self.failures += 1
                self._wait(wait * (1 + random.random() / 4))
                continue
            self._serve()
            for c in (self.current, self.renewing):
                if c:
                    c[1].close()
            self.current = self.renewing = None
            self.owner.peer(self, None)
            if not self.stopped:
                self._wait(BACKOFF[min(self.failures, len(BACKOFF) - 1)] * (1 + random.random() / 4))
                self.failures += 1
        self.owner.ended(self, self.why)

    def _wait(self, seconds):
        """Waits before connecting again, but not past a stop or a kick."""
        end = time.monotonic() + seconds
        while not self.stopped and time.monotonic() < end:
            try:
                e = self.events.get(timeout=end - time.monotonic())
            except queue.Empty:
                return
            if e[0] in ("kick", "stop"):
                return
            if e[0] == "call":
                e[1]()

    def _serve(self):
        """One connection, with its renewals, until it is lost."""
        now = time.monotonic()
        next_ping, pinged, heard = now + PING, None, now
        renew_at = now + RENEW + random.random() * SPREAD
        while not self.stopped:
            try:
                e = self.events.get(timeout=1)
            except queue.Empty:
                e = ("idle",)
            now = time.monotonic()
            kind = e[0]
            if kind == "stop" or kind == "kick" and not self.current[2]:
                return
            if kind == "text" and e[1] in (self.current[0], self.renewing and self.renewing[0]):
                heard = now
                try:
                    m = json.loads(e[2])
                except ValueError:
                    continue
                if isinstance(m, dict) and not self._relay(e[1], m):
                    return
            elif kind == "closed":
                if self.renewing and e[1] == self.renewing[0]:
                    self.renewing = None
                elif e[1] == self.current[0]:
                    if not self.renewing:
                        return
                    self._promote()             # the relay closed the old one for the new one
            elif kind == "call":
                e[1]()
            if self.stopped:
                return
            if now >= next_ping:
                try:
                    self.current[1].send(json.dumps({"relay": "ping"}))
                except Exception:
                    return
                next_ping, pinged = now + PING, now
            if pinged and heard < pinged and now - pinged > PONG:
                return                          # nothing from the relay after a ping: lost
            if pinged and heard >= pinged:
                pinged = None
            if now >= renew_at and not self.renewing:
                renew_at = now + RENEW + random.random() * SPREAD
                try:
                    self.renewing = self._open()
                except Exception:
                    pass
            self.owner.tick(self)

    def _promote(self):
        old, self.current, self.renewing = self.current, self.renewing, None
        old[1].close()

    def _relay(self, gen, m):
        """False if the connection is to end."""
        if "peer" in m:
            turn = m.get("turn", 0) if isinstance(m.get("turn"), int) else 0
            if turn < self.turn.get(gen, -1):
                return True
            self.turn[gen] = turn
            if self.renewing and gen == self.renewing[0]:
                self._promote()
            self.current[2] = True
            self.failures = 0
            self.owner.peer(self, bool(m["peer"]))
            return True
        if "closed" in m:
            if m["closed"] == "replaced":
                if self.renewing or gen != self.current[0]:
                    return True                 # a newer connection of ours
                self.why = "another Peregrine uses this pairing"
            elif m["closed"] == "gone":
                self.why = "gone"
            self.stopped = True
            return False
        if "relay" in m or gen != self.current[0]:
            return True
        self.owner.relayed(self, m)
        return True


# ---- the conversation's history ----
class Transcript:
    """The last KEEP messages, numbered from 1 since the start. "all" and "earlier" come from here."""

    def __init__(self):
        self.lock = threading.Lock()
        self.messages = collections.deque(maxlen=KEEP)
        self.n = 0

    def load(self, entries):
        """entries: (kind, text, when) from the saved history, oldest first."""
        with self.lock:
            self.messages.clear()
            self.n = 0
            for kind, text, when in list(entries)[-KEEP:]:
                self._add(kind, text, when)

    def _add(self, kind, text, when=None, request=None):
        self.n += 1
        m = {"n": self.n, "kind": kind, "text": str(text)[:TEXT], "when": int(when or time.time())}
        if request:
            m["request"] = request              # Randy's words, from this request of the phone's
        self.messages.append(m)
        return m

    def add(self, kind, text, when=None, request=None):
        with self.lock:
            return self._add(kind, text, when, request)

    def clear(self):
        with self.lock:
            self.messages.clear()

    def spoken(self, n):
        """The text of that message, if Peregrine said it."""
        with self.lock:
            return next((m["text"] for m in self.messages if m["n"] == n and m["kind"] != "said"), "")

    @staticmethod
    def fit(page, rest=0):
        while page and len(json.dumps(page)) + rest > ALL_MOST - 500:
            page = page[1:]
        return page

    def all(self, **rest):
        with self.lock:
            page = self.fit(list(self.messages)[-PAGE:], len(json.dumps(rest)))
            return {**rest, "messages": page, "more": len(page) < len(self.messages)}

    def earlier(self, before):
        with self.lock:
            older = [m for m in self.messages if m["n"] < before][-PAGE:]
            page = self.fit(older)
            first = self.messages[0]["n"] if self.messages else 0
            return {"before": before, "messages": page, "more": bool(self.messages) and (page[0]["n"] if page else before) > first}


def valid(setting, value):
    kind = setting.get("kind")
    if kind == "switch":
        return isinstance(value, bool)
    if kind == "choice":
        return any(value == c[0] and type(value) is type(c[0]) for c in setting.get("choices", ()))
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        lo, hi, step = setting["min"], setting["max"], setting.get("step") or 0
        steps = (value - lo) / step if step else 0
        return lo - 1e-9 <= value <= hi + 1e-9 and abs(steps - round(steps)) < 1e-6
    return False


# ---- the phone, for the running Peregrine ----
class Phone:
    """host has: ask(text, request_id, others), answer(question_id, text, request_id), note(who, to, text) and set(name, value),
    each returning None or a reason in words; speaks(), whether it can make sound for the phone, then speak(request_id, text,
    out), which calls out(sound in base64 or None, whether it is the last) as voice.Voice.make() does, and hush(request_id);
    tasks(), the task list as Tasks.sheet() gives it, with "keep"; others: the other Peregrines that got the same request at once;
    settings(), the list of SETTING (protocol 4.6); connected(on), told when the phone comes or goes. Called on a thread
    of this module's own, one request at a time: they must not wait long."""

    def __init__(self, host, notify=True):
        self.host = host
        self.transcript = Transcript()
        self.question = None                    # QUESTION, or None
        self.lock = threading.RLock()
        self.rooms = {}                         # "paired" / "pending": Room
        self.convo = None                       # the conversation's keys and state, on the paired room's thread
        self.picked = False                     # a sealed message opened in this conversation
        self.done = collections.OrderedDict()   # request id: error, or ... while it runs
        self.repeats = collections.Counter()    # request id: how often it came again while it ran
        self.work = queue.Queue()
        self.aloud = set()                      # the ids of what is being made for the phone to read aloud
        self.notify = notify
        self.paired = None
        self.relay = None
        self.changed = lambda: None             # told when the status may be another one: for the window
        threading.Thread(target=self._worker, daemon=True, name="phone requests").start()

    # what the app calls; none of these wait

    @property
    def why(self):
        """Why the paired phone cannot reach this Peregrine now, or ""."""
        r = self.rooms.get("paired")
        return r.why if r else ""

    @property
    def connected(self):
        return self.convo is not None and self.convo["open"]

    @property
    def is_paired(self):
        return self.paired is not None

    def start(self):
        self.reload()

    def stop(self):
        with self.lock:
            for r in self.rooms.values():
                r.stop()
            self.rooms = {}

    def kick(self):
        """The computer woke up: connect again at once."""
        for r in list(self.rooms.values()):
            r.post("kick")

    def reload(self):
        """Reads the secrets again, after peregrine --phone changed them."""
        with self.lock:
            self.relay = load(RELAY)
            self.paired = load(PAIRED)
            pending = load(PENDING)
            if pending and pending.get("ends", 0) < time.time():
                save(PENDING, None)
                pending = None
            for kind, want in (("paired", self.paired), ("pending", pending)):
                room = self.rooms.get(kind)
                same = room and want and room.room == want["room"] and room.token == want["token"] and not room.stopped and \
                    self.relay and (room.url, room.key) == (self.relay["url"], self.relay["key"])
                if room and room.leaving:
                    continue                    # it waits for the phone to go after pairing: it ends by itself
                if room and not same:
                    room.stop()
                    del self.rooms[kind]
                    if kind == "paired":
                        self._gone()
                if want and self.relay and not same and not (kind == "paired" and self.rooms.get("pending") and
                                                              self.rooms["pending"].room == want["room"]):
                    room = Room(self.relay["url"], self.relay["key"], want["room"], want["token"], self)
                    room.kind, room.pending = kind, want if kind == "pending" else None
                    self.rooms[kind] = room
                    room.start()
            self._status()
        self._byes()

    def message(self, kind, text, when=None, request=None):
        """Something said: kind is said, say, confirm or error. request: the phone's request that Randy's words came from."""
        m = self.transcript.add(kind, text, when, request)
        self._post({"message": m})
        return m

    def ask_question(self, text, detail=""):
        """Peregrine asks and waits: the message, and the question. Returns the question's id."""
        m = self.transcript.add("confirm", text)
        q = {"id": uuid.uuid4().hex, "n": m["n"], "text": m["text"], "detail": detail[:TEXT]}
        self.question = q
        self._post({"message": m})
        self._post({"question": q})
        self.push("question")
        return q["id"]

    def no_question(self):
        if self.question:
            self.question = None
            self._post({"question": None})

    def setting(self, name, value):
        if any(s["name"] == name for s in self._settings()):
            self._post({"setting": {"name": name, "value": value}})

    def settings_changed(self):
        """The list itself changed, for example once the models are known."""
        if self.connected and self.convo.get("settings"):
            self._post({"settings": self._settings()})

    def tasks_changed(self):
        """The task list may be another one now. It is read when it is sent, so that what goes out last is the latest."""
        room = self.rooms.get("paired")
        if room and self.convo:
            room.post("call", lambda: self._send_tasks(room))

    def _send_tasks(self, room):
        c = self.convo
        if not c or not c["open"]:
            return
        tasks = self.host.tasks()
        if tasks != c.get("tasks"):
            c["tasks"] = tasks
            self._seal(room, {"tasks": tasks})

    def cleared(self):
        """The history was cleared at the computer."""
        self.transcript.clear()
        if self.connected:
            self._post({"all": self._all()})

    def push(self, kind):
        """A notification, if the phone is not connected: question, needs or report."""
        if self.notify and not self.connected and self.paired and self.paired.get("push"):
            threading.Thread(target=self._notify, args=(kind,), daemon=True, name="phone push").start()

    # inside

    def _post(self, obj):
        room = self.rooms.get("paired")
        if room and self.convo:
            room.post("call", lambda: self._seal(room, obj))

    def _settings(self):
        try:
            return list(self.host.settings())
        except Exception as e:              # nothing to change from the phone, then; the kind only, never the values
            print(f"phone: no settings: {type(e).__name__}", flush=True)
            return []

    def _all(self):
        me = identity()
        return self.transcript.all(protocol=PROTOCOL, features=FEATURES + ["tasks"] + ["speech"] * bool(self.host.speaks()), id=me["id"], name=me["name"], question=self.question)

    def _status(self):
        write_status(paired=(self.paired or {}).get("name", ""), relay=bool(self.relay), connected=self.connected,
                     pairing=bool(self.rooms.get("pending")), why=self.why)
        self.changed()

    def _gone(self):
        for rid in list(self.aloud):
            self._hush(rid)
        if self.convo:
            self.convo = None
            self.picked = False
            self._tell_host(False)

    def _tell_host(self, on):
        try:
            self.host.connected(on)
        except Exception:
            pass

    def _byes(self):
        me = identity()
        if not me["bye"] or not self.relay:
            return
        relay = dict(self.relay)

        def go():
            for room, token in me["bye"]:
                if say_bye(relay["url"], relay["key"], room, token):
                    with _secrets:
                        now = load(ID) or {}
                        now["bye"] = [b for b in now.get("bye", []) if b[0] != room]
                        save(ID, now)
        threading.Thread(target=go, daemon=True, name="phone bye").start()

    # the room's side: on its thread

    def peer(self, room, there):
        if room.kind == "pending":
            if there is False and room.leaving:
                room.close_soon()
            return self._status()
        if not there:
            self._gone()
        self._status()

    def tick(self, room):
        if room.kind == "pending":
            if room.leaving and time.monotonic() > room.leaving:
                room.close_soon()
            elif room.pending["ends"] < time.time():
                room.close_soon()
            return
        c = self.convo
        if c and c["since"] and time.monotonic() - c["since"] > MISSING:
            self._again(room)

    def ended(self, room, why):
        with self.lock:
            if self.rooms.get(room.kind) is room:
                del self.rooms[room.kind]
        if room.kind == "pending":
            if load(PENDING) and load(PENDING)["room"] == room.room and room.pending["ends"] < time.time():
                save(PENDING, None)
            self.reload()                       # after pairing: connect to the room in the normal way
        elif why == "gone":
            with _secrets:
                if (load(PAIRED) or {}).get("room") == room.room:
                    save(PAIRED, None)          # unpaired by another of the owner's computers
            self.paired = None
            self._gone()
        self._status()

    def relayed(self, room, m):
        if room.kind == "pending":
            return self._pair(room, m)
        if "hello" in m:
            try:
                p = unb64(m["hello"])
            except ValueError:
                return
            k = unb64(self.paired["key"])
            mm = os.urandom(16)
            if self.convo:
                self._gone()
            self.convo = {"m": mm, "to": Box(hkdf(k, p + mm, "peregrine to phone")),
                          "from": Box(hkdf(k, p + mm, "peregrine from phone")), "next": 1, "held": {},
                          "open": False, "since": None, "settings": False}
            room.send({"welcome": b64(mm), "hello": m["hello"]})
        elif "box" in m:
            c = self.convo
            if not c or m.get("in") != b64(c["m"]):
                return room.send({"again": m.get("in", "") if isinstance(m.get("in"), str) else ""})
            n = m.get("n")
            if not isinstance(n, int) or n < c["next"] or n in c["held"]:
                return
            if n - c["next"] > AHEAD:
                return self._again(room)
            c["held"][n] = m["box"]
            while c["next"] in c["held"]:
                try:
                    request = c["from"].open(c["held"].pop(c["next"]), c["next"])
                except ValueError:
                    return self._again(room)
                c["next"] += 1
                if not c["open"]:
                    c["open"] = True
                    self.picked = True
                    self._tell_host(True)
                    self._seal(room, {"all": self._all()})
                    self._send_tasks(room)
                    self._status()
                if isinstance(request, dict):
                    self._request(room, request)
            c["since"] = (c["since"] or time.monotonic()) if c["held"] else None

    def _again(self, room):
        c = self.convo
        if c:
            room.send({"again": b64(c["m"])})
            self._gone()

    def _seal(self, room, obj):
        c = self.convo
        if not c or not c["open"] and "all" not in obj:
            return
        data = json.dumps(obj).encode()
        pieces = [obj] if len(data) <= PIECE else [
            {"part": b64(data[i:i + PIECE]), "last": i + PIECE >= len(data)} for i in range(0, len(data), PIECE)]
        for piece in pieces:
            n, box = c["to"].seal(piece)
            if not room.send({"box": box, "in": b64(c["m"]), "n": n}):
                return

    def _request(self, room, r):
        do, rid = r.get("do"), r.get("id")
        if do == "earlier" and isinstance(r.get("before"), int):
            return self._seal(room, {"earlier": self.transcript.earlier(r["before"])})
        if do == "settings":
            self.convo["settings"] = True
            return self._seal(room, {"settings": self._settings()})
        if do == "speak" and isinstance(rid, str):
            return self._speak(room, rid, r.get("n"))
        if do == "hush" and isinstance(rid, str):
            return self._hush(rid)
        if do not in ("ask", "answer", "set", "push", "note") or not isinstance(rid, str):
            return
        if rid in self.done:
            if self.done[rid] is ...:
                self.repeats[rid] += 1            # answered again once it is done
            else:
                self._seal(room, {"id": rid, "error": self.done[rid]})
            return
        self.done[rid] = ...
        while len(self.done) > DONE:
            self.done.popitem(last=False)
        self.work.put((room, r))

    def _speak(self, room, rid, n):
        """The phone reads a message aloud with this Peregrine's voice: its sound, piece by piece, sealed like all else."""
        text = self.transcript.spoken(n)
        if not text or not self.host.speaks():
            return self._seal(room, {"speech": {"id": rid, "data": None, "last": True}})
        self.aloud.add(rid)

        def pass_on(data, last):
            if rid not in self.aloud:
                return
            if last:
                self.aloud.discard(rid)
            sound = base64.b64decode(data) if data else b""
            for i in range(0, len(sound) or 1, SOUND):
                more = i + SOUND < len(sound)
                self._seal(room, {"speech": {"id": rid, "data": b64(sound[i:i + SOUND]) if data else None, "more": more, "last": last and not more}})
        self.host.speak(rid, text, lambda data, last: room.post("call", lambda: pass_on(data, last)))

    def _hush(self, rid):
        if rid in self.aloud:
            self.aloud.discard(rid)
            self.host.hush(rid)

    def _worker(self):
        while True:
            room, r = self.work.get()
            try:
                error = self._carry_out(r)
            except Exception as e:
                error = f"That did not work: {e}"
            self.done[r["id"]] = error
            times = 1 + self.repeats.pop(r["id"], 0)
            for _ in range(times):
                room.post("call", lambda rid=r["id"], error=error: self._seal(room, {"id": rid, "error": error}))

    def _carry_out(self, r):
        do = r["do"]
        text = r.get("text")
        if do in ("ask", "answer"):
            if not isinstance(text, str) or not text.strip():
                return "That was empty."
            if len(text) > ASK_MOST:
                return "That is too long."
        if do == "ask":
            others = [str(n)[:40] for n in r.get("with", []) if isinstance(n, str)][:10] if isinstance(r.get("with"), list) else []
            return self.host.ask(text, r["id"], others)
        if do == "note":
            who, to = r.get("from"), r.get("to", [])
            if not isinstance(who, str) or not isinstance(text, str) or not isinstance(to, list) or not text.strip():
                return "That note is not complete."
            return self.host.note(who[:40], [str(t)[:40] for t in to if isinstance(t, str)][:10], text[:TEXT])
        if do == "answer":
            if not self.question or r.get("question") != self.question["id"]:
                return "That question no longer waits."
            return self.host.answer(r["question"], text, r["id"])
        if do == "set":
            setting = next((s for s in self._settings() if s["name"] == r.get("name")), None)
            if not setting:
                return "That setting cannot be changed from the phone."
            if not valid(setting, r.get("value")):
                return "That value is not allowed."
            return self.host.set(setting["name"], r["value"])
        if do == "push":
            token = r.get("token")
            if not isinstance(token, str) or not re.fullmatch(r"[0-9a-fA-F]{16,200}", token):
                return "That is not a device token."
            with _secrets:
                paired = load(PAIRED)
                if paired:
                    paired.update(push=token.lower(), sandbox=bool(r.get("sandbox")))
                    save(PAIRED, paired)
                    self.paired = paired
            return None

    def _notify(self, kind):
        key = load(PUSH)
        paired = self.paired
        if not key or not paired or not paired.get("push"):
            return
        status, reason = apns(key, paired["push"], paired.get("sandbox", False), kind, identity())
        if status == 410 or reason in ("BadDeviceToken", "Unregistered"):
            with _secrets:
                now = load(PAIRED)
                if now and now.get("push") == paired["push"]:
                    now.pop("push", None)
                    save(PAIRED, now)
                    self.paired = now

    # pairing (protocol 4.2)

    def _pair(self, room, m):
        p = room.pending
        if "pair" not in m or room.leaving:
            return
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
        try:
            private = X25519PrivateKey.from_private_bytes(unb64(p["private"]))
            k = pairing_key(private, unb64(m["pair"]), unb64(p["secret"]))
            phone = Box(hkdf(k, b"", "pair phone")).open(m["box"], 1)
            name = str(phone.get("name", "iPhone"))[:40]
        except (ValueError, TypeError, KeyError, AttributeError):
            return                              # a wrong secret: go on waiting
        with _secrets:
            old = load(PAIRED)
            save(PAIRED, {"room": p["room"], "token": p["token"], "key": b64(k), "name": name})
            save(PENDING, None)
            if old and old["room"] != p["room"]:
                me = load(ID) or {}
                me["bye"] = (me.get("bye", []) + [[old["room"], old["token"]]])[-5:]
                save(ID, me)
        _, box = Box(hkdf(k, b"", "pair mac")).seal({"ok": True})
        room.send({"paired": box})
        # Not at once: the relay may handle the closing before "paired", and then drop it.
        room.leaving = time.monotonic() + 5


# ---- notifications, from this computer directly to Apple ----
_jwt = {}


def jwt(key):
    """ES256, used for about 40 minutes."""
    made = _jwt.get(key["key_id"])
    if made and time.time() - made[0] < 40 * 60:
        return made[1]
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    head = b64(json.dumps({"alg": "ES256", "kid": key["key_id"]}).encode())
    claims = b64(json.dumps({"iss": key["team_id"], "iat": int(time.time())}).encode())
    private = serialization.load_pem_private_key(key["p8"].encode(), None)
    r, s = decode_dss_signature(private.sign(f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256())))
    token = f"{head}.{claims}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
    _jwt[key["key_id"]] = (time.time(), token)
    return token


BODIES = {"question": "Peregrine has a question", "needs": "A task needs you", "report": "Peregrine has news"}


def apns(key, device, sandbox, kind, me):
    """Sends one notification with curl (HTTP/2), its settings on standard input. (status, reason)."""
    host = "api.sandbox.push.apple.com" if sandbox else "api.push.apple.com"
    body = {"aps": {"alert": {"title": me["name"], "body": BODIES[kind]}, "sound": "default", "thread-id": me["id"],
                    "interruption-level": "time-sensitive" if kind == "question" else "active"},
            "kind": kind, "peregrine": me["id"]}
    expires = int(time.time()) + (600 if kind == "question" else 86400)
    me_id = me["id"]

    def q(text):
        return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'
    config = "\n".join([
        f"url = {q(f'https://{host}/3/device/{device}')}", "http2", "silent", "show-error",
        f"header = {q('authorization: bearer ' + jwt(key))}", f"header = {q('apns-topic: ' + TOPIC)}",
        f"header = {q('apns-push-type: alert')}", f"header = {q('apns-priority: 10')}",
        f"header = {q(f'apns-collapse-id: {kind}-{me_id}')}", f"header = {q(f'apns-expiration: {expires}')}",
        f"data = {q(json.dumps(body))}", f"write-out = {q(chr(10) + '%{http_code}')}", ""])
    try:
        out = subprocess.run(["curl", "--config", "-"], input=config, capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return 0, ""
    text, _, status = out.rpartition("\n")
    try:
        reason = json.loads(text).get("reason", "") if text.strip() else ""
    except ValueError:
        reason = ""
    return int(status) if status.isdigit() else 0, reason


# ---- peregrine --phone ----
HELP = """peregrine --phone relay URL          the relay's address; it then asks for the relay's key
peregrine --phone name NAME          what the phone calls this Peregrine
peregrine --phone pair               show a code to scan with the app (Peregrine must be running)
peregrine --phone unpair             cut the phone off at once
peregrine --phone status
peregrine --phone push KEY_ID TEAM_ID FILE.p8    the key for notifications, from developer.apple.com"""


# ---- setting it up: for the command and for the window (peregrine/pairing.py) ----
def relay_problem(url, key):
    """Why these cannot be a relay's address and key, in words, or None."""
    if not relay_url_ok(url):
        return "The relay's address begins with wss://"
    if not re.fullmatch(r"[0-9a-f]{64}", key.strip().lower()):
        return "That is not a relay key: it has 64 hexadecimal digits"


def set_relay(url, key):
    """Keeps the relay's address and key. Returns why not, in words, or None."""
    if problem := relay_problem(url, key):
        return problem
    save(RELAY, {"url": url, "key": key.strip().lower()})


def try_relay(url, key, wait=10):
    """Asks the relay itself, in a room of its own that is deleted again: "ok", "refused", "strange" (something else answered) or
    "silent" (nothing did)."""
    try:
        sock = connect(url, key.strip().lower(), b64(os.urandom(16)), b64(os.urandom(32)))
    except ImportError:
        raise
    except Exception as e:
        import ssl
        from websockets.exceptions import InvalidHandshake
        return "refused" if refused(e) else "strange" if isinstance(e, (InvalidHandshake, ssl.SSLError)) else "silent"
    joined = False
    try:
        end = time.monotonic() + wait
        while not joined and time.monotonic() < end:
            m = json.loads(sock.recv(timeout=max(end - time.monotonic(), 0.01)))
            joined = isinstance(m, dict) and "peer" in m
        if joined:
            sock.send(json.dumps({"relay": "bye"}))
            sock.recv(timeout=3)            # the room is gone; if this fails, the relay forgets the empty room by itself
    except Exception:
        pass
    finally:
        sock.close()
    return "ok" if joined else "strange"


def new_code():
    """Makes a pairing code, in place of one that still waits: (its text, its room, when it ends). None without a relay.
    The running Peregrine must then reload()."""
    relay = load(RELAY)
    if not relay:
        return None
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    private = X25519PrivateKey.generate()
    raw = lambda k: k.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    p = {"room": b64(os.urandom(16)), "token": b64(os.urandom(32)), "secret": b64(os.urandom(32)),
         "private": b64(private.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                              serialization.NoEncryption())), "ends": int(time.time()) + PAIRING}
    save(PENDING, p)
    me = identity()
    from urllib.parse import quote
    q = {"v": "1", "relay": relay["url"], "room": p["room"], "token": p["token"], "secret": p["secret"],
         "mac": b64(raw(private.public_key())), "id": me["id"], "name": me["name"]}
    return "peregrine://pair?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in q.items()), p["room"], p["ends"]


def qr(code):
    """The code as rows of dark (true) and light modules, without a margin."""
    import segno
    return [[bool(m) for m in row] for row in segno.make(code, error="m").matrix]


def drop_code(room):
    """That code no longer works, if it still waits."""
    with _secrets:
        if (load(PENDING) or {}).get("room") == room:
            save(PENDING, None)


def unpair():
    """Forgets the phone, and a code that waits. False if there was neither. Their rooms at the relay are deleted by reload()."""
    with _secrets:
        paired, pending = load(PAIRED), load(PENDING)
        if not paired and not pending:
            return False
        me = load(ID) or {}
        for r in (paired, pending):
            if r:
                me["bye"] = (me.get("bye", []) + [[r["room"], r["token"]]])[-5:]
        save(ID, me)
        save(PAIRED, None)
        save(PENDING, None)
        return True


def command(args, link, up, out=print, secret=None):
    """Returns an exit message, or None."""
    import getpass
    secret = secret or getpass.getpass
    told = lambda: up and link.send("Set", "phone=changed")
    what, rest = (args[0], args[1:]) if args else ("status", [])
    if what == "relay" and len(rest) == 1:
        if not relay_url_ok(rest[0]):
            return "The relay's address begins with wss://"
        problem = set_relay(rest[0], secret("The relay's key (64 hexadecimal digits): "))
        if problem:
            return problem
        told()
        return out("Saved. The relay's key is in " + ("the keychain" if platform.system() == "Darwin" else "the keyring"))
    if what == "name" and rest:
        name = " ".join(rest).strip()[:40]
        if not name:
            return "The name is empty"
        change_identity(name=name)
        return out(f"The phone calls this Peregrine {name}")
    if what == "pair" and not rest:
        if not load(RELAY):
            return "First tell Peregrine the relay: peregrine --phone relay URL"
        if not up:
            return "Peregrine is not running: start it first"
        code, room, _ = new_code()
        told()
        try:
            import io, segno
            qr = io.StringIO()
            segno.make(code, error="m").terminal(out=qr, compact=True)
            out(qr.getvalue())
        except ImportError:
            pass
        out(f"Scan this with the Peregrine app on your iPhone, or paste it there:\n{code}\nIt works for 10 minutes.")
        end = time.time() + PAIRING
        while time.time() < end:
            time.sleep(1)
            now = load(PAIRED)
            if now and now.get("room") == room:
                return out(f"Paired with {now.get('name', 'the phone')}")
            if (load(PENDING) or {}).get("room") != room:
                return "The code was replaced or Peregrine stopped"
        drop_code(room)
        return "Nobody used the code: it no longer works"
    if what == "unpair" and not rest:
        if not unpair():
            return out("No phone is paired")
        if up:
            told()
            return out("Unpaired: the phone can no longer reach this Peregrine")
        relay = load(RELAY)
        done = relay and all(say_bye(relay["url"], relay["key"], r, t) for r, t in identity()["bye"])
        if done:
            change_identity(bye=[])
            return out("Unpaired: the phone can no longer reach this Peregrine")
        return out("Unpaired here. The relay could not be reached: Peregrine deletes the room there when it next can")
    if what == "push" and len(rest) == 3:
        key_id, team_id, path = rest
        try:
            with open(os.path.expanduser(path)) as f:
                p8 = f.read().strip()
        except OSError as e:
            return f"Could not read {path}: {e.strerror}"
        if "PRIVATE KEY" not in p8 or not re.fullmatch(r"[A-Z0-9]{10}", key_id) or not re.fullmatch(r"[A-Z0-9]{10}", team_id):
            return "That needs the key's ID, the team's ID (10 letters and digits each) and the .p8 file"
        save(PUSH, {"key_id": key_id, "team_id": team_id, "p8": p8})
        told()
        return out("Saved: this Peregrine can now send notifications to the phone")
    if what == "status" and not rest:
        relay, paired, me = load(RELAY), load(PAIRED), identity()
        s = read_status() if up else {}
        lines = [f"Name: {me['name']}",
                 f"Relay: {'set' if relay else 'not set: peregrine --phone relay URL'}",
                 f"Phone: {paired['name'] if paired else 'none paired: peregrine --phone pair'}",
                 f"Notifications: {'set up' if load(PUSH) else 'not set up: peregrine --phone push'}"
                 + ("" if not paired or paired.get("push") else " (the app has not registered yet)")]
        if not up:
            lines.append("Peregrine is not running")
        elif paired:
            lines.append("The phone is connected now" if s.get("connected") else
                         f"Not reachable from the phone: {s['why']}" if s.get("why") else "Waiting for the phone")
        if me.get("bye"):
            lines.append("A room at the relay still has to be deleted: Peregrine does that when it can reach it")
        return out("\n".join(lines))
    return HELP
