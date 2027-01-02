"""Sound through PulseAudio's commands (PipeWire answers them), speech on an NVIDIA GPU. Standard library only."""
import json, os, shutil, subprocess, sys, time
from .. import whisper

PACKAGES = ["faster-whisper", "kokoro-onnx", "nvidia-cublas-cu12", "nvidia-cudnn-cu12", "nvidia-cuda-runtime-cu12",
            "nvidia-cufft-cu12"]


def microphone():
    name = os.environ.get("PEREGRINE_MIC") or subprocess.check_output(["pactl", "get-default-source"], text=True).strip()
    for line in microphones().splitlines():
        f = line.split("\t")
        if f[1] == name:
            return name, int(f[3].split()[1].rstrip("ch"))
    return name, 1


def microphones():
    return subprocess.check_output(["pactl", "list", "short", "sources"], text=True)


CLEAN = "peregrine-microphone"              # the microphone without what the speakers play
# The canceller runs as a program of its own, so that the user's sound setup stays as it is. It compares with what the default
# speakers play, whichever they are at that moment. One channel only: with several it takes the user's voice away too. It works in
# blocks of 480; with less room than three of them, the usual 1024 at a time leaves gaps in the sound.
CANCEL = """context.properties = { log.level = 1 }
context.spa-libs = { audio.convert.* = audioconvert/libspa-audioconvert, support.* = support/libspa-support }
context.modules = [
  { name = libpipewire-module-protocol-native } { name = libpipewire-module-client-node } { name = libpipewire-module-adapter }
  { name = libpipewire-module-echo-cancel args = {
      library.name = aec/libspa-aec-webrtc  monitor.mode = true  audio.rate = 48000  node.latency = 1440/48000
      aec.args = { webrtc.noise_suppression = false webrtc.gain_control = false webrtc.transient_suppression = false }
      capture.props = { node.name = "%s-in" node.autoconnect = false audio.channels = 1 audio.position = [ MONO ] }
      source.props = { node.name = "%s" node.description = "Microphone without echo (Peregrine)"
                       audio.channels = 1 audio.position = [ MONO ] priority.session = 1 priority.driver = 1 }
      sink.props = { node.name = "%s-speakers" node.passive = true audio.channels = 2 audio.position = [ FL FR ] } } }
]
""" % (CLEAN, CLEAN, CLEAN)


class Recording:
    """parec, and the echo canceller it listens to, if there is one."""
    def __init__(self, source, channels, rate, canceller=None):
        self.canceller, self.channels = canceller, channels
        self.p = subprocess.Popen(["parec", "-d", source, "--raw", f"--rate={rate}", f"--channels={channels}",
                                   "--format=s16le", "--latency-msec=30", "--no-remix", "--no-remap"], stdout=subprocess.PIPE)
        self.stdout = self.p.stdout

    def kill(self):
        self.p.kill()
        if self.canceller:
            self.canceller.kill()

    def wait(self):
        self.p.wait()
        if self.canceller:
            self.canceller.wait()


def cancel_echo(name):
    """Start the echo canceller on that microphone. None if it does not work here: then the text alone tells an echo."""
    if os.environ.get("PEREGRINE_ECHO") == "off" or not (shutil.which("pipewire") and shutil.which("pw-link")):
        return None
    conf = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or os.path.expanduser("~/.cache"), f"{CLEAN}.conf")
    p = None
    try:
        with open(conf, "w") as f:
            f.write(CANCEL)
        p = subprocess.Popen(["setpriv", "--pdeathsig", "KILL", "pipewire", "-c", conf], stdout=subprocess.DEVNULL)   # ends with us
        end = time.monotonic() + 2
        ports = lambda way: subprocess.check_output(["pw-link", way], text=True, timeout=2).splitlines()
        while time.monotonic() < end and p.poll() is None:
            into = [x for x in ports("-i") if x.startswith(f"{CLEAN}-in:")]
            sound = [x for x in ports("-o") if x.startswith(f"{name}:capture_")]
            if into and sound and f"\t{CLEAN}\t" in microphones():
                for port in sound:          # whichever channel the user's voice is on: they are added up
                    subprocess.run(["pw-link", port, into[0]], check=True, timeout=2)
                return p
            time.sleep(0.05)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"echo canceller: {e}", file=sys.stderr, flush=True)
    if p:
        p.kill()
        p.wait()
    return None


def record(name, channels, rate):
    canceller = cancel_echo(name)
    how = "without the echo of the speakers" if canceller else "with no echo cancelling"
    print(f"microphone: {name}, {how}", file=sys.stderr, flush=True)
    return Recording(CLEAN, 1, rate, canceller) if canceller else Recording(name, channels, rate)


def follow_output():
    """Move even a sentence already playing. Leave other clients and the system default alone."""
    try:
        streams = subprocess.check_output(["pactl", "-f", "json", "list", "sink-inputs"], text=True, timeout=2)
        for stream in json.loads(streams):
            props = stream.get("properties", {})
            if props.get("application.name") == "Peregrine" and props.get("application.process.binary") == "pacat":
                subprocess.run(["pactl", "move-sink-input", str(stream["index"]), "@DEFAULT_SINK@"],
                               timeout=2, stderr=subprocess.DEVNULL)  # the sentence may have ended
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as e:
        print(f"following speakers: {e}", file=sys.stderr, flush=True)


def follow(on_change):
    while True:
        sub = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE, text=True,
                               env={**os.environ, "LC_ALL": "C"})
        for line in sub.stdout:
            if "on server" in line:
                follow_output()
            if "on server" in line or "on source #" in line:    # others include our own pactl calls
                on_change()
        sub.wait()
        time.sleep(1)                   # the sound server restarted


def play(rate):
    return subprocess.Popen(["pacat", "--device=@DEFAULT_SINK@", "--raw", f"--rate={rate}", "--channels=1", "--format=s16le",
                             "--latency-msec=15", "--client-name=Peregrine"], stdin=subprocess.PIPE)


PACKS = bool(shutil.which("ffmpeg"))        # without it the iPhone app reads aloud with a voice of its own


def packed(pcm):
    return subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", "pipe:0", "-c:a", "aac",
                           "-b:a", "24k", "-f", "adts", "pipe:1"], input=pcm, capture_output=True, check=True, timeout=20).stdout


def speech_packages():
    return [(["install", "--python", "{python}", *PACKAGES],
             "Setting up speech (2 of 4): downloading the libraries, about 4 GB. This takes a while"),
            (["uninstall", "--python", "{python}", "onnxruntime"], "Setting up speech (3 of 4): the GPU build of ONNX Runtime"),
            (["install", "--reinstall", "--python", "{python}", "onnxruntime-gpu"], None)]


def worker_env(python):
    """CUDA's libraries are in the venv, where the loader does not look by itself."""
    site = subprocess.check_output([python, "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], text=True).strip()
    return {"LD_LIBRARY_PATH": ":".join(f"{site}/nvidia/{d}/lib" for d in ("cublas", "cudnn"))}


def stt_models():
    model = os.environ.get("PEREGRINE_STT", "mobiuslabsgmbh/faster-whisper-large-v3-turbo")
    return [(model, "cuda", "float16"), (model, "cuda", "int8_float16"),
            ("Systran/faster-whisper-small.en", "cpu", "int8")]


def gpu_problem():
    """Return the reason a retry is unsafe, or an empty string if there is room."""
    device = os.environ.get("CUDA_VISIBLE_DEVICES", "0").split(",")[0]
    if not device or device == "-1":
        return "GPU access is disabled by CUDA_VISIBLE_DEVICES."
    try:
        free = int(subprocess.check_output(["nvidia-smi", "-i", device, "--query-gpu=memory.free",
                                            "--format=csv,noheader,nounits"], timeout=2, stderr=subprocess.DEVNULL))
    except FileNotFoundError:
        return "Cannot check GPU memory because nvidia-smi is missing."
    except subprocess.TimeoutExpired:
        return "The GPU memory check timed out."
    except (OSError, ValueError, subprocess.SubprocessError):
        return "Cannot read GPU memory. Check the NVIDIA driver and selected GPU."
    if free < 4096:
        return f"Only {free:,} MiB of GPU memory is free. Free up at least {4096-free:,} MiB more to retry."
    return ""


def stt_load(name, device, kind):
    return whisper.load(name, device, kind)


def tts_providers():
    return ["CUDAExecutionProvider", "CPUExecutionProvider"]
