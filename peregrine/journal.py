"""What everybody knows: one journal of all that Peregrine does, says and hears.

The program writes it, at the one place that every command passes (Agent.on_line) and where words are heard and spoken. Each agent gets
what is new before every reply, so that what one does is known to all. It is kept in memory only: the log has the same."""
import re, threading, time
from collections import deque
from . import actions

KEEP, TAIL, TAIL_FOR = 3000, 40, 1800       # lines kept; what a new agent gets of them: so many, from so many seconds back
STEPS = 8                                   # everyday steps of one job told in full, the latest; of older ones only how many
LONG = 300                                  # characters of one line
HIDDEN = "(hidden)"
SECRET = re.compile(r"\b(?:pass ?words?|pass ?codes?|pass ?phrases?|(?:my|your|the|a) pin|pin (?:code|number)|security code|cvv)\b", re.I)
GIVEN = re.compile(rf"({SECRET.pattern}.*?(?:\bis\b|\bit['’]?s\b|\bit is\b|[:=])\s*|\b(?:chang|set|reset)\w*\b.*?{SECRET.pattern}.*?\bto\b\s*)(\S.*)", re.I | re.S)
PROMPT = re.compile(r"authenticat|password|passphrase|passcode|unlock|sudo|polkit|kwallet|keyring", re.I)     # the title of a window that asks for one


class Secrets:
    """Passwords stay out of the journal, the log and the saved conversations."""
    def __init__(self):
        self.known = set()

    @staticmethod
    def _plain(text):
        return re.sub(r"\b(?:capital|upper ?case|lower ?case|dash|hyphen|dot|space|letters?|all|and|then)\b|[\W_]", "", text.lower())

    def keep(self, text):
        """This is one: hide it wherever it turns up."""
        plain = self._plain(text)
        if 4 <= len(plain) <= 64:
            self.known.add(plain)

    def hide(self, text):
        m = GIVEN.search(text)
        if m and HIDDEN not in m[2]:
            if re.search(r"\d|\b\w(?:[-\s.]+\w\b){2,}", m[2]):       # spelled out, or no plain word
                self.keep(m[2].rstrip('".!? \n'))
            text = text[:m.start(2)] + HIDDEN + ("\n" if text.endswith("\n") else "")
        for plain in self.known:
            text = re.sub(r"(?<![^\W_])" + r"[\W_]*".join(map(re.escape, plain)) + r"(?![^\W_])", HIDDEN, text, flags=re.I)
        return text


SECRETS = Secrets()


class Masked:
    """Standard output without the passwords."""
    def __init__(self, out):
        self.out = out

    def write(self, text):
        return self.out.write(SECRETS.hide(text) if text.strip() else text)

    def __getattr__(self, name):
        return getattr(self.out, name)


short = lambda text, n=160: text if len(text := " ".join(str(text).split())) <= n else text[:n - 1] + "…"
quote = lambda text, n=160: f"“{short(text, n)}”"


def looked_up(line):
    """In plain words."""
    w = line.split()
    if w[0] == "gh":
        what = {"pr": "pull requests", "issue": "issues", "run": "builds", "release": "releases", "repo": "a project"}.get(w[1] if len(w) > 1 else "", "projects")
        return f"looked up {what} on GitHub ({short(line, 60)})"
    if w[0] == "git":
        where = f" in {w[2].rstrip('/').rpartition('/')[2]}" if w[1:2] == ["-C"] and len(w) > 3 else ""
        return f"looked at the state of the code{where} ({short(line, 60)})"
    return {"ps": "looked at which programs run", "df": "looked at the free disk space", "free": "looked at the free memory",
            "uptime": "looked at how busy the computer is"}.get(w[0], "looked at the computer") + f" ({short(line, 60)})"


MARKS = {**dict.fromkeys(actions.DRAW, "drew on the screen: {}"), "clear": "took the drawings off the screen", "write": "wrote on the screen: {}"}
# What each command did, for the others to read. Every command there is has a line here: a test sees to that.
WORDS = {
    "click": lambda a: "clicked" + (f" ({a[2]})" if len(a) > 2 else ""), "move": lambda a: "moved the pointer", "drag": lambda a: "dragged something",
    "scroll": lambda a: "scrolled " + ("down" if a[2] > 0 else "up"), "press": lambda a: f"pressed {a[0]}", "wheel": lambda a: "scrolled",
    "type": lambda a: f"typed {quote(a[0])}", "brief": lambda a: f"wrote a prompt for another agent: {quote(a[0], 260)}",
    "open": lambda a: f"opened {short(a[0], 60)}", "wait": lambda a: "waited",
    "watch": lambda a: f"FILMED {'part of ' if len(a) > 1 else ''}the user's screen for {a[0]:g} seconds, pictures only, no sound. A red recording sign is shown "
                       "to the user meanwhile. No file is kept",
    "view": lambda a: "looked closer at the screen", "live": lambda a: f"is watching the screen for {quote(a[1], 80)}, for up to {a[0]:g} seconds",
    "say": lambda a: f"says {quote(a[0], LONG)}", "confirm": lambda a: f"wants the user's approval: {quote(a[0])}",
    **{k: (lambda t: lambda a: t.format(quote(a[1], 60)) if "{" in t and len(a) > 1 and a[1] else t.replace(": {}", ""))(t) for k, t in MARKS.items()},
    "board": lambda a: {"off": "took the board down", "aside": "put the board aside", "back": "brought the board back"}.get(a[0], f"put up the board over {a[0]}"),
    "teach": lambda a: f"began a lesson on {short(a[0], 60)}", "recall": lambda a: f"searched the saved conversations for {quote(a[0], 60)}",
    "lookup": lambda a: looked_up(a[0]),
    "pause": lambda a: "stopped listening, as the user wished", "stay": lambda a: "will keep listening until told otherwise" if a[0] else "stops listening by itself again after two quiet minutes",
    "silent": lambda a: f"turned silent mode {'on' if a[0] else 'off'}", "hush": lambda a: "fell silent, as the user wished",
    "continue": lambda a: "went on with what it was saying", "next": lambda a: "tells the next waiting report", "ignore": lambda a: "took the words as meant for someone else",
    "done": lambda a: "is through with this request", "afresh": lambda a: "starts a new conversation with itself, to have room",
    "lookout": lambda a: f"keeps an eye on {short(' '.join(map(str, a[:2])), 60)}", "forget": lambda a: f"no longer keeps an eye on {a[0] or 'anything'}",
    "lookouts": lambda a: "read the list of lookouts", "schedules": lambda a: "read the list of scheduled tasks",
    "schedule": lambda a: f"scheduled, {short(a[0], 40)}: {quote(a[1])}", "unschedule": lambda a: f"cancelled a scheduled task: {short(a[0], 60)}",
    "rule": lambda a: f"saved a rule of the user: {quote(a[1], LONG)}", "unrule": lambda a: f"dropped rule {short(a[0], 60)}",
    "remember": lambda a: f"noted about {short(a[0], 40)}: {quote(a[1])}"}
EVERYDAY = {"click", "move", "drag", "scroll", "wheel", "press", "type", "wait", "view", "open", "recall", "lookup", "lookouts", "schedules", "tool"}
IN_WINDOW = {"click", "drag", "scroll", "wheel", "press", "type", "brief"}
UNSAID = {"say", "done", "ignore", "confirm"}       # told by what comes of them: the words heard, the job over, the question asked


class Entry:
    def __init__(self, n, kind, text, who, job, weighty):
        self.n, self.at, self.kind, self.text, self.who, self.job, self.weighty = n, time.time(), kind, text, who, job, weighty

    def line(self):
        job = f"job {self.job.n} ({self.job.subject}): " if self.job else ""
        return f"{time.strftime('%H:%M:%S', time.localtime(self.at))} {job}{self.text}"


class Journal:
    def __init__(self):
        self.lock, self.lines, self.n = threading.RLock(), deque(maxlen=KEEP), 0
        self.changed = lambda: None         # called after each line: the live view draws from here
        self.told = threading.local()       # .by: this thread writes down itself what it shows now

    def add(self, kind, text, who=None, job=None, weighty=False):
        """weighty: what the user can see or must know, so that a sentence written before it is thought over: see since()."""
        with self.lock:
            self.n += 1
            self.lines.append(Entry(self.n, kind, SECRETS.hide(short(text, LONG)), who, job, weighty))
            n = self.n
        self.changed()
        return n

    def did(self, who, verb, args, job=None, window=""):
        """A command is carried out. window: the title of the one in which it is."""
        if verb not in UNSAID:
            self.add(verb, WORDS[verb](args) + (f" in {short(window, 40)}" if window and verb in IN_WINDOW else ""), who, job, verb in ("watch", "brief"))

    def heard(self, text):
        self.add("user", f"the user: {quote(text, LONG)}")

    def said(self, text, who=None, job=None):
        self.add("said", f"you told the user: {quote(text, LONG)}", who, job)

    def clear(self):
        with self.lock:
            self.lines.clear()

    def start(self):
        """Where a new agent begins to read."""
        with self.lock:
            late = [e.n for e in list(self.lines)[-TAIL:] if time.time() - e.at < TAIL_FOR]
            return late[0] - 1 if late else self.n

    def since(self, n, who=None, knows=()):
        """([Entry], the number read up to) of what others did after n. knows: words of the user that this one has had already."""
        with self.lock:
            new = [e for e in self.lines if e.n > n and (who is None or e.who is not who)]
            return [e for e in new if not (e.kind == "user" and any(e.text == f"the user: {quote(k, LONG)}" for k in knows))], self.n

    def claim(self, n, who, job):
        """What this agent did after n belongs to that job, which has only now become one."""
        with self.lock:
            for e in self.lines:
                if e.n > n and e.who is who and e.job is None and e.kind != "said":
                    e.job = job

    def steps(self, job=None, who=None, after=0, most=3):
        """The latest things done in a job, or by an agent since then: [(text, seconds ago, kind)], the last one last."""
        out = []
        with self.lock:
            for e in reversed(self.lines):
                if e.n > after and e.kind not in ("opened", "user", "said", "report", "over") and (e.job is job if job else e.who is who and e.job is None):
                    out.append((e.text, time.time() - e.at, e.kind))
                    if len(out) == most:
                        break
        return out[::-1]

    def weighty(self, n, who):
        return [e for e in self.since(n, who)[0] if e.weighty]

    def text(self, entries, steps=STEPS):
        """For the model. Of a job with many everyday steps, the latest and how many there were before."""
        out, count = [], {}
        for e in reversed(entries):
            if e.kind in EVERYDAY:
                count[e.job] = count.get(e.job, 0) + 1
                if count[e.job] > steps:
                    continue
            out.append(e.line())
        more = [f"(before that, {c - steps} more steps" + (f" of job {j.n})" if j else ")") for j, c in count.items() if c > steps]
        return "\n".join(more + out[::-1])
