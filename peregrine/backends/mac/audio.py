"""macOS: speech is not there yet. Until it is, requests are typed and answers are read."""
from .. import Missing


def _missing():
    raise Missing("Speech does not work on macOS yet. Type your requests")


def microphone():
    _missing()


def microphones():
    _missing()


def record(name, channels, rate):
    _missing()


def follow(on_change):
    _missing()


def play(rate):
    _missing()


def speech_packages():
    _missing()


def worker_env(python):
    return {}


def stt_models():
    _missing()


def stt_load(name, device, kind):
    _missing()


def tts_providers():
    _missing()
