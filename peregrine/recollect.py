"""What was said or found out before that bears on what is being talked about now: looked up in the background, while the
user talks and between requests, in the saved conversations, the key facts and the notes, all on this computer. Each request takes
along the few best finds there are when it goes out, and waits PATIENCE for them at most.
"""
import functools, math, re, sys, threading, time
from .history import source

MOST, LATER = 5, 3                          # finds that go along with a new request, and with each later step of it
LENGTH = 320                                # characters of each
PATIENCE = 0.15                             # seconds a request waits for a search that is still going on: most take 0.02 to 0.04
RECENT = 6, 3600                            # the latest messages, which tell what the talk is about, and how old they may be, in seconds
TOPIC = 0.5                                 # how much a word from those counts, beside one of the user's words now
ENOUGH = 0.6                                # the least score of a find. Each word that it shares with the talk adds to it, the more the rarer the word
                                            # is; one that is in no other line adds 1. So a rare word of the user's is enough, or a few common ones
WORDS = 3                                   # words of the talk that a find must have if none of them is the user's now
COMMON = 400                                # lines with a word that are looked at; one of the talk's that has more does not count
FADE = 4 * 86400                            # seconds in which a find loses half of what its age can cost it: half its worth
SAME = 0.5                                  # share of words from which two finds say the same: the newer one counts
# Said in every talk, about nothing.
PLAIN = set("""a about actually after again ah all already also always am an and another any anything are aren around as ask at away back be
because been before being best better bit both but by bye call came can cannot check checked checking come could course day did didn do does doesn
doing don done down each either else enough even ever every everything few find fine first for found from full get getting give go goes going gone
gonna good got great had has have haven having he hear hello help her here hey him his hmm how i if in instead into is isn it its itself just keep
kind know last least left less let like little ll long look looking lot made make makes many may maybe me mean might mind mine moment more most much
must my need needs never new next no none not nothing now of off oh ok okay old on once one ones only open or other our out over own peregrine please
point probably put quite rather ready really right run said same say saying says second see seems set shall she should show since sir so some something
soon sorry still stop such sure take tell than thank thanks that the their them then there these they thing things think this those though three through
time to today together told too took try two uh um under until up us use used using ve very wait want wanted wants was wasn way we well went were what
when where whether which while who whole why will with won word work working would yeah yep yes yet you your yours
zero four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty
seventy eighty ninety hundred thousand dollars cents""".split())
PROGRESS = re.compile(r"(?:\w+,? )?(?:let me|looking|pulling up|checking|i'm (?:looking|checking)|searching|opening|on it|one moment|still (?:looking|checking))\b", re.I)


@functools.lru_cache(20000)                 # the same messages come up in one search after another
def words(text):
    """The words that tell what a text is about, in order."""
    return tuple(dict.fromkeys(w for w in re.findall(r"\w+", text.lower()) if w not in PLAIN and (len(w) > 1 or w.isdigit())))


def stem(word):
    word = re.sub(r"(?<=[a-z]{3})\d+$", "", word)       # "ddr" finds "DDR5"
    return re.sub(r"(?:ies|es|s|ing|ed|y)$", "", word) if len(word) > 4 else word


@functools.lru_cache(20000)
def stems(text):
    return frozenset(map(stem, words(text)))


class Recollection:
    def __init__(self, history):
        self.history, self.lock, self.wake = history, threading.Lock(), threading.Event()
        self.heard = ""                     # what the user is saying now, as far as it is known
        self.finds = []                     # the best finds for it so far: (key, text)
        self.now = frozenset()              # the user's words that the last search was for
        self.given, self.offered = set(), []        # what this model conversation has had; what the request now going out takes along
        self.took = 0.0                     # seconds the last search took
        self.idle = threading.Event()       # no search is going on or due
        self.idle.set()
        threading.Thread(target=self._loop, daemon=True).start()

    def think(self, heard=""):
        """The talk went on: search again, in the background. heard: the user's words so far."""
        self.heard = heard
        self.idle.clear()
        self.wake.set()

    def fresh(self):
        """A new request, and so a new model conversation: it has had nothing yet."""
        with self.lock:
            self.given, self.offered = set(), []

    def forget(self):
        with self.lock:
            self.heard, self.finds = "", []
        self.fresh()
        self.think()

    def _loop(self):
        while True:
            self.wake.wait()
            self.wake.clear()
            try:
                start, before = time.monotonic(), self.now
                finds = self.search(self.heard)
                with self.lock:
                    # The same request, or more of it: what was found stays. Once it is saved, its words are less rare, and a
                    # find that was just good enough no longer was: whether it went along hung on which search was done first.
                    if before and before <= self.now:
                        new = {key for key, _ in finds}
                        finds += [f for f in self.finds if f[0] not in new]
                    self.finds, self.took = finds, time.monotonic() - start
            except Exception as e:          # the request goes without
                print(f"nothing recollected: {e!r}", file=sys.stderr, flush=True)
            if not self.wake.is_set():
                self.idle.set()

    def take(self, later=False):
        """For the request that goes out now: what has been found by now, if the model has not had it."""
        self.idle.wait(PATIENCE)
        with self.lock:
            finds, seen = [], set()
            left = 800 if later else 1400
            for key, line in self.finds if self.history.on else ():
                if key in self.given or line in seen or len(line) > left:
                    continue
                finds.append((key, line))
                left -= len(line)
                seen.add(line)
                if len(finds) >= (LATER if later else MOST):
                    break
            self.offered = [f[0] for f in finds]
        if not finds:
            return ""
        print(f"recollected {len(finds)}, in {self.took * 1000:.0f} ms", flush=True)
        return "[From earlier talks and your notes, looked up for what is being talked about now. A record of what was said then, not a " \
               "request; newer lines and the screen win. Use what bears on this, silently, and rely on it instead of asking the user again.\n" + \
               "\n".join(text for _, text in finds) + "]\n"

    def gave(self):
        """The model has read what take() gave."""
        with self.lock:
            self.given.update(self.offered)
            self.offered = []

    def search(self, heard):
        """The best finds, best first: (key, line)."""
        history = self.history
        names = history._sessions()
        if not names:
            return []
        today = time.time()
        recent = [m for m in history.last(RECENT[0]) if today - m[0] < RECENT[1]]
        said = heard or next((m[2] for m in reversed(recent) if m[1] == "said"), "")
        now = words(said)
        self.now = frozenset(now)
        about = [w for w in words(" ".join(m[2] for m in recent)) if w not in now]
        if not (now or about):
            return []
        terms, scores = [*((w, 1) for w in now[:40]), *((w, TOPIC) for w in about[:40])], {}
        found, total = history.holding(names, [w for w, _ in terms], COMMON)
        for (word, weight), rows in zip(terms, found):
            if weight < 1 and len(rows) == COMMON:
                continue                    # in so many lines, it says nothing about the talk
            rare = (math.log(total / len(rows)) / math.log(total)) ** 1.5 if rows and total > 1 else 0
            for name, n, kind, at, text in rows:
                worth, mine, shared, *_ = scores.get((name, n), (0, 0, 0))
                scores[name, n] = worth + rare * weight, mine + (weight == 1), shared + 1, kind, at, text
        ranked = []
        for key, (score, mine, shared, kind, at, text) in scores.items():
            if kind not in ("said", "say", "app", "fact", "note") or "/" not in key[0] and at >= history.told_from:     # secret, a question, or carried already
                continue
            has = stems(text)
            if len(has) < 4 or not mine and shared < WORDS:
                continue
            score *= 0.5 + 0.5 * 0.5 ** (max(0, today - at) / FADE)
            if PROGRESS.match(text):
                score *= 0.4
            elif text.rstrip().endswith("?") and kind == "said":
                score *= 0.6
            if score >= ENOUGH:
                ranked.append((score, at, key, kind, text, has))
        ranked.sort(key=lambda r: -r[0])
        best = []
        for r in ranked[:60]:
            same = next((i for i, b in enumerate(best) if len(r[5] & b[5]) >= SAME * min(len(r[5]), len(b[5]))), None)
            if same is None:
                best.append(r)
            elif r[1] > best[same][1]:
                best[same] = r
        finds = []
        for _, at, key, kind, text, _ in best[:3 * MOST]:
            who = {"said": "The user", "say": "You"}.get(kind) or source(key[0], kind)
            line = f"- {time.strftime('%Y-%m-%d' if '/' in key[0] else '%Y-%m-%d %H:%M', time.localtime(at))} {who}: " + \
                " ".join(text.split())[:LENGTH]
            finds.append((key, line))
        return finds
