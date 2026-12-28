"""Offline timing of a confirmed prefix, a revision and local screen preparation.
Run with PYTHONPATH pointing to the checkout being tested. No live desktop or user data.
"""
import os, statistics, threading, time
from types import SimpleNamespace
os.environ["PEREGRINE_BACKEND"] = "fake"
from peregrine import agent
from peregrine.backends.fake.desktop import Desktop
from peregrine.backends.linux.desktop import Desktop as Screen


class Replay:
    brief_spec = "fake:fast"

    def short_answer(self, question, jpeg, cancelled):
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            if cancelled():
                return
            time.sleep(.002)
        return "Paris" if "France" in question else "wrong"


def speech(prefix):
    text = "What is the capital of France?"
    done, results = threading.Event(), []
    def show(kind, value):
        if kind == "say":
            results.append((value, time.monotonic()))
            done.set()
    assistant = agent.Agent(Desktop({}), Replay(), show)
    end = time.monotonic() + .2
    if hasattr(assistant, "preview"):
        assistant.preview(prefix)
    time.sleep(max(0, end + .3 - time.monotonic()))
    assistant.maybe(text)
    time.sleep(max(0, end + .9 - time.monotonic()))
    assert not results
    assistant.final(text)
    assert done.wait(5) and len(results) == 1 and results[0][0] == "Paris"
    return results[0][1] - end


def picture():
    d = Screen.__new__(Screen)
    d._frames()
    d.source, d.made, d.made_lock = "synthetic", None, threading.Lock()
    d.size, d.origin = (3840, 2160), (0, 0)
    d.rect, d.frame_size = (0, 0, *d.size), (1456, 818)
    pixels = bytes(range(256)) * 129600
    frame = lambda: SimpleNamespace(width=3840, height=2160, stride=15360, offset=0,
                                    data=bytes(bytearray(pixels)))
    d.newest = lambda check=True: current
    cold, ready, unchanged = [], [], []
    for _ in range(12):
        current, d.made = frame(), None
        for samples in (cold, ready, unchanged):
            if samples is ready:
                d.made = None
                if hasattr(d, "prefetch"):
                    d.prefetch()
                    with d.preparing:
                        pass
            if samples is unchanged:
                current = frame()
            start = time.monotonic()
            jpeg = d.jpeg
            samples.append((time.monotonic() - start) * 1000)
            if samples is cold:
                reference = jpeg
            assert jpeg and reference == jpeg
    print("Median foreground milliseconds, cold, prepared, new identical pixels:",
          *(round(statistics.median(a), 3) for a in (cold, ready, unchanged)))


if __name__ == "__main__":
    picture()
    for prefix in ("What is the capital of France?", "What is the capital of Italy?"):
        print("Median seconds from speech end to reply for", prefix,
              round(statistics.median(speech(prefix) for _ in range(3)), 3))
