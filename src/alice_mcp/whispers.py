"""Whispers, which stock Alice answers in a whisper: told from a voice, and spoken.

Plain Python, for the satellite needs no other package. For a second of sound the first takes
some 10 ms of one core and the second some 100 ms.
"""

from __future__ import annotations

import math
import random
from array import array
from collections import deque
from collections.abc import Iterable, Iterator
from itertools import chain
from operator import mul

FRAME = 160  # 40 ms at 4 kHz.
PITCHES = range(10, 57)  # From 400 down to 70 times a second.
VOICE = 0.55  # So well a sound repeats itself at such a pitch if somebody uses their voice.
GAIN = 1.0  # Then it is some 8 dB softer than her voice.


def whispered(pcm: bytes) -> bool:
    """Whether a phrase at 16 kHz was whispered: there is no voice even in its loud moments. In
    doubt it was not, as beside a humming fan."""
    samples, slow, sound = array("h", pcm), 0.0, []
    for at in range(0, len(samples) - 3, 4):
        now = sum(samples[at:at + 4]) / 4
        slow += (now - slow) * 0.4  # What is below 300 Hz may be the hum of the mains.
        sound.append(now - slow)
    moments = sorted((_alike(sound, at, 0), at) for at in range(
        0, len(sound) - FRAME - PITCHES[-1], FRAME // 2))
    voiced = sorted(max(
        _alike(sound, at, pitch) / math.sqrt(power * _alike(sound, at + pitch, 0) + 1)
        for pitch in PITCHES) for power, at in moments[len(moments) * 2 // 3:] if power)
    return bool(voiced) and voiced[len(voiced) * 4 // 5] < VOICE


def softly(pieces: Iterable[bytes], rate: int) -> Iterator[bytes]:
    """These words in a whisper: what the mouth does to the sound stays (linear prediction), but
    it is done to noise instead of a voice."""
    step, order, noise = rate // 100, rate // 1000, random.Random(1).gauss
    window = [math.sin(math.pi * (at + 0.5) / step / 3) ** 2 for at in range(step * 3)]
    sound, before, said = [0.0] * step, 0.0, deque([0.0] * order, order)
    for piece in chain(pieces, [bytes(step * 4)]):  # So the end of the last word comes, too.
        for each in array("h", piece):
            sound.append(each - 0.97 * before)  # A whisper has little of the low sounds.
            before = each
        out = array("h")
        while len(sound) >= step * 3:
            shape, power = _mouth(list(map(mul, sound, window)), order)
            loud = GAIN * math.sqrt(power / step)
            for _ in range(step):
                now = noise(0.0, loud) - sum(map(mul, shape, said))
                said.appendleft(now)
                out.append(int(max(-32768, min(32767, now))))
            del sound[:step]
        if out:
            yield out.tobytes()


def _alike(sound: list[float], at: int, later: int) -> float:
    """How much of a moment comes again so much later; with 0 its power."""
    return math.fsum(map(mul, sound[at:at + FRAME], sound[at + later:at + later + FRAME]))


def _mouth(sound: list[float], order: int) -> tuple[list[float], float]:
    """Levinson and Durbin: how each sample follows from those before it, and what is new in it."""
    alike = [sum(map(mul, sound, sound[lag:])) for lag in range(order + 1)]
    shape: list[float] = []
    power = alike[0] * 1.0001 + 1
    for lag in range(1, order + 1):
        new = -(alike[lag] + sum(map(mul, shape, reversed(alike[1:lag])))) / power
        shape = [*(old + new * mirrored for old, mirrored in zip(
            shape, reversed(shape), strict=True)), new]
        power *= 1 - new * new
    return shape, power
