"""Where Peregrine draws: the monitors in the screenshots, and the board it teaches on. Also the curves it plots.

Three kinds of coordinates meet here. The model points in screenshot pixels ("frame"). The desktop portal and KWin
count in logical desktop pixels: the shared stream sits at "origin" with "size". Qt (on XWayland) may count in device
pixels, larger by one factor k. A screen is (name, x, y, w, h) in Qt's pixels.
"""
import ast, math, re

SIDES = {"left": lambda g: g[1], "right": lambda g: -g[1] - g[3], "top": lambda g: g[2], "bottom": lambda g: -g[2] - g[4]}
ALL = re.compile(r"(?:both|all|every|whole|entire|full)\b|\bscreens\b|\bmonitors\b|\bdisplays\b|\beverything\b")
ORDINALS = {"first": 0, "1": 0, "one": 0, "second": 1, "2": 1, "two": 1, "third": 2, "3": 2, "three": 2}


def scale_for(geometries, origin, size):
    """How many of Qt's pixels make one of the portal's, for a stream at origin with size, or None if that fits nothing
    here. The stream is one monitor or all of them together (the whole workspace)."""
    if not (size[0] and size[1] and geometries):
        return None
    left, top = min(g[0] for g in geometries), min(g[1] for g in geometries)
    union = (left, top, max(g[0] + g[2] for g in geometries) - left, max(g[1] + g[3] for g in geometries) - top)
    for x, y, w, h in [*geometries, union]:
        k = w / size[0]
        if math.isclose(k, h / size[1], rel_tol=0.01) and abs(x - origin[0] * k) < 2 and abs(y - origin[1] * k) < 2:
            return k
    return None


def to_frame(rect, place, k):
    """A rectangle in Qt's pixels as screenshot pixels, cut to what the screenshot shows. None if it shows none of it."""
    (ox, oy), (sw, sh), (fw, fh) = place["origin"], place["size"], place["frame"]
    x1, y1 = max(rect[0] / k, ox), max(rect[1] / k, oy)
    x2, y2 = min((rect[0] + rect[2]) / k, ox + sw), min((rect[1] + rect[3]) / k, oy + sh)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return None
    sx, sy = fw / sw, fh / sh
    return [round((x1 - ox) * sx), round((y1 - oy) * sy), round((x2 - x1) * sx), round((y2 - y1) * sy)]


def area(where, screens, place, window=None):
    """The board's place, from the user's words: "both monitors", "the right monitor", "DP-2", "second screen", or a window
    (window: its (title, x, y, w, h) in portal pixels, found by the caller). Returns (rect in screenshot pixels, a name
    for it). Raises ValueError, in words for the user."""
    geometries = [s[1:] for s in screens]
    k = scale_for(geometries, *place.get("stream", (place["origin"], place["size"]))) or 1.0
    whole = [place["origin"][0] * k, place["origin"][1] * k, place["size"][0] * k, place["size"][1] * k]
    shown = [s for s in screens if to_frame(s[1:], place, k)]
    said = where.lower().strip()
    if window:
        rect = to_frame([n * k for n in window[1:]], place, k)
        if not rect:
            raise ValueError(f"the {window[0]} window is not on the screen I can see")
        return rect, f"the {window[0]} window"
    if not said or ALL.search(said) and not any(w in said for w in (*SIDES, *ORDINALS)) or len(shown) == 1 and \
            re.fullmatch(r"(?:the |this |my )?(?:screen|monitor|display)", said):
        return to_frame(whole, place, k), ("both monitors" if len(shown) == 2 else "all monitors" if len(shown) > 2 else "the screen")
    pick = next((s for s in screens if s[0].lower() == said.split()[-1] or s[0].lower() in said.split()), None)
    if not pick and screens:               # among all the monitors: one not shared is an answer of its own
        side = next((w for w in SIDES if re.search(rf"\b{w}", said)), None)
        nth = next((n for w, n in ORDINALS.items() if re.search(rf"\b{w}\b", said)), None)
        if side:
            pick = min(screens, key=SIDES[side])
        elif nth is not None and nth < len(screens):
            pick = sorted(screens, key=lambda s: (s[1], s[2]))[nth]
        elif re.search(r"\b(?:primary|main)\b", said):
            pick = screens[0]               # the caller lists the primary monitor first
    if not pick:
        names = ", ".join(s[0] for s in shown)
        raise ValueError(f"I can't tell which monitor “{where}” is. I can see {names or 'no monitor'}")
    rect = to_frame(pick[1:], place, k)
    if not rect:
        raise ValueError(f"{pick[0]} is not in what you share with me. Share both monitors, or pick another")
    if len(screens) == 2:
        left = min(screens, key=SIDES["left"])
        return rect, "the left monitor" if pick is left else "the right monitor"
    return rect, pick[0]


# ---- curves ----
FUNCTIONS = {n: getattr(math, n) for n in ("sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh", "exp", "log",
                                           "log10", "log2", "sqrt", "floor", "ceil")}
FUNCTIONS.update(abs=abs, ln=math.log)
CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}
OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
       ast.Pow: lambda a, b: a ** b, ast.Mod: lambda a, b: a % b}


def curve(expression):
    """A function of x from an expression such as "x^2 - 3*x + 1" or "sin(2*x)/x". Only arithmetic, x, pi, e and the
    FUNCTIONS: nothing else in it ever runs. Raises ValueError if it is anything else."""
    text = expression.strip().lower().replace("^", "**").replace("−", "-").replace("×", "*").replace("·", "*")
    text = re.sub(r"^(?:y|f\(x\))\s*=", "", text).strip()
    text = re.sub(r"(\d)\s*([a-z(])", r"\1*\2", text)          # 2x, 3(x+1), 2pi
    text = re.sub(r"\)\s*([\w(])", r")*\1", text)               # (x+1)(x-1), (x+1)x
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        raise ValueError(f"I can't read the formula {expression}")

    def check(node):
        if isinstance(node, ast.Expression):
            return check(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return
        if isinstance(node, ast.Name) and (node.id == "x" or node.id in CONSTANTS):
            return
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            return check(node.left), check(node.right)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return check(node.operand)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS and \
                len(node.args) == 1 and not node.keywords:
            return check(node.args[0])
        raise ValueError(f"I can only plot arithmetic in x: {expression}")
    check(tree)

    def run(node, x):
        if isinstance(node, ast.Constant):
            return float(node.value)        # floats overflow at once, where integers would grow without end
        if isinstance(node, ast.Name):
            return x if node.id == "x" else CONSTANTS[node.id]
        if isinstance(node, ast.BinOp):
            return OPS[type(node.op)](run(node.left, x), run(node.right, x))
        if isinstance(node, ast.UnaryOp):
            v = run(node.operand, x)
            return -v if isinstance(node.op, ast.USub) else v
        return FUNCTIONS[node.func.id](run(node.args[0], x))

    def f(x):
        try:
            y = run(tree.body, float(x))
            return y if isinstance(y, float) and math.isfinite(y) else None
        except (ArithmeticError, ValueError, TypeError):
            return None                     # outside its domain: a gap in the curve
    return f


def samples(f, low, high, n=400):
    """Points of the curve, None where it has a gap, and the y range worth showing (outliers cut off)."""
    xs = [low + (high - low) * i / (n - 1) for i in range(n)]
    ys = [f(x) for x in xs]
    good = sorted(y for y in ys if y is not None)
    if not good:
        return list(zip(xs, ys)), (-1.0, 1.0)
    cut = len(good) // 50                   # an asymptote must not squash the rest flat
    bottom, top = good[cut], good[-1 - cut]
    if top - bottom < 1e-9:
        bottom, top = bottom - 1, top + 1
    pad = (top - bottom) * 0.08
    return list(zip(xs, ys)), (bottom - pad, top + pad)
