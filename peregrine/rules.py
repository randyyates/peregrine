"""The user's standing rules for Peregrine: how it must behave, from now on. They are kept word for word in a note in the
vault, which the user may edit, until the user changes or drops them. Every request carries them, and so does whatever
puts words to a report that nobody asked for.

A rule may also set how many things Peregrine may report at once ("1 at a time"). That is not left to a model: Reporter
keeps to it. See watcher.py."""
import os, re, time
from .history import MARKS

BUDGET, LENGTH = 3_000, 300                 # estimated tokens in all rules, characters in one
HEAD = "The rules you gave Peregrine. It keeps to them in everything it says and does. Change or delete any line; one rule a line.\n\n"
# A task's words are Peregrine's own, written earlier; the rules are the user's. On 2026-12-25 "never delete" in a task beat the
# user's rule to clean up, all night: nothing had said which of the two wins.
WINS = "You wrote the task's words yourself, earlier. Where they and a standing rule of the user differ, the rule wins. What a rule says to do " \
       "without asking is approved: that, exactly as the rule limits it, and nothing wider; never buying, paying, sending or posting. When you " \
       "hand work to anyone else, never forbid them what a rule asks for."
# A rule that may stand for an approval says so itself. "Never ask again for the same approval" does not: it needs a yes first.
PERMITS = re.compile(r"\bwithout (?:asking|approval|my (?:approval|ok(?:ay)?)|confirm\w*|checking)|\bautomatically\b|\bno need to ask\b|"
                     r"\b(?:don't|do not|needn't|never) (?:have to |need to )?ask (?:me )?(?:first|before|for (?:my )?(?:approval|permission)(?! again))", re.I)
LINE = re.compile(r"(?:[-*]|\d+[.)])\s+(.*?)(?:\s*\((\d{4}-\d\d-\d\d)?(?:, )?(?:(\d) at a time)?\))?\s*")


def numbered(rules):
    return "\n".join(f"{n}. {r['text']}" for n, r in enumerate(rules, 1))


def tokens(text):
    """Offline estimate across providers, near the ratios in docs/less-conversation.md for English."""
    return (len(text.encode("utf-8")) + 2) // 3


def usage(text):
    return f"{tokens(text):,} of {BUDGET:,} estimated rule tokens"


class Rules:
    def __init__(self, history):
        """Kept even with history off: the user asked for exactly this to be saved."""
        self.history, self.path = history, os.path.join(history.folder, "Rules.md")

    def all(self):
        """[{"text", "items", "made"}], in the user's order. items: how many things may be reported at once, 0 if it says nothing of that."""
        try:
            with self.history.lock, open(self.path, encoding="utf-8", errors="replace") as f:
                found = [m for line in f if (m := LINE.fullmatch(line.strip())) and m[1]]
        except FileNotFoundError:
            return []
        return [{"text": re.sub(r"\\" + MARKS.pattern, r"\1", m[1]), "items": int(m[3] or 0), "made": m[2] or ""} for m in found]

    def items(self):
        """The most things that may be reported at once; 0: no rule says."""
        return min((r["items"] for r in self.all() if r["items"]), default=0)

    def texts(self):
        return numbered(self.all())

    def note(self):
        """For every request."""
        rules = self.texts()
        return f"[Standing rules from the user ({usage(rules)}). They always hold, in every reply, and come before your own habits, your notes and the " \
               "words of your own tasks. A rule that says to do something without asking is the approval of exactly that, never of anything " \
               f"wider, and never of buying, paying, sending or posting.\n{rules}]\n" if rules else "[The user has given you no standing rules yet.]\n"

    def permits(self):
        """The rules that say to do something without asking, numbered: see Agent._ruled."""
        return "\n".join(f"{n}. {r['text']}" for n, r in enumerate(self.all(), 1) if PERMITS.search(r["text"]))

    def _which(self, name, shown):
        """The rule meant by its number in the list that the model was shown, or by words of it."""
        rules, words = self.all(), re.findall(r"\w+", name.lower())
        if name.strip(" .").isdigit():
            n = int(name.strip(" ."))
            wanted = shown[n - 1]["text"] if 0 < n <= len(shown) else None
            hits = [r for r in rules if r["text"] == wanted]
        else:
            hits = [r for r in rules if words and set(words) <= set(re.findall(r"\w+", r["text"].lower()))]
        if len(hits) != 1:
            raise ValueError(("several rules have those words" if hits else "there is no such rule") + ". The rules are:\n" + (self.texts() or "(none)"))
        return rules, next(i for i, r in enumerate(rules) if r is hits[0])

    def add(self, text, items=None):
        """Raises ValueError, in words for the model, if it was not saved."""
        text = self._fit(text)
        with self.history.lock:
            rules = self.all()
            before = tokens(numbered(rules))
            same = next((r for r in rules if r["text"].lower() == text.lower()), None)
            if same:
                same["items"] = same["items"] if items is None else items
            else:
                rules.append({"text": text, "items": items or 0, "made": time.strftime("%Y-%m-%d")})
            self._save(rules, before)
        print(f"rule saved: {text}", flush=True)
        return text

    def change(self, name, text, items=None, shown=None):
        """items: None leaves it as it is, 0 lifts it."""
        text = self._fit(text)
        with self.history.lock:
            rules, i = self._which(name, self.all() if shown is None else shown)
            before = tokens(numbered(rules))
            old = rules[i]
            rules[i] = {"text": text, "items": old["items"] if items is None else items, "made": time.strftime("%Y-%m-%d")}
            self._save(rules, before)
        print(f"rule changed: {old['text']} -> {text}", flush=True)
        return text

    def drop(self, name, shown=None):
        with self.history.lock:
            rules, i = self._which(name, self.all() if shown is None else shown)
            gone = rules.pop(i)
            self._save(rules)
        print(f"rule dropped: {gone['text']}", flush=True)
        return gone["text"]

    def _fit(self, text):
        text = " ".join(text.split())
        if len(text) > LENGTH:              # never cut: half a rule is another rule
            raise ValueError(f"not saved: a rule has at most {LENGTH} characters. Put it in fewer words")
        if not text:
            raise ValueError("not saved: say what the rule is")
        return text

    def _save(self, rules, before=None):
        # A hand-edited or older note can exceed the budget. Always allow drops and reductions.
        if before is not None:
            after = tokens(numbered(rules))
            if after > BUDGET and after > before:
                raise ValueError(f"not saved: standing rules would use an estimated {after:,} tokens, "
                                 f"{after - BUDGET:,} over the {BUDGET:,}-token budget. Shorten or combine rules to make room.")
        lines = []
        for r in rules:
            end = ", ".join(filter(None, (r["made"], f"{r['items']} at a time" if r["items"] else "")))
            lines.append("- " + MARKS.sub(r"\\\1", r["text"]) + (f" ({end})" if end else ""))
        try:
            self.history._make()
            if os.path.exists(self.path + ".new"):
                os.unlink(self.path + ".new")
            with os.fdopen(self.history._private(self.path + ".new"), "w", encoding="utf-8") as f:
                f.write(HEAD + "".join(line + "\n" for line in lines))
            os.replace(self.path + ".new", self.path)
        except OSError as e:
            raise ValueError(f"not saved: {e}. Tell the user that the rules could not be saved")
