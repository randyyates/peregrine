"""The audio part: the microphone, the speaker, and what speech runs on. Standard library only: the speech
workers load it in their own Python."""


def microphone():
    """(name, channels) of the microphone to use: PEREGRINE_MIC if set, else the system's default."""


def microphones():
    """A text in which the name of every microphone now present appears between tabs."""


def record(name, channels, rate):
    """Start recording: an object with stdout (raw 16-bit little-endian sound), kill() and wait(). Raises RuntimeError,
    in words for the user, if the microphone cannot be used."""


def follow(on_change):
    """Block for good, calling on_change() whenever the default microphone may have changed or one was unplugged."""


def play(rate):
    """Start playing: an object with stdin (raw 16-bit little-endian mono sound), kill() and wait()."""


PACKS = False                               # whether packed() works here


def packed(pcm):
    """24000 samples a second of 16-bit mono sound as a small AAC file (ADTS), for the iPhone app. Only the voice worker calls it."""


def speech_packages():
    """The uv pip commands that set up the speech libraries, in order: [([words after "uv pip"], text to show for
    the step, or None)], with "{python}" where the venv's Python goes."""


def worker_env(python):
    """Extra environment variables for the speech workers. python: the venv's Python."""


def stt_models():
    """[(model, device, compute type)], the best first; the next is tried if one fails to load."""


def stt_load(name, device, kind):
    """Load one of stt_models(): a function that takes sound (32-bit floats, 16000 a second, mono) and returns
    [(text, how likely it is no speech at all, 0 to 1, how sure of the words: their mean log probability), ...]. Only the recognition worker calls it."""


def tts_providers():
    """ONNX Runtime providers for the voice, the best first."""
