"""Where Peregrine's files are. The program itself may be a git checkout (for development) or installed by the .deb
in /usr/lib/peregrine, where nothing may be written: everything of the user's lives in their home folder."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.expanduser("~/.local/share/peregrine")
VAULT = os.environ.get("PEREGRINE_VAULT") or os.path.join(DATA, "vault")       # the Obsidian vault: see history.py
VOICES = os.path.join(DATA, "voices")
# The speech libraries: a checkout's own .venv if it has one, else the one set up on first start (see prepare.py).
VENV = os.environ.get("PEREGRINE_VENV") or (os.path.join(ROOT, ".venv") if os.path.isdir(os.path.join(ROOT, ".venv"))
                                            else os.path.join(DATA, "venv"))
PYTHON = os.path.join(VENV, "bin", "python")


def version():
    try:
        with open(os.path.join(ROOT, "VERSION")) as f:
            return f.read().strip()
    except OSError:
        return "unknown"
