"""Compare the agent on a synthetic canvas. Default is offline, --live calls the configured Claude CLI.
Run from the repository root with PYTHONPATH pointing to the version under test.
No user screenshots, history, microphone, input devices or standing rules are accessed.
"""
import io, json, os, sys, threading, time
from unittest.mock import Mock
os.environ["PEREGRINE_BACKEND"] = "fake"
from PIL import Image, ImageDraw
from peregrine import planner, agent
from peregrine.backends.fake.desktop import Desktop
from peregrine.backends.linux import system

TASK = ("Draw three groups of eight black vertical strokes each on this prepared white canvas. "
        "Pencil and layer are ready. For each group start at x=100 and step right 50 pixels for each stroke. "
        "Groups start at y=100, 220 and 340 respectively. Each stroke goes down 60 pixels. "
        "Use the drawing protocol. This is one task, no task list. Inspect the finished drawing once and fill any gaps.")
PARTS = {f"row {y}": [[x, y, x, y+60] for x in range(100, 500, 50)] for y in (100, 220, 340)}
STROKES = sum(PARTS.values(), [])


class Canvas(Desktop):
    def __init__(self):
        super().__init__({})
        self.shared = self.rect = (0, 0, 640, 480)
        self.image = Image.new("RGB", (640, 480), "white")
        self.draw = ImageDraw.Draw(self.image)
        self.draw.rectangle((15, 35, 620, 465), outline="gray")
        self.draw.text((20, 8), "Canvas   Pencil active   640 x 480", fill="black")
        self.shots = 0

    def picture(self):
        self.shots += 1
        buf = io.BytesIO()
        self.image.save(buf, format="JPEG", quality=85)
        return buf.getvalue(), (self.shots,)

    def run(self, verb, args, cancelled):
        if verb != "drag":
            raise ValueError("This test canvas accepts only strokes")
        super().run(verb, args, cancelled)
        self.draw.line(args, fill="black", width=4)

    def settle(self, cancelled, *args, **kw):
        time.sleep(.12)


class Replay:
    def __init__(self):
        self.turns = [["drag " + " ".join(map(str, row)) for row in rows] for rows in PARTS.values()]
        if hasattr(agent, "drawing"):
            self.turns = [["paint " + json.dumps(dict(canvas=[16, 36, 619, 464], parts=PARTS))]]
        self.turns.append(["done"])

    def begin(self): pass
    def rest(self): pass
    def spent(self): return ""

    def ask(self, text, jpeg, on_line, cancelled):
        delay = 3.71 if not desktop.ran else 2.99
        time.sleep(delay)
        for line in self.turns.pop(0):
            if on_line(line) is False:
                break
        return delay


if __name__ == "__main__":
    desktop, finished = Canvas(), threading.Event()
    model = planner.make("claude:sonnet", planner.instructions(system.FACTS), "medium") if "--live" in sys.argv else Replay()
    model.ask = Mock(wraps=model.ask)
    def show(kind, text):
        if kind == "finished":
            finished.set()
        elif kind == "error":
            print(text, flush=True)
    a = agent.Agent(desktop, model, show)
    start = time.monotonic()
    a.final(TASK)
    assert finished.wait(120)
    print("elapsed=%.3f requests=%d strokes=%d" % (time.monotonic()-start, model.ask.call_count, len(desktop.ran)))
    assert sorted([list(s[1:]) for s in desktop.ran]) == sorted(STROKES)
    if hasattr(agent, "drawing"):
        assert model.ask.call_count == 2
