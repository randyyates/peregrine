"""The user's list of tasks: what they gave Peregrine to do, in order, until each is finished.

The model writes a task down as it hears it; Peregrine then takes them one by one, each as a request of its own: see Agent.go_on. The list is
kept in one private file, so that it outlives restarts and conversations with the model, which is told the open tasks with each request."""
import json, os, re, threading, time

STATES = ("waiting", "now", "handed", "needs", "done")      # now: in progress; handed: to Claude or another agent; needs: the user
MOST = 60                                   # open tasks there can be
NAME, NOTE, DETAILS, SAID = 90, 160, 1500, 500      # characters kept of a name, a note, the details and the user's words
KEPT, KEPT_FOR = 10, 24 * 3600              # finished ones that stay on the list, and for how many seconds
TOLD, LATELY = 12, 3                        # open tasks named to the model with each request, and finished ones


def clip(text, most):
    text = " ".join(str(text or "").split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def squash(text):
    return re.sub(r"[\W_]+", "", text.lower())


class Tasks:
    """changed(rows, held) is called when the list has changed: see rows() and held(). file() is where it is kept, or None if nothing may
    be saved."""
    def __init__(self, changed=lambda rows, held: None, file=lambda: None, clock=time.time):
        self.changed, self.file, self.clock = changed, file, clock
        self.lock = threading.RLock()
        self.paused = ""                    # why it does not go on until the user says so
        self.resting = True                 # it goes on once the user has said something: after a start, or when Peregrine stopped listening
        self.list = self._load()
        self.used = bool(self.list)         # something has been on it: the model may still believe so

    # ---- changing it. ValueErrors are in words for the model ----
    def add(self, name, details="", said=""):
        """Returns (the task, whether it is new): a request may be planned twice, and is on the list once."""
        name = clip(name, NAME)
        with self.lock:
            same = next((t for t in self.list if t["state"] != "done" and squash(t["name"]) == squash(name)), None)
            if same:
                same["details"] = clip(details, DETAILS) or same["details"]
            elif sum(t["state"] != "done" for t in self.list) >= MOST:
                raise ValueError(f"there are {MOST} open tasks on the list already: tell the user that some must go first")
            else:
                self.list.append({"n": self._number(), "name": name, "details": clip(details, DETAILS), "said": clip(said, SAID), "state": "waiting",
                                  "note": "", "watch": None, "begun": False, "ended": 0})
            task, self.used = dict(same or self.list[-1]), True
        self._changed()
        return task, not same

    def _number(self):
        return max((t["n"] for t in self.list), default=0) + 1

    def _find(self, n):
        t = next((t for t in self.list if t["n"] == n), None)
        if not t:
            raise ValueError(f"no task has number {n}. " + (self.note().strip() or "The list is empty."))
        return t

    def get(self, n):
        with self.lock:
            return next((dict(t) for t in self.list if t["n"] == n), None)

    def reword(self, n, name, details=""):
        with self.lock:
            t = self._find(n)
            t["name"], t["details"] = clip(name, NAME), clip(details, DETAILS) or t["details"]
        self._changed()

    def set(self, n, state, note=""):
        """n: a number, or "all" for every open task. Only one is in progress at a time."""
        with self.lock:
            some = [t for t in self.list if t["state"] != "done"] if n == "all" else [self._find(n)]
            if state == "now":
                for t in self.list:
                    if t["state"] == "now":
                        t["state"] = "waiting"
            for t in some:
                t.update(state=state, note=clip(note, NOTE), begun=t["begun"] or state == "now", ended=self.clock() if state == "done" else 0)
                if state != "handed":
                    t["watch"] = None
        self._changed()

    def remove(self, n):
        """n: a number, "all", or "done" for the finished ones."""
        with self.lock:
            gone = self.list if n == "all" else [t for t in self.list if t["state"] == "done"] if n == "done" else [self._find(n)]
            self.list = [t for t in self.list if not any(t is g for g in gone)]
        self._changed()

    def move(self, n, by=None):
        """Up (-1) or down (1) among the open ones; without by, to where it is next."""
        with self.lock:
            t, places = self._find(n), [i for i, t in enumerate(self.list) if t["state"] != "done"]
            if t["state"] == "done":
                return
            at = self.list.index(t)
            to = min(max(places.index(at) + by, 0), len(places) - 1) if by else 0
            self.list.insert(places[to], self.list.pop(at))
        self._changed()

    # ---- working through it ----
    def next(self):
        """The task to go on with, or None: the one that was interrupted, else the first that waits."""
        with self.lock:
            if self.paused or self.resting:
                return None
            return next((dict(t) for state in ("now", "waiting") for t in self.list if t["state"] == state), None)

    def pause(self, why):
        """The user stopped it: it goes on when they say so."""
        self._halt(why)

    def rest(self):
        """It goes on once the user has said something."""
        self._halt("")

    def _halt(self, why):
        with self.lock:
            for t in self.list:
                if t["state"] == "now":
                    t["state"] = "waiting"
            if any(t["state"] == "waiting" for t in self.list):
                self.paused = why or self.paused
            self.resting = self.resting or not why
        self._changed()

    def spoken(self):
        """The user has said something, and has been served."""
        if self.resting:
            self.resting = False
            self._changed()

    def go(self):
        self.paused, self.resting = "", False
        self._changed()

    def held(self):
        """Why tasks wait although nothing else is going on, for the window: "" if they do not."""
        with self.lock:
            if not any(t["state"] == "waiting" for t in self.list):
                return ""
        return f"Paused: {self.paused}" if self.paused else "Goes on when you next say something" if self.resting else ""

    # ---- handed over: see watcher.py ----
    def follow(self, n, label, watch):
        """Task n is with that session or program now, and a lookout tells how it goes. Without n: the task that was with it before."""
        with self.lock:
            t = next((t for t in self.list if t["n"] == n), None) if n else \
                next((t for t in self.list if t["state"] in ("needs", "handed") and t.get("with") == label), None)
            if not t:
                return False
            t.update(state="handed", note=label, watch=list(watch), ended=0)
            t["with"] = label
        self._changed()
        return True

    def heard(self, w, events):
        """A lookout has news, or its session is at work again."""
        with self.lock:
            mine = [t for t in self.list if t.get("watch") == [w["kind"], w["id"]]]
            for t in mine:
                asks, over = next((e for e in events if e["ask"]), None), next((e for e in events if e["over"]), None)
                if asks:
                    t.update(state="needs", note=clip(asks["plain"], NOTE))
                elif over and w.get("state") in ("idle", "ended 0"):
                    t.update(state="done", ended=self.clock())
                elif over and t["state"] != "done":     # closed, failed, or watched for a day
                    t.update(state="needs", note=clip(over["plain"], NOTE))
                elif not events and w.get("state") == "busy" and (t["state"] == "needs" or w.get("again")):
                    t.update(state="handed", note=w["label"], ended=0)
                else:
                    continue
                self._changed()

    def unwatched(self, watches):
        """Those lookouts are gone, because the user wished so."""
        with self.lock:
            for t in self.list:
                if t.get("watch") in [[w["kind"], w["id"]] for w in watches]:
                    t["watch"] = None
        self._changed()

    def check(self, watches):
        """After a start: a task whose lookout did not last cannot tell any more how it goes."""
        with self.lock:
            for t in self.list:
                if t["state"] == "handed" and t["watch"] and t["watch"] not in [[w["kind"], w["id"]] for w in watches]:
                    t.update(state="needs", note=f"I lost sight of {t['note']}: is it finished?", watch=None)
        self._changed()

    # ---- telling ----
    def note(self):
        """For the model, with each request. It costs nothing until something is on the list."""
        with self.lock:
            if not self.list:
                return "[The user's task list is empty.]\n" if self.used else ""
            words = {"now": "in progress", "waiting": "waiting", "needs": "needs the user", "handed": "handed over"}
            rank = {"now": 0, "waiting": 1, "needs": 1, "handed": 2}
            all_ = sorted((t for t in self.list if t["state"] != "done"), key=lambda t: rank[t["state"]])
            lines = [f"{t['n']} {words[t['state']]}" + (f" ({t['note']})" if t["note"] else "") + f": {t['name']}" for t in all_[:TOLD]]
            done = sorted((t for t in self.list if t["state"] == "done"), key=lambda t: -t["ended"])[:LATELY]
            return "[The user's task list:\n" + ("\n".join(lines) or "Nothing is open.") + \
                (f"\nand {len(all_) - TOLD} more" if len(all_) > TOLD else "") + \
                ("\nDone lately: " + "; ".join(f"{t['n']} {t['name']}" for t in done) if done else "") + \
                f"\nThe next new one gets number {self._number()}." + \
                (f' The list is paused ({self.paused.replace("you ", "the user ")}): write tasks "go" when they want it to go on.' if self.paused and all_ else "") + "]\n"

    def rows(self):
        """For the window: dicts with n, name, state and what to say of it. The finished ones last, the latest first."""
        words = {"waiting": "Waiting", "now": "In progress", "done": "Done"}
        with self.lock:
            done = sorted((t for t in self.list if t["state"] == "done"), key=lambda t: -t["ended"])
            return [{"n": t["n"], "name": t["name"], "state": t["state"], "says": words.get(t["state"]) or
                     ("With " if t["state"] == "handed" else "Needs you: ") + (t["note"] or "another agent" if t["state"] == "handed" else t["note"] or "your word")}
                    for t in [t for t in self.list if t["state"] != "done"] + done]

    def sheet(self):
        """For the iPhone app: the same rows in the same order, each with its note by itself, and why they wait."""
        with self.lock:
            notes = {t["n"]: t["note"] for t in self.list}
            return {"list": [{"n": r["n"], "name": r["name"], "state": r["state"], "note": notes[r["n"]]} for r in self.rows()], "held": self.held()}

    # ---- keeping it ----
    def clear(self):
        with self.lock:
            self.list, self.paused, self.used = [], "", False
        self._changed()

    def _changed(self):
        with self.lock:
            now = self.clock()
            kept = [t["n"] for t in sorted((t for t in self.list if t["state"] == "done"), key=lambda t: -t["ended"])[:KEPT] if now - t["ended"] < KEPT_FOR]
            self.list = [t for t in self.list if t["state"] != "done" or t["n"] in kept]
            if not any(t["state"] in ("waiting", "now") for t in self.list):
                self.paused = ""
            self.save()
            self.changed(self.rows(), self.held())

    def save(self):
        path = self.file()
        if not path:
            return
        try:
            with self.lock:
                with open(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                    json.dump({"paused": self.paused, "tasks": self.list}, f, ensure_ascii=False)
                os.replace(path + ".new", path)
        except OSError as e:
            print(f"tasks not saved: {e}", flush=True)

    def _load(self):
        try:
            with open(self.file() or "") as f:
                kept = json.load(f)
            tasks = [t for t in kept["tasks"] if {"n", "name", "details", "said", "state", "note", "watch", "begun", "ended"} <= set(t) and t["state"] in STATES]
            self.paused = str(kept.get("paused") or "")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return []
        for t in tasks:                     # nobody is at it any more
            t["state"] = "waiting" if t["state"] == "now" else t["state"]
        return tasks
