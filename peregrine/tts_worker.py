"""Text -> speech on this machine (Kokoro). Runs in the project's own venv.

stdin:  JSON lines {"say": text, "voice": name, "speed": x, "n": number}, {"stop": true} or {"wake": true} (it is about to speak)
        {"make": text, "voice": name, "speed": x, "id": id}, to be sent to the iPhone app and not played, or {"drop": id}
stdout: JSON lines {"ev": ready | start | done | error, "text": sentence}
        or {"ev": "sound", "id": id, "data": an AAC file in base64, "last": bool}, one for each piece of what was to be made.
        If that fails, "data" is null and "last" is true.
"done" has the "n" of the last thing said. "start" identifies its job by "n" and also has "secs", its length, and "marks": [[second, position in the text],
...], when each word begins. A sentence that is the end of one played before in the same voice and at the same speed, from
one of its words on, is played from that very sound on: this is how it picks up again.
"""
import base64, collections, difflib, json, os, queue, re, subprocess, sys, threading, time
from concurrent import futures
import numpy as np
import backends                         # beside this file

audio = backends.load("audio")

FILES = os.path.expanduser("~/.local/share/peregrine/voices/")
jobs, player, lock, turn = queue.Queue(), None, threading.Lock(), 0
makes, dropped = queue.Queue(), collections.deque(maxlen=100)       # what is to be made for the phone; the ids it no longer wants
WAIT, LEAD = 8, 0.6                     # seconds of hiss without a reply, and how much comes before the first word
FOREVER = float("inf")
maker = futures.ThreadPoolExecutor(1)   # one thread for all: the model takes most of a second longer for the first sentence in a new one
SPOKEN = collections.deque(maxlen=12)   # (sentence, voice, speed, sound, marks) played lately
hiss, awake, until, waking = None, 0.0, 0.0, threading.Lock()


def wake(end=None):
    """Wireless headsets fade in after a silence, which swallows the first word. A very quiet hiss (about -80 dB)
    makes this happen before Peregrine speaks. It lasts until the speech ends, or WAIT seconds without any."""
    global hiss, awake, until
    with waking:
        until = end or time.monotonic() + WAIT
        if not hiss:
            hiss, awake = play(), time.monotonic()
            threading.Thread(target=feed, args=(hiss,), daemon=True).start()


def feed(p):
    noise = np.random.default_rng()
    try:
        while time.monotonic() < until:
            p.stdin.write(noise.integers(-4, 5, 1200, np.int16).tobytes())      # blocks at playing speed
            p.stdin.flush()
    except (BrokenPipeError, ValueError):
        pass
    hush(p)
    try:
        p.stdin.close()
    except OSError:
        pass


def hush(p=None):
    """End the hiss: this one, or the one that was only waiting for the speech to end."""
    global hiss
    with waking:
        if hiss and (p is hiss or (p is None and until == FOREVER)):
            hiss.kill()
            hiss.wait()
            hiss = None


def play():
    return audio.play(24000)


_said = threading.Lock()


def emit(ev, **kw):
    """One line, whole: print() writes the text and the newline apart, so two threads could merge their lines."""
    line = json.dumps({"ev": ev, **kw}) + "\n"
    with _said:
        sys.stdout.write(line)
        sys.stdout.flush()


def stdin_loop():
    for line in sys.stdin:
        job = json.loads(line)
        if "say" in job:
            jobs.put((turn, job))
        elif "make" in job:
            makes.put(job)
        elif "drop" in job:
            dropped.append(job["drop"])
        elif "wake" in job:
            wake()
        else:
            stop()
    os._exit(0)                         # the app went away


def stop():
    """Cancel in-flight synthesis and discard queued replies before reading another say."""
    global turn
    with lock:
        turn += 1
        if player:
            player.kill()
    last = None
    while True:
        try:
            _, last = jobs.get_nowait()
        except queue.Empty:
            break
    if last:
        emit("done", n=last.get("n"))


def sentences(text):
    return [s for s in re.split(r"(?<=[.!?;:])\s+|\n+", text.strip()) if re.search(r"\w", s)]


def pieces(text, quick):
    """What to speak one after the other. quick: a long first sentence begins with its first phrase, which is made sooner."""
    parts = sentences(text)
    phrase = quick and parts and len(parts[0]) > 44 and not parts[0].endswith("?") and re.match(r".{15,80}?[,\u2013\u2014](?=\s)", parts[0])
    if not phrase and quick and parts and len(parts[0]) > 90 and not parts[0].endswith("?"):
        phrase = re.match(r".{25,62}?(?= (?:but|because|while|although|which|before|after) )", parts[0])
    return [phrase[0], parts[0][phrase.end():].strip(), *parts[1:]] if phrase else parts


def timed_session(path, providers):
    """The voice model with one more output, the length of each sound. It is in there; this adds it to the model's list of
    outputs. Two serialized protobuf messages one after the other are read as one, so a few bytes at the end do it."""
    import onnxruntime as ort

    def field(number, data):
        size, n = bytearray(), len(data)
        while n > 127:
            size.append(n & 127 | 128)
            n >>= 7
        return bytes([number << 3 | 2, *size, n]) + data

    node = field(1, b"/encoder/Clip_output_0") + field(2, b"duration") + field(4, b"Identity")
    output = field(1, b"duration") + field(2, field(1, bytes([8, 1])))      # a tensor of floats
    try:
        with open(path, "rb") as f:
            session = ort.InferenceSession(f.read() + field(7, field(1, node) + field(12, output)), providers=providers)
        session._model_path = path      # kokoro_onnx looks for it
        return session
    except Exception as e:              # another version of the model: where a word begins is then estimated
        print(f"no word times: {e}", file=sys.stderr, flush=True)
        return ort.InferenceSession(path, providers=providers)


def word_marks(text, timings, alone):
    """When each word of the text begins, as [second, position]. alone: the sounds of each word by itself. Spoken together
    they run into one another ("of the") or fall apart ("7:45"), so the two are matched sound by sound."""
    spoken = [t for t in timings if t.phoneme not in " ˈˌ"]
    words = list(re.finditer(r"\S+", text))
    bare = [re.sub(r"[\sˈˌ]", "", a) for a in alone]
    if not spoken or len(bare) != len(words):
        return []
    blocks = difflib.SequenceMatcher(None, "".join(bare), "".join(t.phoneme for t in spoken), False).get_matching_blocks()
    out, at = [], 0
    for word, sounds in zip(words, bare):
        hit = next((m for m in blocks if m.a + m.size > at and m.size), None)
        if sounds and hit and hit.a < at + len(sounds):     # else it is not heard as a word: left out
            t = round(spoken[hit.b + max(0, at - hit.a)].start, 3)
            if not out or t > out[-1][0]:
                out.append([t, word.start()])
        at += len(sounds)
    if out:
        out[0] = [0, 0]
    return out


def make(kokoro, text, voice, speed):
    """(sound, marks) of a sentence."""
    for before, whose, pace, pcm, marks in reversed(SPOKEN):
        at = len(before) - len(text)
        start = next((t for t, c in marks if c == at), None)
        if start and (whose, pace) == (voice, speed) and before.endswith(text):
            rest = pcm[max(0, int((start - 0.01) * 24000)):].copy()
            rest[:120] = rest[:120] * np.linspace(0, 1, len(rest[:120]))    # no click
            return rest, [[round(max(0, t - start), 3), c - at] for t, c in marks if c >= at]
    lang = "en-gb" if voice[0] == "b" else "en-us"
    audio, _, timings = kokoro.create_timed(text, voice=voice, speed=speed, lang=lang, sentence_pause=0, clause_pause=0)
    marks = []
    if timings:
        try:
            marks = word_marks(text, timings, [kokoro.tokenizer.phonemize(w, lang) for w in text.split()])
        except Exception as e:          # speech matters more than where its words begin
            print(f"no word times: {e}", file=sys.stderr, flush=True)
    return (np.clip(audio, -1, 1) * 32767).astype(np.int16), marks


def speak(kokoro, mine, job):
    global player
    parts, voice, speed = queue.Queue(), job.get("voice", "bm_george"), job.get("speed", 1.25)
    began, steps = time.monotonic(), None

    def synthesize():                   # the next sentence is made while this one plays
        try:
            for s in pieces(job["say"], job.get("quick")):
                if mine != turn:
                    break
                parts.put((s, voice, speed, *make(kokoro, s, voice, speed)))
        finally:
            parts.put(None)

    making = maker.submit(synthesize)
    wake(FOREVER)
    while (part := parts.get()) and mine == turn:
        first, made = steps is None, time.monotonic()
        time.sleep(max(0, awake + LEAD - time.monotonic()))
        with lock:
            if mine != turn:
                break
            player = play()
        SPOKEN.append(part)
        steps = {"made": round((made - began) * 1000), "waited": round((time.monotonic() - made) * 1000)} if first else {}
        emit("start", n=job.get("n"), text=part[0], secs=len(part[3]) / 24000, marks=part[4], **steps)
        try:
            player.stdin.write(part[3].tobytes())
            player.stdin.close()
        except BrokenPipeError:
            pass
        player.wait()
    if mine == turn:
        making.result()                 # raises what went wrong


def send_sounds(kokoro, job):
    """Makes it with the voice and speed it would have here, and hands each piece over as soon as it is there."""
    parts = pieces(job["make"], True)
    try:
        if not parts:
            raise ValueError("no words")
        for i, text in enumerate(parts, 1):
            if job["id"] in dropped:
                return
            pcm, _ = maker.submit(make, kokoro, text, job["voice"], job["speed"]).result()      # between two sentences spoken here
            emit("sound", id=job["id"], data=base64.b64encode(audio.packed(pcm.tobytes())).decode(), last=i == len(parts))
    except Exception as e:
        print(f"no sound for the phone: {type(e).__name__}", file=sys.stderr, flush=True)
        emit("sound", id=job["id"], data=None, last=True)


def main():
    import onnxruntime as ort
    from kokoro_onnx import Kokoro
    ort.set_default_logger_severity(3)
    ort.preload_dlls()                  # CUDA from the venv; without a GPU it runs on the CPU, ten times slower
    session = timed_session(FILES + "kokoro-v1.0.onnx", audio.tts_providers())
    print(f"voice providers: {session.get_providers()}", file=sys.stderr, flush=True)
    kokoro = Kokoro.from_session(session, FILES + "voices-v1.0.bin")
    for text in ("Ready.", "Good evening. Everything is ready.", "Everything is in order, and I am at your service whenever you need me."):
        maker.submit(kokoro.create, text, voice="bm_george", lang="en-gb").result()
    threading.Thread(target=stdin_loop, daemon=True).start()
    threading.Thread(target=lambda: [send_sounds(kokoro, job) for job in iter(makes.get, None)], daemon=True).start()
    emit("ready")
    while True:
        mine, job = jobs.get()
        try:
            if mine == turn:
                speak(kokoro, mine, job)
        except Exception as e:
            emit("error", text=f"Could not speak: {e}")
        if jobs.empty():
            hush()
            emit("done", n=job.get("n"))


if __name__ == "__main__":
    main()
