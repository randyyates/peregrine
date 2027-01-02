"""Whose voice it is, all on this machine: sound -> a voiceprint, and how much that is like the user's. Used by the speech worker, whose
Python has numpy and onnxruntime; the app's side of it is in whose.py.

The model is WeSpeaker's ResNet34-LM, trained on VoxCeleb. It wants what Kaldi calls fbank features, made here with numpy."""
import json, os, sys, time
import numpy as np
import paths                            # beside this file

RATE = 16000
FRAME, STEP, FFT, MELS = 400, 160, 512, 80              # 25 ms every 10 ms
ENDS = 500                                              # frames looked at, from the end: more take longer and tell little more
SAME, ENOUGH = 0.45, 4                                 # how alike the sentences of one person are, and how many make a profile
LEAST = 20                                              # frames that a voice can be told by: a fifth of a second
SHORT = -1.0                                            # the likeness of what is too short to have a voice
LOUD = 30                                               # dB below the loudest: quieter frames are pauses and hold no voice


def _filters():
    """Kaldi's mel filters, from 20 Hz to 8 kHz."""
    mel = lambda hz: 1127 * np.log(1 + hz / 700)
    edges = np.linspace(mel(20), mel(RATE / 2), MELS + 2)
    at = mel(np.arange(FFT // 2 + 1) * RATE / FFT)
    up = (at - edges[:-2, None]) / (edges[1:-1, None] - edges[:-2, None])
    down = (edges[2:, None] - at) / (edges[2:, None] - edges[1:-1, None])
    return np.maximum(0, np.minimum(up, down)).astype(np.float32)


FILTERS, SHAPE = _filters(), np.hamming(FRAME).astype(np.float32)


def features(sound):
    """The frames of a sound (16 kHz, -1 to 1) that hold speech, or None if there is less than a fifth of a second of it."""
    if len(sound) < FRAME:
        return None
    x = np.lib.stride_tricks.sliding_window_view(sound.astype(np.float32) * 32768, FRAME)[::STEP]
    x = x - x.mean(1, keepdims=True)
    level = 10 * np.log10((x ** 2).mean(1) + 1)
    x = np.concatenate([x[:, :1] * 0.03, x[:, 1:] - 0.97 * x[:, :-1]], 1) * SHAPE
    power = np.abs(np.fft.rfft(x, FFT)).astype(np.float32) ** 2
    mels = np.einsum("tf,mf->tm", power, FILTERS)       # not @, whose many threads wait for one another on a busy computer
    mels = np.log(np.maximum(mels, np.finfo(np.float32).eps))
    mels = mels[level > level.max() - LOUD][-ENDS:]
    return mels - mels.mean(0) if len(mels) >= LEAST else None


class Model:
    def __init__(self, path):
        import onnxruntime
        how = onnxruntime.SessionOptions()
        how.intra_op_num_threads, how.inter_op_num_threads = 4, 1
        how.add_session_config_entry("session.intra_op.allow_spinning", "0")    # no CPU between two sentences
        self.model = onnxruntime.InferenceSession(path, how, providers=["CPUExecutionProvider"])

    def print(self, sound):
        """The voiceprint of a sound, a vector of length 1, or None if it is too short."""
        frames = features(sound)
        if frames is None:
            return None
        v = self.model.run(None, {"feats": frames[None]})[0][0]
        return v / np.linalg.norm(v)


class Judge:
    """How much what the microphone hears is like the user's voice, and the making of their profile. A failure means that nothing is
    known about the voice: the speech counts then, as without all this."""
    def __init__(self, model=None, profile=None):
        self.path, self.file = model or os.path.join(paths.VOICES, paths.SPEAKER), profile or paths.PROFILE
        self.model = self.user = self.last = self.kept = None       # kept: the voiceprints of the sentences read aloud so far

    def load(self):
        """The model if there is one, and the user's profile."""
        self.user = None
        try:
            if not self.model:
                self.model = Model(self.path)
                self.model.print(np.random.default_rng(1).normal(0, 0.1, RATE))     # the first time takes longer
            if os.path.exists(self.file):
                with open(self.file) as f:
                    profile = json.load(f)
                if profile["model"] == os.path.basename(self.path):
                    self.user = np.array(profile["print"], np.float32)
        except Exception as e:
            print(f"voices are not told apart: {e}", file=sys.stderr, flush=True)

    def off(self):
        self.user = None

    def busy(self):
        return self.model is not None and (self.user is not None or self.kept is not None)

    def like(self, sound, *, remember=True):
        """From about 0, somebody else, to 1. SHORT: too little sound to tell. None: nobody to compare with, or it failed."""
        try:
            vector = self.model.print(sound)
            if remember:
                self.last = vector
            user = self.user
            return None if user is None else SHORT if vector is None else round(float(vector @ user), 3)
        except Exception as e:
            print(f"the voice was not compared: {e}", file=sys.stderr, flush=True)

    def enrol(self):
        user = self.user
        self.load()
        self.user, self.last, self.kept = user, None, []

    def keep(self):
        if self.kept is not None and self.last is not None:
            self.kept.append(self.last)

    def leave(self):
        self.kept = None

    def save(self):
        """Make the profile of the sentences kept, without any that is unlike the others. False, and no change, if too few are left."""
        kept, self.kept = self.kept or [], None
        alike = [v for i, v in enumerate(kept) if len(kept) > 1 and v @ _mean(kept[:i] + kept[i + 1:]) >= SAME]
        if len(alike) < ENOUGH:
            return False
        user = _mean(alike)
        new = self.file + ".new"
        if os.path.exists(new):
            os.unlink(new)
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            json.dump({"model": os.path.basename(self.path), "made": time.strftime("%Y-%m-%d %H:%M"), "print": user.tolist()}, f)
        os.replace(new, self.file)
        return True


def _mean(prints):
    v = np.mean(prints, 0)
    return v / np.linalg.norm(v)
