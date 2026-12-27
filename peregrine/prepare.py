"""Sets up what Peregrine needs beside its own code, the first time it starts: the speech libraries (about 4 GB
with CUDA, 1.2 GB on a Mac, in paths.VENV) and the voice (about 350 MB, in paths.VOICES). Run again, it does only what is missing."""
import hashlib, os, shutil, subprocess, urllib.request
from . import backends, paths

PYTHON_VERSION = "3.13"                     # the speech libraries have no builds for the system's newer Python yet
VOICE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
VOICE_FILES = ["kokoro-v1.0.onnx", "voices-v1.0.bin"]
# Tells voices apart: WeSpeaker's own release of its ResNet34-LM model (CC BY 4.0), 26 MB
SPEAKER = "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/f0c48c298fd835726c27956a5d617bad7115627e/"
SPEAKER_SHA256 = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"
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


def speaker_ready(folder=None):
    return os.path.exists(os.path.join(folder or paths.VOICES, paths.SPEAKER))


def fetch_speaker(folder=None):
    """Download the model that tells voices apart. Only acting on the user's voice alone needs it, so ready() does not ask for it."""
    folder = folder or paths.VOICES
    path = os.path.join(folder, paths.SPEAKER)
    os.makedirs(folder, exist_ok=True)
    try:
        with urllib.request.urlopen(SPEAKER + paths.SPEAKER, timeout=30) as r:
            data = r.read()
    except OSError as e:
        raise RuntimeError(f"Downloading the model that tells voices apart failed: {e}")
    if hashlib.sha256(data).hexdigest() != SPEAKER_SHA256:
        raise RuntimeError("The model that tells voices apart did not arrive whole. Try again")
    with open(path + ".part", "wb") as f:
        f.write(data)
    os.replace(path + ".part", path)


def uv():
    """The uv command. Apps started from the menu may not have ~/.local/bin on their PATH."""
    for path in (shutil.which("uv"), os.path.expanduser("~/.local/bin/uv"), os.path.expanduser("~/.cargo/bin/uv")):
        if path and os.access(path, os.X_OK):
            return path
    raise RuntimeError("Peregrine needs the uv command to set up speech. Install it with: "
                       "curl -LsSf https://astral.sh/uv/install.sh | sh")


def run(say=print, venv=None, folder=None, command=None, audio=None):
    """Set up what is missing. say(text) reports each step. Raises RuntimeError, in words for the user.
    audio: the backend's audio part, which knows what this system's speech needs."""
    venv, folder = venv or paths.VENV, folder or paths.VOICES
    if not libraries_ready(venv):
        u = command or uv()
        python = os.path.join(venv, "bin", "python")
        steps = [(f"Setting up speech (1 of 4): Python {PYTHON_VERSION}", [u, "venv", "--clear", "--python", PYTHON_VERSION,
                                                                         "--system-site-packages", venv]),
                 *((text, [u, "pip", *(python if word == "{python}" else word for word in words)])
                   for words, text in (audio or backends.load("audio")).speech_packages())]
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
    if not speaker_ready(folder):
        try:
            fetch_speaker(folder)
        except RuntimeError as e:
            print(e, flush=True)            # it is fetched when the user teaches Peregrine their voice
    say("Speech is ready")
