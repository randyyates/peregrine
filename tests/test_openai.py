"""OpenAI's models, through the ChatGPT sign-in and with an API key, against a stand-in for OpenAI on this computer."""
import base64, hashlib, json, os, random, stat, tempfile, threading, time, unittest, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from peregrine import backends, chatgpt, keys, planner, sight

b64 = lambda data: base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def prime(bits, rng):
    while True:
        n = rng.getrandbits(bits) | 1 | 3 << (bits - 2)
        if n % 65537 != 1 and all(n % p for p in (3, 5, 7, 11, 13, 17, 19, 23, 29)) and all(pow(a, n - 1, n) == 1 for a in (2, 3, 5, 7)):
            return n


class Keys:
    """An RSA key to sign ID tokens with, as OpenAI does."""
    def __init__(self, seed):
        rng = random.Random(seed)
        p, q = prime(512, rng), prime(512, rng)
        self.n, self.d = p * q, pow(65537, -1, (p - 1) * (q - 1))
        self.public = {"keys": [{"kty": "RSA", "kid": "one", "n": b64(self.n.to_bytes(128, "big")), "e": "AQAB"}]}

    def sign(self, said, **head):
        text = b64(json.dumps({"alg": "RS256", "kid": "one", **head}).encode()) + "." + b64(json.dumps(said).encode())
        info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(text.encode()).digest()
        padded = b"\0\1" + b"\xff" * (128 - len(info) - 3) + b"\0" + info
        return text + "." + b64(pow(int.from_bytes(padded, "big"), self.d, self.n).to_bytes(128, "big"))


KEYS, OTHERS = Keys(1), Keys(2)


class OpenAI(BaseHTTPRequestHandler):
    """Signs in, gives tokens and answers requests. say: what each answer does next, a list of texts, "think" (says nothing until let go), or an event."""
    protocol_version, disable_nagle_algorithm = "HTTP/1.1", True

    def log_message(self, *a): pass
    def handle(self):
        try:
            super().handle()
        except OSError:
            self.server.hung.set()          # Peregrine hung up

    def json(self, obj, status=200):
        data = json.dumps(obj).encode()
        self.send_response(status); self.send_header("Content-Length", str(len(data))); self.end_headers()
        self.wfile.write(data)

    def event(self, obj):
        data = b"event: x\ndata: " + json.dumps(obj).encode() + b"\n\n"
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data)); self.wfile.flush()

    def do_GET(self):
        self.server.tokens.append(self.headers.get("Authorization"))
        if self.path == "/jwks":
            return self.json(KEYS.public)
        self.json(self.server.models)

    def do_POST(self):
        s, raw = self.server, self.rfile.read(int(self.headers["Content-Length"]))
        if self.path in ("/token", "/revoke"):
            form = dict(urllib.parse.parse_qsl(raw.decode()))
            s.forms.append((self.path, form))
            if self.path == "/revoke":
                return self.json({})
            if s.refuse:
                return self.json({"error": s.refuse}, 400 if s.refuse in chatgpt.OVER else 503)
            s.n += 1
            return self.json({"access_token": f"access-{s.n}", "refresh_token": f"refresh-{s.n}", "token_type": "Bearer", "expires_in": 3600,
                              "scope": s.scope, **({"id_token": s.signer.sign({"iss": chatgpt.AUTH, "aud": form["client_id"], "exp": time.time() + 600,
                                                                               "nonce": s.nonce, "sub": s.who, "email": "someone@example.com"})}
                                                   if form["grant_type"] == "authorization_code" else {})})
        token, body = self.headers["Authorization"], json.loads(raw)
        s.tokens.append(token); s.bodies.append(body)
        if token == f"Bearer {s.expired}":
            return self.json({"detail": "not accepted"}, 401)
        if body.get("reasoning", {}).get("effort") in s.no_effort:
            return self.json({"error": {"message": "Unsupported value for reasoning.effort", "code": "unsupported_value"}}, 400)
        if s.error:
            return self.json({"error": s.error}, 429)
        self.send_response(200); self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
        self.event({"type": "response.created", "response": {"status": "in_progress"}})
        said, broken = "", False
        for part in s.say.pop(0) if s.say else ["click 1", " 2\ndo", "ne"]:
            if part == "think":
                s.thinking.set(); s.go.wait(5)
                for _ in range(20):         # what is written after the other side has gone fails in the end
                    self.event({"type": "response.in_progress"}); time.sleep(0.01)
            elif isinstance(part, dict):
                self.event(part); broken = True
            else:
                said += part
                self.event({"type": "response.output_text.delta", "delta": part})
        if not broken:
            for item in ({"type": "reasoning", "id": "r", "summary": [], "encrypted_content": "secret"}, {"type": "reasoning", "id": "r2", "summary": []},
                         {"type": "message", "id": "m", "role": "assistant", "status": "completed", "phase": "final_answer",
                          "content": [{"type": "output_text", "text": said, "annotations": []}]}):
                self.event({"type": "response.output_item.done", "item": item})
            self.event({"type": "response.completed", "response": {"usage": {
                "input_tokens": 5000, "input_tokens_details": {"cached_tokens": 4000}, "output_tokens": 30}}})
        self.wfile.write(b"0\r\n\r\n")


class Case(unittest.TestCase):
    def setUp(self):
        self.server = s = ThreadingHTTPServer(("127.0.0.1", 0), OpenAI)
        s.daemon_threads = True
        s.tokens, s.bodies, s.forms, s.say, s.n, s.no_effort, s.error, s.refuse, s.expired = [], [], [], [], 0, (), None, None, None
        s.scope, s.nonce, s.who, s.signer = chatgpt.SCOPE, None, "user-1", KEYS
        s.thinking, s.go, s.hung = threading.Event(), threading.Event(), threading.Event()
        s.models = {"models": [{"slug": "gpt-6.3-astra", "display_name": "GPT-6.3 Astra", "visibility": "list"},
                               {"slug": "gpt-6.2-sol", "display_name": "GPT-6.2 Sol", "visibility": "list"}, {"slug": "inner", "visibility": "hide"}]}
        threading.Thread(target=s.serve_forever, args=(0.01,), daemon=True).start()
        self.url = f"http://127.0.0.1:{s.server_port}"
        self.dir = tempfile.TemporaryDirectory()
        file = os.path.join(self.dir.name, "deep", "chatgpt.json")
        for name, value in (("TOKEN", self.url + "/token"), ("REVOKE", self.url + "/revoke"), ("CERTS", self.url + "/jwks"), ("API", self.url + "/v1"),
                            ("FILE", file), ("PORT", 0)):
            p = mock.patch.object(chatgpt, name, value); p.start(); self.addCleanup(p.stop)
        backends.load("system").secret_set("chatgpt", ""); chatgpt._now.clear()
        self.addCleanup(lambda: (backends.load("system").secret_set("chatgpt", ""), backends.load("system").secret_set("openai", ""), chatgpt._now.clear()))

    def tearDown(self):
        self.server.go.set()
        self.server.shutdown(); self.server.server_close(); self.dir.cleanup()

    def browser(self, **change):
        """The user, who allows it (or what change says instead). The address that was opened is kept in self.asked."""
        def visit(address):
            self.asked = ask = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(address).query))
            self.server.nonce = ask["nonce"]
            back = {"code": "abc", "state": ask["state"], "client_id": "oaiapp_1" if ask["client_id"] == chatgpt.NEW else ask["client_id"], **change}
            back = {k: v for k, v in back.items() if v}
            threading.Thread(target=self.open, args=(f"{ask['redirect_uri']}?{urllib.parse.urlencode(back)}",), daemon=True).start()
        return visit

    def open(self, url):
        try:
            with urllib.request.urlopen(url) as r:
                self.page = r.read().decode()
        except OSError:
            pass


class SignInTest(Case):
    def test_signing_in(self):
        self.assertEqual(chatgpt.account(), "")
        self.assertEqual(chatgpt.sign_in(self.browser()), "someone@example.com")
        self.assertEqual(chatgpt.account(), "someone@example.com")
        self.assertEqual((self.asked["client_id"], self.asked["agent_name_hint"], self.asked["code_challenge_method"], self.asked["resource"]),
                         ("dynamic_agent_client", "Peregrine", "S256", chatgpt.API))
        self.assertTrue(self.asked["redirect_uri"].startswith("http://127.0.0.1:") and self.asked["ext_agent_host_id"].startswith("urn:uuid:"))
        path, form = self.server.forms[0]
        self.assertEqual((form["client_id"], form["code"], form["redirect_uri"]), ("oaiapp_1", "abc", self.asked["redirect_uri"]))
        self.assertEqual(b64(hashlib.sha256(form["code_verifier"].encode()).digest()), self.asked["code_challenge"])
        self.assertEqual(chatgpt.token(), "access-1")
        self.assertIn("Back to Peregrine", self.page)

    def test_an_answer_that_is_not_the_users(self):
        """Another page on this computer sends one too: only the one with the state of this sign-in counts."""
        real = self.browser()
        def visit(address):
            back = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(address).query))["redirect_uri"]
            threading.Thread(target=lambda: (self.open(f"{back}?code=evil&state=x&client_id=y"), real(address)), daemon=True).start()
        chatgpt.sign_in(visit)
        self.assertEqual([f["code"] for _, f in self.server.forms], ["abc"])

    def test_what_does_not_count_as_signed_in(self):
        def no(says, browser=None, **server):
            before = {name: getattr(self.server, name) for name in server}
            vars(self.server).update(server)
            with self.assertRaisesRegex(RuntimeError, says):
                chatgpt.sign_in(browser or self.browser())
            self.assertEqual(chatgpt.account(), "")
            vars(self.server).update(before)
        no("did not allow", self.browser(error="access_denied", code=None))
        no("does not fit", self.browser(client_id=None))
        no("does not fit", self.browser(iss="https://elsewhere.example"))
        no("could not be verified", signer=OTHERS)
        no("did not allow Peregrine to use its plan", scope="openid email")
        no("HTTP 503", refuse="busy")
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            chatgpt.sign_in(lambda url: None, stop=lambda: True)

    def test_an_id_token_must_be_right_in_every_part(self):
        good = {"iss": chatgpt.AUTH, "aud": "c", "exp": time.time() + 60, "nonce": "n", "sub": "u"}
        self.assertEqual(chatgpt.identity(KEYS.sign(good), "c", "n", KEYS.public)["sub"], "u")
        for bad in (KEYS.sign({**good, "aud": "d"}), KEYS.sign({**good, "nonce": "m"}), KEYS.sign({**good, "exp": 5}), KEYS.sign({**good, "iss": "x"}),
                    KEYS.sign(good, alg="none"), KEYS.sign(good, kid="two"), KEYS.sign(good)[:-6] + "AAAAAA", OTHERS.sign(good), "", "a.b.c"):
            with self.assertRaises(RuntimeError):
                chatgpt.identity(bad, "c", "n", KEYS.public)

    def test_a_token_is_renewed_before_it_ends_and_only_once(self):
        chatgpt.sign_in(self.browser())
        record = chatgpt.load()
        chatgpt.store({**record, "saved_at": time.time() - 3400})
        chatgpt._now.clear()
        got = []
        threads = [threading.Thread(target=lambda: got.append(chatgpt.token())) for _ in range(5)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(set(got), {"access-2"})
        form = self.server.forms[1][1]
        self.assertEqual((form["grant_type"], form["refresh_token"], form["client_id"], len(self.server.forms)), ("refresh_token", "refresh-1", "oaiapp_1", 2))
        self.assertEqual(chatgpt.load()["refresh_token"], "refresh-2")

    def test_when_a_token_cannot_be_renewed(self):
        chatgpt.sign_in(self.browser())
        self.server.refuse = "busy"                     # for the moment: nothing is thrown away
        with self.assertRaisesRegex(RuntimeError, "503"):
            chatgpt.token("access-1")
        self.assertTrue(chatgpt.account())
        self.server.refuse = "refresh_token_expired"    # for good
        with self.assertRaisesRegex(chatgpt.SignedOut, "again"):
            chatgpt.token("access-1")
        self.assertEqual(chatgpt.account(), "")
        self.server.refuse = None                       # the same account signs in again under the same client id
        chatgpt.sign_in(self.browser())
        self.assertEqual((self.asked["client_id"], self.asked["login_hint"], "agent_name_hint" in self.asked), ("oaiapp_1", "someone@example.com", False))
        self.server.who = "user-2"
        with self.assertRaisesRegex(RuntimeError, "another ChatGPT account"):
            chatgpt.sign_in(self.browser())

    def test_signing_out(self):
        chatgpt.sign_in(self.browser())
        host = chatgpt.load()["ext_agent_host_id"]
        self.assertTrue(chatgpt.sign_out())
        self.assertEqual((self.server.forms[-1][0], self.server.forms[-1][1]["token"]), ("/revoke", "refresh-1"))
        self.assertEqual(chatgpt.load(), {"ext_agent_host_id": host})
        with self.assertRaises(chatgpt.SignedOut):
            chatgpt.token()

    def test_where_the_keyring_takes_only_short_secrets(self):
        system = backends.load("system")
        real = system.secret_set
        def short(vendor, key):
            if len(key) > 1000:
                raise ValueError("too long")
            real(vendor, key)
        with mock.patch.object(system, "secret_set", short):
            chatgpt.store({"ext_agent_host_id": "short"})
            chatgpt.store({"refresh_token": "x" * 2000, "client_id": "c", "scopes": [chatgpt.PLAN]})
            self.assertEqual(stat.S_IMODE(os.stat(chatgpt.FILE).st_mode), 0o600)
            self.assertEqual(chatgpt.account(), "ChatGPT")
            chatgpt.sign_out()
            self.assertFalse(os.path.exists(chatgpt.FILE))


class AnswerTest(Case):
    def planner(self, key="k", model="gpt-6.3-astra", effort="low"):
        p = planner.OpenAI(model, self.url + "/v1", key, effort=effort)
        self.addCleanup(p.close)
        return p

    def ask(self, p, text="hi", jpeg=b"jpg", cancelled=lambda: False):
        lines = []
        p.ask(text, jpeg, lines.append, cancelled)
        return lines

    def test_a_conversation(self):
        p = self.planner()
        self.assertEqual([self.ask(p), self.ask(p, "again")], [["click 1 2", "done"]] * 2)
        one, two = self.server.bodies
        self.assertEqual((one["store"], one["stream"], one["reasoning"], set(one)), (False, True, {"effort": "low"},
                                                                                     {"model", "input", "stream", "store", "reasoning"}))
        self.assertEqual((one["input"][0]["role"], one["input"][0]["content"][0]["text"]), ("developer", p.prompt))
        self.assertEqual(one["input"][1]["content"], [{"type": "input_image", "image_url": "data:image/jpeg;base64,anBn", "detail": "original"},
                                                      {"type": "input_text", "text": "hi"}])
        self.assertEqual(two["input"][:2], one["input"])                # an unchanged beginning, for the cache
        self.assertEqual([i.get("encrypted_content") or i["role"] for i in two["input"][2:]], ["secret", "assistant", "user"])
        self.assertEqual((p.used, p.spent()), (5030, "new 1000, written 0, cached 4000, out 30"))
        self.assertEqual(self.server.tokens, ["Bearer k"] * 2)

    def test_the_users_rules_reach_it_with_every_request(self):
        """Each request starts on a clean page, with the rules and the index of the vault at its head, and a rule changed since then."""
        rules = ["Your rules:\n1. Speak softly.\n"]
        with mock.patch.object(planner.Planner, "note", staticmethod(lambda: rules[0])):
            p = self.planner()
            for text in ("one", "two"):
                p.begin()
                self.ask(p, text)
            rules[0] = "Your rules:\n1. Speak up.\n"
            p.begin()
            self.ask(p, "three")
            self.ask(p, "three, next step")
            p.rest()
        heads = [b["input"][0] for b in self.server.bodies]
        self.assertEqual([h["role"] for h in heads], ["developer"] * 4)
        self.assertEqual(heads[0], heads[1])                            # word for word, for the cache
        self.assertEqual(heads[0]["content"][0]["text"], f"{p.prompt}\n\nYour rules:\n1. Speak softly.\n")
        self.assertIn("1. Speak up.", heads[2]["content"][0]["text"])
        self.assertEqual([len(b["input"]) for b in self.server.bodies], [2, 2, 2, 5])        # nothing of the request before

    def test_words_are_spoken_while_the_rest_is_still_being_written(self):
        self.server.say = [['say "Right a', 'way, sir."\n', "think", "click 1 2\n"]]
        p, heard = self.planner(), []
        t = threading.Thread(target=lambda: p.ask("hi", None, heard.append, lambda: False))
        t.start()
        self.assertTrue(self.server.thinking.wait(3))
        end = time.monotonic() + 1
        while not heard and time.monotonic() < end:
            time.sleep(0.005)
        self.assertEqual(heard, ['say "Right away, sir."'])
        self.server.go.set(); t.join()
        self.assertEqual(heard[1:], ["click 1 2"])

    def test_talking_over_it_frees_the_model_at_once(self):
        """Also while OpenAI is still thinking and has written nothing."""
        for before, text in (([], "(stopped)"), (['say "One moment."\n'], 'say "One moment."\n')):
            self.server.thinking.clear(); self.server.go.clear()
            self.server.say = [[*before, "think"]]
            p, stop, heard = self.planner(), threading.Event(), []
            t = threading.Thread(target=lambda: p.ask("half a sen", b"jpg", heard.append, stop.is_set))
            t.start()
            self.assertTrue(self.server.thinking.wait(3)); time.sleep(0.05)
            begun = time.monotonic(); stop.set(); t.join(2)
            self.assertLess(time.monotonic() - begun, 0.3)
            asked = len(self.server.bodies)
            self.assertEqual(self.ask(p, "half a sentence"), ["click 1 2", "done"])         # the same conversation goes on
            self.assertEqual(len(self.server.bodies), asked + 1)                            # and nothing was sent twice
            sent = self.server.bodies[-1]["input"]
            self.assertEqual(sent[2]["content"][0]["text"], text)
            self.assertEqual([c["type"] for c in sent[1]["content"]], ["input_text"] if not before else ["input_image", "input_text"])

    def test_the_plans_token_is_renewed_when_it_is_refused(self):
        chatgpt.sign_in(self.browser())
        self.server.expired = "access-1"
        p = planner.make("chatgpt:gpt-6.3-astra")
        self.addCleanup(p.close)
        self.assertIsInstance(p, planner.OpenAI)
        self.assertEqual(self.ask(p), ["click 1 2", "done"])
        self.assertEqual(self.server.tokens[-2:], ["Bearer access-1", "Bearer access-2"])
        self.server.expired, self.server.refuse = "access-2", "refresh_token_invalidated"
        with self.assertRaisesRegex(RuntimeError, "Sign in with ChatGPT again"):
            self.ask(p)

    def test_the_limits_of_the_plan_are_told_in_words(self):
        over = {"code": "subscription_sharing_usage_limit_exceeded", "message": "x"}
        self.server.say = [[{"type": "response.failed", "response": {"error": over}}]]
        with self.assertRaisesRegex(RuntimeError, "reached its usage limit"):
            self.ask(self.planner())
        self.server.error = over
        with self.assertRaisesRegex(RuntimeError, "reached its usage limit"):
            self.ask(self.planner())

    def test_answers_that_fail(self):
        for event, says in (({"type": "error", "error": {"code": "server_error", "message": "oops"}}, "oops"),
                            ({"type": "response.refusal.done"}, "declined"),
                            ({"type": "response.incomplete", "response": {"incomplete_details": {"reason": "content_filter"}}}, "content_filter"),
                            ({"type": "response.in_progress"}, "broke off")):
            self.server.say = [[event]]
            p = self.planner()
            with self.assertRaisesRegex(RuntimeError, says):
                self.ask(p)
            self.assertEqual(self.ask(p), ["click 1 2", "done"])        # a new conversation

    def test_levels_of_effort_that_a_model_lacks(self):
        self.server.no_effort = ("max", "high")
        p = self.planner(model="gpt-5", effort="max")
        self.ask(p); self.ask(p)
        self.assertEqual([b.get("reasoning") for b in self.server.bodies], [{"effort": "max"}, {"effort": "high"}, None, None])
        self.assertEqual(self.server.bodies[0]["input"][1]["content"][0]["detail"], "high")


class ChoiceTest(Case):
    CLAUDE = staticmethod(lambda: [{"value": "opus", "displayName": "Opus 5.6", "resolvedModel": "claude-opus-5-6"}])

    def specs(self):
        vendors = {k: v for k, v in planner.VENDORS.items() if k in ("chatgpt", "openai")}
        vendors["openai"] = (self.url + "/v1", "OPENAI_API_KEY")
        with mock.patch.dict(planner.VENDORS, vendors, clear=True), mock.patch.dict(os.environ):
            os.environ.pop("OPENAI_API_KEY", None)
            return planner.available(["chatgpt", "openai"], claude=self.CLAUDE)

    def test_astra_is_offered_beside_claude_once_there_is_a_way_to_it(self):
        found, problems = self.specs()
        self.assertEqual(([m["spec"] for m in found], problems), (["claude:opus"], []))
        chatgpt.sign_in(self.browser())
        found, _ = self.specs()
        self.assertEqual([(m["spec"], m["name"]) for m in found], [("claude:opus", "Opus 5.6"), ("chatgpt:gpt-6.3-astra", "GPT-6.3 Astra (ChatGPT plan)"),
                                                                   ("chatgpt:gpt-6.2-sol", "GPT-6.2 Sol (ChatGPT plan)")])
        self.assertEqual(planner.newest_opus(found), "claude:opus")     # Claude stays the default
        chatgpt.sign_out()
        backends.load("system").secret_set("openai", "sk-test")
        self.server.models = {"data": [{"id": "gpt-6.3-astra"}]}
        found, _ = self.specs()
        self.assertEqual([(m["spec"], m["name"]) for m in found][1:], [("openai:gpt-6.3-astra", "GPT-6.3 Astra (API key)")])
        self.assertEqual(self.server.tokens[-1], "Bearer sk-test")

    def test_claude_is_the_default(self):
        self.assertEqual(keys.DEFAULTS["model"], "claude:opus")

    def test_without_a_sign_in_it_says_what_to_do(self):
        with self.assertRaisesRegex(ValueError, "Sign in with ChatGPT"):
            planner.make("chatgpt:gpt-6.3-astra")

    def test_the_size_of_its_screenshots(self):
        for spec in ("chatgpt:gpt-6.3-astra", "openai:gpt-6.3-astra"):
            self.assertEqual(sight.frame((0, 0, 2560, 1440), sight.limits(spec)), (1600, 900))
        self.assertEqual(sight.limits("openai:gpt-5"), sight.OTHER)


class SettingsTest(unittest.TestCase):
    def setUp(self):
        from PySide6 import QtWidgets
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        from peregrine.app import COLORS
        from peregrine.gui import Window
        no, self.asked = lambda *a: None, []
        self.w = Window(COLORS, no, no, no, no, dict(keys.DEFAULTS), no, accounts=lambda *a: self.asked.append(a))

    def test_signing_in_and_out(self):
        w = self.w
        self.assertIn("scheduled tasks", w.plan.text())                 # what the plan is used for, before the user agrees
        self.assertEqual(w.sign.text(), "Continue with ChatGPT")
        w.sign.click()
        w.account({"busy": True})
        self.assertFalse(w.sign.isEnabled())
        w.account({"plan": "someone@example.com", "new": True, "changed": True})
        self.assertIn("Got it", [b.text() for b in w.welcome.buttons()])
        w.welcome.close()
        self.assertIn("someone@example.com", w.plan.text())
        self.assertNotIn("Using ChatGPT plan", w.plan.text())           # Claude is still in use
        w.set_option("model", "chatgpt:gpt-6.3-astra")
        self.assertIn("Using ChatGPT plan", w.plan.text())
        self.assertIn("chatgpt.com/settings/usage", w.plan.text())
        self.assertEqual(w.model.spec(w.model.currentText()), "chatgpt:gpt-6.3-astra")
        w.sign.click()
        self.assertEqual(self.asked, [("in",), ("out",)])

    def test_an_api_key(self):
        from PySide6 import QtWidgets
        with mock.patch.object(QtWidgets.QInputDialog, "getText", return_value=(" sk-1 ", True)) as box:
            self.w.key.click()
        self.assertEqual(box.call_args[0][3], QtWidgets.QLineEdit.Password)
        with mock.patch.object(QtWidgets.QInputDialog, "getText", return_value=("", False)):
            self.w.key.click()                                          # Cancel removes nothing
        self.assertEqual(self.asked, [("key", "sk-1")])
        self.w.account({"key": True})
        self.assertIn("saved", self.w.key.text())


if __name__ == "__main__":
    unittest.main()
