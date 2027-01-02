import os
import json, queue, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import actions, planner


class Server(BaseHTTPRequestHandler):
    protocol_version, disable_nagle_algorithm = "HTTP/1.1", True
    seen, ports = [], set()
    def log_message(self, *a): pass
    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass                        # a turn ended early hangs up on the rest of the reply
    def chunk(self, obj, end=False):
        data = b"data: " + (obj if isinstance(obj, bytes) else json.dumps(obj).encode()) + b"\n\n"
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data) + (b"0\r\n\r\n" if end else b""))
        self.wfile.flush()
    def json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/api/tags":
            self.json(self.server.tags if self.server.tags is not None else {"models": [
                {"name": "local-vision", "model": "local-vision",
                 "capabilities": ["completion", "vision", "tools"],
                 "details": {"parameter_size": "27B", "context_length": 262144}},
                {"name": "text-only", "model": "text-only", "capabilities": ["completion", "tools"]},
                {"name": "legacy:cloud", "model": "legacy:cloud", "remote_host": "https://ollama.com"},
                {"name": "unknown-local", "model": "unknown-local"}
            ]})
            return
        self.json({"data": []})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/show":
            self.json(getattr(self.server, "details", {}).get(body["model"], {"capabilities": ["completion"]}))
            return
        self.seen.append((self.path, dict(self.headers), body))
        self.ports.add(self.client_address[1])
        if body["model"] == "stall" and not self.server.waiting.is_set():
            self.server.waiting.set()
            self.server.release.wait(3)
            return
        if body["model"] == "plain" and "reasoning_effort" in body:
            data = b'{"error": {"message": "Unsupported parameter: reasoning_effort"}}'
            self.send_response(400); self.send_header("Content-Length", str(len(data))); self.end_headers()
            return self.wfile.write(data)
        self.send_response(200); self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
        if self.path.endswith("/messages"):
            asked = 1000 * len(body["messages"])
            self.chunk({"type": "message_start", "message": {"usage": {
                "input_tokens": 5, "cache_read_input_tokens": asked - 5, "cache_creation_input_tokens": 0, "output_tokens": 1}}})
            self.chunk({"type": "content_block_start", "content_block": {"type": "thinking", "thinking": ""}})
            self.chunk({"type": "content_block_delta", "delta": {"type": "signature_delta", "signature": "sig"}})
            self.chunk({"type": "content_block_start", "content_block": {"type": "text", "text": ""}})
            for t in ("click 1", " 2\ndo", "ne"):
                self.chunk({"type": "content_block_delta", "delta": {"type": "text_delta", "text": t}})
            self.chunk({"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 20}})
            self.chunk({"type": "message_stop"}, end=True)
        else:
            for t in ("click 1", " 2\ndo", "ne"):
                self.chunk({"choices": [{"delta": {"content": t}}]})
            self.chunk({"choices": [], "usage": {"prompt_tokens": 700, "completion_tokens": 9}})
            self.chunk(b"[DONE]", end=True)



class ModelsServer(ThreadingHTTPServer):
    def __init__(self, *args, **kwargs):
        self.tags = self.details = None
        super().__init__(*args, **kwargs)


class LinesTest(unittest.TestCase):
    def lines(self, *deltas):
        class Fake(planner.Planner):
            def _open(self): pass
            def _shut(self): pass
            def _send(self, text, jpeg, ended): yield from deltas
        got = []
        Fake("x").ask("hi", None, got.append, lambda: False)
        return got

    def test_it_never_marks_what_scrolls_in_its_own_window(self):
        """Its next answer scrolls the conversation, and the mark is then on something else."""
        self.assertRegex(planner.PROMPT, r"Never mark the conversation in your own window")

    def test_a_line_break_inside_quotes_stays_in_the_command(self):
        self.assertEqual(self.lines('write 1 2 "A line\nand ', 'more" large\nsay "ok"\ndone'),
                         ['write 1 2 "A line\\nand more" large', 'say "ok"', "done"])
        self.assertEqual(actions.parse(self.lines('write 1 2 "A\nB" white\n')[0])[1][2], "A\nB")

    def test_a_new_conversation_starts_from_nothing(self):
        class Fake(planner.Planner):
            def _open(self): pass
            def _shut(self): pass
            def _send(self, text, jpeg, ended):
                self._usage({"input_tokens": 900, "output_tokens": 3})
                yield "done"
        p = Fake("x")
        p.ask("hi", None, lambda l: True, lambda: False)
        self.assertEqual(p.used, 903)
        p.close()
        p._ensure()
        self.assertEqual((p.used, p.context()), (None, ""))

    def test_a_stray_quote_does_not_swallow_everything(self):
        got = self.lines('say "oops\nclick 1 2\nclick 3 4\nclick 5 6\nclick 7 8\nclick 9 9\ndone\n')
        self.assertIn("done", got)
        self.assertIn("click 9 9", got)


class PlannerTest(unittest.TestCase):
    def setUp(self):
        self.server = ModelsServer(("127.0.0.1", 0), Server)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        Server.seen.clear(); Server.ports.clear()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close()

    def ask(self, p, text="hi", keep=True):
        lines = []
        p.ask(text, b"jpg", lambda l: lines.append(l) or keep, lambda: False)
        return lines

    def test_stale_request_does_not_wait_for_headers(self):
        for kind in (planner.Anthropic, planner.OpenAICompatible):
            self.server.waiting, self.server.release = threading.Event(), threading.Event()
            extra = ["custom"] if kind is planner.OpenAICompatible else []
            p = kind("stall", self.url, "key", *extra)
            self.addCleanup(p.close)
            started = time.monotonic()
            try:
                p.ask("obsolete", b"old", self.fail, self.server.waiting.is_set)
                self.assertLess(time.monotonic() - started, 1)
                self.assertEqual(p.messages, [])
            finally:
                self.server.release.set()
            self.assertEqual(self.ask(p), ["click 1 2", "done"])

    def test_anthropic(self):
        p = planner.Anthropic("claude-sonnet-5-5", self.url, "k")
        self.assertEqual(self.ask(p), ["click 1 2", "done"])
        self.assertEqual(self.ask(p, "again"), ["click 1 2", "done"])
        path, headers, body = Server.seen[1]
        self.assertEqual((path, headers["x-api-key"]), ("/v1/messages", "k"))
        self.assertEqual(body["thinking"], {"type": "between_tools"})
        self.assertEqual([m["role"] for m in body["messages"]], ["user", "assistant", "user"])
        self.assertEqual(body["messages"][1]["content"][0], {"type": "thinking", "thinking": "", "signature": "sig"})
        self.assertEqual(len(Server.ports), 1)      # one connection, reused

    def test_it_knows_how_large_the_conversation_is(self):
        p = planner.Anthropic("m", self.url, "k")
        self.assertEqual(p.context(), "")                       # nothing known before the first reply
        self.ask(p)
        self.assertEqual(p.used, 1020)                          # all it read, and all it wrote: output counted once
        self.ask(p, "again")
        self.assertEqual(p.used, 3020)
        p.window = 200000
        self.assertIn("3,020 tokens of the 200,000 that fit (1%)", p.context())
        o = planner.OpenAICompatible("m", self.url, "k", "ollama")
        self.ask(o)
        self.assertEqual(o.used, 709)
        self.assertIn("709 tokens, ", o.context())               # no window known: only the size

    def test_the_claude_command_tells_the_window_too(self):
        class Pipe:
            def __init__(self, events): self.lines = [json.dumps(e) + "\n" for e in events]
            def __iter__(self): return iter(self.lines)
        p = planner.ClaudeCLI.__new__(planner.ClaudeCLI)
        p.used, p.window, p.usage = None, None, {}
        p.p = type("P", (), {"stdin": type("S", (), {"write": lambda s, x: None, "flush": lambda s: None})(),
                             "stdout": Pipe([
            {"type": "stream_event", "event": {"type": "message_start", "message": {"usage": {
                "input_tokens": 2, "cache_creation_input_tokens": 3482, "cache_read_input_tokens": 10000, "output_tokens": 1}}}},
            {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "done"}}},
            {"type": "stream_event", "event": {"type": "message_delta", "usage": {"output_tokens": 4}}},
            {"type": "result", "modelUsage": {"claude-sonnet-5-6": {"contextWindow": 1000000}}}])})()
        self.assertEqual("".join(p._send("hi", None, None)), "done")
        self.assertEqual((p.used, p.window), (13488, 1000000))

    def claude(self, *turns):
        """The claude command: writes these events for each request, or waits to be interrupted where a turn has "HANG"."""
        inbox, sent = queue.Queue(), []
        class In:
            def write(self, line): sent.append(json.loads(line)); inbox.put(sent[-1])
            def flush(self): pass
        def out():
            for events in turns:
                while inbox.get()["type"] != "user":
                    pass                    # an interruption that came too late
                for e in events:
                    if e == "HANG":
                        while inbox.get(timeout=3)["type"] != "control_request":
                            pass
                        e = {"type": "result", "subtype": "error_during_execution", "is_error": True}
                    yield json.dumps(e) + "\n"
        p = planner.ClaudeCLI.__new__(planner.ClaudeCLI)
        p.used = p.window = None
        p.lock, p.up, p.wanted, p.usage = threading.Lock(), True, 0, {}
        p.p = type("P", (), {"stdin": In(), "stdout": out(), "poll": lambda s: None})()
        return p, sent

    @staticmethod
    def text(t):
        return {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": t}}}

    def test_a_request_that_was_dropped_stops_the_claude_command_at_once(self):
        for before in ([], [self.text("click 1 2\n")]):          # nothing written yet, or a line that waits for the go-ahead
            p, sent = self.claude([*before, "HANG"], [self.text("done"), {"type": "result"}])
            dropped, got = threading.Event(), []
            threading.Timer(0.05, dropped.set).start()
            p.ask("half a sen", None, lambda line: not dropped.wait(3), dropped.is_set)
            self.assertEqual([s["type"] for s in sent], ["user", "control_request"])
            self.assertEqual(sent[1]["request"], {"subtype": "interrupt"})
            p.ask("half a sentence", None, got.append, lambda: False)      # the same conversation goes on
            self.assertEqual((got, p.up), (["done"], True))

    def test_what_was_begun_is_read_to_the_end(self):
        """The conversation must keep what has been done or said."""
        p, sent = self.claude([self.text("click 1 2\n"), self.text("done"), {"type": "result"}])
        stop = threading.Event()
        def line(_):
            stop.set()
            time.sleep(0.1)
        p.ask("do it", None, line, stop.is_set)
        self.assertEqual([s["type"] for s in sent], ["user"])

    def test_the_subscription_lists_what_the_model_picker_shows(self):
        """claude_models asks the claude command as its /model picker does, with no model request: a fake command
        that answers the control request "initialize"."""
        import sys, tempfile
        script = os.path.join(tempfile.mkdtemp(), "claude")
        with open(script, "w") as f:
            f.write("import json, sys\n"
                    "ask = json.loads(sys.stdin.readline())\n"
                    "assert ask['request']['subtype'] == 'initialize' and '--model' not in sys.argv\n"
                    "print(json.dumps({'type': 'system', 'subtype': 'hook_started'}))\n"
                    "print(json.dumps({'type': 'control_response', 'response': {'subtype': 'success', 'request_id': ask['request_id'],"
                    " 'response': {'models': [{'value': 'default', 'displayName': 'Default (recommended)'},"
                    " {'value': 'opus', 'displayName': 'Opus 5.6', 'resolvedModel': 'claude-opus-5-6'},"
                    " {'value': 'claude-opus-5-5', 'displayName': 'Opus 5.5', 'resolvedModel': 'claude-opus-5-5'}]}}}))\n"
                    "sys.stdout.flush(); sys.stdin.read()\n")
        got = planner.claude_models((sys.executable, script))
        self.assertEqual([m["value"] for m in got], ["opus", "claude-opus-5-5"])        # "default" is a second name for one
        models, problems = planner.available([], claude=lambda: got)
        self.assertEqual((models[0], problems), ({"spec": "claude:opus", "name": "Opus 5.6", "model": "claude-opus-5-6"}, []))

    def test_the_default_is_the_newest_opus(self):
        def m(spec, model):
            return {"spec": spec, "name": spec, "model": model}
        self.assertEqual(planner.newest_opus([m("claude:sonnet", "claude-sonnet-5-6"), m("claude:claude-opus-5-5", "claude-opus-5-5"),
                                              m("claude:opus", "claude-opus-5-6"), m("claude:claude-opus-4-8", "claude-opus-4-8")]),
                         "claude:opus")
        self.assertEqual(planner.newest_opus([m("claude:opus", "claude-opus-5-6"), m("claude:claude-opus-5-10", "claude-opus-5-10")]),
                         "claude:claude-opus-5-10")         # 5.10 is newer than 5.6
        self.assertEqual(planner.newest_opus([m("claude:claude-opus-5-6", "claude-opus-5-6"), m("claude:opus", "claude-opus-5-6")]),
                         "claude:opus")                     # the same model: its short name
        self.assertIsNone(planner.newest_opus([m("ollama:qwen3:14b", "qwen3:14b")]))
        self.assertEqual(planner.version("claude-haiku-4-5-20251001"), (4, 5))
        self.assertEqual(planner.version("Opus 5"), (5, 0))

    def test_openai_compatible_retries_without_effort(self):
        p = planner.OpenAICompatible("plain", self.url, "k", "openai")
        self.assertEqual(self.ask(p), ["click 1 2", "done"])
        self.assertEqual(self.ask(p), ["click 1 2", "done"])
        self.assertEqual(["reasoning_effort" in b for _, _, b in Server.seen], [True, False, False])
        self.assertEqual(Server.seen[0][1]["Authorization"], "Bearer k")

    def test_the_effort_goes_to_the_model(self):
        for effort, model, thinking, room in (("low", "claude-haiku-5-5", {"type": "disabled"}, 4096), ("xhigh", "claude-haiku-5-5", None, 64000),
                                              ("low", "claude-sonnet-5-5", {"type": "between_tools"}, 4096), ("max", "claude-sonnet-5-5", None, 64000)):
            self.ask(planner.Anthropic(model, self.url, "k", effort=effort))
            body = Server.seen[-1][2]
            self.assertEqual((body["output_config"], body.get("thinking"), body["max_tokens"]), ({"effort": effort}, thinking, room))
        for vendor, effort, sent in (("openai", "medium", "medium"), ("ollama", "low", "none"), ("ollama", "high", "high")):
            self.ask(planner.OpenAICompatible("m", self.url, "k", vendor, effort=effort))
            self.assertEqual(Server.seen[-1][2]["reasoning_effort"], sent)
        n = len(Server.seen)
        p = planner.OpenAICompatible("plain", self.url, "k", "openai", effort="max")
        self.assertEqual(self.ask(p), ["click 1 2", "done"])
        self.assertEqual([b.get("reasoning_effort") for _, _, b in Server.seen[n:]], ["max", "high", None])

    def test_the_effort_goes_to_the_claude_command(self):
        from unittest import mock
        for given, effort in (((), "low"), ((None, "high"), "high")):
            with mock.patch.object(planner.Planner, "warm"), mock.patch.object(planner.ClaudeCLI, "_send", return_value=[]), \
                    mock.patch.object(planner.subprocess, "Popen") as popen:
                planner.make("claude:sonnet", *given)._open()
            command = popen.call_args[0][0]
            self.assertEqual(command[command.index("--effort") + 1], effort)

    def test_ending_a_turn_early_leaves_the_planner_usable(self):
        p = planner.OpenAICompatible("m", self.url, None, "ollama")
        self.assertEqual(self.ask(p, keep=False), ["click 1 2"])
        self.assertEqual(self.ask(p), ["click 1 2", "done"])

    def test_a_recording_is_sent_in_order(self):
        clip = [("At 0 s:", b"a"), ("At 1 s: no change", None), ("Now:", b"b")]
        for p, kind in ((planner.Anthropic("m", self.url, "k"), "image"), (planner.OpenAICompatible("m", self.url, "k", "openai"), "image_url")):
            p.ask("judge", clip, lambda l: True, lambda: False)
            content = Server.seen[-1][2]["messages"][-1]["content"]
            self.assertEqual([c.get("text", c["type"]) for c in content], ["At 0 s:", kind, "At 1 s: no change", "Now:", kind, "judge"])

    def test_gemini_grid(self):
        p = planner.OpenAICompatible("gemini-x", self.url, "k", "gemini")
        self.assertIn("0-1000 grid", p.prompt)
        self.assertEqual(actions.from_grid("click", [500, 1000, "right"], (1536, 864)), [768, 864, "right"])
        self.assertEqual(actions.from_grid("scroll", [500, 500, 3], (1536, 864)), [768, 432, 3])

    def test_ollama_offers_only_models_that_accept_images(self):
        from unittest import mock
        with mock.patch.dict(planner.VENDORS, {"ollama": (self.url, None)}):
            self.assertEqual(planner.list_models("ollama"), ["local-vision"])

    def test_ollama_with_no_models_offers_none(self):
        from unittest import mock
        import io
        with mock.patch.object(planner.urllib.request, "urlopen") as fetch:
            fetch.return_value.__enter__.return_value = io.BytesIO(b'{"models": []}')
            self.assertEqual(planner.ollama_models(), [])

    def test_older_ollama_checks_each_models_capabilities(self):
        from unittest import mock
        self.server.tags = {"models": [{"name": "old"}, {"name": "vision"}]}
        self.server.details = {"old": {}, "vision": {"capabilities": ["completion", "vision"]}}
        with mock.patch.dict(planner.VENDORS, {"ollama": (self.url, None)}):
            self.assertEqual(planner.list_models("ollama"), ["vision"])

    def test_names(self):
        self.assertEqual(planner.split("ollama:qwen3:8b"), ("ollama", "qwen3:8b"))
        for bad in ("gpt", "nobody:x", "openai:"):
            with self.assertRaises(ValueError):
                planner.split(bad)


if __name__ == "__main__":
    unittest.main()
