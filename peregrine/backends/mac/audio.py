"""macOS: sound through PortAudio (the sounddevice package), speech on the Mac's own graphics processor. Only the speech
workers have those packages: the rest of Peregrine loads this file too, so they are imported where they are used."""
import importlib, os, sys, threading, time
from .. import whisper
from . import coreaudio

LOOK = 1                                    # seconds between looks at which microphone is the default
AHEAD = 0.1                                 # seconds of sound that a program may write ahead of what is heard
STUCK = 3                                   # seconds without a sign from a device after which it is gone
opening, streams, speaker = threading.Lock(), set(), None        # speaker: the default one when PortAudio last looked


def microphone():
    name = os.environ.get("PEREGRINE_MIC") or coreaudio.default_input()
    if not name:
        raise ValueError("there is no microphone")
    return name, coreaudio.channels(name)


def microphones():
    return "".join(f"\t{name}\t\n" for name in coreaudio.inputs())


def follow(on_change):
    before = coreaudio.default_input(), coreaudio.inputs()
    while True:
        time.sleep(LOOK)
        now = coreaudio.default_input(), coreaudio.inputs()
        if now != before:
            before = now
            on_change()


class Stream:
    """A stream of sound with a buffer, in the shape of a program like parec or pacat. The system calls _turn() on a thread
    of its own; everything else waits for that. (Ending a stream that a program writes into directly can hang.)"""
    def __init__(self, kind, find=None, **options):
        global speaker
        import sounddevice as sd
        self.sd, self.buffer, self.changed = sd, bytearray(), threading.Condition()
        self.killed, self.closed, self.seen, self.over = False, False, time.monotonic(), threading.Event()
        with opening:
            now = coreaudio.default_output()
            if now != speaker:              # such as headphones: nothing may stay on the old one
                for s in list(streams):
                    s.kill()
                    s._close()
            if not streams:                 # PortAudio learns of new devices only when it starts, which ends every stream
                sd._terminate()
                sd._initialize()
                speaker = now
            self.stream = getattr(sd, kind)(dtype="int16", callback=self._call, finished_callback=self.over.set,
                                            **(find(sd) if find else {}), **options)
            try:
                self.stream.start()
            except Exception:
                self.stream.close()
                raise
            streams.add(self)
            self.seen = time.monotonic()    # a wireless headset may have taken seconds to open

    def _call(self, data, frames, when, status):
        with self.changed:
            self.seen = time.monotonic()
            self._turn(data)
            self.changed.notify_all()
        if self.killed:
            raise self.sd.CallbackAbort
        if self.closed and not self.buffer:
            raise self.sd.CallbackStop

    def _until(self, ready):
        """Wait, holding self.changed, until ready() or the end: whether it is ready."""
        while not self.killed and not ready():
            if time.monotonic() - self.seen > STUCK:
                self.killed = True
            self.changed.wait(0.1)
        return not self.killed

    def kill(self):
        with self.changed:
            self.killed = True
            self.changed.notify_all()

    def wait(self):
        while not self.over.wait(0.1) and time.monotonic() - self.seen < STUCK:
            pass
        with opening:
            self._close()

    def _close(self):
        if self in streams:
            streams.discard(self)
            self.stream.abort()
            self.stream.close()
            self.over.set()


class Recorder(Stream):
    asking = False                          # macOS is asking the user whether we may listen
    looked = 0.0

    @property
    def stdout(self):
        return self

    def _turn(self, data):
        self.buffer += bytes(data)

    def read(self, size):
        if self.asking and time.monotonic() - self.looked > LOOK:
            self.looked = time.monotonic()
            if coreaudio.permission() != coreaudio.NOT_ASKED:
                self.kill()                 # answered: start again, to hear, or to say what is not allowed
        with self.changed:
            if not self._until(lambda: len(self.buffer) >= size):
                return b""
            out = bytes(self.buffer[:size])
            del self.buffer[:size]
            return out


class Player(Stream):
    def __init__(self, rate):
        self.ahead = round(rate * 2 * AHEAD)
        super().__init__("RawOutputStream", samplerate=rate, channels=1, latency=0.04)

    @property
    def stdin(self):
        return self

    def _turn(self, data):
        size = 0 if self.killed else min(len(data), len(self.buffer))
        data[:size] = bytes(self.buffer[:size])
        data[size:] = bytes(len(data) - size)
        del self.buffer[:size]

    def write(self, sound):
        with self.changed:
            self.buffer += sound
            if not self._until(lambda: len(self.buffer) <= self.ahead):
                raise BrokenPipeError("the sound was stopped")

    def flush(self):
        pass

    def close(self):
        with self.changed:
            self.closed = True


class Nothing:
    """In place of a player when there is nothing to play on."""
    def write(self, sound):
        raise BrokenPipeError("there is no speaker")

    def kill(self):
        pass

    flush = close = wait = kill
    stdin = property(lambda self: self)


def record(name, channels, rate):
    allowed = coreaudio.permission()
    if allowed not in (coreaudio.ALLOWED, coreaudio.NOT_ASKED):      # macOS would only give silence
        raise RuntimeError("Peregrine may not use the microphone yet. In System Settings, Privacy & Security, Microphone, allow the "
                           "app you start Peregrine from, such as Terminal. Then quit that app and start Peregrine again")

    def find(sd):
        return {"device": next(i for i, d in enumerate(sd.query_devices()) if d["name"] == name and d["max_input_channels"])}
    try:
        rec = Recorder("RawInputStream", find, samplerate=rate, channels=channels, blocksize=rate // 20)
        rec.asking = allowed == coreaudio.NOT_ASKED
        return rec
    except StopIteration:
        raise RuntimeError(f"the microphone {name} is not there") from None
    except Exception as e:                  # PortAudio's own kind of error
        raise RuntimeError(f"the microphone {name} does not open: {e}") from e


def play(rate):
    try:
        return Player(rate)
    except Exception as e:
        print(f"no sound: {e}", file=sys.stderr, flush=True)
        return Nothing()


def speech_packages():
    return [(["install", "--python", "{python}", "faster-whisper==1.2.1", "kokoro-onnx==0.6.1", "onnxruntime==1.32.0", "sounddevice==0.5.6"],
             "Setting up speech (2 of 4): downloading the voice's libraries"),
            (["install", "--python", "{python}", "mlx-whisper==0.4.3", "mlx==0.33.0"],
             "Setting up speech (3 of 4): downloading speech recognition's libraries, about 1 GB")]


def worker_env(python):
    return {}


def stt_models():
    return [(os.environ.get("PEREGRINE_STT", "mlx-community/whisper-large-v3-turbo"), "metal", "float16"),
            ("Systran/faster-whisper-small.en", "cpu", "int8")]


def stt_load(name, device, kind):
    if device == "cpu":
        return whisper.load(name, device, kind)
    import mlx.core
    whole = importlib.import_module("mlx_whisper.transcribe")       # the package has a function of the same name in its place
    mlx.core.set_cache_limit(256 << 20)     # it keeps the memory it has used for the next time, without end
    whole.ModelHolder.get_model(name, getattr(mlx.core, kind))     # now, so that a failure is seen here

    def hear(sound):
        said = whole.transcribe(sound, path_or_hf_repo=name, language="en", temperature=0.0, without_timestamps=True,
                                condition_on_previous_text=False, verbose=None)
        return [(s["text"], s["no_speech_prob"]) for s in said["segments"]]
    return hear


def tts_providers():
    return ["CPUExecutionProvider"]         # quicker here than CoreML
