"""Sound through PulseAudio's commands (PipeWire answers them), speech on an NVIDIA GPU. Standard library only."""
import json, os, subprocess, time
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


def record(name, channels, rate):
    return subprocess.Popen(["parec", "-d", name, "--raw", f"--rate={rate}", f"--channels={channels}",
                             "--format=s16le", "--latency-msec=30", "--no-remix", "--no-remap"],
                            stdout=subprocess.PIPE)


def follow(on_change):
    while True:
        sub = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE, text=True,
                               env={**os.environ, "LC_ALL": "C"})
        for line in sub.stdout:
            if "on server" in line or "on source #" in line:    # others include our own pactl calls
                on_change()
        sub.wait()
        time.sleep(1)                   # the sound server restarted


def play(rate):
    return subprocess.Popen(["pacat", "--raw", f"--rate={rate}", "--channels=1", "--format=s16le",
                             "--latency-msec=40", "--client-name=Peregrine"], stdin=subprocess.PIPE)


def quieten(muted=()):
    """Mute what plays now, but for Peregrine itself. Returns what it muted, for loud()."""
    new = []
    for s in _streams():
        name = s["properties"].get("application.name", "")
        if name != "Peregrine" and not s["mute"] and not s["corked"]:
            subprocess.run(["pactl", "set-sink-input-mute", str(s["index"]), "1"], timeout=2)
            new.append((s["index"], name))
    return [*muted, *new]


def loud(muted):
    """Undo quieten(). A stream that an app opened meanwhile starts out muted like its last one, so that is undone too."""
    names, numbers = {n for _, n in muted if n}, {i for i, _ in muted}
    for s in _streams():
        if s["mute"] and (s["index"] in numbers or s["properties"].get("application.name") in names):
            subprocess.run(["pactl", "set-sink-input-mute", str(s["index"]), "0"], timeout=2)


def _streams():
    return json.loads(subprocess.check_output(["pactl", "-f", "json", "list", "sink-inputs"], text=True, timeout=2,
                                              env={**os.environ, "LC_ALL": "C"}) or "[]")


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
    return [(os.environ.get("PEREGRINE_STT", "mobiuslabsgmbh/faster-whisper-large-v3-turbo"), "cuda", "float16"),
            ("Systran/faster-whisper-small.en", "cpu", "int8")]


def stt_load(name, device, kind):
    return whisper.load(name, device, kind)


def tts_providers():
    return ["CUDAExecutionProvider", "CPUExecutionProvider"]
