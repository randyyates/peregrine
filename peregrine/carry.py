"""What Peregrine carries from one request to the next. The vault holds everything; the conversation with the model starts from a clean page
with each request, and takes along only:

  the opening     your rules, how you two talk, and the index: what is in the vault and how to get it. Always, all of it
  the exchanges   the last few, word for word, with what was done in them
  the finds       what the request's own words turn up in the vault: see recollect.py, Apps.about and Tasks.note

The model asks for the rest with recall."""
import re, threading, time

MOST, WHOLE = 8, 3                          # exchanges that are carried, and how many of the newest at full length
FULL, SHORT, ALL = 1200, 600, 6000          # characters of one at full length, of an older one, and of all together
LINE = 600                                  # characters of one command in it
IDLE = ("wait", "move", "done")             # what says nothing about what was done
INDEX = """[Your vault holds everything from before. With each request comes only what its words turned up there; if that leaves something open, \
ask for more with recall, which ends your turn and brings:
recall "words": all earlier conversations, notes and key facts that have those words. recall "": the latest conversation in full. recall \
"YYYY-MM-DD": that day
recall "key facts": what was lately found out, chosen and turned down
recall "task list": every task on the user's list{notes}]
"""


def clip(text, most):
    text = " ".join(text.split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


class Exchanges:
    """The last few exchanges with the user. After a start they come from the saved conversation, without what was done on the screen."""
    def __init__(self, history=None):
        self.history, self.lock = history, threading.Lock()
        self.list, self.seeded = [], history is None        # (time it began, text, whether Peregrine took it as not for it)

    def add(self, said, did, note="", at=None, who="The user"):
        """said: what began it; did: the lines the model wrote; note: how it ended, if not as it should."""
        lines = [clip(line, LINE) for line in did if line.split(" ")[0] not in IDLE]
        self.put(f"{who}: {said}\nYou: {' | '.join(lines) or '(nothing)'}" + (f" ({note})" if note else ""), at, lines == ["ignore"])

    def put(self, text, at=None, ignored=False):
        """Of what was not meant for Peregrine only the latest stays, in case it was after all."""
        with self.lock:
            self._seed()
            kept = [e for e in self.list if not e[2]]
            if ignored and self.list and self.list[-1][2]:
                kept.append(self.list[-1])
            self.list = [*kept, (at or time.time(), text, ignored)][-MOST:]

    def amend(self, text):
        """Something that became known of the last one."""
        with self.lock:
            if self.list:
                at, before, ignored = self.list[-1]
                self.list[-1] = at, f"{before} {text}", ignored

    def _seed(self, but=""):
        """but: a request that has been saved already, and is only now being answered."""
        if self.seeded:
            return
        self.seeded = True
        for t, kind, text in self.history.latest(4 * MOST):
            if kind == "said" and text and text in but:
                continue
            if kind == "said" or not self.list:
                self.list.append((t, ("The user: " if kind == "said" else "You: ") + text, False))
            else:
                self.list[-1] = self.list[-1][0], f"{self.list[-1][1]}\nYou: {text}", False
        self.list = self.list[-MOST:]

    def note(self, now=""):
        """For the request that goes out now."""
        with self.lock:
            self._seed(now)
            lines, left = [], ALL
            for i, (t, text, _) in enumerate(reversed(self.list)):
                day = "%H:%M" if time.localtime(t)[:3] == time.localtime()[:3] else "%Y-%m-%d %H:%M"
                line = f"{time.strftime(day, time.localtime(t))} " + self._fit(text, FULL if i < WHOLE else SHORT)
                left -= len(line)
                if left < 0:
                    break
                lines.append((t, line))
            if self.history:                # the search need not bring these
                self.history.told_from = lines[-1][0] if lines else float("inf")
        return "[Your last exchanges with the user, oldest first. A record: what is done in them is done, so do not do it again unless asked.\n" + \
            "\n".join(line for _, line in reversed(lines)) + "]\n" if lines else ""

    def _fit(self, text, most):
        """What was said first and what came of it last tell the most."""
        return text if len(text) <= most else f"{text[:most // 2].rstrip()} … {text[-most // 2:].lstrip()}"

    def aside(self):
        """The user wants a new start: only the last one stays."""
        with self.lock:
            self._seed()
            self.list = self.list[-1:]

    def forget(self):
        with self.lock:
            self.list, self.seeded = [], True


def index(history, apps, lessons):
    """The small index: what the vault holds, by name. It changes only when a note is added, so that it stays in the model's cache."""
    others = history.others()
    return INDEX.format(notes=f"\nrecall with its name, a note of the user's: {', '.join(others[:40])}" if others else "") + apps.note() + lessons.note()


def recall(query, history, apps, facts, tasks):
    """What the model asked for."""
    said = re.sub(r"\W+", " ", query.lower()).strip()
    if said == "key facts":
        return facts.note() or "[There are no key facts yet.]"
    if said in ("task list", "tasks", "the task list"):
        return tasks.note() or "[The user's task list is empty.]"
    return history.named(query) + apps.about(query, whole=True) + history.recall(query)
