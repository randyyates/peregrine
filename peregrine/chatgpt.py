"""Sign in with ChatGPT: Peregrine uses the user's own ChatGPT plan, without an API key.

The browser does the signing in, and Peregrine never sees the password. It gets tokens, which stay on this computer: in the keyring, or, where
that takes only short secrets, in a file that only the user can read. https://developers.openai.com/siwc/token-sharing-open-source"""
import base64, contextlib, fcntl, hashlib, http.server, json, os, secrets, threading, time, urllib.error, urllib.parse, urllib.request, uuid, webbrowser
from . import backends, keys

AUTH = "https://auth.openai.com"
API = "https://api.openai.com/v1"
AUTHORIZE, TOKEN, REVOKE = (f"{AUTH}/api/accounts/{path}" for path in ("authorize", "oauth/token", "oauth/revoke"))
CERTS = f"{AUTH}/.well-known/jwks.json"
USAGE = "https://chatgpt.com/settings/usage"
NEW = "dynamic_agent_client"                # the client id of a first sign-in; the answer brings this computer's own
PLAN = "chatgpt.tokens.use.direct"          # the permission to use the plan
SCOPE = f"openid profile email offline_access resource.invoke {PLAN}"
PORT, PATH = 1455, "/auth/callback"
WAIT = 300                                  # seconds to sign in
EARLY = 300                                 # seconds before a token ends at which it is renewed
NAME = "chatgpt"                            # in the keyring
FILE = os.path.join(os.path.dirname(keys.CONFIG), "chatgpt.json")
OVER = {"invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired", "refresh_token_invalidated", "refresh_token_reused"}
AGAIN = "Sign in with ChatGPT again: on the settings page, or with peregrine --sign-in"
PAGE = """<!doctype html><meta charset=utf-8><title>Peregrine</title><body style="font:18px system-ui;margin:15vh auto;max-width:28em;text-align:center">
<p>%s</p>"""

_now = {}                                   # the tokens in use, so that the keyring is not asked for each request
_signing = threading.Lock()


class SignedOut(RuntimeError):
    pass


def load():
    text = backends.load("system").secret_get(NAME)
    if not text:
        try:
            with open(FILE) as f:
                text = f.read()
        except OSError:
            return {}
    try:
        return json.loads(text)
    except ValueError:
        return {}


def store(record):
    text, keyring = json.dumps(record) if record else "", backends.load("system")
    try:
        keyring.secret_set(NAME, text)
        text = ""
    except ValueError:                      # the Mac's keychain takes 1000 characters at most
        keyring.secret_set(NAME, "")
    if not text:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(FILE)
        return
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    new = f"{FILE}.new"
    with contextlib.suppress(FileNotFoundError):
        os.unlink(new)
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(text)
    os.replace(new, FILE)


@contextlib.contextmanager
def alone():
    """One process and thread at a time: each renewal ends the renewal token before it."""
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    with open(f"{FILE}.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def account():
    """The email address (or "ChatGPT") that is signed in and may use its plan, or ""."""
    record = load()
    return (record.get("email") or "ChatGPT") if record.get("refresh_token") and PLAN in record.get("scopes", ()) else ""


def _post(url, **fields):
    """The JSON answer to a form. Raises RuntimeError, or SignedOut if the tokens no longer count. Neither shows a token."""
    try:
        with urllib.request.urlopen(url, urllib.parse.urlencode(fields).encode(), 30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            said = json.loads(e.read())
            said = said.get("error") or said.get("detail") or ""
            code = str(said.get("code") if isinstance(said, dict) else said)[:80]
        except (ValueError, AttributeError):
            code = ""
        if code in OVER:
            raise SignedOut(AGAIN) from None
        raise RuntimeError(f"OpenAI's sign-in answered HTTP {e.code} {code}".strip()) from None
    except (OSError, ValueError) as e:
        raise RuntimeError(f"OpenAI's sign-in could not be reached: {getattr(e, 'reason', e)}") from None


def token(refused=None):
    """An access token that still counts. refused: one that OpenAI did not take."""
    if _now.get("until", 0) - EARLY > time.time() and _now["access"] != refused:
        return _now["access"]
    with alone():
        record = load()
        if not record.get("refresh_token"):
            _now.clear()
            raise SignedOut(AGAIN)
        if record["access_token"] == refused or record["saved_at"] + record["expires_in"] - EARLY <= time.time():
            try:
                got = _post(TOKEN, grant_type="refresh_token", client_id=record["client_id"], refresh_token=record["refresh_token"], resource=API)
            except SignedOut:
                _now.clear()
                store({k: v for k, v in record.items() if k not in ("access_token", "refresh_token")})
                raise
            record.update({k: got[k] for k in ("access_token", "refresh_token", "id_token", "expires_in") if got.get(k)}, saved_at=time.time())
            store(record)
        _now.update(access=record["access_token"], until=record["saved_at"] + record["expires_in"])
        return _now["access"]


def _bytes(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _text(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def identity(token, client, nonce, certs):
    """What an ID token says of the user, once it is certain that OpenAI signed it for this sign-in (RS256). certs: OpenAI's public keys."""
    try:
        head, body, sign = token.split(".")
        about, said = json.loads(_bytes(head)), json.loads(_bytes(body))
        key = next(k for k in certs["keys"] if k["kid"] == about["kid"] and k["kty"] == "RSA")
        n, e = (int.from_bytes(_bytes(key[x]), "big") for x in "ne")
        size = (n.bit_length() + 7) // 8
        digest = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(f"{head}.{body}".encode()).digest()
        right = b"\0\1" + b"\xff" * (size - len(digest) - 3) + b"\0" + digest
        signed = about["alg"] == "RS256" and pow(int.from_bytes(_bytes(sign), "big"), e, n).to_bytes(size, "big") == right
        audience = said["aud"] if isinstance(said["aud"], list) else [said["aud"]]
        if signed and said["iss"] == AUTH and client in audience and said["exp"] > time.time() - 60 and said["nonce"] == nonce and said["sub"]:
            return said
    except (ValueError, KeyError, StopIteration, OverflowError, TypeError):
        pass
    raise RuntimeError("OpenAI's answer to the sign-in could not be verified")


def _answer(server, state, stop):
    """What the browser brings back to this computer after the sign-in."""
    got = {}

    class Page(http.server.BaseHTTPRequestHandler):
        timeout = 2                         # browsers also open connections that they do not use

        def log_message(self, *a):
            pass                            # the address holds the code

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            fields = dict(urllib.parse.parse_qsl(url.query))
            ours = url.path == PATH and secrets.compare_digest(fields.get("state", "").encode(), state.encode())
            if ours:
                got.update(fields)
            page = (PAGE % ("Back to Peregrine: you can close this tab." if ours else "This is not a sign-in that Peregrine is waiting for.")).encode()
            self.send_response(200 if ours else 404)
            for name, value in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", len(page)), ("Cache-Control", "no-store"),
                                ("Referrer-Policy", "no-referrer"), ("Connection", "close")):
                self.send_header(name, str(value))
            self.end_headers()
            self.wfile.write(page)
    server.RequestHandlerClass = Page
    server.timeout, end = 0.3, time.monotonic() + WAIT
    while not got:
        if stop():
            raise RuntimeError("The sign-in was stopped")
        if time.monotonic() > end:
            raise RuntimeError("Nobody signed in within five minutes")
        server.handle_request()
    return got


def sign_in(show=webbrowser.open, stop=lambda: False):
    """Open the browser for the user to sign in and allow the use of their plan, and wait for that. Returns the account's email address."""
    if not _signing.acquire(blocking=False):
        raise RuntimeError("A sign-in is under way in the browser")
    try:
        try:
            server = http.server.HTTPServer(("127.0.0.1", PORT), None)
        except OSError:                     # taken by another program
            server = http.server.HTTPServer(("127.0.0.1", 0), None)
        with server:
            with alone():
                old = load()
                if not old.get("ext_agent_host_id"):
                    old["ext_agent_host_id"] = uuid.uuid4().urn
                    store(old)
            state, nonce, proof = (secrets.token_urlsafe(32) for _ in range(3))
            back = f"http://127.0.0.1:{server.server_port}{PATH}"
            ask = {"client_id": old.get("client_id") or NEW, "ext_agent_host_id": old["ext_agent_host_id"], "response_type": "code",
                   "redirect_uri": back, "scope": SCOPE, "resource": API, "state": state, "nonce": nonce,
                   "code_challenge_method": "S256", "code_challenge": _text(hashlib.sha256(proof.encode()).digest())}
            if old.get("client_id"):
                ask.update({name: old[key] for name, key in (("id_token_hint", "id_token"), ("login_hint", "email")) if old.get(key)})
            else:
                ask["agent_name_hint"] = "Peregrine"
            show(f"{AUTHORIZE}?{urllib.parse.urlencode(ask)}")
            got = _answer(server, state, stop)
        if got.get("error"):
            raise RuntimeError("You did not allow it in the browser" if got["error"] == "access_denied" else f"OpenAI refused the sign-in: {got['error'][:80]}")
        client = got.get("client_id") or old.get("client_id")
        if not client or client == NEW or old.get("client_id") not in (None, client) or got.get("iss", AUTH) != AUTH or not got.get("code"):
            raise RuntimeError("OpenAI's answer to the sign-in does not fit this computer. Sign out, then sign in again")
        new = _post(TOKEN, grant_type="authorization_code", client_id=client, code=got["code"], code_verifier=proof, redirect_uri=back, resource=API)
        try:
            with urllib.request.urlopen(CERTS, timeout=30) as r:
                certs = json.load(r)
        except (OSError, ValueError) as e:
            raise RuntimeError(f"OpenAI's public keys could not be fetched: {e}") from None
        who = identity(new.get("id_token") or "", client, nonce, certs)
        if old.get("subject") not in (None, who["sub"]):
            raise RuntimeError("That is another ChatGPT account. Sign out first, then sign in with it")
        scopes = (new.get("scope") or got.get("scope") or "").split()
        if PLAN not in scopes or not new.get("refresh_token"):
            raise RuntimeError("This ChatGPT account did not allow Peregrine to use its plan")
        with alone():
            store({"email": who.get("email", ""), "issuer": who["iss"], "subject": who["sub"], "client_id": client,
                   "ext_agent_host_id": old["ext_agent_host_id"], "scopes": scopes, "saved_at": time.time(),
                   **{k: new[k] for k in ("id_token", "access_token", "refresh_token", "token_type", "expires_in") if k in new}})
            _now.clear()
        return who.get("email") or "ChatGPT"
    finally:
        _signing.release()


def sign_out():
    """Forget the account here, and have OpenAI end the tokens. Returns whether OpenAI confirmed that."""
    with alone():
        record = load()
        _now.clear()
        store({k: v for k, v in record.items() if k == "ext_agent_host_id"})
    if not record.get("refresh_token"):
        return True
    try:
        _post(REVOKE, token=record["refresh_token"], token_type_hint="refresh_token", client_id=record["client_id"])
        return True
    except RuntimeError:
        return False
