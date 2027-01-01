"""The light modes of a station's ring: lava lamp, candle and night light, as stock Alice has them,
and a string of lights.

«Включи лава-лампу», «сделай свечу темнее», «режим ночник на час» (docs/SMART_HOME.md). What the
ring shows is drawn here once, for minutes, and the station's own programs go from one of these
frames to the next by themselves: voice_lights.c on a Mini 3 and a Mini 3 Pro, the music's
voice_player.c on a Mini 1. Every other light is shown over it. «Погаси экран» is known here, too.
"""

from __future__ import annotations

import math
import random
import re
import threading
from collections.abc import Callable
from datetime import datetime
from functools import partial
from typing import NamedTuple

from alice_mcp import moments, router, signs

LAVA, CANDLE, NIGHT, STRING, SCREEN = "lava", "candle", "night", "string", "screen"
# How bright the brightest lamp gets, each step a fifth more to the eye, and which step a mode has
# at first and at least: what moves needs enough levels to do so softly.
BRIGHT = (0.02, 0.035, 0.06, 0.1, 0.18, 0.32, 0.56, 1.0)
USUAL = {LAVA: 6, CANDLE: 6, NIGHT: 2, STRING: 6}
LEAST = {LAVA: 3, CANDLE: 3, NIGHT: 0, STRING: 3}
# Milliseconds from one frame to the next, and how many there are before it begins anew.
FRAMES = {LAVA: (500, 1200), CANDLE: (80, 1500), NIGHT: (1000, 1), STRING: (100, 1200)}
GREEN = 0.77  # The green lamps of a Mini 1 are stronger: so much of them looks like all elsewhere.
Colour = tuple[float, float]  # Hue in degrees and chroma, both of OKLCH.
Light = tuple[float, float, float]  # Red, green and blue, 1 at most.
COLOURS: dict[str, Colour] = {
    "красный": (27, 0.23), "коралловый": (35, 0.17), "оранжевый": (52, 0.18), "желтый": (95, 0.17),
    "салатовый": (125, 0.2), "зеленый": (145, 0.21), "изумрудный": (160, 0.16),
    "бирюзовый": (190, 0.13), "голубой": (225, 0.13), "синий": (255, 0.19), "лунный": (230, 0.04),
    "сиреневый": (305, 0.14), "фиолетовый": (295, 0.2), "пурпурный": (325, 0.22),
    "розовый": (355, 0.16), "малиновый": (10, 0.21), "лиловый": (315, 0.17), "белый": (100, 0),
    "теплый": (75, 0.08), "холодный": (250, 0.04), "дневной": (230, 0.01), "мягкий": (85, 0.04)}

LASTS = re.compile(r"\b(?:на|(через)) (?:\w+ ){0,4}?(?:час|минут|полчас)")
_FILLERS = set("пожалуйста мне нам снова опять чуть чуточку немного немножко слегка еще".split())
_HERE = re.compile(r"\b(?:(?:на|в|у) )?(?:(?:этой|своей|твоей|самой) )?(?:колонк[еи]|станции)\b"
                   r"|\bна (?:колонку|станцию)\b")
_DYE = re.compile(rf"{router._COLOUR.pattern}(?: цвет(?:а|ом|у)?\b)?")
_BRIGHTER = re.compile(r"\b(?:по)?(?:(ярче|светлее)|темнее|тусклее)\b")
_ON = r"(?:включи(?:ть)?|включай|вруби|зажги|зажечь|запусти|активируй)"
_OFF = r"(?:выключи(?:ть)?|отключи(?:ть)?|погаси(?:ть)?|потуши(?:ть)?|гаси|туши|убери|выруби)"
_MAKE = r"(?:поставь|сделай|установи|выбери|поменяй|измени|смени|перейди|переключи(?:сь)?)"
# «Ночник» and «свечи» alone may well be lamps of the home. A lava lamp the recognizer does not
# know: it writes «лавала», «лама лампу» or «lava lamp».
_NAMED = re.compile(
    rf"(?:(?:(?P<on>{_ON})|(?P<off>{_OFF}|задуй|останови)|{_MAKE}) )?"
    r"(?P<mode>(?:в |на )?(?:режим[еа]?|цвет) )?"
    r"(?:(?P<lava>(?:ла[вмб][ауы]|lava) ?(?:ла(?:мп[ауые]|пу)?|lampa?)|лавов\w\w ламп[ауые])"
    r"|(?P<candle>(?P<one>свеч[ау]|свечк[ау])|свечи|свечой|свечки)"
    r"|(?P<night>ночник(?:а|ом|у)?)"
    r"|(?P<string>(?:(?:новогод|празднич|елоч)\w+ )?(?P<some>гирлянд(?:а|у|ы|ой))"
    r"|(?:новогод|празднич|елоч)\w+ (?:подсветк[ауи]|огоньки|огни)))(?P<to> на)?")
_ANY = re.compile(r"(?:погаси(?:ть)?|потуши(?:ть)?|гаси|туши) (?:колонку|станцию)")
_THERE = re.compile(rf"{_OFF} (?:подсветку|свет)")
_SCREEN = re.compile(rf"(?:(?P<off>{_OFF})|{_ON}|покажи|верни) (?:экран|дисплей|часы"
                     r"|(?:часы|время) на (?:экране|дисплее))")


class Wish(NamedTuple):
    """`signs.ON` or `signs.OFF`, and which mode, `SCREEN`, or "" for whatever is on."""

    do: str
    what: str
    colour: Colour | None = None
    brighter: int = 0  # Steps, or darker if less than 0.
    seconds: int = 0  # So long, 0 for good.


def asked(said: str) -> Wish | None:
    """What these words want of the ring or the display, None if they are about something else. All
    of them must have a meaning: small letters, and «е» for «ё»."""
    lasts = LASTS.search(said)
    seconds, said = (moments.duration(said) if lasts else moments.until(
        said, datetime.now())) or (0, said)
    said, here = _HERE.subn(" ", " ".join(each for each in said.split() if each not in _FILLERS))
    dye, step = _DYE.search(said), _BRIGHTER.search(said)
    colour = COLOURS[router.COLOURS[dye[1]]] if dye else None
    brighter = 0 if step is None else 1 if step[1] else -1
    said = " ".join(_BRIGHTER.sub(" ", _DYE.sub(" ", said, count=1), count=1).split())
    plain = not (dye or step or seconds)
    if plain and (_ANY.fullmatch(said) or here and _THERE.fullmatch(said)):
        return Wish(signs.OFF, "")
    if plain and (screen := _SCREEN.fullmatch(said)):
        return Wish(signs.OFF if screen["off"] else signs.ON, SCREEN)
    found = _NAMED.fullmatch(said)
    if found is None or found["to"] and not dye or not (
            found["mode"] or here or found["lava"] or found["one"] or found["string"]):
        return None
    what = next(mode for mode in (LAVA, CANDLE, NIGHT, STRING) if found[mode])
    late = lasts is not None and lasts[1] is not None  # «Выключи лава-лампу через час».
    if found["off"]:
        return Wish(signs.OFF, what, seconds=seconds) if plain or (
            late and not dye and not step) else None
    if late:
        return None
    if not (found["on"] or found["mode"] or here or dye or step):
        return None  # «Поставь свечу», or the name alone.
    return Wish(signs.ON, what, colour, brighter, seconds)


def _light(colour: Colour, shade: float = 0) -> Light:
    """A colour of OKLCH, where equal steps look equal, as light as it looks cleanest: yellow and
    green more so than blue, and with less `shade`, from -1 to 1. What no lamp can show loses some
    of its chroma, but none is ever quite dark: a pure one looks hard."""
    clean = math.cos(math.radians(colour[0] - 115))
    light = 0.69 + 0.1 * clean + (0.05 - 0.03 * clean) * shade
    hue, chroma = math.radians(colour[0]), colour[1]
    a, b = chroma * math.cos(hue), chroma * math.sin(hue)
    long = (light + 0.3963377774 * a + 0.2158037573 * b) ** 3
    middle = (light - 0.1055613458 * a - 0.0638541728 * b) ** 3
    short = (light - 0.0894841775 * a - 1.2914855480 * b) ** 3
    red = 4.0767416621 * long - 3.3077115913 * middle + 0.2309699292 * short
    green = -1.2684380046 * long + 2.6097574011 * middle - 0.3413193965 * short
    blue = -0.0041960863 * long - 0.7034186147 * middle + 1.7076147010 * short
    least = 0.03 * max(red, green, blue)
    return min(max(red, least), 1), min(max(green, least), 1), min(max(blue, least), 1)


def _wave(chance: random.Random, slowest: float, fastest: float,
          parts: int) -> Callable[[float], float]:
    """Something between -1 and 1 that wanders, from 0 to 1 and over again without a seam: so many
    turns has its slowest part in that time, and so many its fastest."""
    turns = [(2 * math.pi * round(slowest * (fastest / slowest) ** (at / max(parts - 1, 1))
                                  * chance.uniform(0.9, 1.1)), chance.uniform(0, 2 * math.pi),
              0.7 ** at) for at in range(parts)]
    whole = sum(share for *_, share in turns) * 0.7
    return lambda at: math.tanh(
        sum(share * math.sin(turn * at + begin) for turn, begin, share in turns) / whole)


def lava(leds: int, colour: Colour | None, chance: random.Random) -> list[list[Light]]:
    """Clouds that flow through and into each other, close relatives in hue: so nothing between two
    of them is grey. All of them wander from coral and gold to teal and blue and back, over the
    greens in between quickly, and never to purple, which is Alice's."""
    count = FRAMES[LAVA][1]
    clouds = [(waves, round(way * chance.uniform(0.85, 1.15)), chance.uniform(0, 2 * math.pi),
               share, _wave(chance, 3, 14, 3))
              for waves, way, share in ((1, 12, 0.6), (2, -29, 0.5), (3, 43, 0.25))
              if waves < 3 or leds > 6]
    swells, wanders = _wave(chance, 9, 25, 3), _wave(chance, 2, 5, 2)
    middle, wide, near, chroma = (142, 84, 34, 0.18) if colour is None else (
        colour[0], 5, 14, colour[1])
    frames = []
    for at in (number / count for number in range(count)):
        there, frame = middle + wide * math.tanh(2.5 * wanders(at)), []
        for led in range(leds):
            place = 2 * math.pi * led / leds
            cloud = sum(share * math.cos(waves * place + 2 * math.pi * way * at + begin
                                         + 1.5 * sways(at))
                        for waves, way, begin, share, sways in clouds)
            depth = math.cos(place - 2 * math.pi * 7 * at + clouds[1][2] + 2 * swells(at))
            frame.append(_light((there + near * math.tanh(1.6 * cloud), chroma), depth))
        frames.append(frame)
    return frames


def candle(leds: int, colour: Colour | None, chance: random.Random) -> list[list[Light]]:
    """A flame that leans to one side and to another. It wavers and flutters all the time, in a
    draught more, which runs across the ring, and is redder where it is darker."""
    each, count = FRAMES[CANDLE]
    seconds = each * count / 1000
    leans, draught = _wave(chance, 3, 12, 3), _wave(chance, 6, 20, 3)
    wavers = _wave(chance, 0.35 * seconds, 1.3 * seconds, 4)
    flutters = _wave(chance, 2 * seconds, 4.2 * seconds, 4)
    (hue, chroma), warmer = (colour, 8) if colour else ((54, 0.17), 16)
    frames = []
    for at in (number / count for number in range(count)):
        side, lively = 2.2 * math.pi * leans(at), 0.6 + 0.4 * draught(at)
        frame = []
        for led in range(leds):
            place = 2 * math.pi * led / leds
            near = (1 + math.cos(place - side)) / 2
            then = at + 0.07 * math.cos(place - side) / seconds
            flicker = lively * (0.6 * wavers(then) + 0.4 * flutters(then))
            bright = (0.51 + 0.2 * near) * (1 + 0.4 * flicker)
            red, green, blue = _light((hue + warmer * near + 6 * flicker, chroma))
            most = max(red, green, blue)
            frame.append((bright * red / most, bright * green / most, bright * blue / most))
        frames.append(frame)
    return frames


def night(leds: int, colour: Colour | None, chance: random.Random) -> list[list[Light]]:
    """As cold a white as Alice's, the same everywhere."""
    red, green, blue = _light(colour or (250, 0.016))
    most = max(red, green, blue)
    return [[(red / most, green / most, blue / most)] * leds]


def string(leds: int, colour: Colour | None, chance: random.Random) -> list[list[Light]]:
    """Red, gold, green and blue lamps between dark ones. Each glows up and fades in a time of its
    own, and then has the next colour."""
    dyes = [colour] if colour else [COLOURS[each] for each in ("красный", "желтый", "зеленый",
                                                               "синий")]
    each, count = FRAMES[STRING]
    lamps = []
    for led in range(leds):
        turns = len(dyes) * max(1, round(each * count / 1000 / len(dyes) / chance.uniform(4, 6.5)))
        lamps.append((turns, chance.random(), led))
    frames = []
    for at in (number / count for number in range(count)):
        frame = []
        for turns, begin, led in lamps:
            there = turns * at + begin
            red, green, blue = _light(dyes[(int(there) + led) % len(dyes)])
            bright = (0.06 + 0.94 * math.sin(math.pi * (there % 1)) ** 2) / max(red, green, blue)
            frame.append((bright * red, bright * green, bright * blue))
        frames.append(frame)
    return frames


DRAWS = {LAVA: lava, CANDLE: candle, NIGHT: night, STRING: string}


def drawn(mode: str, colour: Colour | None, step: int, leds: int, green: float,
          seed: int) -> tuple[int, list[bytes]]:
    """What the station's program takes: the milliseconds from one frame to the next, and the
    frames, blue, green and red of each lamp. None of these is ever 0: beside a dim light one that
    changed between that and 1 would be seen."""
    bright = 255 * BRIGHT[step]
    return FRAMES[mode][0], [bytes(
        max(round(bright * level), 1) for red, middle, blue in frame
        for level in (blue, green * middle, red))
        for frame in DRAWS[mode](leds, colour, random.Random(seed))]


class Modes:
    """What the ring of one station shows while nothing else does. `shine` takes what `drawn`
    gives, or nothing for darkness. If the station has a display `blank` makes that dark, too."""

    def __init__(self, shine: Callable[..., None], blank: Callable[[bool], None] | None,
                 leds: int, green: float = 1) -> None:
        self.shine, self.blank, self.leds, self.green = shine, blank, leds, green
        self.lock = threading.RLock()
        self.on = ""  # Which mode, if one is,
        self.colour: Colour | None = None
        self.step = self.seed = 0
        self.ends: threading.Timer | None = None  # and until when.
        self.dark = False  # The display.

    def wish(self, said: str, lamps: bool = True) -> Callable[[], str] | None:
        """What to do about these words: it gives what she says then, or which sound tells as much
        (signs.py). None if they are not meant for this or, as long as there may be `lamps`, for
        one of these: most can look like a candle."""
        if (wish := asked(said)) is None:
            return None
        if wish.what == SCREEN:
            return partial(self.show, wish.do == signs.ON) if self.blank is not None and (
                self.dark or wish.do == signs.OFF) else None
        if wish.do == signs.ON:
            if lamps and wish.what in {CANDLE, STRING} - {self.on} and not _HERE.search(said):
                return None
            return partial(self.turn, wish)
        if not self.on or wish.what not in {"", self.on}:
            return None
        return partial(self.go_out, wish.seconds) if wish.seconds else self.end

    def go_out(self, seconds: int) -> str:
        with self.lock:
            self._until(seconds)
        return f"Выключу через {moments.length(seconds)}."

    def turn(self, wish: Wish) -> str:
        """That mode is on. If it was already, what the wish says nothing about stays as it is."""
        with self.lock:
            stays = self.on == wish.what and any(wish[2:])
            step = (self.step if stays else USUAL[wish.what]) + wish.brighter
            if not LEAST[wish.what] <= step < len(BRIGHT):
                return "Ярче уже некуда." if wish.brighter > 0 else "Темнее уже некуда."
            colour = wish.colour or (self.colour if stays else None)
            seed = self.seed if stays else random.randrange(1 << 32)
            self.shine(*drawn(wish.what, colour, step, self.leds, self.green, seed))
            self.on, self.colour, self.step, self.seed = wish.what, colour, step, seed
            if wish.seconds or not stays:
                self._until(wish.seconds)
        return f"Включаю на {moments.length(wish.seconds)}." if wish.seconds else signs.ON

    def end(self, late: threading.Timer | None = None) -> str:
        """It goes out. If that is because of the time, there may be another one by now."""
        with self.lock:
            if late is None or late is self.ends:
                self._until(0)
                self.on = ""
                self.shine()
        return signs.OFF

    def show(self, on: bool) -> str:
        """The time on the display, or nothing."""
        assert self.blank is not None
        self.dark = not on
        self.blank(self.dark)
        return signs.ON if on else signs.OFF

    def _until(self, seconds: int) -> None:
        if self.ends is not None:
            self.ends.cancel()
        self.ends = timer = threading.Timer(
            seconds, lambda: self.end(timer)) if seconds else None
        if timer is not None:
            timer.daemon = True
            timer.start()
