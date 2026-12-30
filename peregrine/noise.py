"""Telling speech from the sounds of a room, before and after speech recognition, which makes words of anything it is given: a cough, a
breath or a footstep comes back as "Thank you.", "Bye." or "Yeah.". Used by the speech worker.

Measured on 2026-12-27 with household sounds and with short answers in eight voices: the detector sees an answer such as "yeah" or "stop" for
290 ms or more and is sure of it (0.86 or more); most noises that wake it last under 150 ms and leave it in doubt."""
import re
from collections import deque
import numpy as np
import actions, names                   # beside this file

TALK = 0.5                                  # how sure the voice detector must be that somebody talks
FRAMES, SURE = 5, 0.75                      # real speech: so many of its frames (32 ms each), and one it is this sure of
FEWER, LESS = 3, 0.6                        # the same, when the voice is compared with the user's as well: that tells more
ABOVE, SILENCE = 3.0, -75.0                 # dB: how far above the room's sound speech begins, and the quietest that a room counts as
ROOM = 150                                  # steps of 100 ms that tell how loud the room is
DOUBT, WILD = -0.7, -1.0                    # how sure recognition was (mean log probability): less, and a stock phrase, or anything short, is made up
SHORT = 1.0                                 # seconds of speech
KNOWN = 0.25                                # a voice this much like the user's: they did say something
# What recognition makes of noise. Said by the user these are heard clearly, and count.
STOCK = re.compile(r"(?:(?:you|thanks?(?: you)?(?: (?:so|very) much)?|(?:good|bye)?bye|yeah|yes|okay|ok|oh|ah|hey|hi|hm+|mm+(?:hm+)?|uh|um|sure|cool|all right|right|"
                   r"wait|i don't know|here we go|oh my god|(?:we'll |i'll )?see you(?: (?:next time|later|soon))?)\b ?)+")


class Room:
    """How loud it is when nobody talks. Follows the room within seconds: a fan that starts, a window that opens."""
    def __init__(self):
        self.levels = deque(maxlen=ROOM)

    def above(self, x):
        """Take in a step of sound. Whether it stands out from the room."""
        level = max(SILENCE, 10 * np.log10(float((x ** 2).mean()) + 1e-12))
        self.levels.append(level)
        return len(self.levels) < 10 or level >= np.percentile(self.levels, 20) + ABOVE


class Evidence:
    """What the voice detector has seen of one piece of speech so far."""
    def __init__(self):
        self.frames, self.sure = 0, 0.0

    def add(self, chances):
        self.frames += int(np.sum(chances > TALK))
        self.sure = max(self.sure, float(np.max(chances)))

    def real(self, compared=False):
        frames, sure = (FEWER, LESS) if compared else (FRAMES, SURE)
        return self.frames >= frames and self.sure >= sure


def invented(text, sure, secs, like=None):
    """Whether recognition made this up. sure: its mean log probability, None if not known. secs: how long somebody talked. like: see speaker.py."""
    said = actions.plain(text)
    if sure is None or secs > SHORT or (like or 0) >= KNOWN or names.fits(actions.STOP, said):
        return False
    return sure < (DOUBT if STOCK.fullmatch(said) else WILD)
