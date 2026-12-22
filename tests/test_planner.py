import os
import json, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
os.environ.setdefault("PEREGRINE_BACKEND", "fake")     # no test here may touch a real desktop
from peregrine import actions, planner


class Server(BaseHTTPRequestHandler):
    protocol_version, disable_nagle_algorithm = "HTTP/1.1", True
    seen, ports = [], set()
    def log_message(self, *a): pass
    def chunk(self, obj, end=False):
        data = b"data: " + (obj if isinstance(obj, bytes) else json.dumps(obj).encode()) + b"\n\n"
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data) + (b"0\r\n\r\n" if end else b""))
        self.wfile.flush()
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append((self.path, dict(self.headers), body))
        self.ports.add(self.client_address[1])
        if body["model"] == "plain" and "reasoning_effort" in body:
            data = b'{"error": {"message": "Unsupported parameter: reasoning_effort"}}'
            self.send_response(400); self.send_header("Content-Length", str(len(data))); self.end_headers()
            return self.wfile.write(data)
        self.send_response(200); self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
        if self.path.endswith("/messages"):
            self.chunk({"type": "content_block_start", "content_block": {"type": "thinking", "thinking": ""}})
            self.chunk({"type": "content_block_delta", "delta": {"type": "signature_delta", "signature": "sig"}})
            self.chunk({"type": "content_block_start", "content_block": {"type": "text", "text": ""}})
            for t in ("click 1", " 2\ndo", "ne"):
                self.chunk({"type": "content_block_delta", "delta": {"type": "text_delta", "text": t}})
            self.chunk({"type": "message_stop"}, end=True)
        else:
            for t in ("click 1", " 2\ndo", "ne"):
                self.chunk({"choices": [{"delta": {"content": t}}]})
            self.chunk(b"[DONE]", end=True)


class LinesTest(unittest.TestCase):
    def lines(self, *deltas):
        class Fake(planner.Planner):
            def _open(self): pass
            def _shut(self): pass
            def _send(self, text, jpeg, ended): yield from deltas
        got = []
        Fake("x").ask("hi", None, got.append, lambda: False)
        return got

    def test_a_line_break_inside_quotes_stays_in_the_command(self):
        self.assertEqual(self.lines('write 1 2 "A line\nand ', 'more" large\nsay "ok"\ndone'),
                         ['write 1 2 "A line\\nand more" large', 'say "ok"', "done"])
        self.assertEqual(actions.parse(self.lines('write 1 2 "A\nB" white\n')[0])[1][2], "A\nB")

    def test_a_stray_quote_does_not_swallow_everything(self):
        got = self.lines('say "oops\nclick 1 2\nclick 3 4\nclick 5 6\nclick 7 8\nclick 9 9\ndone\n')
        self.assertIn("done", got)
        self.assertIn("click 9 9", got)


class PlannerTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        Server.seen.clear(); Server.ports.clear()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close()

    def ask(self, p, text="hi", keep=True):
        lines = []
        p.ask(text, b"jpg", lambda l: lines.append(l) or keep, lambda: False)
        return lines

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

    def test_openai_compatible_retries_without_effort(self):
        p = planner.OpenAICompatible("plain", self.url, "k", "openai")
        self.assertEqual(self.ask(p), ["click 1 2", "done"])
        self.assertEqual(self.ask(p), ["click 1 2", "done"])
        self.assertEqual(["reasoning_effort" in b for _, _, b in Server.seen], [True, False, False])
        self.assertEqual(Server.seen[0][1]["Authorization"], "Bearer k")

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

    def test_names(self):
        self.assertEqual(planner.split("ollama:qwen3:8b"), ("ollama", "qwen3:8b"))
        for bad in ("gpt", "nobody:x", "openai:"):
            with self.assertRaises(ValueError):
                planner.split(bad)


if __name__ == "__main__":
    unittest.main()
