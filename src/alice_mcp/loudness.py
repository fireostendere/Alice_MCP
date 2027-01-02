"""How loud «Вега» answers and rings: as stock Alice would on the same station (docs/SMART_HOME.md).

Before Alice speaks she compares how loud the room is with how loud she would be, and answers two
or three levels louder or softer than the station is set. An alarm begins at level 1 and rises. Both
change the mixer only while she sounds, without a click or a number. All numbers here are the
stations' own settings (`quasar.cfg`: smart_volume, alarmd and volume_capability).
"""

from __future__ import annotations

import math
from array import array
from bisect import bisect_left
from collections import deque
from collections.abc import Sequence

from alice_mcp.station_commands import KEYED, MINI1

PRO = "station-mini3-pro"
_DECIBELS = 31.8, 35.6, 41.3, 46.5, 51.9, 55.9, 61.4, 65.0, 69.0, 72.6, 74.4  # Levels 0-10.
# The mixer's value at every half level. That of a Mini 1 has 32 steps of 1.87 dB.
SCALE = {**KEYED, MINI1: (0, *(
    round(32 - (_DECIBELS[10] - (_DECIBELS[half // 2] + _DECIBELS[(half + 1) // 2]) / 2) / 1.87)
    for half in range(1, 21)))}
# For the levels 1 to 10: up to so many decibels in the room she answers at the first of these,
# else at the second; 0 leaves it as it is.
SMART = {
    MINI1: ((31.65, 0, 3), (37.65, 0, 4), (42.15, 0, 5), (47.65, 0, 6), (51.15, 0, 7),
            (55.65, 0, 8), (51.15, 5, 0), (55.65, 6, 0), (59.65, 7, 0), (60.65, 7, 0)),
    "station-mini3": ((32.15, 0, 3), (37.15, 0, 4), (42.65, 0, 5), (48.15, 0, 6), (53.65, 0, 7),
                      (48.15, 4, 0), (53.65, 5, 0), (59.15, 6, 0), (64.65, 7, 0), (68.65, 8, 0)),
    # Its settings name only the pairs. The limits are as on the other Mini 3: how loud it is at
    # the level between the two.
    PRO: ((30.24, 1, 3), (35.78, 2, 4), (41.44, 3, 5), (47.02, 4, 6), (52.45, 5, 7),
          (57.73, 6, 8), (52.45, 5, 7), (57.73, 6, 8), (62.89, 7, 9), (67.82, 8, 10)),
}
# From full scale of the microphone to decibels in the room.
MICROPHONE = {MINI1: 116.0, "station-mini3": 124.3, PRO: 122.9}
# How much softer than a Mini 3 each hears one and the same voice, in decibels. The numbers above
# are for the noise of a room. These are from stations that spoke and listened to each other both
# ways, and good to some five decibels: a station in another room is farther off than that.
CALLED = {MINI1: -4.0, "station-mini3": 0.0, PRO: 10.0}
WINDOW, QUIETEST = 256, 0.15
# In a silent room a microphone hears its own noise: -83, -89 and -84 on that scale. Something
# sounds there if 0.1 s of it is louder than SILENCE, or 5 dB over the quietest of the last seconds.
SILENCE, RISE = -76.0, 3.2
CLEAR = 10 ** -2.5  # The loudest 0.1 s of somebody who speaks into a microphone.
BY_HAND_S = 300.0  # Whoever has just set the volume gets that one.
FIRST, LAST, RISE_S = 1, 7, 10  # An alarm: half a level more every ten seconds.


def _power(pcm: bytes | bytearray) -> list[int]:
    samples = array("h", bytes(pcm))
    return [sum(each * each for each in samples[at:at + WINDOW])
            for at in range(0, len(samples), WINDOW)]


def _quietest(power: Sequence[float]) -> float:
    return sorted(power)[int(len(power) * QUIETEST)]


def _quiet(pcm: bytes | bytearray) -> float:
    return _quietest(_power(pcm)) / WINDOW / 2**30


def noise(model: str, pcm: bytes) -> float:
    """How loud the room is by itself: the quietest moments between the words, in decibels."""
    return MICROPHONE[model] + 10 * math.log10(max(_quiet(pcm), 1 / WINDOW / 2**30))


def still(pcm: bytes | bytearray) -> bytes:
    """The one moment of it that tells as much about the room."""
    windows = sorted((bytes(pcm[at:at + 2 * WINDOW]) for at in range(0, len(pcm), 2 * WINDOW)),
                     key=_quiet)
    return windows[int(len(windows) * QUIETEST)] if windows else b""


def hum(pcm: bytes | bytearray) -> float:
    """Up to there it is only the room that sounded so lately: see `loudest`."""
    return _quiet(pcm) * RISE


def faint(model: str) -> float:
    """Up to there it may be the noise of a microphone, or come from another room."""
    return 10 ** ((SILENCE - CALLED[model]) / 10)


def silence(model: str, pcm: bytes | bytearray) -> float:
    """Up to there a microphone that heard this lately hears nothing."""
    return min(faint(model), hum(pcm))


def loudest(pcm: bytes | bytearray) -> float:
    """The power of the loudest 0.1 s in it, 1 being full scale."""
    power = _power(pcm)
    return max(sum(power[at:at + 6]) for at in range(max(1, len(power) - 5))) / 6 / WINDOW / 2**30


def clear(pcm: bytes) -> bytes:
    """The same without its first 0.1 s, as loud as somebody beside a microphone, and with 0.2 s of
    silence before and after it."""
    samples, still = array("h", pcm[3200:]), bytes(6400)
    gain = max(1.0, min((CLEAR / max(loudest(samples.tobytes()), 1e-9)) ** 0.5,
                        30000 / (max(map(abs, samples), default=1) or 1)))
    return still + array("h", (round(each * gain) for each in samples)).tobytes() + still


class Apart:
    """Notices a word of its own in what a microphone hears: a short sound with silence before it
    and after it. Or a phrase, which may have such silences in it: then it is told again with each
    part that follows. Of what was heard `before`, her own voice, only the silence counts."""

    BEFORE, AFTER = 25, 19  # So many windows of 16 ms are these silences at least,
    LEAST, MOST = 14, 94  # and so many such a word itself,
    PHRASE, WITHIN = 280, 50  # or such a phrase at most, and a silence in it.

    def __init__(self, before: bytes = b"") -> None:
        self.power: deque[float] = deque(maxlen=375)  # Of the last six seconds.
        self.rest = b""
        self.silent = self.since = 0  # For how long now, and since when it is no longer.
        self.whole = 0  # Since when there is a phrase.
        # Whether something has lasted as long as a word so far, and whether before this began.
        self.word = self.others = False
        self.after = False  # Whether there was silence before that.
        self.old = 0  # So many of these are from before.
        self.heard(before)
        self.since, self.whole, self.old, self.word = 0, 0, len(self.power), False

    def heard(self, pcm: bytes, phrase: bool = False) -> int:
        """How many bytes ago such a sound began, if it is known just now, else 0."""
        self.rest += pcm
        whole = len(self.rest) // (2 * WINDOW) * 2 * WINDOW
        began = 0
        for power in _power(self.rest[:whole]):
            self.old -= bool(self.old and len(self.power) == self.power.maxlen)
            self.power.append(power)
            quiet = _quietest(self.power)
            if self.old:  # A Mini 3 Pro hears its own noise 10 dB softer while she speaks.
                now = _quietest(list(self.power)[self.old:])
                quiet = max(quiet, min(now, max(20 * quiet, WINDOW)))
            loud = sum(list(self.power)[-6:]) / 6 > RISE * quiet
            self.since += bool(self.since or loud)
            self.whole += bool(self.whole)
            if loud:
                if self.since == 1:
                    # The first one after her own voice is heard without that silence: some reply at
                    # once, and then the noise of a Mini 3 Pro rises by 7 dB for a second.
                    self.after = (self.silent >= self.BEFORE or self.whole > 0
                                  or self.old > 0 and not self.word)
                    if not self.whole:
                        self.others = self.word
                self.silent = 0
                continue
            self.silent += 1
            if self.silent > self.WITHIN:
                self.whole = 0
            if self.since and self.silent == self.AFTER:
                if self.after:
                    lasts = phrase and self.whole or self.since
                    fits = lasts - self.AFTER <= (self.PHRASE if phrase else self.MOST)
                    self.whole = lasts if phrase and fits else 0
                    if fits and self.since - self.AFTER >= self.LEAST:
                        began = lasts * 2 * WINDOW
                self.word |= self.since - self.AFTER >= self.LEAST
                self.since = 0
        self.rest = self.rest[whole:]
        return began and began + len(self.rest)


def called(model: str, peak: int) -> float:
    """How loud a station was called whose microphone has heard this: to be compared with others."""
    return CALLED[model] + 20 * math.log10(max(peak, 1) / 32768)


def level(model: str, value: int) -> int:
    """The whole level at this value of the mixer: 3.5 counts as 4, as Alice has it."""
    return (bisect_left(SCALE[model], value) + 1) // 2


def answer(room: bytes, model: str, value: int) -> int:
    """The mixer's value for an answer on a station where it is `value` now. Without the sound of
    the room it is only what Alice does in any case: even muted she answers at level 1, and a
    Mini 3 Pro knows no half levels."""
    now = level(model, value)
    if not now:
        return SCALE[model][2]
    limit, quiet, loud = SMART[model][now - 1]
    if room:
        wanted = quiet if noise(model, room) <= limit else loud
    else:
        wanted = now if model == PRO else 0
    return SCALE[model][wanted * 2] if wanted else value


def least(model: str, value: int) -> int:
    """A timer or a reminder, however quiet the station is."""
    return max(value, SCALE[model][LAST * 2])


def rising(seconds: float, most: int, model: str, value: int) -> int:
    """An alarm that has rung for so long, however loud the station is."""
    return SCALE[model][min(FIRST * 2 + round(seconds / RISE_S), most * 2)]


def below(seconds: float, model: str, value: int) -> float:
    """The same for what goes on without an end: so many decibels softer than this value of the
    mixer, to which it rises."""
    top = bisect_left(SCALE[model], value)
    return _decibels(top) - _decibels(min(FIRST * 2 + seconds / RISE_S, top))


def _decibels(half: float) -> float:
    whole = min(int(half / 2), 9)
    return _DECIBELS[whole] + (_DECIBELS[whole + 1] - _DECIBELS[whole]) * (half / 2 - whole)


def decibels(model: str, value: int) -> float:
    """How loud her voice is at this value of the mixer."""
    return _decibels(bisect_left(SCALE[model], value))


def softer(pcm: bytes, decibels: float) -> bytes:
    much = 10 ** (-decibels / 20)
    return array("h", (round(each * much) for each in array("h", pcm))).tobytes()
