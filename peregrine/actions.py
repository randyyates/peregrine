"""Command lines: parsing, the local safety check, and requests that need no model."""
import json, math, os, re, shlex, tempfile
try:
    from . import names
    from .backends import contract
except ImportError:                         # the speech workers load this file by itself
    import names
    from backends import contract

TEXT = ("type", "brief", "open", "say", "confirm")
COUNTS = {"click": (2, 4), "move": (2, 2), "drag": (4, 48), "scroll": (3, 3), "press": (1, 1), "wait": (1, 1),
          "done": (0, 0), "ignore": (0, 0), "lookouts": (0, 0), "schedules": (0, 0), "pause": (0, 0), "hush": (0, 0), "continue": (0, 0),
          "afresh": (0, 0), "next": (0, 0)}
# Marks Peregrine draws on the screen to point things out. Each kind: what its numbers are (x and y count across and down
# the screenshot, r across, n is a plain number; "+" repeats the pair, for 2 to 16 points), and whether a text follows.
DRAW = {"circle": ("xyr", True), "arrow": ("xyxy", True), "highlight": ("xywh", True), "rect": ("xywh", True),
        "line": ("xyxy", True), "path": ("xy+", True), "cross": ("xyr", True), "check": ("xyr", True),
        "number": ("xyn", True), "ping": ("xy", True), "spotlight": ("xywh", True), "label": ("xy", None), "clear": ("", False),
        "write": ("xy", None), "box": ("xywh", True), "plot": ("xywh", None)}
# How a mark is drawn, as words after its numbers: one colour, one brush, maybe thin or thick, and a text size.
INKS = ("amber", "red", "green", "blue", "purple", "white")
BRUSHES = ("solid", "dashed", "dotted", "marker", "glow")
WIDTHS = ("thin", "thick")
SIZES = ("small", "large", "title")
LIVE_MOST = 3600                            # seconds a live watch may last
LABEL_MAX = 60                              # characters: a label is a few words, never a paragraph
TEXT_MAX = 600                              # what write puts on the board at once
BOARD = ("off", "aside", "back")            # board "where" opens it there; these close it, put it aside, bring it back
TASK_STATES = ("now", "waiting", "needs", "handed", "done", "first", "gone")
QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"', re.S)
TASK = re.compile(rf'(?:"?(\d+|all)"?(?=\s|$))?\s*(?:({"|".join(TASK_STATES)})(?=\s|$))?\s*((?:{QUOTED.pattern}\s*){{0,2}})', re.S)
RISKY = re.compile(r"\b(sudo|rm|mkfs\S*|dd|shred|shutdown|reboot|pkexec)\s|\bgit\s+push|\|\s*(ba|z)?sh\b|>\s*/dev/(?!(?:null|stdout|stderr|tty)\b)", re.I)


def parse(line):
    """'click 10 20' -> ('click', [10, 20]). Raises ValueError on anything else."""
    verb, _, rest = line.strip().partition(" ")
    rest = rest.strip()
    if verb == "paint":
        return verb, [rest]
    if verb in TEXT:
        try:
            value = json.loads(rest, strict=False)
        except ValueError:
            value = rest.strip('"')
        if not isinstance(value, str) or not value:
            raise ValueError(f"bad text: {line}")
        return verb, [value]
    if verb == "remember":
        try:
            name, end = json.JSONDecoder(strict=False).raw_decode(rest)
            fact = json.loads(rest[end:], strict=False)
        except ValueError:
            raise ValueError(f"remember needs two quoted texts: {line}")
        if not (isinstance(name, str) and isinstance(fact, str) and name.strip() and fact.strip()):
            raise ValueError(f"remember needs two quoted texts: {line}")
        return verb, [name, fact]
    if verb == "lookout":
        m = re.fullmatch(r'"?(\w+)"?(?:\s+"([^"]*)")?(\s+keep)?', rest)
        if not m:
            raise ValueError(f'lookout needs what, a name in quotes and maybe keep: {line}')
        return verb, [m[1].lower(), (m[2] or "").strip(), bool(m[3])]
    if verb == "forget":
        return verb, [rest.strip('" ')]
    if verb == "schedule":
        try:
            when, end = json.JSONDecoder(strict=False).raw_decode(rest)
            task, end2 = json.JSONDecoder(strict=False).raw_decode(rest[end:].lstrip())
            flags = rest[end:].lstrip()[end2:].split()
        except ValueError:
            flags = None
        if flags is None or not (isinstance(when, str) and isinstance(task, str) and when.strip() and task.strip()) or \
                set(flags) - {"background", "approved"}:
            raise ValueError(f'schedule needs when and the task in quotes, and maybe background and approved: {line}')
        return verb, [when, task, "background" in flags, "approved" in flags]
    if verb == "unreport":                  # reports that wait: "all", their numbers, or words of one
        word = rest.strip('" ')
        if not word:
            raise ValueError(f'unreport needs "all", or the number or words of a report: {line}')
        return verb, [word]
    if verb in ("unschedule", "unrule"):
        return verb, [rest.strip('" ')]
    if verb == "rule":                      # a new one, or another text for one there is: [which or "", text, items or None]
        m = re.fullmatch(r'(?:"?(\d+)"?\s+)?("(?:[^"\\]|\\.)*")(?:\s+items=([1-9]|any))?', rest, re.S)
        try:
            text = json.loads(m[2], strict=False).strip() if m else ""
        except ValueError:
            text = ""
        if not text:
            raise ValueError(f'rule needs its text in quotes, maybe after the number of the rule it replaces, and maybe items=N: {line}')
        return verb, [m[1] or "", text, None if m[3] is None else 0 if m[3] == "any" else int(m[3])]
    if verb == "task":                      # [number, "all" or "" (the one in progress, or a new one), state or "", texts]
        m = TASK.fullmatch(re.sub(r"(?<!\S)\[|\](?!\S)", "", rest))       # some write brackets around what is optional
        which, state = (m[1] or "", m[2] or "") if m else ("", "")
        try:
            texts = [t for t in (" ".join(json.loads(t, strict=False).split()) for t in QUOTED.findall(m[3])) if t] if m else []
        except ValueError:
            texts = []
        if not (texts if not state else len(texts) < 2) or which == "all" and state not in ("waiting", "done", "gone"):
            raise ValueError(f'task needs a few words in quotes, or a number and one of {", ".join(TASK_STATES)}: {line}')
        return verb, [int(which) if which.isdigit() else which, state, texts]
    if verb == "tasks":
        word = rest.strip('" ').lower()
        if word not in ("show", "hide", "go"):
            raise ValueError(f'tasks needs "show", "hide" or "go": {line}')
        return verb, [word]
    if verb == "recall":
        return verb, [rest.strip('"')]
    if verb == "watch":
        try:
            n = [float(a) for a in rest.split()]
        except ValueError:
            n = []
        if len(n) not in (1, 5) or not all(map(math.isfinite, n)):
            raise ValueError(f"watch needs seconds, or seconds X Y W H: {line}")
        return verb, [max(1.0, min(10.0, n[0])), *map(round, n[1:])]
    if verb == "view":
        words = rest.strip().strip('"').strip()
        try:
            n = [float(a) for a in rest.split()]
        except ValueError:
            n = None
        if n and len(n) == 4 and all(map(math.isfinite, n)) and n[2] > 0 and n[3] > 0:
            return verb, [round(a) for a in n]
        if not words or n is not None or len(words) > 40:
            raise ValueError(f'view needs "left", "right", "whole", "auto", a monitor\'s name, or X Y W H: {line}')
        return verb, [words.lower()]
    if verb == "live":                      # in the background: see live.py
        m = re.fullmatch(r'(\d+(?:\.\d+)?)\s+"([^"]+)"((?:\s+-?\d+(?:\.\d+)?){4})?', rest)
        if not m or not m[2].strip():
            raise ValueError(f'live needs seconds, what to watch for in quotes, and maybe X Y W H: {line}')
        area = [round(float(a)) for a in m[3].split()] if m[3] else []
        return verb, [max(5.0, min(LIVE_MOST, float(m[1]))), m[2].strip(), *area]
    if verb in DRAW:
        return verb, mark(verb, rest, line)
    if verb == "board":
        m = re.fullmatch(r'"([^"]*)"(\s+see-through)?|(\w+)', rest)
        if not m or not (m[1] or m[3] or "").strip():
            raise ValueError(f'board needs where in quotes, and maybe see-through: {line}')
        where = (m[1] if m[1] is not None else m[3]).strip()
        return verb, [where.lower() if where.lower() in BOARD else where, bool(m[2])]
    if verb in ("stay", "silent"):
        word = rest.strip().strip('"').strip().lower()
        if word not in ("on", "off"):
            raise ValueError(f'{verb} needs "on" or "off": {line}')
        return verb, [word == "on"]
    if verb == "pace":
        word = rest.strip().strip('"').strip().lower()
        if word not in PACES and not (re.fullmatch(r"\d(?:\.\d+)?", word) and SLOWEST <= float(word) <= FASTEST):
            raise ValueError(f'pace needs one of {", ".join(PACES)}, or a number from {SLOWEST} to {FASTEST}: {line}')
        return verb, [word]
    if verb == "theme":
        word = rest.strip().strip('"').strip().lower()
        if word not in THEMES:
            raise ValueError(f'theme needs one of {", ".join(THEMES)}: {line}')
        return verb, [word]
    if verb == "teach":
        subject = rest.strip().strip('"').strip()
        if not subject:
            raise ValueError(f"teach needs a subject in quotes: {line}")
        return verb, [subject]
    if verb not in COUNTS:
        raise ValueError(f"unknown command: {line}")
    args = shlex.split(rest)
    low, high = COUNTS[verb]
    if verb in ("done", "ignore"):
        return verb, []
    if not low <= len(args) <= high or (verb == "drag" and len(args) % 2):
        raise ValueError(f"wrong arguments: {line}")
    if verb == "press":
        chord(args[0])
        return verb, args
    numbers = 2 if verb == "click" else len(args)
    if any(a not in ("left", "right", "middle", "x1", "x2", "x3") for a in args[numbers:]):
        raise ValueError(f"wrong arguments: {line}")
    return verb, [round(float(a)) for a in args[:numbers]] + args[numbers:]


def mark(verb, rest, line):
    """The arguments of a drawing: its numbers, then its label ("" if none), then its style {"ink", "brush", "width"}.
    label needs its text and clear takes nothing; the others may have a label in quotes and style words, in any order."""
    axes, text = DRAW[verb]
    many = axes.endswith("+")
    words = re.findall(r'"(?:[^"\\]|\\.)*"?|[^\s,]+', rest)
    numbers = []
    while words and re.fullmatch(r"-?\d+(?:\.\d+)?", words[0]) and (many or len(numbers) < len(axes)):
        numbers.append(round(float(words.pop(0))))
    if (not 4 <= len(numbers) <= 32 or len(numbers) % 2) if many else len(numbers) != len(axes):
        what = "2 to 16 points" if many else f"{len(axes)} numbers"
        extra = "" if text is False else " and a label in quotes" if text is None else " and maybe a label, a colour and a brush"
        raise ValueError(f"{verb} needs {what}{extra}: {line}")
    style, label, spare = {"ink": INKS[0], "brush": BRUSHES[0], "width": ""}, [], []
    for word in words:
        w = word.lower()
        key = "ink" if w in INKS else "brush" if w in BRUSHES else "width" if w in WIDTHS else "size" if w in SIZES else None
        if verb == "plot" and label and re.fullmatch(r"-?\d+(?:\.\d+)?", word):
            spare.append(float(word))      # the range of x, after the formula
        elif word.startswith('"'):          # quoted: always the label
            try:
                label.append(json.loads(word, strict=False))
            except ValueError:
                label.append(word.strip('"'))
        elif key:
            style[key] = w
        else:
            label.append(word)
    label = " ".join(label) if verb == "write" else " ".join(" ".join(label).split())
    label = "\n".join(" ".join(l.split()) for l in label.split("\n")).strip()      # write keeps its line breaks
    if text is False and words:
        raise ValueError(f"wrong arguments: {line}")
    if text is None and not label:
        raise ValueError(f"{verb} needs its text in quotes: {line}")
    most = TEXT_MAX if verb in ("write", "box", "plot") else LABEL_MAX
    if len(label) > most:
        label = label[:most - 1].rstrip() + "…"
    if verb == "plot":
        if len(spare) not in (0, 2) or spare and spare[0] >= spare[1]:
            raise ValueError(f"plot takes the formula in quotes, then maybe the lowest and highest x: {line}")
        from .board import curve
        curve(label)                        # raises ValueError for anything that is not a formula in x
        style["range"] = spare or [-10.0, 10.0]
    elif spare:
        raise ValueError(f"wrong arguments: {line}")
    if axes == "xyr" and numbers[2] <= 0 or verb in ("highlight", "rect", "spotlight", "box", "plot") and (numbers[2] <= 0 or numbers[3] <= 0):
        raise ValueError(f"{verb} needs a size above 0: {line}")
    return [] if verb == "clear" else numbers + [label, style]


def from_grid(verb, args, size):
    """0-1000 grid coordinates to pixels."""
    if verb in DRAW and verb != "clear":
        axes = DRAW[verb][0].rstrip("+") * 16
        scale = {"x": size[0], "w": size[0], "r": size[0], "y": size[1], "h": size[1], "n": 1000}
        return [round(a * scale[k] / 1000) for a, k in zip(args[:-2], axes)] + args[-2:]
    if verb == "watch":
        return args[:1] + [round(a * size[i % 2] / 1000) for i, a in enumerate(args[1:])]
    if verb == "live":
        return args[:2] + [round(a * size[i % 2] / 1000) for i, a in enumerate(args[2:])]
    if verb == "view" and len(args) == 4:
        return [round(a * size[i % 2] / 1000) for i, a in enumerate(args)]
    pairs = {"click": 2, "move": 2, "scroll": 2, "drag": len(args)}.get(verb, 0)
    return [round(a * size[i % 2] / 1000) for i, a in enumerate(args[:pairs])] + args[pairs:]


def chord(spec):
    """'Ctrl+Shift+T' -> ['ctrl', 'shift', 't']: the names every backend knows."""
    names = [contract.ALIASES.get(n, n) for n in spec.lower().replace("++", "+plus").split("+")]
    for n in names:
        if n not in contract.KEY_NAMES:
            raise ValueError(f"unknown key {n!r} in {spec}")
    return names


def risky(verb, args):
    return (verb == "type" and bool(RISKY.search(args[0] + " "))) or \
           (verb == "press" and any(keys <= set(chord(args[0])) for keys in contract.RISKY_KEYS))


WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
INSTANT = [
    (r"scroll (down|up)(?: a (?:bit|little))?(?: more)?", lambda m: [f"wheel {6 if m[1] == 'down' else -6}"]),
    (r"page (down|up)", lambda m: [f"press page{m[1]}"]),
    (r"select (?:everything|all)", lambda m: ["shortcut select_all"]),
    (r"(?:restore|reopen) (?:the )?(?:last )?closed tab", lambda m: ["shortcut restore_tab"]),
    (r"press (?:control|ctrl) shift t", lambda m: ["press ctrl+shift+t"]),
    (r"make the text (bigger|smaller)", lambda m: ["shortcut zoom_" + ("in" if m[1] == "bigger" else "out")]),
    (r"(?:go to |switch to )?(?:the )?(next|previous) tab", lambda m: [f"shortcut {m[1]}_tab"]),
    (r"(?:open (?:a )?)?new tab", lambda m: ["shortcut new_tab"]),
    (r"go back", lambda m: ["shortcut back"]),
    (r"zoom (in|out)", lambda m: [f"shortcut zoom_{m[1]}"]),
    (r"(undo|redo|copy|paste|save)(?: (?:that|this|it))?", lambda m: [f"shortcut {m[1]}"]),
    (r"press (enter|return|escape|tab|space|backspace)", lambda m: [f"press {m[1]}"]),
    (r"(?:clear|hide|remove|erase|get rid of|take away)(?: (?:all|the|your|those|these|that|this|of))* "
     r"(?:drawings?|marks?|markings?|circles?|arrows?|highlights?|labels?|annotations?|overlay|scribbles?|pointers?)"
     r"(?: (?:off|from|on|the|screen|please))*", lambda m: ["clear"]),
    (r"(?:(?:please |and )?(?:keep|stay|remain) (?:on |in )?listening(?: mode)?|(?:do not|don't|never) (?:stop|go off|turn off|quit) "
     r"(?:listening|of listening mode)|(?:do not|don't) go to sleep)(?: (?:all the time|always|until i say so|until i tell you|from now on|please|for me))*",
     lambda m: ['stay "on"']),
    (r"(?:you can |go back to )?(?:stop listening|turn off|go to sleep|sleep) (?:by|on) (?:your own|yourself)(?: again)?(?: when it's quiet)?|"
     r"(?:turn|switch) (?:the )?(?:auto(?:matic)? )?sleep (?:back )?on|you (?:don't|do not) have to (?:keep|stay) listening",
     lambda m: ['stay "off"']),
    (r"(?:close|hide|take down|turn off|remove|get rid of|stop using) (?:the |your |that )?(?:white ?)?board", lambda m: ['board "off"']),
    (r"(?:put|move|set) (?:the |your )?(?:white ?)?board (?:aside|away|out of the way)|(?:put|move) aside (?:the |your )?board",
     lambda m: ['board "aside"']),
    (r"(?:bring|put) (?:the |your )?(?:white ?)?board back|(?:show|give) me the (?:white ?)?board(?: again)?|board back",
     lambda m: ['board "back"']),
]
LIST = re.compile(r"(?:(?:please|hey peregrine|peregrine|ok|okay) )*(?:(show|open|bring up)|hide|close|put away)(?: me)? (?:the|your|my) "
                  r"(?:task list|list of tasks)(?: (?:again|please))*")      # needs no model, and interrupts nothing
ADDRESS = r"(?:(?:hey )?(?:peregrine|perry) )?(?:please )?"
STOP = re.compile(ADDRESS + r"(?:stop|cancel|hold on|never ?mind|stop it|halt|abort)(?: peregrine| that| now| please)?")
CORRECTION = re.compile(ADDRESS + r"(?:(?:no|wait|actually) )?(?:"
                        r"(?:don'?t|do not) (?:do|click|press|use|type|open|send|select|close|delete|go|move|run|save|touch)\b.*"
                        r"|(?:that.s the )?wrong (?:one|window|button|file|tab)\b.*|not (?:that|this|there|the other)\b.*|i meant .+"
                        r"|(?:click|press|use|open|select) .+ instead|instead .+)"
                        r"|" + ADDRESS + r"(?:no|actually) (?:don'?t|stop|(?:click|press|use|open|select|go|the other) .+)")
UNWATCH = re.compile(r"(?:(?:please|ok|okay|peregrine) )*(?:you can )?(?:stop|cancel|end|quit) (?:the |your )?(?:live )?watch(?:ing)?"
                     r"(?: (?:it|that|this|(?:the|my) screen))?(?: (?:now|please|peregrine))*")      # ends live watches: see Agent.end_live
AGREE = r"(?:yes|yeah|yep|yup|sure|sure thing|ok|okay|confirm|confirmed|approved|affirmative|do it|do that|go ahead|go for it|" \
        r"please do|that'll work|that will work|that works|works for me|that'll do|sounds good|sounds great|" \
        r"absolutely|definitely|of course|by all means|that's fine)"
YES = re.compile(rf"(?:please )?{AGREE}(?: (?:and |then )?{AGREE})*(?: (?:please|thanks|thank you|peregrine))*")
# Answers to a question that need no thinking about. The model judges all others.
FILL = r"(?:please|just|and|then|well|oh|thanks|peregrine)"
_AYE = rf"(?:{AGREE}|just do (?:it|that)|yea|aye|right|exactly|correct|that's (?:right|it)|go on)"
_NAY = r"(?:no|nope|nah|no way|no thanks|don't|don't do (?:it|that)|do not|leave it(?: alone)?|never ?mind|not now|not yet|wait|hold on|forget (?:it|that)|stop(?: it)?|cancel(?: it| that)?)"
POSITIVE, NEGATIVE = (re.compile(rf"(?:{FILL} )*{w}(?: (?:{FILL}|{w}))*") for w in (_AYE, _NAY))
ASSENT = re.compile(rf"(?:(?:sorry|uh|um|{FILL}) )*{_AYE}\b")        # how words begin that agree to what was said before
DOUBT = re.compile(r"\b(but|unless|until|if|except|instead|not yet|wait|hold on|only|later|maybe|perhaps|first|not sure)\b")
RAW = re.compile(r"[|<>\\{}`~*]|&&|\$\(|(?:^|\s)--?[a-z]|\S*/\S+/|(?:^|\s)/\w|\b(?:sudo|grep|mkdir|chmod|chown|2>)(?!\w)")    # not fit to be read aloud
NO = re.compile(r"\b(no|nope|nah|not|never|don't|dont|do not|won't|can't|cannot|shouldn't|isn't|wait|hold|but|unless|until|"
                r"except|instead|only|if|maybe|later|stop|cancel|wrong|actually|rather|first|\w+n't)\b")
GRAVE = re.compile(r"\b(delet\w*|eras\w*|remov\w*|wip\w*|overwrit\w*|format\w*|uninstall\w*|empty\w*|trash\w*|discard\w*|reset\w*|"
                   r"buy\w*|purchas\w*|pay\w*|order\w*|transfer\w*|trad\w*|sell\w*|subscri\w*|send\w*|email\w*|repl(?:y|ies)\w*|submit\w*|"
                   r"post\w*|publish\w*|shar\w*|upload\w*|push\w*|merg\w*|passwords?|sudo|shut\w*|reboot\w*|restart\w*)\b|[$€£]", re.I)


# What a standing rule can never approve: it needs the user's own yes each time.
OWN_YES = re.compile(r"\b(buy\w*|purchas\w*|pay\w*|order\w*|transfer\w*|trad\w*|sell\w*|subscri\w*|send\w*|e?mail\w*|repl(?:y|ies)\w*|submit\w*|"
                     r"post\w*|publish\w*|shar\w*|upload\w*|passwords?|curl|wget|scp|rsync)\b|[$€£]", re.I)
# claude "a long prompt": work for an agent goes through brief, so that Peregrine knows it was handed over
PROMPTED = re.compile(r"""\b(?:claude|codex)\b[^\n;|&]*?(["'])[^"'\n]*\s[^\n]{30,}""")
HABIT = re.compile(r"\bthe user(?: \w+ly| always)? (?:wants?|prefers?|insists|asked|likes|would rather)\b|\bnever (?:open|use|ask|give|go|do)\b", re.I)


def deeds(text):
    """The risky things it speaks of, by the beginning of their words: "merged" and "merge" are one."""
    return {m[0][:4].lower() for m in GRAVE.finditer(text)}


def told(question, heard):
    """Whether what was heard of a question for approval includes what it is about: all of it up to the first pause, or to
    what a message says, after its last risky word. Without such a word, all of it."""
    risky = [m.end() for m in GRAVE.finditer(question)]
    pause = risky and re.search(r"[.,;!?](?!\w)|\s(?:saying|telling|asking)\b", question[risky[-1]:])
    return question[:risky[-1] + pause.start() if pause else len(question)] in heard


THEMES = ("system", "light", "dark")        # how the window looks. "system": as the rest of the computer, also when that changes
SLOWEST, FASTEST = 0.5, 2                   # how fast it can speak: what the voice model takes
PACES = {"a bit faster": 0.1, "faster": 0.25, "much faster": 0.5, "fastest": FASTEST,
         "a bit slower": -0.1, "slower": -0.25, "much slower": -0.5, "slowest": -FASTEST, "normal": None}


def paced(name, now, normal):
    """The speed of speech that one of PACES means when it is now that."""
    return normal if PACES[name] is None else round(max(SLOWEST, min(FASTEST, now + PACES[name])), 2)


def plain(text):
    return re.sub(r"[^\w\s']", "", text.replace("’", "'")).lower().strip()


QUICK, NORMAL, UNFINISHED = 0.65, 1.1, 1.7      # seconds of silence after which a request is over; NORMAL is the "wait" setting
LONGER = UNFINISHED - NORMAL                    # how much longer it waits after half a sentence
HANGING = re.compile(r"\b(?:a|an|the|and|or|but|so|because|if|of|to|i|my|your|our|their|i'm|i'll|i'd|we're|we'll|let's|gonna|uh|um|er|erm|(?:tell|show|give) me|want|would like)$")


def patience(text, normal=NORMAL):
    """How long to wait in silence before taking what was said as complete. normal: after a whole sentence, in seconds."""
    said = plain(text)
    if names.fits(STOP, said) or names.fits(YES, said) or said in ("no", "nope", "nah") or instant(text, lambda name: False):
        return min(QUICK, normal)
    return normal + LONGER if not re.search(r"(?<!\.)[.?!][\"')]*$", text.strip()) or HANGING.search(said) else normal


QUOTES = {'"': '"', "'": "'", "\u201c": "\u201d", "\u2018": "\u2019", "\u201e": "\u201c"}     # " ' “” ‘’ „“


def quoted(text):
    """What is inside the quotes when the whole text is in one pair of them (a full stop after them aside), else None:
    'type "hello"' types hello, while 'type he said "hi"' keeps its quotes."""
    text = text.strip()
    if text.endswith("."):
        text = text[:-1].rstrip()
    if len(text) >= 2 and QUOTES.get(text[0]) == text[-1] and text[-1] not in text[1:-1] and text[0] not in text[1:-1]:
        return text[1:-1]
    return None


# Only navigation can be chained. Reusable sequences expand to the same
# platform-specific shortcuts as their one-step counterparts.
SEQUENCES = {"zoom in two levels": "zoom in twice", "zoom out two levels": "zoom out twice",
             "go up a page": "page up", "go down a page": "page down",
             "switch tabs": "next tab", "go back one tab": "previous tab"}
NAVIGATION = re.compile(r"(zoom in|zoom out|page down|page up|next tab|previous tab|scroll up|scroll down)"
                        r"(?: (twice|three times|four times|five times))?")
SEQUENCE = re.compile(r"(?:please )?(save|run|forget) sequence (.+)")


def sequence(request, shortcuts, file):
    """Named navigation only. Re-parse on each use, even if the saved file changed."""
    verb, name = request.groups()
    if not file:
        return None, "Turn on history to use saved sequences."
    try:
        with open(file) as source:
            saved = json.load(source)
    except FileNotFoundError:
        saved = {}
    if not isinstance(saved, dict):
        raise ValueError("Cannot read saved sequences")
    if verb == "save":
        name, _, steps = name.partition(" as ")
        if not navigation(steps, shortcuts) or not 1 <= len(name) <= 48:
            return None, "Give the sequence a short name and up to ten navigation steps."
        saved[name] = steps
        answer = f"Saved sequence {name}."
    elif name not in saved:
        return None, f"There is no sequence called {name}."
    elif verb == "forget":
        del saved[name]
        answer = f"Forgot sequence {name}."
    else:
        steps = saved[name]
        lines = navigation(steps, shortcuts) if isinstance(steps, str) else None
        return lines, "" if lines else "That sequence has invalid steps."
    with tempfile.NamedTemporaryFile(mode="w", dir=os.path.dirname(file), delete=False) as target:
        try:
            json.dump(saved, target)
            target.close()
            os.replace(target.name, file)
        finally:
            if os.path.exists(target.name):
                os.unlink(target.name)
    return None, answer


def navigation(text, shortcuts):
    parts = re.split(r" (?:and then|then|and) ", text)
    if len(parts) > 5:
        return
    sequence = []
    for part in parts:
        step = NAVIGATION.fullmatch(SEQUENCES.get(part, part))
        if not step:
            return
        count = [None, "twice", "three times", "four times", "five times"].index(step[2]) + 1
        sequence.extend(instant(step[1], lambda _: False, shortcuts) * count)
    return sequence if len(sequence) <= 10 else None


def instant(text, find_app, shortcuts=None):
    """Command lines for a request simple enough to skip the model, else None. shortcuts: the backend's keys for
    what a shortcut does (contract.MEANINGS); without them the keys are "?", for when only a yes or no is wanted."""
    return next(filter(None, (_instant(said, text, find_app, shortcuts) for said in names.readings(plain(text), True))), None)


def _instant(said, text, find_app, shortcuts):
    t = re.sub(r"^(please|hey peregrine|peregrine|ok|okay) ", "", said)
    # Only repeated navigation, never a free-form sequence with side effects.
    if t in SEQUENCES or " then " in t or " and " in t or t.endswith((" twice", " times")):
        steps = navigation(t, shortcuts)
        if steps:
            return steps
    for pattern, make in INSTANT:
        m = re.fullmatch(pattern, t)
        if m:
            return [f"press {(shortcuts or {}).get(line[9:], '?')}" if line.startswith("shortcut ") else line for line in make(m)]
    m = re.fullmatch(r"(?:open|launch|start|switch (?:back )?to|go to)(?: up)?(?: the| my)? (.+?)(?: app)?", t)
    if m and find_app(m[1]):
        return ["open " + json.dumps(m[1])]
    m = re.match(r"\s*type[,:]?\s+(.+)", text, re.I | re.S)
    if m and quoted(m[1]) is not None:
        return ["type " + json.dumps(quoted(m[1]))]
    if m and not re.search(r"\b(in|into|then|and press|and hit|to the)\b", m[1]):
        return ["type " + json.dumps(m[1].rstrip(".") if len(m[1].split()) < 6 else m[1])]
    return None
