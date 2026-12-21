"""Sets up what Peregrine needs beside its own code, the first time it starts: the speech libraries (about 4 GB,
with CUDA, in paths.VENV) and the voice (about 350 MB, in paths.VOICES). Run again, it does only what is missing."""
import os, shutil, subprocess, urllib.request
from . import paths

PYTHON_VERSION = "3.13"                     # the speech libraries have no builds for the system's newer Python yet
PACKAGES = ["faster-whisper", "kokoro-onnx", "nvidia-cublas-cu12", "nvidia-cudnn-cu12", "nvidia-cuda-runtime-cu12",
            "nvidia-cufft-cu12"]
VOICE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
VOICE_FILES = ["kokoro-v1.0.onnx", "voices-v1.0.bin"]
MARK = ".peregrine-ready"                   # written when the libraries are complete


def libraries_ready(venv=None):
    venv = venv or paths.VENV
    python = os.path.join(venv, "bin", "python")
    own = os.path.realpath(venv) == os.path.realpath(os.path.join(paths.ROOT, ".venv"))     # a checkout's, set up by hand
    return os.access(python, os.X_OK) and (own or os.path.exists(os.path.join(venv, MARK)))


def voice_ready(folder=None):
    folder = folder or paths.VOICES
    return all(os.path.getsize(os.path.join(folder, f)) > 0 if os.path.exists(os.path.join(folder, f)) else False
               for f in VOICE_FILES)


def ready():
    return libraries_ready() and voice_ready()


def uv():
    """The uv command. Apps started from the menu may not have ~/.local/bin on their PATH."""
    for path in (shutil.which("uv"), os.path.expanduser("~/.local/bin/uv"), os.path.expanduser("~/.cargo/bin/uv")):
        if path and os.access(path, os.X_OK):
            return path
    raise RuntimeError("Peregrine needs the uv command to set up speech. Install it with: "
                       "curl -LsSf https://astral.sh/uv/install.sh | sh")


def run(say=print, venv=None, folder=None, command=None):
    """Set up what is missing. say(text) reports each step. Raises RuntimeError, in words for the user."""
    venv, folder = venv or paths.VENV, folder or paths.VOICES
    if not libraries_ready(venv):
        u = command or uv()
        python = os.path.join(venv, "bin", "python")
        steps = [(f"Setting up speech (1 of 4): Python {PYTHON_VERSION}", [u, "venv", "--clear", "--python", PYTHON_VERSION,
                                                                         "--system-site-packages", venv]),
                 ("Setting up speech (2 of 4): downloading the libraries, about 4 GB. This takes a while",
                  [u, "pip", "install", "--python", python, *PACKAGES]),
                 ("Setting up speech (3 of 4): the GPU build of ONNX Runtime", [u, "pip", "uninstall", "--python", python, "onnxruntime"]),
                 (None, [u, "pip", "install", "--reinstall", "--python", python, "onnxruntime-gpu"])]
        for text, argv in steps:
            if text:
                say(text)
            p = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            if p.returncode:
                raise RuntimeError(f"Setting up speech failed: {' '.join(argv[:3])}…\n{p.stdout.strip()[-800:]}")
        with open(os.path.join(venv, MARK), "w") as f:
            f.write("ready\n")
    if not voice_ready(folder):
        say("Setting up speech (4 of 4): downloading the voice, about 350 MB")
        os.makedirs(folder, exist_ok=True)
        for name in VOICE_FILES:
            path = os.path.join(folder, name)
            if os.path.exists(path) and os.path.getsize(path):
                continue
            try:
                with urllib.request.urlopen(VOICE + name, timeout=60) as r, open(path + ".part", "wb") as f:
                    shutil.copyfileobj(r, f, 1 << 20)
            except OSError as e:
                raise RuntimeError(f"Downloading the voice failed: {e}")
            os.replace(path + ".part", path)
    say("Speech is ready")
