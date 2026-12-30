"""The phone side (peregrine/phone.py) against a relay in this process, with a phone written from the protocol.

The relay here keeps the rules of protocol 4.1 that matter to Peregrine, and can repeat, make up, mix up and lose
messages on the way to Peregrine. tests/data/phone.json is the same file as test-data/phone.json of peregrine-phone."""
import json, os, queue, tempfile, threading, time, unittest, uuid
from unittest import mock
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop or keyring
from peregrine import backends, phone
from peregrine.phone import Box, b64, hkdf, unb64

try:
    import cryptography, websockets.sync.server   # noqa: F401
    MISSING = ""
except ImportError as e:
    MISSING = f"needs websockets and cryptography: {e}"

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "phone.json")
KEY = "ab" * 32
SECRETS = backends.load("system").SECRETS


def until(ok, within=10, what="it"):
    end = time.monotonic() + within
    while not ok():
        if time.monotonic() > end:
            raise AssertionError(f"{what} did not happen")
        time.sleep(0.02)


class Relay:
    """protocol 4.1, in short. tamper(text) gives what reaches Peregrine instead of one message from the phone."""

    def __init__(self):
        from websockets.sync.server import serve
        self.rooms, self.lock = {}, threading.Lock()
        self.tamper = lambda text: [text]
        self.held = []
        self.server = serve(self.handle, "127.0.0.1", 0, process_request=self.check)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"ws://127.0.0.1:{self.server.socket.getsockname()[1]}"

    def stop(self):
        self.server.shutdown()

    def check(self, conn, request):
        h = request.headers
        room, token, role = h.get("X-Relay-Room"), h.get("X-Relay-Token"), h.get("X-Relay-Role")
        with self.lock:
            r = self.rooms.get(room)
            if role == "mac" and h.get("X-Relay-Key") != KEY or role not in ("mac", "phone") or not room or not token:
                return conn.respond(403, "")
            if not r:
                if role == "phone":
                    return conn.respond(403, "")
                r = self.rooms[room] = {"token": token, "mac": None, "phone": None, "turn": 0}
            if r["token"] != token:
                return conn.respond(403, "")
        conn.relay = (room, role)
        return None

    def tell(self, conn, obj):
        try:
            conn.send(json.dumps(obj))
            return True
        except Exception:
            return False

    def handle(self, conn):
        room, role = conn.relay
        other = "phone" if role == "mac" else "mac"
        try:
            for text in conn:
                m = json.loads(text)
                with self.lock:
                    r = self.rooms.get(room)
                if r is None:
                    break
                if m.get("relay") == "ping":
                    self.tell(conn, {"relay": "pong"})
                elif m.get("relay") == "join":
                    with self.lock:
                        old, r[role] = r[role], conn
                        r["turn"] += 1
                        turn, peer = r["turn"], r[other]
                    if old:
                        self.tell(old, {"closed": "replaced"})
                        old.close()
                    self.tell(conn, {"peer": peer is not None, "turn": turn})
                    if peer:
                        self.tell(peer, {"peer": True, "turn": turn})
                elif m.get("relay") == "bye" and role == "mac":
                    with self.lock:
                        self.rooms.pop(room, None)
                    for c in (r["mac"], r["phone"]):
                        if c:
                            self.tell(c, {"closed": "gone"})
                            c.close()
                elif r[role] is conn and not any(k in m for k in ("peer", "lost", "closed", "relay")):
                    to = r[other]
                    texts = self.tamper(text) if role == "phone" else [text]
                    if not to:
                        self.tell(conn, {"lost": True})
                    for t in texts:
                        if to:
                            self.tell(to, json.loads(t) if isinstance(t, str) else t)
        except Exception:
            pass
        finally:
            with self.lock:
                r = self.rooms.get(room)
                if r and r[role] is conn:
                    r[role] = None
                    r["turn"] += 1
                    if r[other]:
                        self.tell(r[other], {"peer": False, "turn": r["turn"]})


class App:
    """The phone, as the app does it: pairing (4.2) and the conversation (4.4)."""

    def __init__(self, relay_url, room, token):
        from websockets.sync.client import connect
        self.ws = connect(relay_url, additional_headers={"X-Relay-Room": room, "X-Relay-Token": token, "X-Relay-Role": "phone"},
                          ping_interval=None).__enter__()
        self.got = queue.Queue()
        threading.Thread(target=self.read, daemon=True).start()
        self.send({"relay": "join"})
        self.convo = None

    def read(self):
        try:
            for text in self.ws:
                m = json.loads(text)
                c = self.convo
                if c and "box" in m and m.get("in") == b64(c["m"]):
                    c["held"][m["n"]] = m["box"]
                    while c["next"] in c["held"]:
                        msg = c["to"].open(c["held"].pop(c["next"]), c["next"])
                        c["next"] += 1
                        if "part" in msg:
                            c["parts"] += unb64(msg["part"])
                            if not msg["last"]:
                                continue
                            msg, c["parts"] = json.loads(c["parts"]), b""
                        self.got.put(msg)
                else:
                    self.got.put(m)
        except Exception:
            pass

    def send(self, obj):
        self.ws.send(json.dumps(obj))

    def next(self, fits=lambda m: True, within=5):
        end = time.monotonic() + within
        kept = []
        try:
            while True:
                m = self.got.get(timeout=max(end - time.monotonic(), 0.01))
                if fits(m):
                    return m
                kept.append(m)
        except queue.Empty:
            raise AssertionError("nothing came") from None
        finally:
            for m in kept:
                self.got.put(m)

    def pair(self, code, name="Phone"):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
        mine = X25519PrivateKey.generate()
        self.k = phone.pairing_key(mine, unb64(code["mac"]), unb64(code["secret"]))
        self.next(lambda m: m.get("peer") is True)
        _, box = Box(hkdf(self.k, b"", "pair phone")).seal({"name": name})
        pub = mine.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.send({"pair": b64(pub), "box": box})
        m = self.next(lambda m: "paired" in m)
        return Box(hkdf(self.k, b"", "pair mac")).open(m["paired"], 1)

    def hello(self, k):
        p = os.urandom(16)
        self.send({"hello": b64(p)})
        w = self.next(lambda m: "welcome" in m)
        mm = unb64(w["welcome"])
        self.convo = {"m": mm, "from": Box(hkdf(k, p + mm, "peregrine from phone")),
                      "to": Box(hkdf(k, p + mm, "peregrine to phone")), "next": 1, "held": {}, "parts": b""}
        self.say({"do": "here", "id": str(uuid.uuid4())})
        return self.next(lambda m: "all" in m)["all"]

    def seal(self, obj):
        n, box = self.convo["from"].seal(obj)
        return {"box": box, "in": b64(self.convo["m"]), "n": n}

    def say(self, obj):
        self.send(self.seal(obj))

    def close(self):
        self.ws.close()


class Host:
    """What the running Peregrine gives phone.Phone."""
    SETTINGS = [{"name": "voice", "group": "Voice", "title": "Speak aloud", "note": "", "kind": "switch", "value": True},
                {"name": "voice_speed", "group": "Voice", "title": "Speed", "note": "", "kind": "number", "value": 1.25,
                 "min": 0.5, "max": 2, "step": 0.05},
                {"name": "effort", "group": "Model", "title": "Effort", "note": "", "kind": "choice", "value": "low",
                 "choices": [[e, e.title()] for e in ("low", "medium", "high", "xhigh", "max")]}]

    def __init__(self):
        self.asked, self.answered, self.set_to, self.on, self.notes = [], [], [], [], []
        self.settings_list = json.loads(json.dumps(self.SETTINGS))

    def ask(self, text, rid=None, others=()):
        self.asked.append(text)
        self.others = list(others)

    def answer(self, qid, text, rid=None):
        self.answered.append((qid, text))

    def note(self, who, to, text):
        self.notes.append((who, to, text))

    def set(self, name, value):
        self.set_to.append((name, value))

    def settings(self):
        return self.settings_list

    def connected(self, on):
        self.on.append(on)

    can_speak = True
    sheet = {"list": [], "held": "", "keep": True}

    def tasks(self):
        return self.sheet

    def speaks(self):
        return self.can_speak

    def speak(self, rid, text, out):
        self.aloud = (rid, text, out)

    def hush(self, rid):
        self.hushed = rid


class VectorTest(unittest.TestCase):
    @unittest.skipIf(MISSING, MISSING)
    def test_the_test_values(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
        with open(DATA) as f:
            t = json.load(f)
        raw = lambda k: k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        mac = X25519PrivateKey.from_private_bytes(unb64(t["mac private"]))
        ph = X25519PrivateKey.from_private_bytes(unb64(t["phone private"]))
        self.assertEqual(b64(raw(mac)), t["mac public"])
        self.assertEqual(b64(raw(ph)), t["phone public"])
        k = phone.pairing_key(mac, unb64(t["phone public"]), unb64(t["secret"]))
        self.assertEqual(k, phone.pairing_key(ph, unb64(t["mac public"]), unb64(t["secret"])))
        self.assertEqual(b64(k), t["key"])
        self.assertEqual(Box(hkdf(k, b"", "pair phone")).open(t["pair box"], 1), {"name": "Phone"})
        salt = unb64(t["hello"]) + unb64(t["welcome"])
        frm, to = Box(hkdf(k, salt, "peregrine from phone")), Box(hkdf(k, salt, "peregrine to phone"))
        self.assertEqual([frm.open(b, n) for n, b in enumerate(t["from phone"], 1)],
                         [{"do": "here"}, {"do": "ask", "id": "1", "text": "Grüße"}])
        self.assertEqual([to.open(b, n) for n, b in enumerate(t["to phone"], 1)], [{"id": "1", "error": None}, {"question": None}])
        sealed = Box(hkdf(k, salt, "peregrine to phone"))
        self.assertEqual(sealed.seal({"id": "1", "error": None})[1], t["to phone"][0])    # the same JSON, the same box
        with self.assertRaises(ValueError):
            to.open(t["to phone"][0], 2)


@unittest.skipIf(MISSING, MISSING)
class TryTest(unittest.TestCase):
    def test_what_the_relay_says_to_its_address_and_key(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from websockets.sync.server import serve
        relay = Relay()
        self.addCleanup(relay.stop)
        self.assertEqual(phone.try_relay(relay.url, f" {KEY.upper()} "), "ok")
        self.assertEqual(relay.rooms, {})                       # nothing is left behind
        self.assertEqual(phone.try_relay(relay.url, "cd" * 32), "refused")
        quiet = serve(lambda c: c.recv() and time.sleep(1), "127.0.0.1", 0)

        class Page(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()

            def log_message(self, *_):
                pass
        site = HTTPServer(("127.0.0.1", 0), Page)
        for server in (quiet, site):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
        self.assertEqual(phone.try_relay(f"ws://127.0.0.1:{quiet.socket.getsockname()[1]}", KEY, wait=0.3), "strange")
        self.assertEqual(phone.try_relay(f"ws://127.0.0.1:{site.server_port}", KEY), "strange")
        self.assertEqual(phone.try_relay("ws://127.0.0.1:9", KEY), "silent")


@unittest.skipIf(MISSING, MISSING)
class PhoneTest(unittest.TestCase):
    def setUp(self):
        SECRETS.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(phone, "STATUS", os.path.join(self.tmp.name, "status.json")),
                        mock.patch.object(phone, "computer_name", lambda: "Desk")]
        for p in self.patches:
            p.start()
        self.relay = Relay()
        self.host = Host()
        phone.save(phone.RELAY, {"url": self.relay.url, "key": KEY})
        self.p = phone.Phone(self.host, notify=False)
        self.p.start()
        self.apps = []

    def tearDown(self):
        self.p.stop()
        for a in self.apps:
            a.close()
        self.relay.stop()
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()
        SECRETS.clear()

    def code(self):
        """What peregrine --phone pair makes and shows, as a dict."""
        out = []
        link = mock.Mock()
        link.send.side_effect = lambda *a: self.p.reload()
        t = threading.Thread(target=phone.command, args=(["pair"], link, True, out.append), daemon=True)
        t.start()
        until(lambda: any(o.startswith("Scan") for o in out), what="a code")
        from urllib.parse import parse_qsl, urlsplit
        self.waiting = t
        code = dict(parse_qsl(urlsplit(next(o for o in out if o.startswith("Scan")).split("\n")[1]).query))
        until(lambda: code["room"] in self.relay.rooms, what="Peregrine at the pairing room")    # a person takes longer
        return code

    def app(self, code):
        a = App(code["relay"], code["room"], code["token"])
        self.apps.append(a)
        return a

    def paired(self):
        code = self.code()
        a = self.app(code)
        self.assertEqual(a.pair(code), {"ok": True})
        a.close()
        until(lambda: "paired" in self.p.rooms and "pending" not in self.p.rooms, what="the paired room")
        self.waiting.join(5)
        a = self.app(code)
        a.next(lambda m: m.get("peer") is True)
        return a, code

    def test_pairing_and_a_conversation(self):
        a, code = self.paired()
        self.assertEqual(phone.load(phone.PAIRED)["name"], "Phone")
        self.assertIsNone(phone.load(phone.PENDING))
        self.p.message("say", "Good morning")
        k = unb64(phone.load(phone.PAIRED)["key"])
        all_ = a.hello(k)
        self.assertEqual((all_["protocol"], all_["id"], all_["name"]), (1, phone.identity()["id"], "Desk"))
        self.assertEqual([m["text"] for m in all_["messages"]], ["Good morning"])
        until(lambda: self.p.connected and self.host.on == [True])
        a.say({"do": "ask", "id": "r1", "text": "hello"})
        self.assertEqual(a.next(lambda m: m.get("id") == "r1"), {"id": "r1", "error": None})
        self.assertEqual(self.host.asked, ["hello"])
        self.p.message("say", "You said hello")
        self.assertEqual(a.next(lambda m: "message" in m)["message"]["text"], "You said hello")

    def test_a_wrong_secret_is_ignored_and_the_right_one_then_pairs(self):
        code = self.code()
        a = self.app(code)
        wrong = {**code, "secret": b64(os.urandom(32))}
        with self.assertRaises(AssertionError):
            a.next(lambda m: "paired" in m, within=0.01)
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        mine = X25519PrivateKey.generate()
        k = phone.pairing_key(mine, unb64(wrong["mac"]), unb64(wrong["secret"]))
        a.next(lambda m: m.get("peer") is True)
        _, box = Box(hkdf(k, b"", "pair phone")).seal({"name": "Thief"})
        pub = mine.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        a.send({"pair": b64(pub), "box": box})
        time.sleep(0.5)
        self.assertIsNone(phone.load(phone.PAIRED))
        self.assertIsNotNone(phone.load(phone.PENDING))
        a.got.put({"peer": True})
        self.assertEqual(a.pair(code), {"ok": True})
        self.assertEqual(phone.load(phone.PAIRED)["name"], "Phone")

    def test_a_code_used_twice_or_too_late(self):
        a, code = self.paired()
        key = phone.load(phone.PAIRED)["key"]
        b = self.app(code)                                        # the same code again, by another phone
        with self.assertRaises(Exception):
            b.pair(code)
        self.assertEqual(phone.load(phone.PAIRED)["key"], key)    # still the first phone's
        code2 = self.code()
        p = phone.load(phone.PENDING)
        phone.save(phone.PENDING, {**p, "ends": int(time.time()) - 1})       # ten minutes later
        self.p.reload()
        until(lambda: "pending" not in self.p.rooms)
        self.assertIsNone(phone.load(phone.PENDING))
        with self.assertRaises(Exception):
            c = self.app(code2)
            c.pair(code2)

    def test_pairing_again_says_bye_to_the_old_room(self):
        a, code = self.paired()
        old = code["room"]
        code2 = self.code()
        b = self.app(code2)
        b.pair(code2)
        until(lambda: old not in self.relay.rooms, what="the old room deleted")
        self.assertEqual(a.next(lambda m: "closed" in m), {"closed": "gone"})
        until(lambda: not phone.identity()["bye"])

    def test_a_repeated_request_is_answered_again_and_not_carried_out_again(self):
        a, _ = self.paired()
        a.hello(unb64(phone.load(phone.PAIRED)["key"]))
        for _ in range(2):
            a.say({"do": "ask", "id": "same", "text": "once"})
        a.next(lambda m: m.get("id") == "same")
        a.next(lambda m: m.get("id") == "same")
        a.hello(unb64(phone.load(phone.PAIRED)["key"]))           # and in a new conversation too
        a.say({"do": "ask", "id": "same", "text": "once"})
        self.assertEqual(a.next(lambda m: m.get("id") == "same"), {"id": "same", "error": None})
        self.assertEqual(self.host.asked, ["once"])

    def test_what_the_relay_repeats_makes_up_mixes_up_or_loses(self):
        a, _ = self.paired()
        k = unb64(phone.load(phone.PAIRED)["key"])
        a.hello(k)
        self.relay.tamper = lambda t: [t, t]                      # repeated
        a.say({"do": "ask", "id": "a", "text": "one"})
        a.next(lambda m: m.get("id") == "a")
        self.relay.tamper = lambda t: [t]
        self.assertEqual(self.host.asked, ["one"])
        held = []                                                  # mixed up: 2 before 1
        self.relay.tamper = lambda t: (held.append(t), [])[1] if not held else [t, held.pop()]
        a.say({"do": "ask", "id": "b", "text": "two"})
        a.say({"do": "ask", "id": "c", "text": "three"})
        a.next(lambda m: m.get("id") == "c")
        self.relay.tamper = lambda t: [t]
        until(lambda: self.host.asked == ["one", "two", "three"])
        fake = a.seal({"do": "ask", "id": "x", "text": "made up"})   # made up: a box that does not open
        fake["box"] = b64(os.urandom(40))
        a.send(fake)
        self.assertEqual(a.next(lambda m: "again" in m), {"again": b64(a.convo["m"])})
        self.assertNotIn("made up", self.host.asked)
        a.hello(k)
        with mock.patch.object(phone, "MISSING", 0.5):            # lost: number 2 never comes
            self.relay.tamper = lambda t: [] if json.loads(t)["n"] == 3 else [t]     # 1 is "here"
            a.say({"do": "ask", "id": "d", "text": "four"})
            a.say({"do": "ask", "id": "e", "text": "lost"})
            a.say({"do": "ask", "id": "f", "text": "after"})
            self.assertEqual(a.next(lambda m: "again" in m, within=5), {"again": b64(a.convo["m"])})
        self.relay.tamper = lambda t: [t]
        until(lambda: self.host.asked == ["one", "two", "three", "four"])          # and not what came after the gap
        a.send({"box": "x", "in": b64(os.urandom(16)), "n": 1})   # another conversation's
        self.assertIn("again", a.next(lambda m: "again" in m))

    def test_long_messages_go_in_parts(self):
        a, _ = self.paired()
        for i in range(30):
            self.p.message("say", f"{i} " + "x" * 7990)
        all_ = a.hello(unb64(phone.load(phone.PAIRED)["key"]))
        self.assertLessEqual(len(json.dumps(all_)), phone.ALL_MOST)
        self.assertTrue(all_["more"])
        self.assertEqual(all_["messages"][-1]["text"][:3], "29 ")
        self.assertTrue(all(len(m["text"]) <= phone.TEXT for m in all_["messages"]))
        earlier = (a.say({"do": "earlier", "id": "e", "before": all_["messages"][0]["n"]}),
                   a.next(lambda m: "earlier" in m))[1]["earlier"]
        self.assertTrue(earlier["messages"] and earlier["messages"][-1]["n"] == all_["messages"][0]["n"] - 1)

    def test_the_connection_is_renewed(self):
        with mock.patch.object(phone, "RENEW", 1), mock.patch.object(phone, "SPREAD", 0.1):
            self.p.stop()
            self.p = phone.Phone(self.host, notify=False)
            self.p.start()
            a, _ = self.paired()
            a.hello(unb64(phone.load(phone.PAIRED)["key"]))
            a.next(lambda m: m.get("peer") is True, within=5)    # Peregrine came back with a new connection
            for _ in range(10):                                   # as the app does: again, under the same id
                try:
                    a.hello(unb64(phone.load(phone.PAIRED)["key"]))
                    a.say({"do": "ask", "id": "r", "text": "after renewing"})
                    a.next(lambda m: m.get("id") == "r", within=2)
                    break
                except AssertionError:
                    continue
            time.sleep(2.5)                                       # through more renewals
            self.assertEqual(self.host.asked, ["after renewing"])

    def test_settings(self):
        a, _ = self.paired()
        a.hello(unb64(phone.load(phone.PAIRED)["key"]))
        a.say({"do": "settings", "id": "s"})
        self.assertEqual([s["name"] for s in a.next(lambda m: "settings" in m)["settings"]], ["voice", "voice_speed", "effort"])
        cases = [("voice", False, None), ("voice", "off", "That value is not allowed."), ("voice_speed", 1.5, None),
                 ("voice_speed", 3, "That value is not allowed."), ("voice_speed", 1.23, "That value is not allowed."),
                 ("effort", "max", None), ("effort", "most", "That value is not allowed."),
                 ("api_key", "x", "That setting cannot be changed from the phone.")]
        for i, (name, value, error) in enumerate(cases):
            a.say({"do": "set", "id": f"s{i}", "name": name, "value": value})
            self.assertEqual(a.next(lambda m: m.get("id") == f"s{i}")["error"], error, (name, value))
        self.assertEqual(self.host.set_to, [("voice", False), ("voice_speed", 1.5), ("effort", "max")])
        self.p.setting("voice", False)
        self.assertEqual(a.next(lambda m: "setting" in m), {"setting": {"name": "voice", "value": False}})

    def test_a_question_and_its_answer(self):
        a, _ = self.paired()
        a.hello(unb64(phone.load(phone.PAIRED)["key"]))
        qid = self.p.ask_question("May I delete it?", "rm -rf build")
        q = a.next(lambda m: m.get("question"))["question"]
        self.assertEqual((q["id"], q["detail"]), (qid, "rm -rf build"))
        a.say({"do": "answer", "id": "x1", "question": "other", "text": "yes"})
        self.assertEqual(a.next(lambda m: m.get("id") == "x1")["error"], "That question no longer waits.")
        a.say({"do": "answer", "id": "x2", "question": qid, "text": "yes"})
        self.assertIsNone(a.next(lambda m: m.get("id") == "x2")["error"])
        self.assertEqual(self.host.answered, [(qid, "yes")])

    def test_a_group_conversation(self):
        """Talking with several Peregrines at once: requests to both, notes of what the other heard and said."""
        a, _ = self.paired()
        all_ = a.hello(unb64(phone.load(phone.PAIRED)["key"]))
        self.assertEqual(all_["features"], ["note", "tasks", "speech"])
        a.say({"do": "ask", "id": "g1", "text": "What is on your list?", "with": ["Emma"]})
        a.next(lambda m: m.get("id") == "g1")
        self.assertEqual(self.host.others, ["Emma"])
        self.p.message("said", "What is on your list?", request="g1")
        self.assertEqual(a.next(lambda m: "message" in m)["message"]["request"], "g1")
        a.say({"do": "note", "id": "n1", "from": "Emma", "to": [], "text": "Mine has two tasks."})
        a.say({"do": "note", "id": "n1", "from": "Emma", "to": [], "text": "Mine has two tasks."})    # again: once only
        a.say({"do": "note", "id": "n2", "from": "Randy", "to": ["Emma"], "text": "Emma, book the train."})
        a.say({"do": "note", "id": "n3", "from": 3, "text": "x"})
        self.assertIsNone(a.next(lambda m: m.get("id") == "n2")["error"])
        self.assertEqual(a.next(lambda m: m.get("id") == "n3")["error"], "That note is not complete.")
        self.assertEqual(self.host.notes, [("Emma", [], "Mine has two tasks."), ("Randy", ["Emma"], "Emma, book the train.")])
        self.assertEqual(self.host.asked, ["What is on your list?"])            # a note is never carried out

    def test_a_message_is_read_aloud_in_its_own_voice(self):
        import base64
        a, code = self.paired()
        m = self.p.message("say", "The door is locked.")
        a.hello(unb64(phone.load(phone.PAIRED)["key"]))
        sizes, send = [], phone.Room.send
        sound = lambda: a.next(lambda x: "speech" in x)["speech"]
        with mock.patch.object(phone.Room, "send", lambda r, obj: (sizes.append(len(json.dumps(obj))), send(r, obj))[1]):
            a.say({"do": "speak", "id": "v1", "n": m["n"]})
            until(lambda: getattr(self.host, "aloud", None))
            rid, text, out = self.host.aloud
            self.assertEqual((rid, text), ("v1", "The door is locked."))
            first, second = os.urandom(25000), os.urandom(300)
            out(base64.b64encode(first).decode(), False)
            out(base64.b64encode(second).decode(), True)
            got = [sound() for _ in range(4)]
        self.assertEqual(b"".join(unb64(g["data"]) for g in got[:3]), first)
        self.assertEqual(([(g["more"], g["last"]) for g in got], unb64(got[3]["data"])),
                         ([(True, False), (True, False), (False, False), (False, True)], second))
        self.assertLess(max(sizes), phone.MOST)
        self.assertGreater(max(sizes), 15000)                                   # and none was cut once more
        a.say({"do": "speak", "id": "v2", "n": m["n"]})                         # stopped on the phone
        until(lambda: self.host.aloud[0] == "v2")
        a.say({"do": "hush", "id": "v2"})
        until(lambda: getattr(self.host, "hushed", "") == "v2")
        self.host.aloud[2](base64.b64encode(b"late").decode(), True)
        a.say({"do": "speak", "id": "v3", "n": 999})                            # there is no such message
        self.assertEqual(sound(), {"id": "v3", "data": None, "last": True})     # and nothing of v2
        said = self.p.message("said", "Lock the door.")
        a.say({"do": "speak", "id": "v4", "n": said["n"]})                      # Randy's own words
        self.assertIsNone(sound()["data"])
        a.say({"do": "speak", "id": "v5", "n": m["n"]})
        until(lambda: self.host.aloud[0] == "v5")
        a.close()                                                               # the phone is gone: no more work for it
        until(lambda: self.host.hushed == "v5")

    def test_the_task_list_comes_at_the_start_and_with_each_change(self):
        a, code = self.paired()
        k = unb64(phone.load(phone.PAIRED)["key"])
        tasks = lambda within=5: a.next(lambda x: "tasks" in x, within)["tasks"]
        a.hello(k)
        self.assertEqual(tasks(), {"list": [], "held": "", "keep": True})
        long = [{"n": n, "name": "n" * 89 + "é", "state": "waiting", "note": "ü" * 160} for n in range(1, 71)]
        self.host.sheet = {"list": long, "held": "", "keep": True}
        self.p.tasks_changed()
        self.assertEqual(tasks()["list"], long)                                 # the longest there can be, in parts
        self.p.tasks_changed()                                                  # nothing is new: nothing is sent
        with self.assertRaises(AssertionError):
            tasks(0.5)
        a.hello(k)                                                              # a new conversation: again, though it is the same
        self.assertEqual(tasks()["list"], long)

    def test_unpairing_cuts_the_phone_off(self):
        a, code = self.paired()
        out = []
        link = mock.Mock()
        link.send.side_effect = lambda *x: self.p.reload()
        phone.command(["unpair"], link, True, out.append)
        self.assertIn("Unpaired", out[0])
        self.assertIsNone(phone.load(phone.PAIRED))
        self.assertEqual(a.next(lambda m: "closed" in m or m.get("peer") is False).keys() & {"closed", "peer"} != set(), True)
        until(lambda: code["room"] not in self.relay.rooms, what="the room deleted")
        with self.assertRaises(Exception):
            self.app(code).next(lambda m: m.get("peer") is True, within=1)

    def test_unpairing_while_peregrine_is_not_running(self):
        a, code = self.paired()
        self.p.stop()
        out = []
        phone.command(["unpair"], None, False, out.append)
        self.assertIn("Unpaired: the phone", out[0])
        until(lambda: code["room"] not in self.relay.rooms)
        self.assertEqual(phone.identity()["bye"], [])


class CommandTest(unittest.TestCase):
    def setUp(self):
        SECRETS.clear()

    def test_relay_name_status_push_and_help(self):
        out = []
        self.assertIn("wss://", phone.command(["relay", "http://x"], None, False, out.append, secret=lambda _: KEY))
        self.assertIn("64", phone.command(["relay", "wss://x.example/v1"], None, False, out.append, secret=lambda _: "short"))
        self.assertIsNone(phone.command(["relay", "wss://x.example/v1"], None, False, out.append, secret=lambda _: KEY))
        self.assertEqual(phone.load(phone.RELAY), {"url": "wss://x.example/v1", "key": KEY})
        self.assertNotIn(KEY, "".join(out))
        phone.command(["name", "Studio", "Mac"], None, False, out.append)
        self.assertEqual(phone.identity()["name"], "Studio Mac")
        self.assertEqual(phone.command(["pair"], None, False, out.append), "Peregrine is not running: start it first")
        with tempfile.NamedTemporaryFile("w", suffix=".p8") as f:
            f.write("-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n")
            f.flush()
            self.assertIsNone(phone.command(["push", "ABCDE12345", "TEAM123456", f.name], None, False, out.append))
        phone.command(["status"], None, False, out.append)
        self.assertIn("Name: Studio Mac", out[-1])
        self.assertIn("Notifications: set up", out[-1])
        self.assertIn("--phone pair", phone.command(["what"], None, False, out.append))

    def test_the_secrets_fit_a_macs_keychain(self):
        """One entry has at most 1,000 plain characters there."""
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives import serialization
        p8 = ec.generate_private_key(ec.SECP256R1()).private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                                     serialization.NoEncryption()).decode()
        values = {phone.RELAY: {"url": "wss://abcdefghij.execute-api.eu-central-1.amazonaws.com/v1", "key": KEY},
                  phone.PUSH: {"key_id": "ABCDE12345", "team_id": "TEAM123456", "p8": p8},
                  phone.PAIRED: {"room": b64(os.urandom(16)), "token": b64(os.urandom(32)), "key": b64(os.urandom(32)),
                                 "name": "x" * 40, "push": "ab" * 100, "sandbox": True},
                  phone.ID: {"id": b64(os.urandom(16)), "name": "x" * 40, "bye": [[b64(os.urandom(16)), b64(os.urandom(32))]] * 5}}
        for name, v in values.items():
            phone.save(name, v)
            self.assertLessEqual(len(SECRETS[name]), 1000, name)

    def test_notifications_are_signed_and_sent_with_curl(self):
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives import serialization
        private = ec.generate_private_key(ec.SECP256R1())
        p8 = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        seen = {}

        def curl(args, input, **kw):
            seen.update(args=args, config=input)
            return mock.Mock(stdout='{"reason":"BadDeviceToken"}\n400')
        with mock.patch("subprocess.run", curl):
            status, reason = phone.apns({"key_id": "ABCDE12345", "team_id": "TEAM123456", "p8": p8}, "ab" * 32, True,
                                        "question", {"id": "ID1", "name": "Desk"})
        self.assertEqual((status, reason), (400, "BadDeviceToken"))
        self.assertEqual(seen["args"], ["curl", "--config", "-"])           # the token never on a command line
        c = seen["config"]
        self.assertIn('url = "https://api.sandbox.push.apple.com/3/device/' + "ab" * 32, c)
        self.assertIn("apns-collapse-id: question-ID1", c)
        self.assertIn(r'\"interruption-level\": \"time-sensitive\"', c)
        jwt = c.split("authorization: bearer ")[1].split('"')[0]
        head, claims, sig = jwt.split(".")
        self.assertEqual(json.loads(unb64(head)), {"alg": "ES256", "kid": "ABCDE12345"})
        self.assertEqual(json.loads(unb64(claims))["iss"], "TEAM123456")
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        raw = unb64(sig)
        private.public_key().verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
                                    f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))

    def test_settings_values(self):
        s = Host.SETTINGS
        self.assertTrue(phone.valid(s[1], 0.55) and phone.valid(s[1], 2) and not phone.valid(s[1], True))
        self.assertTrue(phone.valid(s[0], True) and not phone.valid(s[0], 1))
        self.assertTrue(phone.valid(s[2], "low") and not phone.valid(s[2], 1))


if __name__ == "__main__":
    unittest.main()
