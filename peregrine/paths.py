"""Where Peregrine's files are. The program itself may be a git checkout (for development) or installed by the .deb
in /usr/lib/peregrine, where nothing may be written: everything of the user's lives in their home folder."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.expanduser("~/.local/share/peregrine")
VAULT = os.environ.get("PEREGRINE_VAULT") or os.path.join(DATA, "vault")       # the Obsidian vault: see history.py
VOICES = os.path.join(DATA, "voices")
SPEAKER = "voxceleb_resnet34_LM.onnx"       # in VOICES: tells voices apart (see speaker.py)
PROFILE = os.path.join(DATA, "voice-profile.json")      # what the user's own voice is like
# The speech libraries: a checkout's own .venv if it has one, else the one set up on first start (see prepare.py).
VENV = os.environ.get("PEREGRINE_VENV") or (os.path.join(ROOT, ".venv") if os.path.isdir(os.path.join(ROOT, ".venv"))
                                            else os.path.join(DATA, "venv"))
PYTHON = os.path.join(VENV, "bin", "python")


# Where a user's own commands live (claude, uv). A login shell adds these to PATH, but an app started from the menu
# gets the session's PATH, which has none of them: then even the claude command is "not found".
USER_BINS = ("~/.local/bin", "~/bin", "~/.cargo/bin")


def user_path(env=os.environ):
    """Put the user's own command folders on env's PATH, after what is there already. Returns the new PATH."""
    have = env.get("PATH", os.defpath).split(os.pathsep)
    extra = [d for d in map(os.path.expanduser, USER_BINS) if d not in have and os.path.isdir(d)]
    env["PATH"] = os.pathsep.join(have + extra)
    return env["PATH"]


def version():
    try:
        with open(os.path.join(ROOT, "VERSION")) as f:
            return f.read().strip()
    except OSError:
        return "unknown"
