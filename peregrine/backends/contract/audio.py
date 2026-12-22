"""The audio part: the microphone, the speaker, and what speech runs on. Standard library only: the speech
workers load it in their own Python."""


def microphone():
    """(name, channels) of the microphone to use: PEREGRINE_MIC if set, else the system's default."""


def microphones():
    """A text in which the name of every microphone now present appears between tabs."""


def record(name, channels, rate):
    """Start recording: an object with stdout (raw 16-bit little-endian sound), kill() and wait()."""


def follow(on_change):
    """Block for good, calling on_change() whenever the default microphone may have changed or one was unplugged."""


def play(rate):
    """Start playing: an object with stdin (raw 16-bit little-endian mono sound), kill() and wait()."""


def speech_packages():
    """The uv pip commands that set up the speech libraries, in order, each as [words after "uv pip"], with
    "{python}" where the venv's Python goes. A second element, if given, is the text to show for the step."""


def worker_env(python):
    """Extra environment variables for the speech workers. python: the venv's Python."""


def stt_models():
    """[(model, device, compute type)], the best first; the next is tried if one fails to load."""


def tts_providers():
    """ONNX Runtime providers for the voice, the best first."""
