"""Microphone -> text, all on this machine. Runs in the project's own venv.

stdin:  "gpu" (try GPU recognition without changing the microphone), "on" / "off" (microphone), "partials" / "whole" (report speech while it goes on), "cut" (forget
        all but the last seconds), "working" / "idle" (also transcribe partial stops during work), "wait MS" (silence after a whole sentence that ends a request),
        "voice" / "novoice" (compare what is said with the user's voice profile), "enrol" / "keep" / "profile" / "leave"
        (make that profile: begin, the last sentence was right, save it, never mind)
stdout: JSON lines: {"ev": recognition | ready | level | prefix | maybe | resume | final | partial | match | mic | open | profile | error, ...}

"match": a recent speaker score during playback. The app decides whether it is high enough to interrupt.
"open": the microphone is on, so from now on it hears. "prefix" is provisional, even before a pause.
"maybe" goes out after a short pause so the planner can start early; "final"
follows if the silence lasts (longer after half a sentence, see actions.patience),
"resume" if the speaker carried on. "since" is when
the sound in a text began, on the clock that all programs share (time.monotonic). "like" is how much the voice is like
the user's, if that is compared, and "secs" how much speech there was to tell it by (see speaker.py).
"""
import json, os, subprocess, sys, threading, time
from concurrent import futures
import numpy as np
import actions, backends, names, noise, speaker        # beside this file

RATE, HOP = 16000, 1600                 # 100 ms steps
MAYBE = 0.25                            # seconds of silence
AGAIN = 20                              # seconds until loading is tried again
WINDOW = 25                             # steps of sound in a partial text
audio = backends.load("audio")
working = threading.Event()
listening, partials, cut = threading.Event(), threading.Event(), threading.Event()
wait = [actions.NORMAL]                             # seconds: see actions.patience
lock, rec, mic = threading.Lock(), None, None       # the recorder and the microphone it was started on
moved = threading.Event()                           # the default microphone is now another one
judge, beside = speaker.Judge(), futures.ThreadPoolExecutor(1)       # whose voice it is, found out while the words are
trouble = None                                      # why the microphone cannot be used, once told


_said = threading.Lock()


def emit(ev, **kw):
    """One line, whole: print() writes the text and the newline apart, so two threads could merge their lines."""
    line = json.dumps({"ev": ev, **kw}) + "\n"
    with _said:
        sys.stdout.write(line)
        sys.stdout.flush()


def command(line, recognizer=None):
    word, _, arg = line.strip().partition(" ")
    if word == "gpu" and recognizer:
        return recognizer.try_gpu()
    if word == "wait":
        wait[0] = max(0.3, min(3.0, int(arg) / 1000))
        return emit("wait", ms=round(wait[0] * 1000))
    if word == "name":                      # "stop" and "yes" may come with it
        return names.call(arg)
    if word == "profile":
        return emit("profile", ok=judge.save())
    {"working": working.set, "idle": working.clear, "voice": judge.load, "novoice": judge.off, "enrol": judge.enrol, "keep": judge.keep, "leave": judge.leave,
     "on": listening.set, "off": listening.clear, "partials": partials.set, "whole": partials.clear, "cut": cut.set}[word]()


def stdin_loop(recognizer):
    for line in sys.stdin:
        command(line, recognizer)
    os._exit(0)                         # the app went away


def check():
    with lock:
        if not rec:
            return
        try:
            if audio.microphone() == mic:
                return moved.clear()    # changed back before we switched
            names = audio.microphones()
        except (subprocess.CalledProcessError, IndexError, ValueError):
            return
        moved.set()                     # listen() switches once the sentence is over
        if f"\t{mic[0]}\t" not in names:
            rec.kill()                  # unplugged: there is no more sound to wait for


def load_model(choices=None, warm=False, report=True):
    """The best of the backend's models that loads: a function that turns sound into text."""
    choices = choices or audio.stt_models()
    for index, choice in enumerate(choices):
        try:
            hear = audio.stt_load(*choice)
            if warm:
                hear(np.zeros(RATE, np.float32))
            break
        except Exception as e:
            hear = None
            if index + 1 == len(choices):
                raise
            if report:
                _, device, precision = choices[index + 1]
                emit("error", text=f"GPU speech failed ({e}); trying {device.upper()} {precision}")

    def transcribe(sound, secs=noise.SHORT + 1, like=lambda: None):
        """The words in it. secs: how long somebody talked: a word or two may be made up. like: tells how much the voice is the user's."""
        said = [(text.strip(), sure) for text, no_speech, sure in hear(sound) if no_speech < 0.6]
        text = " ".join(t for t, _ in said).strip()
        return "" if text and noise.invented(text, min(sure for _, sure in said), secs, like()) else text
    transcribe.choice = choice
    return transcribe


class Recognizer:
    """Single inference lane. Keep the CPU available while a replacement warms."""
    def __init__(self, model):
        self.model, self.retry = model, None
        self.prefix_after = 0.0
        self.next_try = time.monotonic() + 60
        self.gpu = [c for c in audio.stt_models() if c[1] in ("cuda", "metal")]
        self.retry_lock = threading.Lock()
        self.trying = False
        self.status()

    def status(self, state="ready", reason=""):
        name, device, precision = self.model.choice
        emit("recognition", device=device, model=name, precision=precision, can_retry=bool(self.gpu) and device == "cpu",
             state=state, reason=reason)
        print(f"speech recognition: {name} on {device} ({precision}) {state} {reason}", file=sys.stderr, flush=True)

    def __call__(self, *args):
        started = time.monotonic()
        try:
            result = self.model(*args)
            # The final decode shares this GPU lane. Under contention, give
            # that work priority until the device has had a chance to recover.
            if time.monotonic() - started > 0.32:
                self.prefix_after = time.monotonic() + 30
            return result
        except RuntimeError as exc:
            if self.model.choice[1] != "cuda" or "out of memory" not in str(exc).lower():
                raise
            emit("error", text="CUDA out of memory during recognition. Retrying on a smaller configuration.")
        choices = audio.stt_models()
        remaining = choices[choices.index(self.model.choice) + 1:]
        self.model = None                 # release the failed model before the next allocation
        self.model = load_model(remaining, warm=True)
        self.next_try = time.monotonic() + 60
        self.status()
        return self(*args)

    def idle(self):
        model = self.model
        if self.gpu and self.gpu[0][1] == "cuda" and time.monotonic() >= self.next_try and model and model.choice[1] == "cpu":
            self.try_gpu()

    def try_gpu(self):
        """The microphone loop and the control pipe share a single retry."""
        with self.retry_lock:
            if self.trying:
                return
            if not self.model or self.model.choice[1] != "cpu" or not self.gpu:
                if self.model:
                    self.status()
                return
            self.trying = True
            self.status("trying")
            self.retry = recovery.submit(self.restore)

    def restore(self):
        # Work even with the microphone closed. Never interrupt an active decode.
        replacement, problem = None, ""
        try:
            if self.gpu[0][1] == "cuda":
                problem = audio.gpu_problem()
            if not problem:
                replacement = load_model(self.gpu, warm=True, report=False)
        except Exception as exc:
            detail = " ".join(str(exc).split())[:180] or type(exc).__name__
            problem = ("The GPU ran out of memory while loading speech recognition."
                       if "out of memory" in detail.lower() else f"Could not load the GPU model. {detail}")
        decoder.submit(self.finish, replacement, problem).result()

    def finish(self, replacement, problem):
        with self.retry_lock:
            self.trying = False
            self.next_try = time.monotonic() + 60
            if replacement:
                self.model = replacement
                self.status("restored")
            else:
                self.status("failed", problem)


recovery = futures.ThreadPoolExecutor(1)
decoder = futures.ThreadPoolExecutor(1)


def load_or_tell():
    try:
        return load_model(warm=True)
    except Exception:
        emit("error", text="Speech recognition could not be loaded. The first time, it is downloaded, which needs a network connection. "
                           "Typing still works")
        time.sleep(AGAIN)                   # the app starts us again when we end
        raise


def understand(speech, said, transcribe):
    """The text of these steps of sound and, at the same time, how much the voice is like the user's: {"text": ..., "like": ..., "secs": ...}.
    said: which steps somebody talks in. Only those tell a voice: a pause has no more than the noise of the room."""
    voice, secs = [x for x, talks in zip(speech, said) if talks], sum(said) * HOP / RATE
    if secs < 0.8:                      # a word: its beginning and end, which the detector misses, help to tell the voice
        voice = [x for i, x in enumerate(speech) if any(said[max(0, i - 1):i + 2])]
    like = beside.submit(judge.like, np.concatenate(voice)) if voice and judge.busy() else None
    text = transcribe(np.concatenate(speech), secs, like.result if like else lambda: None)
    return {"text": text, "like": like.result(), "secs": round(secs, 1)} if like else {"text": text}


def accelerated(transcribe):
    model = getattr(transcribe, "model", None)
    return bool(model and model.choice[1] == "cuda")


def decode(speech, said, transcribe):
    """Time inference apart from queueing and endpoint silence."""
    start = time.monotonic()
    result = understand(speech, said, transcribe)
    return result, round((time.monotonic() - start) * 1000)


def endpoint(text, normal):
    """Only shorten the wait for a narrow set of reversible navigation commands."""
    if actions.plain(text) in {"next tab", "previous tab", "page down", "page up", "zoom in", "zoom out"}:
        return min(0.5, normal)
    return actions.patience(text, normal)


def begin():
    """Start recording on the microphone to use now: whether it worked."""
    global rec, mic, trouble
    with lock:
        moved.clear()
        try:
            new = audio.microphone()
            started = audio.record(*new, RATE)
        except (subprocess.CalledProcessError, IndexError, ValueError):
            return False                    # the sound server is restarting
        except RuntimeError as e:
            if str(e) != trouble:
                trouble = str(e)
                emit("error", text=trouble)
            return False
        if mic and new != mic:
            emit("mic", name=new[0])
        rec, mic, trouble = started, new, None
        emit("open")
        return True


def main():
    global rec
    from faster_whisper.vad import get_vad_model
    transcribe = Recognizer(load_or_tell())
    vad = get_vad_model()
    threading.Thread(target=stdin_loop, args=(transcribe,), daemon=True).start()
    threading.Thread(target=audio.follow, args=(check,), daemon=True).start()
    emit("ready")
    while True:
        listening.wait()
        if not begin():
            time.sleep(1)
            continue
        try:
            listen(rec.stdout, getattr(rec, "channels", mic[1]), vad, transcribe)
        finally:
            with lock:
                rec.kill()
                rec.wait()
                rec = None


def listen(pipe, ch, vad, transcribe):
    tail = np.zeros(RATE, np.float32)   # last second, for VAD context and pre-roll
    speech, quiet, guessed, steps, room = None, 0, None, 0, noise.Room()
    pending = partial = prefix = None
    last_preview = float("-inf")
    idle_since = time.monotonic()
    at = time.monotonic()               # when the newest sound was made: transcribing can put us behind
    while listening.is_set() and not (moved.is_set() and speech is None):
        raw = pipe.read(HOP * ch * 2)
        if len(raw) < HOP * ch * 2:
            if speech and seen.real(judge.busy()):  # act on what was said before it went
                if guessed is None:
                    guessed, ms = (pending or decoder.submit(decode, speech, said, transcribe)).result()
                    emit("maybe", since=since, ms=ms, **guessed)
                emit("final", since=since, **guessed)
            if moved.is_set():
                return
            emit("error", text="the microphone stopped")
            return time.sleep(1)
        at = min(time.monotonic(), at + 1.01 * HOP / RATE)
        x = np.frombuffer(raw, np.int16).reshape(-1, ch).astype(np.float32) / 32768
        x = x[:, np.argmax((x ** 2).mean(0))]   # audio interfaces: use the live channel
        tail = np.concatenate([tail[HOP:], x])
        chances = np.ravel(vad(tail[-15872:]))[-3:]
        talking, loud = float(np.max(chances)) > noise.TALK, room.above(x)
        if prefix and prefix.done():
            if (speech and since == prefix_turn and not partials.is_set() and not cut.is_set()
                    and (not quiet or not talking) and guessed is None and time.monotonic() - prefix_at < 0.6):
                emit("prefix", since=since, **prefix.result())
            prefix = None
        if partial and partial.done():
            result = partial.result()
            if (partials.is_set() or working.is_set()) and speech is not None and since == partial_turn and time.monotonic() - partial_at < 0.6:
                emit("partial", since=partial_since, **result)
            partial = None
        if speech is None:
            if talking and loud:
                seen = noise.Evidence()
                seen.add(chances)
                speech, said = [tail[-8000:-2 * HOP], tail[-2 * HOP:]], [False, True]
                quiet, guessed, since, steps = 0, None, at - 0.5, 0
            elif time.monotonic() - idle_since > 3 and isinstance(transcribe, Recognizer) and not partial:
                transcribe.idle()
            continue
        speech.append(x)
        said.append(talking)
        seen.add(chances)
        steps += 1
        # Compare recent speech independently of Whisper, even if a video
        # started the utterance. Never overwrite a lesson's last sentence.
        if (talking and partials.is_set() and judge.user is not None and judge.kept is None
                and seen.real(True) and not cut.is_set() and time.monotonic() - at < 0.15):
            like = judge.like(tail[-6 * HOP:], remember=False)
            if like is not None and like >= 0 and partials.is_set() and listening.is_set():
                emit("match", like=like, at=at)
        if cut.is_set():
            if prefix:
                prefix.cancel()
                prefix = None
            cut.clear()
            speech, said = speech[-WINDOW:], said[-WINDOW:]
            since = max(since, at - WINDOW * HOP / RATE)
            if pending:
                pending.cancel()
                pending = None
            if guessed is not None:
                emit("resume")
                guessed = None
        idle_since = time.monotonic()
        if talking:
            if quiet and prefix:
                prefix.cancel()
                prefix = None
            if pending:
                pending.cancel()
                pending = None
            if guessed is not None:
                emit("resume")
                guessed = None
            if ((partials.is_set() or working.is_set()) and not partial and steps >= 3
                    and seen.real(judge.busy()) and time.monotonic() - at < 0.15):
                steps, partial_at, partial_since = 0, at, max(since, at - WINDOW * HOP / RATE)
                partial_turn = since
                partial = decoder.submit(understand, speech[-WINDOW:], said[-WINDOW:], transcribe)
            # The last VAD frame can already be quiet while the full hop still
            # counts as speech. Decode that snapshot only on a fast device.
            elif (not partials.is_set() and not partial and chances[-1] < noise.TALK
                  and at - last_preview >= 2 and seen.real(judge.busy()) and accelerated(transcribe)):
                last_preview = at
                pending = decoder.submit(decode, speech.copy(), said.copy(), transcribe)
            elif (not partials.is_set() and not partial and not prefix and 0 < steps <= 120
                  and steps % 18 == 0 and chances[-1] >= noise.TALK and accelerated(transcribe)
                  and (not isinstance(transcribe, Recognizer) or at >= transcribe.prefix_after)
                  and seen.real(judge.busy()) and time.monotonic() - at < 0.15):
                # One bounded snapshot at a time. Never use this as the final transcript.
                prefix_at, prefix_turn = at, since
                prefix = decoder.submit(understand, speech.copy(), said.copy(), transcribe)
            quiet = 0
            emit("level", v=float(np.abs(x).max()))
            continue
        quiet += HOP                       # integer samples avoid an extra hop at 900/1100 ms
        if prefix and (prefix.cancel() or quiet >= MAYBE * RATE):
            prefix = None
        if not seen.real(judge.busy()):
            if quiet >= MAYBE * RATE:
                speech = None
            continue
        # Decode at the first lull. Keep reading VAD frames, but never release
        # a guess early or reuse it after more speech. Only one snapshot waits.
        if guessed is None and not pending:
            if quiet < MAYBE * RATE and not accelerated(transcribe):
                continue                   # avoid costly speculative CPU decodes
            pending = decoder.submit(decode, speech.copy(), said.copy(), transcribe)
        if quiet < MAYBE * RATE:
            continue
        if pending:
            if not pending.done() and quiet < round((wait[0] + actions.LONGER) * RATE):
                continue
            (guessed, ms), pending = pending.result(), None
            emit("maybe", **guessed, since=since, ms=ms)
            stop_after = round(endpoint(guessed["text"], wait[0]) * RATE)
        if quiet >= stop_after:
            emit("final", **guessed, since=since, waited=round(quiet * 1000 / RATE), ended=at - quiet / RATE)
            speech = None


if __name__ == "__main__":
    main()
