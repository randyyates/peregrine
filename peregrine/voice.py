"""Peregrine's spoken replies, and telling them apart from the user's own voice."""
import difflib, json, os, re, subprocess, threading, time
from . import actions, names, paths

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def events(line):
    """The events in a line from a worker: one, but each of two lines merged into one is still read, and what is not
    JSON is printed and skipped rather than ending the reading."""
    out, at, decode = [], 0, json.JSONDecoder().raw_decode
    line = line.strip()
    while at < len(line):
        try:
            e, at = decode(line, at)
        except ValueError:
            print(f"not an event from a worker: {line[at:]!r}", flush=True)
            break
        if isinstance(e, dict):
            out.append(e)
        while at < len(line) and line[at].isspace():
            at += 1
    return out
HEY, CALL = r"(?:hey|hi|okay|ok|hello)\W*", r"(?:peregrine?|perry|paragon|pelegrine)\b\W*(.*)"       # "HeyPeregrine" is heard too
WAKE = re.compile(rf"\W*(?:{HEY})?{CALL}", re.I | re.S)
# Greeted, it is also called when speech recognition makes "High Peregrines" of it.
GREETED = re.compile(rf"\W*(?:{HEY}|high\W*)(?:peregrines\b\W*(.*)|{CALL})", re.I | re.S)

NAME = re.compile(r"\b(?:peregrine?|perry|perrin|pelegrine)\b", re.I)
NAMED = r"(?:(?:hey ?|hi ?|high ?|ok ?|okay ?)?(?:peregrine?s?|perry|perrin|paragon|pelegrine) |please |you can |now )*"
AFTER = r"(?: (?:to me|for now|for a while|now|again|please|peregrine?|perry|perrin))*"
HUSH = re.compile(rf"{NAMED}(?:(?:(?:just )?(?:be|keep|stay|go) )?quiet|hush(?: up)?|shush|shh+|shut up|silence|pipe down|stop (?:talking|speaking)|"
                  rf"(?:that's )?enough){AFTER}")
QUIET = "Shutting up, sir"                  # all it says when it is told to be quiet, in whatever words
PAUSE = re.compile(rf"{NAMED}(?:(?:stop|pause|quit) listening|(?:turn|switch) (?:off )?(?:your |the )?(?:listening|microphone|mic)(?: off)?|"
                   rf"go to sleep){AFTER}")
RESUME = re.compile(rf"{NAMED}(?:(?:start|resume|begin) listening|listen again|(?:turn|switch) (?:on )?(?:your |the )?"
                    rf"(?:listening|microphone|mic)(?: back)?(?: on)?|wake up){AFTER}")


def switch(text):
    """"pause" or "resume" when that is all the user said, else None. Decided here, never by a model."""
    return next(filter(None, map(_switch, names.readings(actions.plain(text)))), None)


def _switch(said):
    back = re.search(r"\bon\b", said)      # "turn listening off" and "turn listening on" differ in one word
    if PAUSE.fullmatch(said) and not back and (re.search(r"\boff\b", said) or not re.search(r"\b(turn|switch)\b", said)):
        return "pause"
    if RESUME.fullmatch(said) and (back or not re.search(r"\b(turn|switch)\b", said)):
        return "resume"


ASKED = r"(?:(?:can|could|would|will) you |i want you to |i'd like you to |please |just |try to )*"
HOW = r"(?:(?P<bit>(?:just )?a (?:little )?bit|a little|slightly|somewhat|a tad) |(?:(?P<lot>much|a lot|way|far)|even) )?"
SPEEDS = [re.compile(p) for p in (
    rf"(?:speak|talk) {HOW}(?:(?P<up>faster|quicker|more quickly|fast|quickly)|(?P<down>slower|more slowly|slow|slowly))",
    rf"you(?:'re| are)? (?:speak|talk|speaking|talking) {HOW}too (?:(?P<down>fast|quickly)|(?P<up>slow|slowly))",
    r"(?:(?P<up>speed up)|(?P<down>slow down)) (?:your (?:speech|voice|talking)|when you(?:'re| are)? (?:speak|talk|speaking|talking))",
    r"(?:speak|talk) (?:as (?:(?P<most>fast|quickly)|(?P<least>slow|slowly)) as (?:you can|possible))",
    r"(?:speak|talk) at (?:your |the |a )?(?P<normal>normal|usual|default|regular) (?:speed|pace|rate)")]
SHORT = re.compile(rf"(?:go )?{HOW}(?:(?P<up>faster|quicker|speed up)|(?P<down>slower|slow down))")      # of its speech only if it is speaking


def _wanted(text, patterns):
    """The match with one of them of what the user asks of it, its name and politeness aside."""
    asked = [re.match(rf"{NAMED}{ASKED}(.*?){AFTER}(?: from now on)?{AFTER}$", said, re.S)[1] for said in names.readings(actions.plain(text))]
    return next(filter(None, (p.fullmatch(said) for said in asked for p in patterns)), None)


def pace(text, speaking=False):
    """One of actions.PACES when all the user said is to speak faster or slower, else None. Decided here, never by a model.
    speaking: they cut in on it, so that "faster" alone is about its speech too."""
    m = _wanted(text, [*SPEEDS, *[SHORT] * speaking])
    if not m:
        return None
    is_ = {name for name, words in m.groupdict().items() if words}
    if is_ & {"most", "least", "normal"}:
        return "normal" if "normal" in is_ else "fastest" if "most" in is_ else "slowest"
    return ("a bit " if "bit" in is_ else "much " if "lot" in is_ else "") + ("faster" if "up" in is_ else "slower")


LOOK, SYSTEM = r"(?:theme|mode|look|appearance|colou?rs)", r"(?:the |my )?(?:system|computer|mac|macos|desktop)(?:'?s)?"
THEMES = [re.compile(p) for p in (          # always "your": "dark mode" alone may be about the computer, or an app
    rf"(?:use|switch to|change to|go to|turn on|put on|go back to) your (?P<to>light|dark) {LOOK}",
    rf"(?:make|turn|set|switch|change) your (?:(?:own )?window|{LOOK})(?:'?s {LOOK})? (?:to )?(?:the |a )?(?P<to>light|dark)(?: {LOOK})?",
    rf"(?:make|let|have|set|switch|change) your (?:(?:own )?window|{LOOK})(?:'?s {LOOK})? (?:to )?(?:follow|match) {SYSTEM}(?: {LOOK})?")]


def theme(text):
    """One of actions.THEMES when all the user said is how Peregrine's own window should look, else None."""
    m = _wanted(text, THEMES)
    return m and m.groupdict().get("to", "system")


def woken(text, resting=False):
    """What follows its name, if that wakes it, else None. Resting, it must be greeted: the user asked it not to listen, so a
    mention of the name is not a call. With a name of its own (see names.py) only that wakes it, and is told from a mention either way."""
    if names.own:
        return names.called(text)
    m = GREETED.match(text) or (None if resting else WAKE.match(text))
    return m[m.lastindex].strip() if m else None


def by_name(text):
    """Its name is in it: the one it was given, or else Peregrine."""
    return names.mentioned(text) if names.own else bool(NAME.search(text))


def elsewhere(text):
    """It has a name of its own, and this calls another by theirs, or by the one that all share: "Hey Peregrine, start listening"."""
    return bool(names.own) and woken(text) is None and (names.another(text) or bool(NAME.search(text)))


MURMUR = re.compile(r"(?:(?:m+(?: h\w{1,2})?|m*h+m+|m+h+m*|uh|uh ?huh|huh|hum|ah+|aha|oh+|ooh|um|er|ye(?:ah?|p|s)|yup|ok|okay|right|sure|cool|nice|great|"
                    r"good|lovely|sweet|perfect|exactly|true|indeed|wow|(?:ha)+|all ?right|i see|got it|gotcha|thanks|thank you|cheers)\b ?)+")
PHANTOM = re.compile(r"(?:(?:you|thanks? (?:you )?for watching|(?:please )?subscribe|see you (?:in the )?next video)\b ?)+")     # what speech recognition makes of a breath or a noise


def murmur(text):
    """Only shows that the user is listening: "yeah", "mm-hm", "okay"."""
    return bool(MURMUR.fullmatch(actions.plain(text)))


def phantom(text):
    return bool(PHANTOM.fullmatch(actions.plain(text)))


def words(text):
    return actions.plain(text).split()


def plain_answer(word):
    return bool(actions.NO.fullmatch(word) or actions.YES.fullmatch(word) or actions.STOP.fullmatch(word))


def alike(a, b):
    return difflib.SequenceMatcher(None, "".join(a), "".join(b)).ratio()


def same(word, own):
    """The word of its own that this one is, allowing for speech recognition ("opened" is "open"), else the word."""
    if word in own or len(word) < 4:
        return word
    if plain_answer(word):                  # these matter too much to guess, but "stop" may be the start of "stopped"
        return next((w for w in own if w.startswith(word)), word)
    return next(iter(difflib.get_close_matches(word, own, 1, 0.75)), word)


def strip_echo(heard, spoken, silent=False):
    """What the user said, without the runs of Peregrine's own words that the microphone picked up. silent: it fell
    silent when the user began, so a few of its words after theirs are the user's: "tell me more about the lamp"."""
    parts, echo = echo_flags(heard, spoken, silent)
    return " ".join(p for p, own_word in zip(parts, echo) if not own_word)


def echo_flags(heard, spoken, silent=False):
    """The words of heard, and for each whether it is one of Peregrine's own: see strip_echo."""
    own = words(spoken)
    parts = [p for p in heard.split() if words(p)]
    said = [same(words(p)[0], own) for p in parts]
    blocks = [m for m in difflib.SequenceMatcher(None, said, own, False).get_matching_blocks() if m.size >= 2]
    runs = [(m.a, m.a + m.size) for m in blocks]
    for (_, end), (start, _) in list(zip(runs, runs[1:])):
        if start - end <= 2:
            runs.append((end, start))       # misheard words in the middle of its own
    for m in [] if silent else blocks:      # and misheard ones next to a run: they sound like what it said there
        end = m.a + m.size
        runs.append((end, end + misheard(said[end:end + 3], own[m.b + m.size:][:3])))
        runs.append((m.a - misheard(said[max(0, m.a - 3):m.a][::-1], own[max(0, m.b - 3):m.b][::-1]), m.a))
    echo = [any(a <= i < b for a, b in runs) for i in range(len(parts))]
    if silent:
        i = echo.index(False) if False in echo else len(echo)
        while i < len(echo):
            end = next((j for j in range(i, len(echo)) if echo[j] != echo[i]), len(echo))
            if echo[i] and end - i <= 3:
                echo[i:end] = [False] * (end - i)
            i = end
    return parts, echo


PREROLL = 0.5                               # seconds of sound from before the user was noticed, in what is heard
OUTLASTS = 0.15                             # an echo cannot last this much longer than that
TAIL = 0.3                                  # how long a room and its speakers carry its voice on after it stops


def short_answer(heard):
    """A yes, a no, or a few words such as "push it"."""
    said = actions.plain(heard)
    return len(said.split()) <= 3 and bool(names.fits(actions.POSITIVE, said) or names.fits(actions.NEGATIVE, said) or actions.GRAVE.match(said))


def without_echo(heard, spoken, since, stopped, hold=False, ended=None):
    """What the user said. heard: the text of the sound from `since` on; spoken: what Peregrine said meanwhile (see
    Voice.recent); stopped: when its voice had died away, or None while it is still talking; hold: the user cut in.
    Once its voice has died away, its echo can only come first: words of its own after the user's are the user's,
    as in an answer that repeats the question ("should it commit and push?" "Yes, commit and push").
    ended: when the sound ended. A short answer that went on after its voice had died away is the user's, even if it is a word
    of the question: "Shall I say yes?" "Yes"."""
    if not spoken or stopped and ended and ended >= stopped + OUTLASTS and short_answer(heard):
        return heard
    if stopped is None or hold:             # it was talking over them, or they over it: the echo may be anywhere
        return "" if is_echo(heard, spoken, sure=hold) else strip_echo(heard, spoken, hold)
    if stopped <= since:                    # silent before this sound began
        return heard
    parts, echo = echo_flags(heard, spoken)
    lead = next((i for i, own in enumerate(echo) if not own), len(echo))
    if stopped <= since + PREROLL:          # the sound that was noticed was not its voice: someone said all this
        return heard if lead == len(parts) else " ".join(parts[lead:])
    if lead == len(parts) or is_echo(heard, spoken, sure=False):
        return ""
    return " ".join(parts[lead:])


def misheard(said, own):
    """How many of the words are a mishearing of its own at that place: "Jekyll" of "Jackle", "it had" of "it'd"."""
    best = 0
    for n in range(1, len(said) + 1):
        if plain_answer(said[n - 1]):
            break
        if any(alike(said[:n], own[:k]) >= 0.5 for k in range(1, len(own) + 1)):
            best = n
    return best


def foreign(heard, spoken):
    """The words in it that are not Peregrine's: (those, all that is left without its own runs)."""
    left, own = words(strip_echo(heard, spoken)), words(spoken)
    return [w for w in left if same(w, own) not in own and not w.isdigit()], left     # "four" is heard as "4"


def garbled(said, own):
    """Two or three words that are its own at one place with a word misheard: "partly so" of "Partly, sir". Too few for a run
    of its own words, as when it has only begun to talk. An answer or a number is never taken for a mishearing."""
    if not 2 <= len(said) <= 3:
        return False
    for i in range(len(own) - len(said) + 1):
        there = own[i:i + len(said)]
        odd = [w for w, o in zip(said, there) if w != o]
        if len(odd) < len(said) and not any(plain_answer(w) or w.isdigit() for w in odd) and alike(said, there) >= 0.75:
            return True
    return False


def is_echo(heard, spoken, sure=True):
    """Nothing in it came from the user. sure=False: nobody was noticed cutting in, so a few odd words in place of
    words of its own are mishearings too."""
    new, left = foreign(heard, spoken)
    said, own = words(heard), words(spoken)
    if not said or len(new) <= 0.35 * len(left) and not (len(said) <= 3 and any(map(plain_answer, new))):
        return bool(said)
    if garbled(said, own):
        return True
    if len(own) <= 4 and not any(map(plain_answer, new)) and alike(said, own) >= 0.5:
        return True                         # too short to line up word by word: "He is the red bought" is "Here's the red boat"
    return not sure and len(left) <= 3 and len(left) <= 0.25 * len(said) and len(said) <= len(own) + 1 and \
        (said[:len(left)] == left or not any(map(plain_answer, new))) and len(said) - len(left) >= 4


def stops(heard, spoken):
    """The user told it to stop talking, and nothing else."""
    said = actions.plain(strip_echo(heard, spoken))
    return bool(names.fits(actions.STOP, said) or names.fits(HUSH, said))


def hushes(text):
    """All the user said is to be quiet. "Enough" could be about anything when it is not talking: the model judges that."""
    said = actions.plain(text)
    return bool(names.fits(HUSH, said)) and "enough" not in said


class Interruption:
    """Decides, from the last seconds that the microphone picked up while Peregrine talks, that the user has cut in.
    Words that are not its own count once they are heard twice running: a word cut in half at the end is right the
    next time. Nor do a few before its own words count: the sound begins in the middle of a word there. When the user drowns it out, the text is theirs alone, perhaps once
    only: that counts at once if its own words came through clearly just before."""
    NOISE = {"bye"}                         # speech recognition also makes this of near silence. Murmurs and phantoms never count

    def __init__(self):
        self.forget()

    def forget(self):
        self.last, self.clear = set(), False

    def check(self, heard, spoken):
        said, own = [same(w, words(spoken)) for w in words(heard)], words(spoken)
        runs = [m.a for m in difflib.SequenceMatcher(None, said, own, False).get_matching_blocks() if m.size >= 2]
        if runs and runs[0] <= 3:
            heard = " ".join([p for p in heard.split() if words(p)][runs[0]:])
        new = set() if is_echo(heard, spoken) else set(foreign(heard, spoken)[0])
        left = strip_echo(heard, spoken)
        if murmur(left) or phantom(left):
            new = set()
        new = {w for w in new if not murmur(w) and not phantom(w)}
        alone = bool(new) and not runs and not set(said) & set(own) and actions.plain(heard) not in self.NOISE
        sure = bool(new & self.last) or alone and self.clear
        self.last, self.clear = new, bool(runs) and not new
        return sure


# Kokoro's voices for English: where they are from, a woman's or a man's, and the name
VOICES = """af_alloy af_aoede af_bella af_heart af_jessica af_kore af_nicole af_nova af_river af_sarah af_sky
            am_adam am_echo am_eric am_fenrir am_liam am_michael am_onyx am_puck am_santa
            bf_alice bf_emma bf_isabella bf_lily bm_daniel bm_fable bm_george bm_lewis""".split()
SAMPLE = "Hello. This is how I sound."


LAG = 0.1                                   # seconds from "start" until it is heard


class Voice:
    """What Peregrine says: when each sentence played, and what was left unsaid when the user cut in."""
    def __init__(self, on_event):
        self.on_event, self.p, self.text, self.ended, self.speaking = on_event, None, "", 0.0, False
        self.lock = threading.RLock()
        self.played = []                    # (start, end, sentence) of the latest sentences
        self.marks = []                     # when each word of the current sentence begins: [second, position]
        self.at = self.next = 0             # where in the text the current sentence begins and ends
        self.secs, self.silent = 0.0, float("inf")      # how long that sentence is, and when it was cut off
        self.hold = False                   # the user cut in and has not finished: say nothing
        self.cancelled = 0
        self.n = 0                          # counts what it was given to say
        self.cut = None                     # (what the user had heard, what was left) at the last interruption
        self.wanted = {}                    # id: who gets the sound that is made for the iPhone app

    def _start(self):
        if not self.p or self.p.poll() is not None:
            self.p = subprocess.Popen([paths.PYTHON, "-u", f"{ROOT}/peregrine/tts_worker.py"],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            threading.Thread(target=self._read, args=(self.p,), daemon=True).start()

    def warm(self):
        threading.Thread(target=self._start, daemon=True).start()

    def _read(self, p):
        for line in p.stdout:
            for e in events(line):
                self._event(e)
        if self.p is p:
            self.speaking, self.ended = False, time.monotonic()
            for i in list(self.wanted):     # it will not come any more
                self._made(i, None, True)

    def make(self, i, text, voice, speed, out):
        """The sound of that text, for the iPhone app: out(an AAC file in base64, whether it is the last) for each piece of it, and
        out(None, True) if it cannot be made. Nothing is heard here."""
        with self.lock:
            self._start()
            self.wanted[i] = out
            self._send({"make": text, "voice": voice, "speed": speed, "id": i})

    def drop(self, i):
        with self.lock:
            if self.wanted.pop(i, None) and self.p:
                self._send({"drop": i})

    def _made(self, i, data, last):
        with self.lock:
            out = self.wanted.pop(i, None) if last else self.wanted.get(i)
        if out:
            out(data, last)

    def _event(self, e):
        if e["ev"] == "sound":
            return self._made(e["id"], e["data"], e["last"])
        with self.lock:
            if e["ev"] == "done" and e.get("n", self.n) != self.n:
                return                      # the end of what was stopped: it has more to say since
            if e["ev"] == "start" and e.get("n") is not None and e["n"] <= self.cancelled:
                return
            if e["ev"] == "start" and self.speaking:
                now = time.monotonic()
                if self.cut and not self.cut[0]:
                    self.cut = None         # not heard at all: what it says now was written with that in mind
                self.played = [*self.played[-30:], (now, now + e["secs"], e["text"])]
                self.marks, self.secs = e.get("marks") or [], e["secs"]
                self.at = max(self.text.find(e["text"], self.next), self.next)
                self.next = self.at + len(e["text"])
            elif e["ev"] == "done" and self.speaking:
                self.speaking, self.ended = False, time.monotonic()
        self.on_event(e)

    def _send(self, obj):
        try:
            self.p.stdin.write(json.dumps(obj) + "\n")
            self.p.stdin.flush()
        except (OSError, ValueError):
            self.speaking = False

    def say(self, text, voice, speed, quick=False):
        """quick: begin with the first phrase of a long sentence. Not for a question: an answer to it is timed by its sentence."""
        with self.lock:
            if self.hold:                   # the user is talking: this is left unsaid too
                return self.cut[1].append(text)
            self._start()
            if self.speaking:
                self.text += " " + text
            else:
                self.text, self.at, self.next, self.silent = text, 0, 0, float("inf")
            self.speaking = True
            self.n += 1
            self._send({"say": text, "voice": voice, "speed": speed, "n": self.n, "quick": quick})

    def wake(self):
        """It will probably speak soon: get the headset ready."""
        if self.p:
            self._send({"wake": True})

    def wait(self):
        """The user is already talking again: keep what comes next until they have finished."""
        with self.lock:
            if not self.speaking and not self.hold:
                self.hold, self.cut = True, ("", [])

    @property
    def unheard(self):
        """The user spoke before they could hear any of it."""
        return bool(self.hold and self.cut and not self.cut[0])

    def answering(self, since, asked):
        """Whether a "yes" that began then answers it, because it was asking by then, or is only a murmur.
        asked: it is waiting for a yes or no."""
        with self.lock:
            if self.unheard or not self.played or self.next < len(self.text.rstrip()):
                return False                # more is to come, and the question is always last
            return (asked or self.text.rstrip().endswith("?")) and since >= self.played[-1][0]

    def answers(self, ended, question):
        """Whether what the user finished saying then can approve this: by then they had heard what it is about."""
        with self.lock:
            if not self.next:
                return False
            at, _ = self._word(self.text[self.at:self.next], min(ended, self.silent) - self.played[-1][0] - LAG, self.secs)
            return actions.told(question, self.text[:self.at + at])

    def stop(self, hold=False):
        """Fall silent. hold: until release(), because the user is talking."""
        with self.lock:
            if not self.speaking:
                return
            self.cancelled = self.n
            now, at = time.monotonic(), 0
            if self.next:
                start, end, sentence = self.played[-1]
                at, said = self._word(sentence, now - start - LAG, end - start)
                self.played[-1] = (start, min(now, end), sentence[:said])
                at += self.at
            rest = self.text[at:].strip()
            self.cut = (self.text[:at].strip(), [rest] if rest else [])
            self._send({"stop": True})
            self.speaking, self.ended, self.silent, self.hold = False, now, now, hold

    def release(self):
        self.hold = False

    def rest(self):
        """What was left unsaid, once: to carry on from the word at which it was interrupted."""
        with self.lock:
            self.hold, (heard, rest) = False, self.cut or ("", [])
            self.cut = None
            return " ".join(rest)

    def _word(self, sentence, t, secs):
        """Where in the sentence it was after t seconds: (the word to carry on from, the end of the word begun last)."""
        if t >= secs - 0.06:
            return len(sentence), len(sentence)
        marks = self.marks or [[secs * m.start() / len(sentence), m.start()] for m in re.finditer(r"\S+", sentence)]
        at = next((c for s, c in reversed(marks) if s <= t + 0.06), 0)      # 0.06: that word was as good as over
        begun = next((c for s, c in reversed(marks) if s <= t + LAG), 0)
        return at, next((c for s, c in marks if c > begun), len(sentence))

    @staticmethod
    def _until(sentence, share):
        """The words of a sentence that have been spoken when this share of its time has passed."""
        n = round(max(0, min(1, share)) * len(sentence))
        return sentence if n >= len(sentence) else sentence[:n].rpartition(" ")[0]

    def stopped(self):
        """When its voice had died away, on the shared clock; None while it talks."""
        with self.lock:
            if self.speaking or not self.played:
                return None if self.speaking else 0.0
            return self.played[-1][1] + LAG + TAIL

    def recent(self, since):
        """Its own words that a microphone may have picked up since then. They are timed by their length, so this
        takes in about a second more on either side. "" if it was not speaking."""
        out, now = [], time.monotonic()
        with self.lock:
            for start, end, sentence in self.played:
                if end + 0.5 < since or start > now:
                    continue
                span = max(end - start, 0.01)
                first = len(self._until(sentence, (since - 1 - start) / span))
                last = len(self._until(sentence, (now + 1 - start) / span)) if end > now else len(sentence)
                out.append(sentence[first:last].strip())
        return " ".join(out)
