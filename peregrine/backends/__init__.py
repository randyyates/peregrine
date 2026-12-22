"""What differs from one system to the next: the screen, the mouse and keyboard, windows, sound, the keyring.

Each system has a folder here with three parts, and every folder offers what contract/ says:
  desktop   the screen, input, apps and windows, the link to the peregrine command (needs the desktop's libraries)
  system    facts and shortcuts, the keyring, the list of running programs (standard library only, when imported)
  audio     the microphone, the speaker, what speech runs on (standard library only)
This is the only place that asks which system this is. The speech workers run as scripts inside peregrine/ and load
this package as "backends"; the app loads it as "peregrine.backends"."""
import importlib, os, sys


class Missing(RuntimeError):
    """There is no backend for this system."""


def detect():
    return "linux" if sys.platform.startswith("linux") else {"darwin": "mac", "win32": "windows"}.get(sys.platform, sys.platform)


def name():
    """The backend in use: PEREGRINE_BACKEND if set (the tests use "fake"), else this system's."""
    return os.environ.get("PEREGRINE_BACKEND") or detect()


def load(part, backend=None):
    """The module for a part ("desktop", "system", "audio") of the backend in use. Raises Missing, in words for the user."""
    backend = backend or name()
    path = f"{__name__}.{backend}"
    try:
        return importlib.import_module(f"{path}.{part}")
    except ModuleNotFoundError as e:
        if e.name in (path, f"{path}.{part}"):
            raise Missing(f"Peregrine does not run on {backend} yet") from None
        raise
