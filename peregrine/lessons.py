"""Teaching guides: one note per subject, in the user's Obsidian vault, that tells Peregrine how to teach it.

A guide is written once, by the model, the first time the subject comes up, and kept as plain Markdown the user may edit:
whatever is in the note is what Peregrine follows. It sets how to teach (what to start from, the order, what learners get
wrong, how to check understanding, what to show on the board), not new knowledge: the model knows what it knows.
"""
import json, os, re, threading
from . import backends, paths
from .backends import contract

FOLDER = os.path.join("Peregrine", "Teaching")
CHARS = 12000                               # of a guide, given to the model
WRITE = """You write teaching guides for Peregrine, a voice assistant that teaches one learner at a time on a computer. It \
speaks, draws on a board (text, boxes, arrows, plots of formulas, numbered steps, ticks and crosses) and can use the apps \
on the computer to demonstrate. Write the guide for the subject you are given, in Markdown, about 600 to 1000 words:

# <Subject>
One line: what this guide covers.
## How to teach it
The approach that works best for this subject, and the teacher's manner.
## Start by finding out
Two or three questions that place the learner's level, then where to begin for each answer.
## Path
The topics in order, each with its key idea in one line and one concrete example worth showing.
## Common mistakes
The misconceptions learners really have, and how to correct each.
## Showing it
What to draw on the board, and which apps on [[computer]] demonstrate it well (only common, free ones).
## Checking understanding
Short questions or tasks to ask, from easy to hard.
## Sources
Where to check facts that must be exact, such as standard textbooks or official documentation.

Be accurate. Leave out anything you are unsure of rather than guess. Reply with the Markdown only."""


def folder():
    """The user's Obsidian vault if they have one open (the one Obsidian opened last), else Peregrine's own vault.
    PEREGRINE_TEACHING names a folder outright."""
    if os.environ.get("PEREGRINE_TEACHING"):
        return os.environ["PEREGRINE_TEACHING"]
    try:
        with open(os.path.expanduser("~/.config/obsidian/obsidian.json")) as f:
            vaults = [v for v in json.load(f).get("vaults", {}).values() if os.path.isdir(v.get("path", ""))]
        if vaults:
            best = max(vaults, key=lambda v: (bool(v.get("open")), v.get("ts", 0)))
            return os.path.join(best["path"], FOLDER)
    except (OSError, ValueError, AttributeError):
        pass
    return os.path.join(paths.VAULT, FOLDER)


def title(subject):
    """A file name for the subject: "organic chemistry" -> "Organic chemistry"."""
    name = " ".join(re.sub(r'[\\/:*?"<>|#^\[\]]+', " ", subject).split()).strip(" .")[:80]
    return name[:1].upper() + name[1:]


class Lessons:
    def __init__(self, write, where=None):
        """write(prompt, text) -> lines: one request to the model, away from the conversation."""
        self.write, self.where, self.lock = write, where, threading.Lock()

    @property
    def folder(self):
        return self.where or folder()

    def names(self):
        try:
            return sorted(n[:-3] for n in os.listdir(self.folder) if n.endswith(".md") and not n.startswith("."))
        except FileNotFoundError:
            return []

    def find(self, subject):
        """An existing guide for the subject, by name, letting "chemistry" find "Chemistry" and "the guitar" find "Guitar"."""
        squash = lambda s: re.sub(r"\b(?:the|a|an|of|to|how|basics|intro(?:duction)?)\b|[\W_]+", "", s.lower())
        want = squash(subject)
        return next((n for n in self.names() if squash(n) == want), None)

    def guide(self, subject, say=lambda text: None):
        """The guide's text, written first if there is none. Returns (name, text, new)."""
        subject = " ".join(subject.split())
        if not subject:
            raise ValueError("teach needs a subject")
        with self.lock:
            name = self.find(subject)
            new = name is None
            if new:
                name = title(subject)
                say(f"Writing a teaching guide for {name}. This takes a moment")
                text = "\n".join(self.write(contract.fill(WRITE, backends.load("system").FACTS), f"The subject: {subject}")).strip()
                text = re.sub(r"\A```(?:markdown)?\n|\n```\Z", "", text).strip()
                if len(text) < 200:
                    raise RuntimeError(f"the teaching guide for {name} came back empty")
                os.makedirs(self.folder, exist_ok=True)
                path = os.path.join(self.folder, name + ".md")
                with open(path + ".new", "w", encoding="utf-8") as f:
                    f.write(f"---\ntags: [peregrine, teaching]\n---\n{text}\n\n*Written by Peregrine. Edit it: Peregrine "
                            "teaches by what this note says.*\n")
                os.replace(path + ".new", path)
            with open(os.path.join(self.folder, name + ".md"), encoding="utf-8", errors="replace") as f:
                text = re.sub(r"\A---\n.*?\n---\n", "", f.read(), flags=re.S).strip()
        return name, text[:CHARS], new

    def note(self):
        """For a new conversation: which guides exist."""
        names = self.names()
        return f"[Teaching guides you have: {', '.join(names[:80])}]\n" if names else ""
