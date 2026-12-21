"""Microphone -> text, all on this machine. Runs in the project's own venv.

stdin:  "on" / "off" (microphone), "partials" / "whole" (report speech while it goes on), "cut" (forget
        all but the last seconds), "wait MS" (silence after a whole sentence that ends a request)
stdout: JSON lines: {"ev": ready | level | maybe | resume | final | partial | mic | error, ...}

"maybe" goes out after a short pause so the planner can start early; "final"
follows if the silence lasts (longer after half a sentence, see actions.patience),
"resume" if the speaker carried on. "since" is when
the sound in a text began, on the clock that all programs share (time.monotonic).
"""
import json, os, subprocess, sys, threading, time
import numpy as np
import actions                          # beside this file

RATE, HOP = 16000, 1600                 # 100 ms steps
MAYBE = 0.25                            # seconds of silence
WINDOW = 25                             # steps of sound in a partial text
MODEL = os.environ.get("PEREGRINE_STT", "mobiuslabsgmbh/faster-whisper-large-v3-turbo")
listening, partials, cut = threading.Event(), threading.Event(), threading.Event()
wait = [actions.NORMAL]                             # seconds: see actions.patience
lock, rec, mic = threading.Lock(), None, None       # the recorder and the microphone it was started on
moved = threading.Event()                           # the default microphone is now another one


def emit(ev, **kw):
    print(json.dumps({"ev": ev, **kw}), flush=True)


def source():
    name = os.environ.get("PEREGRINE_MIC") or subprocess.check_output(["pactl", "get-default-source"], text=True).strip()
    for line in subprocess.check_output(["pactl", "list", "short", "sources"], text=True).splitlines():
        f = line.split("\t")
        if f[1] == name:
            return name, int(f[3].split()[1].rstrip("ch"))
    return name, 1


def command(line):
    word, _, arg = line.strip().partition(" ")
    if word == "wait":
        wait[0] = max(0.3, min(3.0, int(arg) / 1000))
        return emit("wait", ms=round(wait[0] * 1000))
    {"on": listening.set, "off": listening.clear, "partials": partials.set, "whole": partials.clear, "cut": cut.set}[word]()


def stdin_loop():
    for line in sys.stdin:
        command(line)
    os._exit(0)                         # the app went away


def follow():
    """Notice when another microphone becomes the default, or the current one is unplugged."""
    while True:
        sub = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE, text=True,
                               env={**os.environ, "LC_ALL": "C"})
        for line in sub.stdout:
            if "on server" in line or "on source #" in line:    # others include our own pactl calls
                check()
        sub.wait()
        time.sleep(1)                   # the sound server restarted


def check():
    with lock:
        if not rec:
            return
        try:
            if source() == mic:
                return moved.clear()    # changed back before we switched
            names = subprocess.check_output(["pactl", "list", "short", "sources"], text=True)
        except (subprocess.CalledProcessError, IndexError, ValueError):
            return
        moved.set()                     # listen() switches once the sentence is over
        if f"\t{mic[0]}\t" not in names:
            rec.kill()                  # unplugged: there is no more sound to wait for


def main():
    global rec, mic
    from faster_whisper import WhisperModel
    from faster_whisper.vad import get_vad_model
    try:
        model = WhisperModel(MODEL, device="cuda", compute_type="float16")
    except Exception as e:
        emit("error", text=f"GPU speech failed ({e}); using the CPU")
        model = WhisperModel("Systran/faster-whisper-small.en", device="cpu", compute_type="int8")
    vad = get_vad_model()

    def transcribe(audio):
        segs, _ = model.transcribe(audio, language="en", beam_size=1, without_timestamps=True,
                                   condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segs if s.no_speech_prob < 0.6).strip()

    transcribe(np.zeros(RATE, np.float32))
    threading.Thread(target=stdin_loop, daemon=True).start()
    threading.Thread(target=follow, daemon=True).start()
    emit("ready")
    while True:
        listening.wait()
        with lock:
            moved.clear()
            try:
                new = source()
            except (subprocess.CalledProcessError, IndexError, ValueError):
                new = None              # the sound server is restarting
            if new:
                if mic and new != mic:
                    emit("mic", name=new[0])
                mic, (name, ch) = new, new
                rec = record(name, ch)
        if not new:
            time.sleep(1)
            continue
        try:
            listen(rec.stdout, ch, vad, transcribe)
        finally:
            with lock:
                rec.kill()
                rec.wait()
                rec = None


def record(name, ch):
    return subprocess.Popen(["parec", "-d", name, "--raw", f"--rate={RATE}", f"--channels={ch}",
                             "--format=s16le", "--latency-msec=30", "--no-remix", "--no-remap"],
                            stdout=subprocess.PIPE)


def listen(pipe, ch, vad, transcribe):
    tail = np.zeros(RATE, np.float32)   # last second, for VAD context and pre-roll
    speech, quiet, guessed, steps = None, 0.0, None, 0
    at = time.monotonic()               # when the newest sound was made: transcribing can put us behind
    while listening.is_set() and not (moved.is_set() and speech is None):
        raw = pipe.read(HOP * ch * 2)
        if len(raw) < HOP * ch * 2:
            if speech:                  # act on what was said before it went
                emit("final", since=since, text=guessed if guessed is not None else transcribe(np.concatenate(speech)))
            if moved.is_set():
                return
            emit("error", text="the microphone stopped")
            return time.sleep(1)
        at = min(time.monotonic(), at + 1.01 * HOP / RATE)
        x = np.frombuffer(raw, np.int16).reshape(-1, ch).astype(np.float32) / 32768
        x = x[:, np.argmax((x ** 2).mean(0))]   # audio interfaces: use the live channel
        tail = np.concatenate([tail[HOP:], x])
        talking = float(np.max(vad(tail[-15872:])[-3:])) > 0.5
        if speech is None:
            if talking:
                speech, quiet, guessed, since, steps = [tail[-8000:]], 0.0, None, at - 0.5, 0
            continue
        speech.append(x)
        steps += 1
        if cut.is_set():
            cut.clear()
            speech = speech[-WINDOW:]
            since = max(since, at - WINDOW * HOP / RATE)
        if partials.is_set() and steps >= 3 and time.monotonic() - at < 0.15:
            steps = 0
            emit("partial", since=max(since, at - WINDOW * HOP / RATE), text=transcribe(np.concatenate(speech[-WINDOW:])))
        if talking:
            if guessed is not None:
                emit("resume")
                guessed = None
            quiet = 0.0
            emit("level", v=float(np.abs(x).max()))
            continue
        quiet += HOP / RATE
        if quiet >= MAYBE and guessed is None:
            t = time.monotonic()
            guessed = transcribe(np.concatenate(speech))
            emit("maybe", text=guessed, since=since, ms=round((time.monotonic() - t) * 1000))
        if guessed is not None and quiet >= actions.patience(guessed, wait[0]):
            emit("final", text=guessed, since=since, waited=round(quiet * 1000), ended=at - quiet)
            speech = None


if __name__ == "__main__":
    main()
