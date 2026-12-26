"""API keys in the system's keyring, settings in a file."""
import json, os
from . import backends

CONFIG = os.path.expanduser("~/.config/peregrine/config.json")


def get_key(vendor, env):
    if os.environ.get(env):
        return os.environ[env]
    return backends.load("system").secret_get(vendor)


def set_key(vendor, key):
    backends.load("system").secret_set(vendor, key)


EFFORTS = ("low", "medium", "high", "xhigh", "max")      # how much a model thinks before it acts
MOST_WORKERS = 10                           # jobs at once, each with a work agent: about 170 MB of memory for each
# model and effort are the work agents', talk_model and talk_effort those of the agent that talks: see duo.py.
# The model: at start the app makes it the newest Opus in the live list (see app.main); claude:opus means that too.
DEFAULTS = {"model": "claude:opus", "voice": True, "subtitles": True, "wake": False, "history": True, "lock": True, "sleep": True, "wait": 1100,
            "effort": "low", "talk_model": "claude:haiku", "talk_effort": "low", "workers": 5, "listen_at_start": True, "voice_name": "bm_george", "voice_speed": 1.25}


def settings():
    try:
        with open(CONFIG) as f:
            return {**DEFAULTS, **json.load(f)}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save(**changes):
    new = {**settings(), **changes}
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    with open(CONFIG + ".new", "w") as f:
        json.dump(new, f, indent=1)
    os.replace(CONFIG + ".new", CONFIG)
    return new
