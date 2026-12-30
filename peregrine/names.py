"""The name the user gave this Peregrine, if any: the "name" setting. It takes the place of "Peregrine" as what wakes it, so that of
several within earshot only the one that is called answers. Any name will do: nothing here knows a particular one.

"Hey" and the name is surely a call, so a name that merely sounds the same, or nearly, will do after it. The name alone must be the
name itself, and stand where one is called: by itself, or at the start and followed by a pause or by what is asked of it. "I talked
to Emma" and "Emma said no" are about somebody."""
import re, unicodedata

MOST = 30                                   # characters of a name
SHORT = 3                                   # letters of a name that is easily misheard
only = False                                # it answers only when called by name: the "name_only" setting, see address.py
own = ""                                    # this one's name; "": it is Peregrine, and voice.py knows how that is called

TOKEN = re.compile(r"[^\W_]+(?:['’.&][^\W_]+)*")        # a word, "O'Neil" and "J.R" too
GREET, LOUD = r"(?:(?:hey|hay|hi|high|hello)\b\W*|hey)", r"(?:(?:hey|hay)\b\W*|hey)"     # in a call "Hi" and a name are for a person
LEAD = r"\W*(?:(?:ok|okay|um|uh|er|oh)\b\W*)*"
# What follows a name without a pause when it is asked something. "Emma opens" and "Emma is" are about her: a verb here is one that
# has another form then, in the present and the past.
REQUEST = re.compile(r"\W*(?:please|let's|what|what's|where|where's|why|how|how's|when(?:'s| (?:is|are|am|does|do|did|will|was))|"
                     r"(?:can|could|would|will|do|did|have|should|shall|may|are) (?:you|i|we)|will (?:it|this|that)|"
                     r"is (?:it|there (?:a|an|any|anything|something))|i (?:need|want|would like)|i'd like|"
                     r"(?:open|close|show|tell|find|search|look|play|pause|stop|start|go|check|help|make|write|send|give|take|turn|switch|bring|remind|"
                     r"listen|scroll|click|press|type|move|remove|delete|cancel|save|explain|summari[sz]e|remember|draw|mute|resume|continue|wait|"
                     r"come|wake|schedule|add|launch|use|call|run)|"
                     r"set (?:a|an|my) (?:\w+ ){0,2}(?:timer|alarm|reminder)|read (?:me|this|that|it|my))\b", re.I)
ABOUT = re.compile(r"\s*,\s*(?:who(?!['’]s|\s+(?:is|are|was|did|sent|wrote|called)\b)\b|(?:whom|and|or|she|he|her|his|they)\b|[A-Z][\w'’]*,? (?:and|or)\b)")      # "Emma, who", "Emma, Dana and I"

# Words of ordinary talk: none of them is taken for a mishearing of the name, and a name that is one gets a warning.
EVERYDAY = set("""a about after again ah ahead all almost alright also always am an and another any anybody anyone anything anyway are around as ask at
away baby back bad be because bed been before being best bet better big bit book boss both boy break bring brother but buy by bye call came can car
care case cat chance change check child city class clean clear close coffee cold come computer cool could country cut dad day dear did dinner do doctor
does dog done door down drink drive each early easy eat else end enough even evening ever every everybody everyone everything face fact family far fast
father few fine fire first five folks food for four free friend friends from full fun game gentlemen get girl give go god going gone good got great
group guess guys had half hand happy hard has hat have he head hear heart hello help her here hey hi high him his hold home honey hope hot hour house
how husband i idea if in into is it its job just keep key kid kids kind know ladies land last late later leave left less let life light like line list
listen little live long look lord lot love low lunch make man many maybe me mean meet men mind mine minute miss mister moment money month more morning
most mother move much mum mom music must my name near need never new news next nice night nine no nobody none noon not note nothing now of off office oh
ok okay old on once one only open or order other our out over own page paper part party people person phone pick place plan play please point pretty
problem put question quick quiet quite rain read ready real really red rest right road room run said same save saw say school second see seen send set
seven she shop short should show side sir sister sit six sleep small so some somebody someone something son song soon sorry sound star start state stay
step still stop story street strong such sun sure table take talk tea team tell ten test than thank thanks that the their them then there these they
thing things think this those three through till time to today together told tomorrow tonight too took top town trip true try turn two uh um under until
up us use very wait wake walk wall want was watch water way we weather week welcome well went were what when where which while white who whole why wife
will wind window with woman women word work world would write wrong yeah year yep yes yesterday yet you young your
ace alexa amber angel april art assistant august autumn basil bill buddy captain chase chief claude crystal daisy dawn drew duke faith frank gene
google grace grant guy holly hunter iris ivy jack jade joy june king lily mark may olive pat pearl penny princess queen river rob robin rose ruby sage
siri sky sue summer violet""".split())


def tidy(text):
    """A name as it is kept: words of letters and digits."""
    return " ".join(re.sub(r"[^\w\s'’.&-]|_", " ", str(text)).split())[:MOST].strip(" '’.&-")


def letters(text):
    """Only its letters and digits, without accents."""
    return "".join(c for c in unicodedata.normalize("NFKD", text).lower() if c.isalnum())


def call(name):
    """The name is this from now on."""
    global own
    own = "" if letters(tidy(name)) == "peregrine" else tidy(name)


def phrase(name=None):
    """How it is woken, for the user to read. name: not the one it has now."""
    return f"Hey {(own if name is None else tidy(name)) or 'Peregrine'}"


def everyday(text):
    found = [letters(m[0]) for m in TOKEN.finditer(text)]
    return bool(found) and all(w in EVERYDAY for w in found)


def warning(name):
    """Why it may be woken by accident, or missed, with that name; or ""."""
    name = tidy(name)
    if everyday(name):
        return f"“{name}” also comes up in ordinary talk, which may wake it. A rarer name is safer"
    if name and len(letters(name)) <= SHORT:
        return f"“{name}” is short, so it is easily misheard, above all without “Hey”. A longer name is safer"
    return ""


def sound(text):
    """Roughly how it sounds: the same for "Sarah" and "Sara", "Katherine" and "Catherine"."""
    s = letters(text)
    for pattern, to in ((r"^[kg]n", "n"), (r"^wr", "r"), (r"ph", "f"), (r"chr", "kr"), (r"sch", "sh"), (r"ck", "k"), (r"tch", "ch"), (r"dg(?=[eiy])", "j"),
                        (r"g(?=[eiy])", "j"), (r"eo(?=r)", "o"), (r"c(?=[eiy])", "s"), (r"c(?!h)", "k"), (r"qu?", "k"), (r"x", "ks"), (r"z", "s"),
                        (r"(?<=[^cs])h", ""), (r"(?:ey|ie|ee|y)$", "i"), (r"y", "i"), (r"(.)\1+", r"\1"), (r"(?<=..)e$", "")):
        s = re.sub(pattern, to, s)
    return s


VOWELS, PAIRS = set("aeiou"), {frozenset(p) for p in ("bp", "dt", "gk", "vf", "mn", "sj")}


def near(a, b):
    """Two sounds that differ in one place within the word. Not at its ends: "Martin" and "Martina", "Erica" and "Eric" are two names."""
    a, b = sorted((a, b), key=len)
    if len(a) < 5 or a[0] != b[0] or a[-1] != b[-1]:
        return False
    if len(a) == len(b):
        odd = [{x, y} for x, y in zip(a, b) if x != y]
        return len(odd) == 1 and (odd[0] <= VOWELS or frozenset(odd[0]) in PAIRS)
    return len(b) == len(a) + 1 and any(b[:i] + b[i + 1:] == a for i in range(1, len(a)))


def ends(text, at, loose, name):
    """Where that name ends if it begins there, or None. loose: also what is nearly the name, or the name in more pieces."""
    found, n = [], len(TOKEN.findall(name))
    for m in TOKEN.finditer(text, at):
        if m.start() != at if not found else not re.fullmatch(r"[ -]+", text[found[-1].end():m.start()]) or len(found) > n:
            break
        found.append(m)
    said = [(k, text[at:found[k - 1].end()]) for k in (n, *range(n - 1, 0, -1), *[n + 1] * loose) if k <= len(found)]
    want = letters(name)
    for _, words in said:
        end = at + len(words)
        # Said by itself, it is often heard with an s: "Hey Blue Jays!"
        if letters(words) == want or loose and letters(words) == want + "s" and re.match(r"\s*(?:[,.!?]|$)", text[end:]):
            return end
    for k, words in said:
        if not everyday(words) and (sound(words) == sound(name) or loose and k <= n and near(sound(words), sound(name))):
            return at + len(words)
    return None


def _asked(text, name):
    """Whether what follows the name shows that it was called, rather than talked about."""
    if not TOKEN.search(text):
        return True
    if re.match(r"\s*[,.!?:;…—–]|\s+-\s", text):
        return not ABOUT.match(text)
    return not everyday(name) and bool(REQUEST.match(text.replace("’", "'")))


def called(text, silent=False, name=None):
    """What follows this one's name if that is called, else None. silent: it may come after other talk, at the start of a sentence.
    name: that one instead of its own."""
    name = own if name is None else name
    if not name:
        return None
    starts = [0, *[m.end() for m in re.finditer(r"[.!?…]\s+", text) if silent]]
    places = [(m.end(), True) for m in re.finditer(rf"\b{LOUD}", text, re.I)] if silent else []
    for at in starts:
        if m := re.compile(LEAD + (LOUD if silent else GREET), re.I).match(text, at):
            places.append((m.end(), True))
        places.append((re.compile(LEAD, re.I).match(text, at).end(), False))
    for at, greeted in sorted(set(places)):
        end = ends(text, at, greeted, name)
        if end is not None and (greeted or _asked(text[end:], name)):
            return re.sub(r"^\W+", "", text[end:]).strip()
    return None


def another(text):
    """Somebody else is called by name: "Hey George", or "George, are you there?"."""
    m = re.match(r"\W*((?i:hey|hay|hi|hello|ok|okay)\b[\s,]*)?([A-Z][^\W\d_]+)(?!['’\w])(\s*(?:[,.!?]|$))?", text)
    return bool(m and (m[1] or m[3] is not None) and not everyday(m[2]) and called(text) is None)


def _pattern():
    return " ?".join(re.escape(re.sub(r"[.&]", "", w).replace("’", "'")) for w in TOKEN.findall(own.lower()))


def mentioned(text):
    return bool(own) and bool(re.search(rf"\b{_pattern()}(?!\w)", text.replace("’", "'"), re.I) or called(text) is not None)


def readings(said, first=False):
    """What was said (see actions.plain), and the same with "peregrine" for its name, which the fixed phrases know. As the name may be a
    word of such a phrase too, it counts everywhere, only at the start, and only at the end. first: only at the start."""
    out = [said]
    if own:
        start, end = rf"^((?:hey ?)?){_pattern()}(?![\w'])", rf"()\b{_pattern()}$"
        out += [re.sub(p, r"\1peregrine", said) for p in ([start] if first else [start, end, rf"()\b{_pattern()}(?![\w'])"])]
    return list(dict.fromkeys(out))


def fits(pattern, said):
    """The match if all that was said is such a phrase, whether it is called Peregrine in it or by its name."""
    return next(filter(None, map(pattern.fullmatch, readings(said))), None)


def note():
    """For the model, with what it always carries."""
    return _own_note() + (ONLY.format(own or "Peregrine") if only else "")


ONLY = ("[You are set to answer only when you are called by name. Every spoken request that reaches you did call you, and your name is already taken "
        "off it, or was said to several at once, which you are then told; the rest of the talk in the room never reaches you, so do not wonder about gaps. The user must also say your name to answer a "
        "question of yours (\"{}, yes\"): ask only what you need to know.]\n")


def _own_note():
    return own and (
        f"[Your name is {own}. The user gave you this name in your settings, and it stands whatever your notes, your voice or earlier talks say. "
        f"Answer to it, and give it when asked who you are or what you are called; the program you are is Peregrine. Other Peregrines, on the user's other "
        f"computers, may be within earshot, each with a name of its own. Speech that calls somebody by another name (\"Hey …\", or a name and then a "
        "request) is probably meant for one of them: do not carry it out or answer it (write ignore, or defer where that is all you have), unless what "
        "was said before shows that it is for you. Speech that only mentions somebody is no such call, and neither is yours: what is asked of another about you, also when your name comes last (\"George, what do you think of {own}?\"), is for them. The user changes your name on your settings page.]\n")
