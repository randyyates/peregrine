"""Acting only on the user's own voice: the app's side. The speech worker compares each piece of speech with the user's voice profile (see
speaker.py) and sends the likeness along; here it is decided what that means, and here the user teaches it their voice."""
import difflib, os, time
from . import names, paths
from .voice import by_name, stops, words

# The likeness needed, more or less than usual. Measured with 26 readers of LibriSpeech, Kokoro's voices and recordings of the user.
LIMITS = {"relaxed": -0.07, "normal": 0.0, "strict": 0.08}
LEAN = 0.10                                 # how much less will do when it is called by name, or told to stop
OVER = 0.06                                 # the same, while Peregrine talks: the two voices are mixed then


def needed(secs):
    """The usual likeness: a word or two are less like the voice they come from than a sentence is."""
    return min(0.34, 0.17 + 0.1 * max(0.0, secs - 0.3))


SENTENCES = ("Hey Peregrine, please open my calendar and tell me what is planned for tomorrow morning.",
             "The quick brown fox jumps over the lazy dog, while seven wizards watch from the garden wall.",
             "Could you find the photos from our last holiday and put them together in a new folder?",
             "I usually talk a little faster when I am busy, and a little slower at the end of the day.",
             "Go back to the page before this one and read me the second paragraph from the top.",
             "Peregrine, write a short message to say that I will be about twenty minutes late tonight.")
PATIENCE = 90                               # seconds for one sentence


def sentence(n):
    return SENTENCES[n].replace("Peregrine", names.own or "Peregrine")


def enrolled():
    return os.path.exists(paths.PROFILE)


def interrupt(e, conf):
    """Without words to rule out echoes, require a full sentence's confidence."""
    like = e.get("like")
    return (conf["only_me"] and like is not None
            and like >= round(needed(2) + max(0, LIMITS.get(conf["voice_match"], 0)), 3))


class Gate:
    """Whether a piece of speech is the user's."""
    def __init__(self):
        self.passed = False                 # part of what is being said was the user's: then the rest of it counts too

    def mine(self, e, conf, own="", *, interrupting=False):
        """e: a partial, maybe or final from the speech worker. own: what Peregrine said meanwhile. Once it knows the user's voice, only that
        counts: what is too short to have a voice, with a likeness of -1, is a noise."""
        like, text = e.get("like"), e.get("text") or ""
        if interrupting and conf["only_me"]:
            # No missing scores, inherited matches or discounts for "stop".
            accepted = interrupt(e, conf)
            self.passed = accepted and e["ev"] == "maybe"
            return accepted
        passed = self.passed
        if e["ev"] == "final":
            self.passed = False
        if not conf["only_me"] or like is None or passed:       # like is None: not taught yet, or voices cannot be told here
            return True
        called = by_name(text) and not by_name(own)
        limit = needed(e.get("secs", 9)) + LIMITS.get(conf["voice_match"], 0) - (LEAN if called or stops(text, own) else OVER if own else 0)
        if like >= limit:
            self.passed = e["ev"] == "maybe"
            return True
        if e["ev"] == "final":              # not what was said: that was not for Peregrine
            print(f"another voice: likeness {like:.2f}, {limit:.2f} needed", flush=True)
        return False


class Lesson:
    """The user reads the sentences aloud, and the worker makes a profile of them. tell(command) reaches the worker, show(text, busy) the
    settings page, done(whether it worked) ends it."""
    def __init__(self, tell, show, done):
        self.tell, self.show, self.done, self.on, self.n = tell, show, done, False, 0

    def start(self):
        self.on, self.n = True, 0
        self.tell("enrol")
        self.ask()

    def ask(self, before="Read this aloud"):
        self.asked = time.monotonic()
        self.show(f"{before} ({self.n + 1} of {len(SENTENCES)}):\n“{sentence(self.n)}”", True)

    def stop(self, text="Stopped. Nothing was changed"):
        if self.on:
            self.on = False
            self.tell("leave")
            self.show(text, False)
            self.done(False)

    def hear(self, e):
        """What the worker reports. True if it belongs to the lesson: then it is no request."""
        if e["ev"] == "profile":
            if self.on:
                self.on = False
                self.show("Peregrine knows your voice now" if e["ok"] else
                          "The sentences did not sound like one voice. Try again where it is quiet", False)
                self.done(e["ok"])
            return True
        if self.on and time.monotonic() - self.asked > PATIENCE:
            self.stop()                     # the user went away: speech is for Peregrine again
        if not self.on or e["ev"] not in ("partial", "maybe", "final", "resume"):
            return False
        if e["ev"] == "final" and e.get("text"):
            wanted = words(sentence(self.n))
            if difflib.SequenceMatcher(None, words(e["text"]), wanted, False).ratio() < 0.6:
                self.ask("That was something else. Please read this aloud")
                return True
            self.tell("keep")
            self.n += 1
            if self.n < len(SENTENCES):
                self.ask("Good. Now this one")
            else:
                self.show("One moment…", True)
                self.tell("profile")
        return True
