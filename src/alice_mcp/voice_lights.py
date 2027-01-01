"""What «Вега» shows on a Mini 3 and a Mini 3 Pro, as stock Alice does: ring, button, display.

`native/voice_lights.c` waits on the station as the player does (voice_player.py) and draws beside
Quasar. It is given the station's own animations, which are read there and kept nowhere else;
where Alice is purple they are cyan. Only what she draws from an answer of Yandex is made here,
with the times that were measured on her: a temperature, the time of an alarm, her eyes, the
lights that follow her music. The faces with a mouth are our own.
"""

from __future__ import annotations

import base64
import contextlib
import importlib
import io
import math
import queue
import random
import re
import select
import struct
import subprocess
import tarfile
import time
from array import array
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from functools import partial
from itertools import dropwhile, groupby

from alice_mcp import alarms, controls, timers, voice_player
from alice_mcp import device_runtime as rt
from alice_mcp.core import Controller, SafetyError, Station, _ssh

LIGHTS_SHA256 = "d080df65600bd3edc317751fb2ce2d5b254e6f99983874135413c7f813fbade4"
PATTERNS = "/system/vendor/quasar/ledpatterns"
CACHE = "/data/quasar/data/animations_cache"  # What Quasar has once shown from Yandex's server.
RING, BUTTON, CLOCK = range(3)
# How the names of the display's LEDs begin, and then for the ring and the button: a framebuffer,
# the folder of its patterns and how many LEDs it has.
LEDS = "/sys/class/leds/"
MODELS = {"station-mini3": (f"{LEDS}bergamot:white:clock", [("/dev/fb0", "oknix", 6)]),
          "station-mini3-pro": (f"{LEDS}pickle:white:clock",
                                [("/dev/fb1", "ring", 16), ("/dev/fb0", "oknix", 6)])}
NODES = [f"{letter}{digit}" for digit in range(4) for letter in "ABCDEFG"] + [
    "DEGREE", "DH", "DL", "DM"]
# What she does, the most important first, with what the display shows meanwhile.
LISTENS, SPEAKS, THINKS, RINGS = "alice_listening", "alice_speaking", "alice_thinking", "timer"
DOOR = "door"  # Somebody rings there: stock Alice has no light for that.
OUT = "alice_listening_out"  # Nobody has said anything.
HERS = "alice"  # What Alice draws by herself meanwhile, but in cyan.
# What becomes of the home's own music (music.py), told once and for so long at most.
SIGNS = {"pause": "player_pause", "resume": "player_continue", "next": "player_next_track",
         "previous": "player_previous_track"}
SIGN_S = 2.5
HIDDEN_MS = 4000  # Alice answers to a press of the button, too, though she has nothing to play.
EFFECTS = {LISTENS: LISTENS, DOOR: "", SPEAKS: SPEAKS, THINKS: THINKS, RINGS: "ringing", OUT: "",
           HERS: "", **{sign: sign for sign in SIGNS.values()}}
# Numbers of animations: those with a meaning for the station's program, the effects and the skies.
VOICE, PASSED, FIRST, SKIES, MUSIC, DRAWING, MODE = 1, 2, 3, 14, 30, 31, 32
# These are as bright at night as by day: what rings, the rest of a timer and the doorbell.
RINGING = {PASSED, *(number for number, effect in enumerate(EFFECTS, FIRST)
                     if effect in {RINGS, DOOR})}
NIGHT = bytes(math.ceil(level / 8) for level in range(256))  # What becomes of all other levels.
LATER = 1 << 24  # Then a scene begins in a moment, unless another one comes.
NEVER = 0xffff
ALIVE_S = 2.0  # As in satellite.py.
STEP = 20  # Milliseconds of a frame.
Animation = tuple[int, list[tuple[int, bytes]]]  # Where it begins anew; milliseconds and levels.
Picture = tuple[str, str]  # What the display shows during an answer, and the sky on the ring.

# From when until when these LEDs of the display get how bright.
Move = tuple[int, int, str, int]
BOTH = "A0 B0 F0 A3 B3 F3"
OPENING: list[Move] = [(20, 80, "G0 G3", 255), (100, 160, BOTH, 255)]
SHY: list[Move] = [
    *OPENING, (931, 931, "F0 G0 B3 G3", 0), (3352, 3352, "F0 G0 B3 G3", 255),
    (4112, 4172, BOTH, 0), (4192, 4252, "G0 G3", 0), (4800, 4800, "", 0)]
WINK: list[Move] = [
    *OPENING, (1263, 1263, "A3 B3 F3", 0), (1670, 1670, "A3 B3 F3", 255),
    (2924, 2984, BOTH, 0), (3037, 3097, "G0 G3", 0), (3600, 3600, "", 0)]
GLANCES: list[Move] = [
    *OPENING,
    *(move for at in range(976, 4877, 780) for move in (
        (at, at, BOTH, 0), (at, at, "G0 G3", 255),
        *([(at + 180, at + 180, "G0 G3", 0)] if at < 4876 else []),
        (at + 180, at + 180, BOTH if at == 4876 else
         "A0 A3 B0 B3" if (at - 976) % 1560 else "A0 A3 F0 F3", 255))),
    (5850, 5910, BOTH, 0), (5936, 5996, "G0 G3", 0), (6536, 6536, "", 0)]
HAPPY: list[Move] = [
    *OPENING, (835, 895, "G0 G3", 0), (3254, 3314, "G0 G3", 255),
    (4094, 4154, BOTH, 0), (4174, 4234, "G0 G3", 0), (4780, 4780, "", 0)]
FACES = {"shy": SHY, "wink": WINK, "glances": GLANCES, "happy": HAPPY}


def _face(*moves: Move) -> list[Move]:
    """One of her own: her eyes open, it does this, and all of it goes."""
    return [*OPENING, *moves, (4112, 4172, " ".join(NODES[:28]).replace("G0", "").replace(
        "G3", ""), 0), (4192, 4252, "G0 G3", 0), (4800, 4800, "", 0)]


def _shuts(ms: int, nodes: str = BOTH) -> list[Move]:
    """These are gone for a moment, and only her lids are there."""
    return [(ms, ms, nodes, 0), (ms, ms, "G0 G3", 255), (ms + 180, ms + 180, nodes, 255),
            (ms + 180, ms + 180, "G0 G3", 0)]


SMILES, FROWNS, WIDE = "E1 D1 D2 C2", "E1 G1 G2 C2", f"{BOTH} C0 D0 E0 C3 D3 E3"
OWN = {
    "smile": _face((600, 700, "D1 D2", 255), (700, 800, "E1 C2", 255), (800, 860, "G0 G3", 0),
                   *_shuts(2300)),
    "laugh": _face((500, 600, SMILES, 255), (600, 660, "G0 G3", 0),
                   *(move for ms in range(800, 3800, 260) for move in (
                       (ms, ms, "G1 G2", 255), (ms + 130, ms + 130, "G1 G2", 0)))),
    "sad": _face((600, 760, FROWNS, 255), (1500, 1700, "E0", 255), (1900, 2100, "E0", 0),
                 (1900, 2100, "D0", 255), (2400, 2700, "D0", 0)),  # A tear.
    "angry": _face((600, 700, "A0 B0 A3 F3", 0), (700, 800, "D1 D2", 255),
                   *(move for ms in range(1400, 3000, 400) for move in (
                       (ms, ms, "D1 D2", 60), (ms + 200, ms + 200, "D1 D2", 255)))),
    "surprised": _face((700, 700, "G0 G3", 0), (700, 700, WIDE, 255),
                       (740, 840, f"{SMILES} G1 G2", 255), *_shuts(2300, WIDE)),
    "asleep": [*OPENING, (700, 1000, BOTH, 0), (1400, 1700, "B0 F0 B3 F3", 120),
               (2000, 2300, "B0 F0 B3 F3", 0), (2700, 3500, "G0 G3", 40),
               (3500, 4300, "G0 G3", 255), (4500, 5300, "G0 G3", 40), (5300, 6100, "G0 G3", 255),
               (6300, 7100, "G0 G3", 0), (7400, 7400, "", 0)]}
WAKES = "wakes"  # The station's own eyes at its start, or these.
# A text comes in from the right, column by column, and leaves to the left.
COLUMNS = ("DEGREE", "B3 C3", "A3 D3 G3", "E3 F3 B2 C2", "A2 D2 G2", "E2 F2", "DH DL", "B1 C1",
           "A1 D1 G1", "E1 F1 B0 C0", "A0 D0 G0", "E0 F0")
BLINKS: list[Move] = [(2910, 3260, "DEGREE", 255), (3270, 3590, "DEGREE", 0),
                      (3600, 3940, "DEGREE", 255), (3970, 4300, "DEGREE", 0)]

# Her voice on the ring of a Mini 3 Pro: how much it grows in each frame after a loud or a soft
# syllable has begun, and how it falls again, always down to the least, before the next one.
LEAST, LOUDEST = 58, 240
LOUD, SOFT = (9, 12, 16, 13, 11, 11, 10), (4, 4, 5, 6, 6, 8, 7, 8, 9, 8, 9, 8)
FALL = (-3, -4, -6, -7, -7, -8, -7, -6, -8, -6, -4, -5, -3, -4, -4)
QUIET, NORMAL = 3000, 10000  # Samples: between them a syllable is soft.

# The light of music on that ring: where its three parts may stand, how long they do and take to get
# there, how much of each the next LED on either side has, and for how long it has one colour.
PLACES = ((0, 5, 11), (2, 6, 12), (4, 10, 14))
STAYS, WANDERS, SHARE, COLOURED = 5000, 3500, (0.05, 0.55), 10000

# Of the doorbell: how much blue, green and red, how often it strikes twice, and when again.
GOLD, STRIKES, SECOND = (0.05, 0.5, 1.0), 1600, 400

# In the hub's words or in Alice's: «Сейчас 4 градуса тепла», «Сегодня в Белграде от +1 до +6».
WEATHER = re.compile(
    r"(?:(?:во?|на) [^\d.:]+? )?"
    r"(?:сейчас|сегодня|завтра|послезавтра|в (?:понедельник|среду|четверг|пятницу|субботу"
    r"|воскресенье)|во вторник|(?:через неделю, )?\d\d? [а-я]+[ая],?)"
    r"(?: ночью| утром| дн[её]м| вечером)?(?: во? [^\d,.]+?)? "
    r"(?:от ([+-]?\d+) до ([+-]?\d+)|([+-]?\d+))\b"
    r"(?:(?<=[+-]\d)|(?<=[+-]\d\d)|(?= градус))(?: градус\w*( мороза)?)?")
# What may stand around that: «Да, завтра …», «Завтра на 5 градусов теплее, чем сегодня: от …».
BESIDE = re.compile(r"^(?:да|нет), | (?:на \d+ градус\w* (?:теплее|холоднее), чем сегодня"
                    r"|почти как сегодня|возможен гололёд|гололёда не ожидается):")
SKY = (("rain", "дожд|лив|морос|гроз"), ("cloudy", "облачн|пасмурн"), ("clear", "ясн"))
PRAISE = re.compile(
    r"(?:(?:какая )?ты (?:очень |такая |просто |самая |у меня |у нас )*)?"
    r"(?:супер|молодец|умница|умничка|красавица)"
    r"|(?:какая )?ты (?:очень |такая |просто |самая |у меня |у нас )*(?:красивая|умная|классная"
    r"|крутая|хорошая|лучшая|милая|прекрасная|замечательная)"
    r"|(?:я )?(?:тебя (?:очень )?люблю|(?:очень )?люблю тебя)")
EYES = re.compile(r"покажи (?:мне )?(?:свои )?глаз\w+|подмигни(?: мне)?")
# How somebody asks for a face, or how they call it behind «покажи», and what she says.
FACE = r"(?:морд[ао][чш]к|рожиц|лицо|личик|гримас|эмоци|смайлик|глазк)\w*"
SHOW = r"(?:покажи|сделай|изобрази|сострой)(?: мне| нам)?(?: сво\w+)?"
WISHES = {
    "smile": ("улыбнись", "улыб|вес[её]л|радост|радуе|счастлив|добр", "Вот так!"),
    "laugh": ("(?:по|за|рас)смейся", "сме[её]ш|смех|смеющ|смешн", "Ха-ха-ха!"),
    "sad": ("по ?грусти|поплачь|заплачь", "груст|печал|плач|обиж", "Мне немного грустно."),
    "angry": ("разозлись|рассердись|позлись", "зл[оиу]|серди", "Я уже злюсь!"),
    "surprised": ("удивись", "удив", "Ничего себе!"),
    "asleep": ("поспи", "спишь|спящ|сонн|засып", "Я уже сплю.")}
KNOWS = re.compile(rf"как\w+ (?:у тебя )?(?:есть |ты (?:\w+ )?)?{FACE}(?: ты| у тебя| есть| \w+ть"
                   r"| умеешь| знаешь| можешь)*")
# And what her face does while she says this herself.
MOODS = ((WAKES, "доброе утро"), ("asleep", "спокойной ночи|доброй ночи|сладких снов"),
         ("smile", "(?:спасибо! )?(?:и вас )?с (?:новым годом|рождеством|дн[её]м рождения"
                   "|наступающим|праздником)|привет|здравствуйте|рада помочь|верно|правильно"),
         ("laugh", "ха-ха"), ("sad", "не получилось|нет связи|яндекс сейчас не отвечает"))


def rendered(text: str, leds: int, cyan: bool) -> Animation:
    """A pattern of the station as its own player shows it, or in cyan as bright as it is."""
    again, gamma, smooth, last = NEVER, False, 0, bytes(3 * leds)
    frames: list[tuple[int, bytes]] = []
    for words in map(str.split, text.splitlines()):
        if not words or words[0].startswith("#") or words == ["no_size_optimization"]:
            continue
        if words == ["loop"]:
            again = len(frames)
        elif words == ["gammacorrection"]:
            gamma = True
        elif words[0] == "smooth":
            smooth = int(words[1])
        else:
            if words[0] == "gradient":  # From the first LED to the last; here always one colour.
                if words[2] != words[4]:
                    raise ValueError
                words = [words[2]] * leds + words[5:]
            colors = b"".join(bytes(reversed(bytes.fromhex(word))) for word in words[:-1])
            if len(colors) != 3 * leds:
                raise ValueError
            if cyan:
                colors = b"".join(bytes([max(colors[at:at + 3])] * 2 + [0])
                                  for at in range(0, len(colors), 3))
            for step in range(1, smooth + 2):
                now = [old + (new - old) * step // (smooth + 1)
                       for old, new in zip(last, colors, strict=True)]
                frames.append((round(int(words[-1]) / (smooth + 1)), bytes(
                    math.ceil(255 * (level / 255) ** 2.8) if gamma else level for level in now)))
            last = colors
    return again, frames


def displayed(data: bytes) -> Animation:
    """The same for the display: records of 35 bytes, packed. Needs Python 3.14."""
    records = importlib.import_module("compression.zstd").decompress(data)
    each = [records[at:at + 35] for at in range(0, len(records), 35)]
    return (next((at for at, record in enumerate(each) if record[0]), NEVER),
            [(int.from_bytes(record[33:], "big"), record[1:33]) for record in each])


def after(ms: int, animation: Animation) -> Animation:
    """It begins with so much darkness."""
    again, frames = animation
    return min(again + 1, NEVER), [(ms, bytes(len(frames[0][1]))), *frames]


def drawn(moves: list[Move], *, waits: bool = False) -> Animation:
    """What the display shows from the beginning of the first of them to the end of the last. If it
    waits it stays so, and all of it is over once she has said everything."""
    ways = {node: [(0, 0)] for node in NODES}
    for begin, end, nodes, level in moves:
        for node in nodes.split():
            ways[node] += (begin, ways[node][-1][1]), (end, level)

    def level_at(way: list[tuple[int, int]], ms: int) -> int:
        at = max(at for at, (since, _) in enumerate(way) if since <= ms)
        (since, before), (until, after) = way[at], (way[at:at + 2])[-1]
        return before if until <= since else before + (after - before) * (ms - since) // (
            until - since)

    frames = [bytes(level_at(way, ms) for way in ways.values())
              for ms in range(0, max(end for _, end, _, _ in moves), STEP)]
    each = [(STEP * len(list(same)), levels) for levels, same in groupby(frames)]
    return (len(each), [*each, (1000, bytes(len(NODES)))]) if waits else (NEVER, each)


def drawing(what: str, pro: bool) -> Animation:
    """«4°» outdoors, «=17°» or «=67» in the room, «14:35» or her eyes."""
    if what in (faces := {WAKES: HAPPY} | FACES | OWN):
        return drawn(faces[what])
    room, degrees = what[0] == "=", what[-1] == "°"
    leaves = (5925 if pro else 2940) if degrees else 1950
    lit = {f"{letter}{at}" for at, sign in enumerate(what.strip("=°").replace(":", "").rjust(4))
           for letter in rt.SEGMENTS[sign]} | ({"DEGREE"} if degrees else set() if room else
                                               {"DH", "DL"})
    moves: list[Move] = []
    # In the room all is faster, and the sign comes last.
    for at, column in enumerate((*COLUMNS[1:6], *COLUMNS[:1], *COLUMNS[7:]) if room else COLUMNS):
        nodes = " ".join(node for node in column.split() if node in lit)
        comes, goes = (40 * at, 2975 - 40 * at) if room else (
            33 + 81 * at, leaves + 82 * (11 - at))
        moves += (comes, comes + 160, nodes, 255), (goes, goes + 160, nodes, 0)
    return drawn(moves if degrees or room else moves + BLINKS, waits=pro and degrees and not room)


def wandering(leds: int = 16, orange: float = 0.75) -> Animation:
    """The light of music on a big ring, or on one of fewer `leds`, at its brightest: three soft
    ones, `orange` with so much green in it and red by turns. After 40 s it begins anew."""
    def smooth(part: float) -> float:
        return (1 - math.cos(math.pi * min(part, 1))) / 2

    places = [random.choice(PLACES) for _ in range(8)]
    sides = [[random.uniform(*SHARE) for _ in range(40)] for _ in range(6)]
    frames = []
    for ms in range(0, len(places) * STAYS, 2 * STEP):
        stop, second = ms // STAYS, ms // 1000
        way, grown = smooth(ms % STAYS / WANDERS), smooth(ms % 1000 / 1000)
        middles = [(old + (new - old) * way) * leds / 16
                   for old, new in zip(places[stop - 1], places[stop], strict=True)]
        shares = [side[second - 1] + (side[second] - side[second - 1]) * grown for side in sides]
        red = smooth(ms % COLOURED / 400)
        red = red if ms // COLOURED % 2 else 1 - red
        levels = bytearray()
        for led in range(leds):
            away = [(led - middle + leds / 2) % leds - leds / 2 for middle in middles]
            lit = max(shares[2 * at + (far > 0)] ** far ** 2 for at, far in enumerate(away))
            edge = 1 - math.sqrt(lit)
            for part in red * edge / 10, (1 - red) * (orange - edge / 2) + red / 50, 1:
                levels.append(round(255 * lit * part))
        frames.append((2 * STEP, bytes(levels)))
    return 0, frames


def welcome(leds: int) -> Animation:
    """The light of the doorbell: it strikes on one side and on the other, each time bright at once
    and fading like the sound of a bell."""
    frames = []
    for ms in range(0, STRIKES, STEP):
        levels = bytearray()
        for led in range(leds):
            light = 0.0
            for begins, side in (0, 0.25), (SECOND, 0.75):
                since = (ms - begins) % STRIKES
                near = (1 + math.cos(2 * math.pi * ((led + 0.5) / leds - side))) / 2
                light += near * min((since + STEP) / 100, 1) * math.exp(-since / 330)
            levels += bytes(round(255 * min(light, 1) * part) for part in GOLD)
        frames.append((STEP, bytes(levels)))
    return 0, frames


def weather(answer: str) -> Picture | None:
    """The temperature in an answer about the weather, of a whole day the highest. A whole week is
    only told."""
    answer = BESIDE.sub("", answer.lower().replace("−", "-"))
    if (said := WEATHER.match(answer)) is None or len(WEATHER.findall(answer)) > 2:
        return None
    low, high, one, frost = said.groups()
    degrees = -int(low or one) if frost else int(high or one)
    return f"{degrees}°", next((sky for sky, words in SKY if re.search(words, answer)), "")


def face(answer: str) -> Picture | None:
    """What the display shows while she says this, if it is anything special."""
    return weather(answer) or next(((mood, "") for mood, words in MOODS if re.match(
        rf"(?:{words})\b", answer, re.IGNORECASE)), None)


def smile(said: str) -> tuple[str, Picture] | None:
    """What she answers to praise and to whoever wants to see her eyes or a face, and that."""
    if PRAISE.fullmatch(said):
        return "Спасибо, мне очень приятно.", ("shy", "")
    if EYES.fullmatch(said):
        return "Вот, смотрите.", (random.choice(("wink", "glances", "happy")), "")
    if KNOWS.fullmatch(said):
        return ("Я умею улыбаться, смеяться, грустить, удивляться, злиться, спать и подмигивать.",
                ("smile", ""))
    for what, (order, words, answer) in WISHES.items():
        if re.fullmatch(rf"(?:{order})(?: мне| нам)?|{SHOW} (?:как ты (?:умеешь )?)?"
                        rf"(?:{words})\w*(?: {FACE})?", said):
            return answer, (what, "")
    if re.fullmatch(rf"{SHOW} {FACE}", said):
        return "Вот такая.", (random.choice([*FACES, *OWN]), "")
    return None


def _signs(kept: alarms.Alarms) -> dict[str, str]:
    """Her alarms and long timers, and what the display shows about each when it is set."""
    signs = {key: f"{at:%H:%M}" for key, at in kept.alarms().items()}
    for timer in timers.standing(kept):
        if timer.length >= 3600:  # A pause changes the rest of its key.
            signs[timer.key.split(" ")[1]] = (
                f"{timer.length // 3600:02}:{timer.length // 60 % 60:02}")
    return signs


class Lights:
    """Those of one station. Whatever they are told is done in a thread of its own: neither the
    microphone nor the voice ever waits for them."""

    def __init__(self, controller: Controller, station_id: str, program: bytes,
                 kept: alarms.Alarms, failed: Callable[[Exception], None],
                 asleep: Callable[[], bool] = bool) -> None:
        self.controller, self.station_id, self.program = controller, station_id, program
        self.kept, self.failed, self.asleep = kept, failed, asleep
        self.pro = controller.station(station_id).model == "station-mini3-pro"
        self.process: subprocess.Popen[bytes] | None = None
        self.tasks: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        self.signs = _signs(kept)
        # The station's own animations, each with its number and its place, and whether its program
        # has them for the night.
        self.stock: list[tuple[int, int, Animation]] = []
        self.night = False
        self.skies: dict[str, int] = {}
        self.wakes: Animation | None = None
        self.lit: dict[str, float] = {}  # Which effects are on, and until when at most.
        self.scene, self.marks = "", [0.0, 0.0]  # What the station was told last.
        self.sky, self.drawn = 0, False  # What belongs to the next answer.
        self.pressed = False  # The next sign is because of the button.
        # What the ring shows while nothing else does, and whether the display is dark then.
        self.light, self.blind = _packed(MODE, RING, (0, [])), False

    def wish(self, effect: str, item: str, seconds: float) -> None:
        """As satellite.Wishes has it."""
        self.tasks.put(None if item == "stop" else partial(self._wish, effect, item, seconds))

    def sign(self, order: str) -> None:
        """The home's own music has done this, or the station's button was «pressed» for it."""
        self.tasks.put(partial(self._sign, order))

    def shine(self, ms: int = 0, frames: Iterable[bytes] = ()) -> None:
        """While the ring would be dark it shows these over and over (modes.py), or none."""
        self._permitted()
        self.light = _packed(MODE, RING, (0, [(ms, levels) for levels in frames]))
        self.tasks.put(lambda: self._learn(self.light))

    def blank(self, on: bool) -> None:
        """The display is dark while nothing is drawn there."""
        self._permitted()
        self.blind = on
        self.tasks.put(lambda: self._send(b"N", self.blind))

    def speaks(self, rate: int, pieces: Iterable[bytes],
               picture: Picture | None) -> Iterable[bytes]:
        """This answer comes next. Its sound passes through here."""
        self.tasks.put(partial(self._prepare, picture))
        return self._followed(rate, pieces) if self.pro else pieces

    def news(self) -> Picture | None:
        """What has been set since the last time: an alarm, or a timer of an hour or more."""
        known, self.signs = self.signs, _signs(self.kept)
        new = [sign for key, sign in self.signs.items() if key not in known]
        return (new[0], "") if new else None

    def run(self) -> None:
        late, tries = 0.0, voice_player.Tries()
        while True:
            task: Callable[[], None] | None = partial(self._send, b"K")
            with contextlib.suppress(queue.Empty):
                task = self.tasks.get(timeout=ALIVE_S)
            if task is None:
                break
            for _ in range(2):  # One that broke while it waited is replaced at once.
                try:
                    if self.process is None and time.monotonic() >= late:
                        late = time.monotonic() + tries.again()
                        self._open()
                    task()
                    self._show()
                    break
                except Exception as error:
                    self.failed(error)
                    self._close()
        self._close()

    def _wish(self, effect: str, item: str, seconds: float) -> None:
        if item in {"on", "guess"}:
            self.lit[effect] = time.monotonic() + seconds
        elif item in {"off", "away"}:
            self.lit.pop(effect, None)

    def _sign(self, order: str) -> None:
        pressed, self.pressed = self.pressed, order == "pressed"
        if self.pressed:
            self._send(b"H", HIDDEN_MS)
            return
        for sign in SIGNS.values():
            self.lit.pop(sign, None)
        if order != "resume" or self.pro or pressed:  # On a Mini 3 the word for it shows nothing.
            self.lit[SIGNS[order]] = time.monotonic() + SIGN_S
        if self.scene in SIGNS.values():
            self.scene = ""  # The same one again begins anew.

    def _show(self) -> None:
        """The station is told what has changed."""
        now = time.monotonic()
        self.lit = {effect: until for effect, until in self.lit.items() if until > now}
        effect = next((effect for effect in EFFECTS if effect in self.lit), "")
        was, self.scene = self.scene, effect
        if not effect and not was and self.asleep() != self.night:
            self._teach()
        if effect != was:
            number = list(EFFECTS).index(effect or OUT) + FIRST
            ring = (self.sky or VOICE) if effect == SPEAKS and self.pro else number
            first = {SPEAKS: DRAWING * self.drawn, SIGNS["pause"]: number}.get(effect, 0)
            if effect:
                self._send(b"S", (0 if first == number else number) << 16 | number << 8 | ring)
            else:
                self._send(b"S", LATER | (number * 0x010101 if was == LISTENS else 0))
            if first or effect == LISTENS or effect in SIGNS.values():
                self._send(b"P", first)  # After that the time is there at once.
        running = [timer for timer in timers.standing(self.kept)
                   if timer.left and not timer.paused]
        nearest = min(running, key=lambda timer: timer.left, default=None)
        due = self.kept.due.get(nearest.key, 0) if nearest else 0
        marks = [due, len(self.kept.alarms())]
        if marks != self.marks:
            self.marks = marks
            left = max(round((due - self.kept.now()) * 1000), 0) if due else 0
            self._send(b"T", 8, struct.pack("<II", left, nearest.length * 1000 if nearest else 0))
            self._send(b"D", bool(marks[1]))

    def _prepare(self, picture: Picture | None) -> None:
        self.sky, self.drawn = 0, picture is not None
        if picture is not None:
            self.sky = self.skies.get(picture[1], 0)
            self._learn(_packed(DRAWING, CLOCK, self.wakes if self.wakes and picture[0] == WAKES
                                else drawing(picture[0], self.pro)))

    def _followed(self, rate: int, pieces: Iterable[bytes]) -> Iterator[bytes]:
        """How bright her voice is: the station's own program follows it by itself."""
        self.tasks.put(partial(self._send, b"V"))
        steps, at, rest, size = deque[int](), LEAST, b"", rate // 50 * 2
        for piece in pieces:
            rest += piece
            levels = bytearray()
            while len(rest) >= size:
                loudest = max(map(abs, array("h", rest[:size])))
                rest = rest[size:]
                if not steps and loudest > QUIET:
                    steps.extend((LOUD if loudest > NORMAL else SOFT) + FALL)
                at += steps.popleft() if steps else 0
                levels.append(round(255 * (at / LOUDEST) ** 2))
            self.tasks.put(partial(self._send, b"V", len(levels), bytes(levels)))
            yield piece

    def _send(self, letter: bytes, number: int = 0, data: bytes = b"") -> None:
        if self.process is not None:
            assert self.process.stdin is not None
            self.process.stdin.write(struct.pack("<cI", letter, number) + data)
            self.process.stdin.flush()

    def _teach(self) -> None:
        """The display needs no night: it is as bright as Quasar makes the time."""
        self.night = self.asleep()
        for number, output, (again, frames) in self.stock:
            if self.night and output != CLOCK and number not in RINGING:
                frames = [(ms, levels.translate(NIGHT)) for ms, levels in frames]
            self._learn(_packed(number, output, (again, frames)))

    def _learn(self, animation: bytes) -> None:
        self._send(b"A", len(animation), animation)

    def _permitted(self) -> Station:
        station = self.controller.station(self.station_id)
        for action in ("led.show", "display.show"):
            controls._check_permission(self.controller, station, action)
        if not station.preauthorize_all_actions:
            raise SafetyError("Station has no standing authorization; nothing was shown")
        return station

    def _open(self) -> None:
        station = self._permitted()
        self.stock = self.stock or self._stock(station)
        clock, outputs = MODELS[station.model]
        self.process = process = voice_player.loaded(
            station, "lights", self.program, LIGHTS_SHA256, clock,
            *(str(word) for path, _, leds in outputs for word in (path, 3 * leds)))
        assert process.stdout is not None
        told = b"lost"
        if select.select([process.stdout], [], [], voice_player.OPEN_S)[0]:
            told = process.stdout.readline(256).strip()
        if told != b"ready":
            raise voice_player.refused("The light", told.decode("utf-8", "replace"))
        self._teach()
        self._learn(self.light)
        self._send(b"N", self.blind)
        self.scene, self.marks = "", [0.0, 0.0]

    def _close(self) -> None:
        process, self.process = self.process, None
        voice_player.finished(process)

    def _stock(self, station: Station) -> list[tuple[int, int, Animation]]:
        outputs = MODELS[station.model][1]
        # A Mini 3 shows another song on the display alone.
        rings = [name for name in (*EFFECTS, "timer_countdown") if self.pro or "track" not in name]
        found = self._fetched(
            station, PATTERNS, *(f"{folder}/{name}.led" for _, folder, _ in outputs
                                 for name in rings),
            *(f"clock/{name}.binscled.zst" for name in (*EFFECTS.values(), "boot") if name))
        stock: list[tuple[int, int, Animation]] = []
        for number, (effect, name) in enumerate(EFFECTS.items(), FIRST):
            for output, (_, folder, leds) in enumerate(outputs):
                if effect == HERS:  # Dark until she does.
                    stock.append((number, output, (0, [(1000, bytes(3 * leds))])))
                elif effect == DOOR:
                    stock.append((number, output, welcome(leds)))
                elif (text := found.get(f"{folder}/{effect}.led")) is not None:
                    animation = rendered(text.decode(), leds, effect != RINGS)
                    if effect == THINKS and self.pro and output == RING:
                        # shortcut: this dark lasts at least 0.2 s, longer was not measured; do
                        # so before anybody compares her side by side with Alice.
                        animation = after(200, animation)
                    stock.append((number, output, animation))
            if (data := found.get(f"clock/{name}.binscled.zst")) is not None:
                # Without the module (it came with Python 3.14) the display keeps the time.
                with contextlib.suppress(ModuleNotFoundError):
                    animation = displayed(data)
                    if any(any(levels) for _, levels in animation[1]):  # So does a Mini 3 Pro.
                        stock.append((number, CLOCK, after(1000, animation)
                                      if effect == THINKS else animation))
        with contextlib.suppress(KeyError, ModuleNotFoundError):
            again, frames = displayed(found["clock/boot.binscled.zst"])  # Up to 3 s of it are dark.
            self.wakes = again, [*dropwhile(lambda frame: not any(frame[1]), frames)]
        # The music's steps, from the lowest: they get as high as it is loud. Stock Alice has them
        # only on a Mini 3.
        stock.append((MUSIC, CLOCK, (0, [
            (1000, bytes(255 * (node in {f"{letter}{digit}" for digit in range(4)})
                         for node in NODES)) for letter in "DGA"])))
        if self.pro:
            stock.append((MUSIC, RING, wandering()))
            stock.append((VOICE, RING, (0, [(1000, b"\xff\xff\0" * 16)])))
            if (text := found.get("ring/timer_countdown.led")) is not None:
                stock.append((PASSED, RING, rendered(text.decode(), 16, False)))
            with contextlib.suppress(Exception):  # Quasar has shown no weather yet.
                for number, (name, text) in enumerate(sorted(self._fetched(
                        station, CACHE, "*,weather,*_ring.led").items()), SKIES):
                    if number < MUSIC:  # They have no «loop», but she may speak for longer.
                        stock.append(
                            (number, RING, (0, rendered(text.decode(), 16, False)[1])))
                        self.skies[name.split(",weather,")[1].split(",")[0]] = number
        return stock

    def _fetched(self, station: Station, folder: str, *names: str) -> dict[str, bytes]:
        """Those of these files that the station has."""
        text = self.controller.runner(_ssh(station), (
            f"cd {folder} && tar cf - $(ls -d {' '.join(names)} 2>/dev/null) 2>/dev/null"
            " | gzip -9 | base64"))
        found = {}
        with tarfile.open(fileobj=io.BytesIO(base64.b64decode(text)), mode="r:gz") as tar:
            for member in tar:
                if (file := tar.extractfile(member)) is not None:
                    found[member.name] = file.read()
        return found


def _packed(number: int, output: int, animation: Animation) -> bytes:
    again, frames = animation
    return struct.pack("<BBH", number, output, again) + b"".join(
        struct.pack("<H", ms) + levels for ms, levels in frames)
