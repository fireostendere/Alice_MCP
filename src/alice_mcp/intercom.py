"""«Позвони в спальню»: two rooms hear each other over their stations, as over a telephone
(docs/SMART_HOME.md).

It rings there until somebody answers, and nobody is heard before that. Then each station plays
what is said at the other one, as loud as her own voice. Both may speak at once as long as they are
louder than what a microphone hears of the loudspeaker beside it. Nothing of it is kept, written
down or sent out of the home.
"""

from __future__ import annotations

import math
import re
import threading
import time
from array import array
from collections import deque
from collections.abc import Iterable
from statistics import StatisticsError, correlation, median
from typing import Protocol

from alice_mcp import loudness, moments, rooms, router
from alice_mcp.station_commands import MINI1

RATE, WINDOW = 16000, 2 * loudness.WINDOW  # Of the microphones, and 16 ms of them in bytes.
RINGS = 3  # So often she tells there that somebody calls, and waits for an answer.
# It ends so long after «пока», after such a silence, and in any case.
PARTS_S, QUIET_S, LONGEST_S = 2.5, 90.0, 3600.0
WHERE, HERE = "В какую комнату позвонить?", "Мы и так в этой комнате."
TALKING, NOBODY = "Там уже разговаривают.", "Сейчас никто ни с кем не говорит."
BUSY, LEAVES = "{} сейчас не могут говорить.", "Передать что-нибудь?"
# What introduces the message in a reply to that.
PASSES = re.compile(r"^(?:(?:да|ну|конечно|давай|передай|передать|скажи|сказать|сообщи|пожалуйста"
                    r"|им|туда|что)\b\W*)+", re.IGNORECASE)

_ASKS = r"(?:(?:а|и|ну|вега|пожалуйста|давай|хочу|можно|можешь|надо|нужно|мне|нам|нас|меня) )*"
_STATION = r"(?:колонк|станци)\w+"
ASKED = re.compile(
    rf"{_ASKS}(?:(?:по|пере|до)?звони(?:ть|м)?|набери(?! ванну)|набрать|вызови|вызвать"
    r"|соедини(?:ть)?|свяжи(?:сь)?|связать(?:ся)?|поговорить|переговорить|алло|звонок|связь"
    r"|переговоры|(?:включи|запусти|открой|начни|сделай|устрой) (?:интерком|раци\w+|селектор"
    rf"|громкую связь|связь|звонок|переговоры))(?:те)? {_ASKS}(?:(?:на|с|со|по) {_STATION} )?"
    r"(?:(?:с|со) (?:тем|теми) кто )?(?:номер )?"
    r"(?:(?!вод|ванн)(?:\w+(?:[еиую]|[ая]м) ){1,2}(?=(?:в|во|на) ))?"
    r"(?:(?:в|во|на|с|со|из) )?(?P<room>\w+)"
    rf"(?P<other> (?:комнат\w+|{_STATION}))?(?: пожалуйста)?")
_EVERYBODY = re.compile(rf"{_ASKS}(?:по|об)звони(?:те)? (?:{_ASKS}всем"
                        r"|(?:в|на) \w+ и (?:в |на )?\w+)")
# «Позвони маме»: whoever can be reached by telephone only.
_PEOPLE = re.compile(
    rf"{_ASKS}(?:(?:по|до)звони(?:ть|сь)?(?:те)? (?:по телефону )?(?!мне|нам|себе|врачу|доктору)"
    r"(?:(?:мо|наш)\w+ |т[её]те |дяде |бабе |деду )?\w+(?:[еуюи]|[ая]м)"
    r"|набери(?:те)? (?:номер )?(?:мам|пап|муж|жен|сын|доч|бабушк|дедушк|брат|сестр)\w*)"
    r"(?: пожалуйста)?")
_TALK = r"(?:звонок|разговор|вызов|связь|беседу|переговоры|интерком|рацию|селектор)"
ENDS = re.compile(
    r"(?:(?:ну|все|ладно|хорошо|давай|спасибо|пожалуйста) )*"
    r"(?:(?P<sure>(?:полож|повес)(?:и|ь|ить)(?:те)? тру[бп]\w*|клади тру[бп]\w*"
    r"|(?:закончи|заверши|прекрати|останови|сбрось|отмени|прерви|выключи|отключи|разорви"
    rf"|закончить|завершить|прекратить|отключить)(?:те)? {_TALK})"
    r"|(?:хватит|хорош|закончили|достаточно)(?: (?:говорить|разговаривать|болтать|общаться))?"
    r"|стоп|отбо[йр]|конец связи|отключись|отсоедини(?:сь)?|разъедини|пока)(?: пожалуйста)?")
# Said on its own in the talk, without her name.
_DEAR = (r"мам(?:а|очка|уля|уль)?|пап(?:а|очка|уля|уль)?|сын(?:ок|очек|уля)?|доч(?:а|ка|енька|ь)"
         r"|ба(?:буля|буль|бушка)?|дед(?:а|уля|уль|ушка)?|солнышко|солнце|мил(?:ый|ая)"
         r"|любим(?:ый|ая)|дорог(?:ой|ая)|родн(?:ой|ая)|малыш(?:ка)?|за(?:й|йка|я)|котик|кот"
         r"|друзья|ребята|дети|всем")
BYE = re.compile(
    r"(?:(?:ну|все|ладно|хорошо|давай|спасибо|окей|ок|тогда|целую|обнимаю|я пошел|я пошла"
    rf"|{_DEAR}) )*(?:пока(?: пока)*|до (?:связи|скорого|свидания|встречи)|бывай|чао"
    # «Давай» agrees to something, and «до вечера» may tell how long.
    r"|(?<=все )давай|(?<=все |вай |дно )(?:до (?:вечера|завтра)|увидимся))"
    rf"(?: (?:пока|целую|обнимаю|все|{_DEAR}))*")
# What may be said where it rings: only whoever agrees is heard in the other room.
REFUSES = re.compile(r"(?:.* )?(?:не|нет|потом|позже|попозже|занят\w*|некогда|сбрось|сбрасывай"
                     r"|отклони|отклоняй|отмени|отбой|хватит|стоп)(?: .*)?")
TAKES = re.compile(
    r"(?:(?:ну|о|а|ой|так|вега|да|ага|угу|конечно|хорошо|ладно|давай|можно) )*"
    r"(?:(?:алло|алле|але|ало|слушаю|слушаем|ответь|отвечай|отвечу|отвечаю|ответить|прими|принять"
    r"|принимай|принимаю|возьми|возьму|подними|сними|соедини|соединяй)\b.*"
    # The television says these, too, but mostly in longer sentences.
    r"|(?:да|ага|угу|привет|говори|говорите|давай|конечно|можно|хорошо|ладно|ок|окей|я здесь"
    r"|я тут)(?: \w+){0,2})")
# The same behind her name, where anything else is a request of its own. «Трубку» may lose its end.
_TAKEN = re.compile(
    r"(?:(?:ну|о|а|ой|да|ага|угу|давай|конечно|хорошо|ладно|пожалуйста|алло|алле|ало|слушаю|ответь"
    r"|отвечай|отвечу|отвечаю|ответить|прими|принять|принимай|принимаю|возьми|подними|сними|соедини"
    r"|соединяй|(?:на )?звонок|вызов|тру[бп]\w*|ему|ей|им)(?: |$))+")
_REFUSED = re.compile(
    r"(?:(?:ну|ой|нет|не|я|мы|сейчас|пока|потом|позже|попозже|занят\w*|некогда|могу|можем|буду|хочу|надо"
    r"|говорить|отвечать|отвечай|бери|сбрось|сбрасывай|отклони|отклоняй|отмени|отбой|(?:на )?звонок"
    r"|вызов|тру[бп]\w*|ему|ей|им|скажи|что|спасибо|пожалуйста)(?: |$))+")
# How loud each station hears the voice that it plays, in decibels below full scale: at which level
# of 1 to 10, and how much louder with each more. Measured, and 3 dB over the loudest 0.1 s.
ECHO = {MINI1: (-72.0, 5, 5.0), "station-mini3": (-54.7, 7, 4.5), loudness.PRO: (-67.6, 6, 6.8)}


def asked(words: str, home: Iterable[str], here: str) -> tuple[str, str] | None:
    """The room somebody wants to talk to, or none and what she says or asks then. None if these
    words are about something else, such as «позвони маме»."""
    there = [room for room in home if room != here]
    if there and _EVERYBODY.fullmatch(words):
        return "", WHERE
    if there and _PEOPLE.fullmatch(words):
        return "", (f"По телефону звонить я не умею, только в другие комнаты:"
                    f" {moments._listed([rooms.into(room) for room in there])}.")
    if not there or (found := ASKED.fullmatch(words)) is None:
        return None
    if found["other"] and re.match("друг|соседн|эт[оу]|вс[еюя]", found["room"]):
        return (there[0], "") if len(there) == 1 else ("", WHERE)
    if room := rooms.known(found["room"], [*there, here]):
        return (room, "") if room != here else ("", HERE)
    return ("", rooms.nowhere([*there, here])) if any(
        found["room"].startswith(each) for each in router.ROOMS) else None


def taken(words: str) -> bool | None:
    """Whether these, with her name, take the call that rings here. None if they are about
    something else."""
    if REFUSES.fullmatch(words) and _REFUSED.fullmatch(words):
        return False
    return True if _TAKEN.fullmatch(words) else None


def rings(room: str, who: str) -> str:
    """How it is told there: «Звонок из кабинета. Ответить?»"""
    whence = rooms.whence(room)
    return (f"{who} звонит {whence}." if who else f"Звонок {whence}.") + " Ответить?"


def sure(room: str, night: bool) -> str:
    """Nobody is to be disturbed there, or is likely asleep."""
    there = rooms.within(room)
    return (f"Сейчас ночь. Точно позвонить {rooms.into(room)}?" if night else
            f"{there[0].upper()}{there[1:]} просили не беспокоить. Всё равно позвонить?")


def tone(*seconds: tuple[float, float]) -> bytes:
    """The tone of a telephone: sounding and silent in turn, for so long."""
    pcm = array("h")
    for sounds, silent in seconds:
        last, soft = int(RATE * sounds), RATE // 100
        pcm.extend(round(4000 * min(1, at / soft, (last - at) / soft)
                         * math.sin(2 * math.pi * 425 * at / RATE)) for at in range(last))
        pcm.frombytes(bytes(2 * int(RATE * silent)))
    return pcm.tobytes()


# In the room that calls while nobody answers, so often, and when it is over in both.
WAITS, WAITS_S = tone((1.0, 0.0)), 4.0
OVER = tone((0.15, 0.15), (0.15, 0.15), (0.15, 0.0))


def doors(heard: list[tuple[float, float]], model: str) -> float:
    """How much of a station's voice comes through the doors into another room: from how loud it
    was at a time, in decibels, or 0, and how loud a microphone of this model heard the other room
    just then."""
    loudest = max((loud for loud, _ in heard), default=0.0)
    sounds, silent = (median([power for loud, power in heard if loud == level] or [0.0])
                      for level in (loudest, 0.0))
    # Half of her words are louder than that, and the loudest 0.1 s about four times as loud.
    return max(0.0, 4 * (sounds - silent)) / Ear.TARGET * 10 ** (
        (loudness.CALLED[model] - loudest) / 10)


def echo(model: str, value: int) -> float:
    """How loud a station may hear itself at this value of its mixer, 1 being full scale."""
    decibels, level, more = ECHO[model]
    return 10 ** ((decibels + more * (loudness.level(model, value) - level)) / 10)


class Ear:
    """Takes what is said in one room out of all that its microphone hears, and makes it as loud
    as her own voice. What sounded `before` tells how silent that room is."""

    # So many windows of 16 ms somebody has to speak, and to be silent, to be heard or no longer,
    OPENS, SHUTS, EARLIER = 10, 25, 10  # and so many before the first of them are heard, too.
    # So much louder than the quietest 0.1 s of each half second it is at least, whatever that is.
    OVER, LEAST = 6.3, 10 ** -7.2
    TARGET = 10 ** -1.45  # The loudest 0.1 s of her own voice.
    GAIN = 63.0  # 36 dB at most: whoever is farther away is heard less.
    # What the other station plays of it comes back through the doors, one tone up to 9 dB louder
    # than the rest. It would go round for ever if that were not softer than it was said.
    ROUND = 32.0
    # If it does go round, because that door was shut when it rang, this has been open for so many
    # windows, and the last of them are like those 0.25 to 1 s before. People breathe.
    LONG, LIKE, LAGS = 375, 190, range(16, 64)
    FADES = 0.997  # Whoever spoke loudly is forgotten in some seconds of other speech.
    WHOLE = 4 * 2 * RATE  # Of what lasts longer no words are looked up.

    def __init__(self, before: bytes) -> None:
        self.short, self.lately = deque([0.0], 6), deque([0.0], 31)  # Of the last 0.5 s.
        self.half, self.quiet = list[float](), deque[float](maxlen=40)
        self.loud, self.gain = 0.0, 1.0
        self.rest, self.kept, self.raw = b"", bytearray(), bytearray()
        self.open, self.turns = False, 0
        self.silent = -math.inf  # When the loudspeaker beside it last was.
        self.back = 0.0  # How much of what the other one plays is heard here.
        self.past = deque[float](maxlen=self.LIKE + self.LAGS.stop)
        self.lasts, self.limit, self.deaf = 0, self.GAIN, False
        for power in loudness._power(before)[6:]:
            self._sounds(power)

    def _sounds(self, power: int) -> float:
        """How loud the last 0.1 s was."""
        self.short.append(power / loudness.WINDOW / 2**30)
        now = sum(self.short) / len(self.short)
        self.lately.append(now)
        self.past.append(math.log(now + 1e-12))
        self.half.append(now)
        if len(self.half) > 30:
            self.quiet.append(min(self.half))
            self.half.clear()
        return now

    @property
    def floor(self) -> float:
        """Speech is louder. Nobody speaks for 20 s without a breath."""
        quiet = sorted(self.quiet or self.half or [0.0])
        return max(quiet[len(quiet) // 10] * self.OVER, self.LEAST)

    @property
    def most(self) -> float:
        """So much louder it may be there."""
        return min(self.limit, (self.ROUND * self.back) ** -0.5 if self.back else math.inf)

    def circles(self) -> bool:
        """Whether nothing has sounded here for three seconds but what the other room heard."""
        past, like = list(self.past), self.LIKE
        try:
            return len(past) == self.past.maxlen and any(
                correlation(past[-like:], past[-like - lag:-lag]) > 0.9 for lag in self.LAGS)
        except StatisticsError:  # That never changes.
            return False

    def heard(self, pcm: bytes, least: float = 0) -> bytes:
        """What the other room is to hear of this, if anything. Only what is louder than `least`
        counts while a loudspeaker sounds."""
        self.rest += pcm
        whole = len(self.rest) // WINDOW * WINDOW
        new, self.rest = self.rest[:whole], self.rest[whole:]
        said = bytearray()
        for at, power in enumerate(loudness._power(new)):
            now = self._sounds(power)
            speaks = now > max(self.floor, least)
            if speaks:
                self.loud = max(now, self.loud * self.FADES)
            self.kept += new[at * WINDOW:(at + 1) * WINDOW]
            self.turns = self.turns + 1 if speaks != self.open else 0
            if self.turns >= (self.SHUTS if self.open else self.OPENS):
                self.open, self.turns = not self.open, 0
                if self.open and not said:
                    self.gain = 0.0
            elif not self.open:
                del self.kept[:-(self.OPENS + self.EARLIER) * WINDOW]
            self.lasts = self.lasts + 1 if self.open else 0
            if self.lasts >= self.LONG and self.lasts % 30 == 0 and self.circles():
                self.open, self.lasts, self.deaf, self.limit = False, 0, True, self.gain / 4
            if self.open:
                said += self.kept
                self.kept.clear()
        self.raw += said
        samples = array("h", bytes(said))
        wanted = min((self.TARGET / max(self.loud, 1e-9)) ** 0.5, self.most)
        first, self.gain = self.gain or wanted, wanted
        return array("h", (  # Without a step in it.
            max(-32767, min(32767, round(each * (first + (wanted - first) * at / len(samples)))))
            for at, each in enumerate(samples))).tobytes()

    def shut(self) -> bytes:
        """What was said, as the microphone has heard it, if it was short."""
        raw = bytes(self.raw)
        self.raw.clear()
        if self.open:
            self.open, self.turns = False, 0
        return raw if len(raw) <= self.WHOLE else b""


class Sound(Protocol):
    """What one room is hearing of the other."""

    def add(self, pcm: bytes) -> None: ...

    def end(self) -> None: ...


class Room(Protocol):
    """One station, as far as a call needs it."""

    model: str
    recent: bytearray
    known: bool
    asking: bool
    idle: threading.Event

    def relayed(self) -> Sound | None:
        """What is said in the other room begins to sound here, unless somebody talks to her."""

    def echoes(self) -> float:
        """How loud its microphone may hear its loudspeaker just now, 0 if that is silent."""

    def volume(self) -> float:
        """How loud it plays what is said in the other room, in decibels."""

    def relit(self) -> None:
        """The ring shows that somebody else hears this room."""


class Line:
    """Two rooms that hear each other, from `connect` until it is `over`."""

    DOORS = 6  # Decibels at least from one room to the other, as their microphones hear it.
    # So long a station may hear what it begins to play some 50 dB louder than all the rest of it.
    BEGINS_S = 0.5

    def __init__(self, one: Room, other: Room) -> None:
        self.rooms = one, other
        self.ears: dict[int, Ear] = {}
        self.sounds: dict[int, Sound] = {}  # What somebody says there just now.
        self.lock = threading.RLock()
        self.over = threading.Event()
        self.taken = False  # By somebody who has called her for that.
        self.last = self.parting = 0.0  # When somebody said something, and «пока».
        self.doors = 0.0  # See `doors`.

    @property
    def open(self) -> bool:
        return bool(self.ears) and not self.over.is_set()

    def connect(self, room: Room, pcm: bytes, doors: float = 0.0) -> None:
        """Somebody has answered there, and this is the first that the other room hears."""
        with self.lock:
            self.last, self.doors = time.monotonic(), doors
            self.ears = {id(each): Ear(bytes(each.recent)) for each in self.rooms}
            self.heard(room, pcm)

    def heard(self, room: Room, pcm: bytes) -> bytes:
        """A few milliseconds of it. All that was said there if that is over just now."""
        if not self.open:
            return b""
        with self.lock:
            here, other = id(room), self.rooms[room is self.rooms[0]]
            ear, sound = self.ears[here], b""
            if not (room.known or room.asking):  # That is for her.
                sound = ear.heard(pcm, self.least(room, other))
            if sound:
                self.last = time.monotonic()
                if here not in self.sounds and (sounds := other.relayed()) is not None:
                    self.sounds[here] = sounds
                if here in self.sounds:
                    self.sounds[here].add(sound)
                if ear.open:
                    return b""
            elif ear.open and not (room.known or room.asking):
                return b""
            if (said := self.sounds.pop(here, None)) is not None:
                said.end()
            return ear.shut()

    def least(self, room: Room, other: Room) -> float:
        """How loud somebody has to be here to be heard there. Both loudspeakers are heard here,
        the other one through the doors, and so is whoever speaks loudly there. But whoever speaks
        already is not cut off so soon."""
        ear, there = self.ears[id(room)], self.ears[id(other)]
        now, echo = time.monotonic(), room.echoes()
        if not echo:
            ear.silent = now
        elif now - ear.silent < self.BEGINS_S and not ear.open:
            return math.inf
        ear.deaf = ear.deaf and other.echoes() > 0
        if ear.deaf:  # Until that has faded.
            return math.inf
        softer = loudness.CALLED[room.model]
        ear.back = self.doors * 10 ** ((other.volume() - softer) / 10)
        beside = loudness.CALLED[other.model] - softer - self.DOORS
        return max(echo * (0.16 if ear.open else 1),
                   bool(other.echoes()) * (1.5 if ear.open else 4)
                   * ear.back * min(ear.loud * ear.most ** 2, ear.TARGET),
                   max(there.lately) * 10 ** (beside / 10))

    def told(self, words: str) -> None:
        """What one of them has said, if it was short."""
        if BYE.fullmatch(words):
            self.parting = time.monotonic()
        elif words.count(" ") > 1:
            self.parting = 0.0  # They go on.

    def lasts(self) -> str:
        """Waits for its end, and tells why it came."""
        began = time.monotonic()
        while not self.over.wait(0.2):
            now = time.monotonic()
            if any(each.idle.is_set() for each in self.rooms):
                return "lost"  # No microphone is open there any more.
            if self.parting and now - max(self.parting, self.last) > PARTS_S:
                return "bye"
            if now - self.last > QUIET_S or now - began > LONGEST_S:
                return "silence"
            for each in self.rooms:
                each.relit()
        return "ended"
