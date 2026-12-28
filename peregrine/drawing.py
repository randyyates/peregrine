"""A drawing is data, never a list of arbitrary desktop commands."""
import json
import time

REVIEW = """Here is the finished canvas. Check the entire drawing against the original request once.
Return ONLY done if correct, or fix {"part name":[[x1,y1,x2,y2,...],...],...} with ALL additional
strokes in a single line, same coordinates and canvas. Do not repeat correct strokes.
If it needs removal, a different tool, or the canvas is obscured, return blocked "short reason"."""

def unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Duplicate drawing part")
    return obj


def plan(payload, size, grid=False, canvas=None):
    """Validate all parts and convert all coordinates before pressing any button."""
    if len(payload) > 64000:
        raise ValueError("Drawing too large")
    data = json.loads(payload, object_pairs_hook=unique)
    def coords(row):
        if not isinstance(row, list) or any(type(n) is not int or not 0 <= n <= 65535 for n in row):
            raise ValueError("Drawing needs integer coordinates")
        return [round(v * size[i % 2] / 1000) for i, v in enumerate(row)] if grid else row

    if canvas is None:
        if not isinstance(data, dict) or set(data) != {"canvas", "parts"}:
            raise ValueError("Expected canvas and parts")
        left, top, right, bottom = coords(data["canvas"])
        if not (0 <= left < right < size[0] and 0 <= top < bottom < size[1]):
            raise ValueError("Canvas outside the screenshot")
        canvas, data = (left, top, right, bottom), data["parts"]
    left, top, right, bottom = canvas
    if not isinstance(data, dict) or not 1 <= len(data) <= 32:
        raise ValueError("Expected 1 to 32 named parts")
    strokes = []
    for name, rows in data.items():
        if not name.strip() or not name.isprintable() or len(name) > 64 or not isinstance(rows, list) or not rows:
            raise ValueError("Invalid drawing part")
        for row in rows:
            stroke = coords(row)
            if not 4 <= len(stroke) <= 48 or len(stroke) % 2 or len(strokes) >= 256:
                raise ValueError("Use up to 256 strokes with 2 to 24 points each")
            if any(not (left <= x <= right and top <= y <= bottom) for x, y in zip(stroke[::2], stroke[1::2])):
                raise ValueError("Stroke outside the canvas")
            strokes.append((name, stroke))
    return canvas, strokes


def paint(desktop, seen, strokes, cancelled, show):
    started = time.monotonic()
    previous, drawn = None, []
    for name, stroke in strokes:
        if cancelled():
            return
        if not desktop.stroke_safe(seen, stroke, drawn):
            raise ValueError("Drawing stopped because the target changed. Check the canvas before continuing.")
        if cancelled():
            return
        if name != previous:
            show("acting", "Drawing " + name)
            previous = name
        desktop.run("drag", stroke, cancelled)
        drawn.append(stroke)
    print(f"painted {len(drawn)} strokes in {time.monotonic()-started:.3f}s", flush=True)
