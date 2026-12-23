"""Sound through PulseAudio's commands (PipeWire answers them), speech on an NVIDIA GPU. Standard library only."""
import os, subprocess, time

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
    from faster_whisper import WhisperModel
    model = WhisperModel(name, device=device, compute_type=kind)

    def transcribe(sound):
        segs, _ = model.transcribe(sound, language="en", beam_size=1, without_timestamps=True,
                                   condition_on_previous_text=False)
        return [(s.text, s.no_speech_prob) for s in segs]
    return transcribe


def tts_providers():
    return ["CUDAExecutionProvider", "CPUExecutionProvider"]
