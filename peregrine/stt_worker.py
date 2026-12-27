"""Microphone -> text, all on this machine. Runs in the project's own venv.

stdin:  "on" / "off" (microphone), "partials" / "whole" (report speech while it goes on), "cut" (forget
        all but the last seconds), "wait MS" (silence after a whole sentence that ends a request),
        "voice" / "novoice" (compare what is said with the user's voice profile), "enrol" / "keep" / "profile" / "leave"
        (make that profile: begin, the last sentence was right, save it, never mind)
stdout: JSON lines: {"ev": ready | level | maybe | resume | final | partial | mic | open | profile | error, ...}

"open": the microphone is on, so from now on it hears. "maybe" goes out after a short pause so the planner can start early; "final"
follows if the silence lasts (longer after half a sentence, see actions.patience),
"resume" if the speaker carried on. "since" is when
the sound in a text began, on the clock that all programs share (time.monotonic). "like" is how much the voice is like
the user's, if that is compared, and "secs" how much speech there was to tell it by (see speaker.py).
"""
import json, os, subprocess, sys, threading, time
from concurrent import futures
import numpy as np
import actions, backends, noise, speaker        # beside this file

RATE, HOP = 16000, 1600                 # 100 ms steps
MAYBE = 0.25                            # seconds of silence
AGAIN = 20                              # seconds until loading is tried again
WINDOW = 25                             # steps of sound in a partial text
audio = backends.load("audio")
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


def command(line):
    word, _, arg = line.strip().partition(" ")
    if word == "wait":
        wait[0] = max(0.3, min(3.0, int(arg) / 1000))
        return emit("wait", ms=round(wait[0] * 1000))
    if word == "profile":
        return emit("profile", ok=judge.save())
    {"voice": judge.load, "novoice": judge.off, "enrol": judge.enrol, "keep": judge.keep, "leave": judge.leave,
     "on": listening.set, "off": listening.clear, "partials": partials.set, "whole": partials.clear, "cut": cut.set}[word]()


def stdin_loop():
    for line in sys.stdin:
        command(line)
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


def load_model():
    """The best of the backend's models that loads: a function that turns sound into text."""
    choices = audio.stt_models()
    for choice in choices:
        try:
            hear = audio.stt_load(*choice)
            break
        except Exception as e:
            if choice == choices[-1]:
                raise
            emit("error", text=f"GPU speech failed ({e}); using the CPU")

    def transcribe(sound, secs=noise.SHORT + 1, like=lambda: None):
        """The words in it. secs: how long somebody talked: a word or two may be made up. like: tells how much the voice is the user's."""
        said = [(text.strip(), sure) for text, no_speech, sure in hear(sound) if no_speech < 0.6]
        text = " ".join(t for t, _ in said).strip()
        return "" if text and noise.invented(text, min(sure for _, sure in said), secs, like()) else text
    return transcribe


def load_or_tell():
    try:
        return load_model()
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
    transcribe = load_or_tell()
    vad = get_vad_model()
    transcribe(np.zeros(RATE, np.float32))
    threading.Thread(target=stdin_loop, daemon=True).start()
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
    speech, quiet, guessed, steps, room = None, 0.0, None, 0, noise.Room()
    at = time.monotonic()               # when the newest sound was made: transcribing can put us behind
    while listening.is_set() and not (moved.is_set() and speech is None):
        raw = pipe.read(HOP * ch * 2)
        if len(raw) < HOP * ch * 2:
            if speech and seen.real(judge.busy()):  # act on what was said before it went
                emit("final", since=since, **(guessed if guessed is not None else understand(speech, said, transcribe)))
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
        if speech is None:
            if talking and loud:
                seen = noise.Evidence()
                seen.add(chances)
                speech, said = [tail[-8000:-2 * HOP], tail[-2 * HOP:]], [False, True]
                quiet, guessed, since, steps = 0.0, None, at - 0.5, 0
            continue
        speech.append(x)
        said.append(talking)
        seen.add(chances)
        steps += 1
        if cut.is_set():
            cut.clear()
            speech, said = speech[-WINDOW:], said[-WINDOW:]
            since = max(since, at - WINDOW * HOP / RATE)
        if partials.is_set() and steps >= 3 and seen.real(judge.busy()) and time.monotonic() - at < 0.15:
            steps = 0
            emit("partial", since=max(since, at - WINDOW * HOP / RATE), **understand(speech[-WINDOW:], said[-WINDOW:], transcribe))
        if talking:
            if guessed is not None:
                emit("resume")
                guessed = None
            quiet = 0.0
            emit("level", v=float(np.abs(x).max()))
            continue
        quiet += HOP / RATE
        if quiet >= MAYBE and not seen.real(judge.busy()):
            speech = None                   # a noise: nothing is made of it
            continue
        if quiet >= MAYBE and guessed is None:
            t = time.monotonic()
            guessed = understand(speech, said, transcribe)
            emit("maybe", **guessed, since=since, ms=round((time.monotonic() - t) * 1000))
        if guessed is not None and quiet >= actions.patience(guessed["text"], wait[0]):
            emit("final", **guessed, since=since, waited=round(quiet * 1000), ended=at - quiet)
            speech = None


if __name__ == "__main__":
    main()
