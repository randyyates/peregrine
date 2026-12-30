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


EFFORTS = ("low", "medium", "high", "xhigh", "max")      # how much the model thinks before it acts
# The model: at start the app makes it the newest Opus in the live list (see app.main); claude:opus means that too.
DEFAULTS = {"model": "claude:opus", "voice": True, "subtitles": True, "wake": False, "history": True, "lock": True, "sleep": True, "wait": 1100,
            "effort": "low", "listen_at_start": True, "voice_name": "bm_george", "voice_speed": 1.25,
            "name": "",                    # what this one is called, and woken by; "": Peregrine. Nothing to do with voice_name. See names.py
            "name_only": False,            # act on speech only if it calls this one by name: see address.py
            "theme": "system",             # of the window: one of actions.THEMES
            "task_list": True,             # shown in the window
            "only_me": False, "voice_match": "normal",      # act on the user's voice alone, and how sure to be: see whose.py
            "desktop": ""}                  # the monitor Peregrine's own desktop is on; "": it works on the user's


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
