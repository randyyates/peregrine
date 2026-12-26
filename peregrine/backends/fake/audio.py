"""Sound that is never heard: an empty microphone and a speaker that keeps what it was given."""
import io, threading


class Pipe:
    def __init__(self):
        self.stdout, self.stdin, self.killed = io.BytesIO(), io.BytesIO(), False

    def kill(self):
        self.killed = True

    def wait(self):
        return 0


def microphone():
    return "fake", 1


def microphones():
    return "0\tfake\t"


def record(name, channels, rate):
    return Pipe()


def follow(on_change):
    threading.Event().wait()


def play(rate):
    return Pipe()


def quieten(muted=()):
    return []


def loud(muted):
    pass


def speech_packages():
    return []


def worker_env(python):
    return {}


def stt_models():
    return [("fake", "cpu", "int8")]


def stt_load(name, device, kind):
    return lambda sound: []


def tts_providers():
    return ["CPUExecutionProvider"]
