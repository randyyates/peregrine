"""macOS: microphones through PortAudio (the sounddevice package), sound through CoreAudio, speech on the
Mac's own graphics processor, or on the main one of an Intel Mac. Only the speech workers have those packages: the rest of Peregrine loads this file too, so they
are imported where they are used."""
import importlib, os, platform, subprocess, sys, tempfile, threading, time
from .. import whisper
from . import coreaudio, system

LOOK = 1                                    # seconds between looks at which microphone is the default
AHEAD = 0.1                                 # seconds of sound that a program may write ahead of what is heard
STUCK = 3                                   # seconds without a sign from a device after which it is gone
opening, streams = threading.Lock(), set()      # the recordings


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
    """Sound on its way, in the shape of a program like parec or pacat. The system moves it on a thread of its own; everything
    else waits for that."""
    def __init__(self):
        self.changed, self.killed, self.seen = threading.Condition(), False, time.monotonic()

    def _until(self, ready):
        """Wait, holding self.changed, until ready() or the end: whether it is ready."""
        while not self.killed and not ready():
            if time.monotonic() - self.seen > STUCK:
                self.killed = self._gone()
            self.changed.wait(0.1)
        return not self.killed

    def _gone(self):
        """After STUCK seconds without a sign from the device: whether to give it up."""
        return True

    def kill(self):
        with self.changed:
            self.killed = True
            self.changed.notify_all()


class Recorder(Stream):
    asking = False                          # macOS is asking the user whether we may listen
    looked = 0.0

    def __init__(self, find, **options):
        import sounddevice as sd
        super().__init__()
        self.sd, self.buffer = sd, bytearray()
        with opening:
            if not streams:                 # PortAudio learns of new devices only when it starts, which ends every stream
                sd._terminate()
                sd._initialize()
            self.stream = sd.RawInputStream(dtype="int16", callback=self._heard, **find(sd), **options)
            try:
                self.stream.start()
            except Exception:
                self.stream.close()
                raise
            streams.add(self)
            self.seen = time.monotonic()    # a wireless headset may have taken seconds to open

    def _heard(self, data, frames, when, status):
        with self.changed:
            self.seen = time.monotonic()
            self.buffer += bytes(data)
            self.changed.notify_all()
        if self.killed:
            raise self.sd.CallbackAbort

    def _gone(self):
        if coreaudio.audible():
            return True
        self.seen = time.monotonic()        # the Mac sleeps: the microphone comes back when it wakes
        return False

    @property
    def stdout(self):
        return self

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

    def wait(self):
        with opening:
            if self in streams:
                streams.discard(self)
                self.stream.abort()
                self.stream.close()


class Player(Stream):
    """Hands the system all of the sound at once. Asked for it bit by bit, Python is at times 100 ms late, while the next
    sentence is made: a gap that is heard."""
    def __init__(self, rate):
        super().__init__()
        self.ahead = self.piece = round(rate * AHEAD) * 2
        self.out, self.closed, self.using = 0, False, threading.RLock()      # out: bytes that the system has not taken yet
        self.queue = coreaudio.Queue(rate, self.piece, self._taken)

    def kill(self):
        super().kill()
        # Dispose buffered PCM immediately, even if the writer hasn't reached wait().
        self.wait()

    def _taken(self, size):
        with self.changed:
            self.seen = time.monotonic()
            self.out -= size
            self.changed.notify_all()

    @property
    def stdin(self):
        return self

    def write(self, sound):
        for at in range(0, len(sound), self.piece):
            part = sound[at:at + self.piece]
            with self.using:                # never self.changed while the system is called: it may be waiting in _taken()
                if self.killed or self.closed:
                    raise BrokenPipeError("the sound was stopped")
                with self.changed:
                    if not self.out:
                        self.seen = time.monotonic()
                    self.out += len(part)
                try:
                    self.queue.put(part)
                except OSError as e:
                    print(f"no more sound: {e}", file=sys.stderr, flush=True)
                    self.kill()
                    raise BrokenPipeError("the speaker is gone") from e
        with self.changed:
            if not self._until(lambda: self.out <= self.ahead):
                raise BrokenPipeError("the sound was stopped")

    def flush(self):
        pass

    close = flush                           # wait() ends it

    def wait(self):
        with self.changed:
            taken = self._until(lambda: not self.out)
        with self.using:
            if self.closed:
                return
            self.closed = True
            try:
                if taken:
                    self.queue.finish()
                    end = time.monotonic() + STUCK
                    while self.queue.running() and not self.killed and time.monotonic() < end:
                        time.sleep(0.005)
            finally:
                self.queue.close()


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
        raise RuntimeError("Peregrine may not use the microphone yet. " + system.how_to_allow("Microphone"))

    def find(sd):
        return {"device": next(i for i, d in enumerate(sd.query_devices()) if d["name"] == name and d["max_input_channels"])}
    try:
        rec = Recorder(find, samplerate=rate, channels=channels, blocksize=rate // 20)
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


def intel():
    return platform.machine() == "x86_64"


PACKS = True


def packed(pcm):
    """By macOS's own afconvert, which works on files: they are there for a moment, in a folder that only the user can read."""
    import wave
    with tempfile.TemporaryDirectory() as folder:
        wav, aac = os.path.join(folder, "a.wav"), os.path.join(folder, "a.aac")
        with wave.open(wav, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(pcm)
        subprocess.run(["/usr/bin/afconvert", wav, aac, "-f", "adts", "-d", "aac", "-b", "24000"], check=True, capture_output=True, timeout=20)
        with open(aac, "rb") as f:
            return f.read()


def speech_packages():
    onnx = "1.23.2" if intel() else "1.32.0"        # the last one for Intel Macs
    voice = (["install", "--python", "{python}", "faster-whisper==1.2.1", "kokoro-onnx==0.6.1", f"onnxruntime=={onnx}", "sounddevice==0.5.6"],
             "Setting up speech (2 of 4): downloading the voice's libraries")
    if intel():                             # MLX is for Apple silicon only: faster-whisper recognises speech instead
        return [voice]
    return [voice,
            (["install", "--python", "{python}", "mlx-whisper==0.4.3", "mlx==0.33.0"],
             "Setting up speech (3 of 4): downloading speech recognition's libraries, about 1 GB")]


def worker_env(python):
    return {}


def stt_models():
    small = "Systran/faster-whisper-small.en"
    if intel():
        return [(os.environ.get("PEREGRINE_STT", small), "cpu", "int8")]
    return [(os.environ.get("PEREGRINE_STT", "mlx-community/whisper-large-v3-turbo"), "metal", "float16"),
            (small, "cpu", "int8")]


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
        return [(s["text"], s["no_speech_prob"], s["avg_logprob"]) for s in said["segments"]]
    return hear


def tts_providers():
    return ["CPUExecutionProvider"]         # quicker here than CoreML
