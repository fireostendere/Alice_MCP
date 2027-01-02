"""Timers and alarms that ring until somebody says «стоп» (docs/SMART_HOME.md).

Home Assistant keeps its timers only in memory, and alarms it does not know at all. Both are
understood, answered and kept here, in a small file per station, and rung by this program's own
clock: neither a restart nor a hub that is away loses one.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from datetime import datetime, timedelta
from itertools import groupby
from pathlib import Path

from alice_mcp import loudness, moments, timers

RING_S = 600.0  # As stock Alice's `alarmTimerTimeoutSec`: whoever is there has stopped it by then.
PAUSE_S = 1.5  # So long after a ring that could not sound comes the next one.
HEAR_S, HEARS_S = 0.5, 2.0  # So often it is asked what was said so lately.
SOON_S = 15.0  # So long before it rings its light and the ear for «стоп» get ready.
PHRASE_S = 20.0  # A ring waits while somebody talks to the station, but never longer.
ECHO_S = 5.0  # The «стоп» that ended a ring may arrive once more, as a phrase.
LATE_S = 3600.0  # What came due while this program was down still rings, if not later than this.
MOST = 100  # As stock Alice's `alarmCountLimit`.
ALARM = "alarm "  # Begins the key of an alarm; then come its time and how often it comes.
LOUDEST = "loudest "  # An entry that is never due: the level to which an alarm rises.
# Another one: which alarm, or none for the next ones, what it plays instead of the ring, in the
# words that find it, and how she calls that.
SOUND = "sound "
Sound = tuple[str, str]
SNOOZE_S = 600  # «Дай поспать».

# A lone «стоп» is often written «сток». «Выключи свет» must not end a ring.
STOP = re.compile(r"\b(?:сто[пк]|хватит|замолчи|прекрати|остановись|выключись)\b"
                  r"|^(?:вега |vega )?(?:выключи|отключи|останови|отмени|убери)"
                  r"(?: таймер| будильник| звук| сигнал)?$")
# What one that plays something understands, too.
OFF = re.compile(r"(?:вега |vega )?(?:выключи|отключи|останови|выруби|убери) (?:это )?"
                 r"(?:радио|песню|мелодию)")
CANCEL = {"отмени", "отключи", "выключи", "удали", "убери", "сними", "сбрось"}
ASK = {"какие", "какой", "сколько", "когда", "есть", "стоит", "стоят", "покажи", "проверь"}
PLAIN = {"вега", "vega", "поставь", "заведи", "включи", "установи", "сделай", "создай", "добавь",
         "разбуди", "разбудить", "разбудишь", "меня", "мне", "нас", "еще", "один", "все", "всех",
         "мой", "мои", "пожалуйста", "время", "который", "тот", "переведи", "перенеси",
         "передвинь", "измени", "сдвинь", "подвинь", "отложи"}
DAY = re.compile(rf"\b(?:завтра|послезавтра|числа|{'|'.join(moments.DAYS + moments.MONTHS)})\b")
# «Отмени завтрашнее напоминание», «субботний будильник».
_DAYS = {"понедельничн": "в понедельник", "вторничн": "во вторник", "четвергов": "в четверг",
         "пятничн": "в пятницу", "субботн": "в субботу", "воскресн": "в воскресенье"}
ITS_DAY = re.compile(rf"\b(?:((?:после)?завтра|сегодня)шн|({'|'.join(_DAYS)}))\w+")
_FROM_DAY = re.compile(rf"\bсо? ({moments._any(moments._OF_DAY)}) (?=на )")
_PARTS = {"утренн": range(4, 12), "дневн": range(12, 18), "вечерн": range(18, 24),
          "ночн": (22, 23, *range(4))}
ITS_PART = re.compile(rf" ?\b({'|'.join(_PARTS)}|ближайш|следующ)(?:[иыо]й|[ео]го|[ие]е|ые)\b")
MOVE = {"переведи", "перенеси", "передвинь", "измени", "сдвинь", "подвинь", "отложи"}
WAY = re.compile(r" ?\b(?:по)?(?:(раньше|назад)|позже|позднее|вперед)\b")
# Whoever is woken, the same rings: «разбуди Сашу в семь».
WHOM = re.compile(
    r"\b(разбуди(?:те)?) (?!меня|мне|нас|сегодня|завтра|послезавтра|через|утра"
    rf"|(?:{moments._any(moments.DAYS)})\b"
    r"|(?:музык|песн|мелод|радио|сказк))(?:(?:мо|тво|наш)\w+ )?\w+(?:[уюаяь]|ей|их|ее|его)(?!\w)")
# What for, and who else gets up.
BESIDE = re.compile(
    r" (?:в (?:школу|сад(?:ик)?|институт|университет|колледж|аэропорт|бассейн)"
    r"|на (?:работу|учебу|смену|тренировку|занятия|экзамен|поезд|самолет|электричку|автобус"
    r"|рыбалку|дачу)"
    r"|к (?:завтраку|врачу|зубному|первому уроку|первой паре))\b"
    r"|(?<= нас) с (?!музык|песн|мелоди|радио|звук|сигнал)\w+(?:ой|ей|[оеё]м|ью)\b")
LATE = re.compile(r" чтобы? (?:(?:я|мы|мне|нам) )?не (?:просп|опозд)\w+")
# No time that she knows.
VAGUE = re.compile(r" ?\b(?<!не )(?:как можно )?(?:(?:по)?раньше|рано|попозже|под утро)\b")
# «Разбуди меня завтра как обычно», «поставь такой же будильник на завтра».
SAME = re.compile(r" ?\b(?:(?:точно )?так же|(?:такой|тот) же|как (?:обычно|всегда|сегодня|вчера)"
                  r"|в (?:то|это|такое|обычное) (?:же )?(?:самое )?время)\b")
WEEKEND = re.compile(r"\b(?:на|в) (?:эт\w+ |ближайш\w+ )?выходны[ех]\b(?: дни)?")
ORDER = "первый", "второй", "третий", "четвертый", "пятый"
OF = moments.OF | {"выходных": "по выходным", "будней": "по будням"} | dict(  # Behind «кроме».
    zip(moments.HALF, ORDER, strict=False))
PARTS = {"утра", "дня", "вечера", "ночи"}
LAST = "последний"
LEFT = {"на", "в", "с", "к", LAST}  # What may remain of a phrase that was understood.
SNOOZE = re.compile(r"\b(?:дай|можно|хочу)\b.*\b(?:поспать|полежать)\b|\bотложи\b"
                    r"|\b(?:пере|с|по)(?:неси|двинь)\b.* (?:минут\w*|полчаса|час)\b"
                    r"|\bразбуди\w* .*(?:позже|через)\b"
                    r"|\bеще (?:(?!таймер|будильник|раз\b)\w+ ){0,3}"
                    r"(?:минут\w*|полчас\w*|час\w*|чуть чуть|немно\w+|чуток)"
                    r"(?: (?:и|поспать|полежать|посплю|встаю|встану|пожалуйста))*$")
_ALARM = r"будильник(?:а|е|у|и|ов|ах)?"
_ITS = r"(?:(?:друг|нов)\w+ )?(?:музык[уа]|мелоди[юя]|звук|сигнал|песн[юя])"
_SET = rf"(?:(?:{'|'.join(PLAIN)}|{_ALARM}|хочу|можешь) )*"
_PUT = (r"(?:(?:мне|нам|хочу|можешь|давай|поставь|поставить|включи|установи|сделай|смени|поменяй"
        r"|измени|замени|верни|пусть|будет) )++")
_NO = r"(?!громк|врем|таймер|повтор|назван|имя)"
# How it is said what an alarm shall play, once its time is cut out; whether nothing else can be
# meant; and whether that is for the alarms that stand already.
WAYS = [(re.compile(way), sure, stands) for way, sure, stands in (
    (rf"{_SET}под (?!утро|вечер|ночь|нов\w+ год|рождество|конец|назван|имен)(.+)", True, False),
    (rf"{_SET}со? ((?:музык|песн|мелоди|радио|звук|сигнал|колыбельн|шум|пени)\w*.*)", True, False),
    (rf"{_PUT}(?:{_ITS} (?:(?:на|для) )?|(?:на|для) ){_ALARM} (?:на )?{_NO}(.+)", True, True),
    (rf"{_PUT}({_ITS}) {_ALARM}", True, True),
    (rf"{_PUT}{_NO}(.+) (?:на|для) (?:{LAST} )?{_ALARM}", True, True),
    (rf"{_PUT}(.+) {_ALARM}", False, False), (rf"{_SET}(?:со? )?(.+)", False, False))]
USUAL = re.compile(r"(?:но )?(?:(?:обычн|стандартн|прежн|стар)\w+"
                   r"(?: (?:звук|сигнал|звонк|музык|мелоди|песн)\w*)?"
                   r"|без (?:музыки|радио|мелодии|песни))")
RESET = re.compile(
    r"(?:убери|сними|удали|выключи|отключи|отмени|сбрось) (?:"
    rf"(?:музык[уа]|мелоди[юя]|песн[юя]|радио)(?: \w+)*? (?:(?:на|из|для) )?{_ALARM}"
    rf"|(?!звук|сигнал)(?:\w+ )+со? {_ALARM})")
AGAIN = re.compile(r"верни (?:обычн|стандартн)\w+ (?:звук|сигнал|мелодию)")
ASKS = re.compile(r"\bкак(?:ая|ой|ое) (?:\w+ )?(?:музыка|мелодия|песня|звук|сигнал|радио)\b"
                  r"|\bчто (?:играет|звучит) на\b|\bпод (?:что|какую)\b(?! (?:нибудь|то|либо)\b)")
WHEN = "На какое время поставить будильник?"
NONE = "На этой станции будильников нет."
UNSAVED = "Не могу сохранить будильник, он не поставлен."
PASSED = "Это время уже прошло."


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold().replace("ё", "е"))


def _often(key: str) -> str:
    """How often this alarm comes: «» is once."""
    return key[len(ALARM):].partition(" ")[2]


def on_its_day(said: str) -> str:
    """«Субботний» as «в субботу»."""
    return ITS_DAY.sub(lambda found: found[1] or _DAYS[found[2]], said)


def of_day(said: str) -> tuple[str, str] | None:
    """The day of what is to be moved, «субботний» or «с субботы на …», and the rest."""
    if found := ITS_DAY.search(said):
        day = on_its_day(found[0])
    elif found := _FROM_DAY.search(said):
        day = f"в {moments.DAYS[moments._OF_DAY[found[1]]]}"
    else:
        return None
    return day, " ".join((said[:found.start()] + said[found.end():]).split())


def _shift(said: str) -> tuple[int, str] | None:
    """The seconds of «на полчаса раньше», below zero for that, and the phrase without them.
    Without such a word «на восемь часов» is a time, but nobody rises «на два часа»."""
    way = WAY.search(said)
    before, *parts = re.split(r"(?:^| )на ", WAY.sub("", said))
    for part in reversed(parts):
        lasts = moments.duration(part)
        if lasts and lasts[1].split(" ")[0] not in PARTS and (
                way or part in {"час", "два часа", "три часа"}
                or not moments.clock(part.split())):
            others = [f"на {each}" for each in parts if each is not part]
            return (-lasts[0] if way and way[1] else lasts[0],
                    " ".join(filter(None, [before, *others, lasts[1]])))
    return None


def _entry(key: str, sound: Sound) -> str:
    return "\t".join((f"{SOUND}{key}", *sound))


def _under(sound: Sound | None) -> str:
    return f" под {sound[1]}" if sound else ""


def saved(path: Path, content: object) -> bool:
    """Whether it is on disk now, whole: a power cut must not leave an empty file."""
    draft = path.with_suffix(".new")
    try:
        with draft.open("w") as file:
            draft.chmod(0o600)  # Nobody else's to read.
            json.dump(content, file)
            file.flush()
            os.fsync(file.fileno())
        draft.replace(path)
    except OSError:
        return False
    return True


_LAST_DAY = re.compile(r"<(\d{4}-\d\d-\d\d)")
_COMES = re.compile(
    rf"({ALARM}|)(\d{{4}}-\S+) ((?:day|week|month|year)(?:<\S+)?|\d\S*)(?!\S)")


class Kept:
    """What one station must not forget, by name and time, in a small private file."""

    def __init__(self, path: Path, log: Callable[..., None], now: Callable[[], float],
                 late: float) -> None:
        self.path, self.log, self.now, self.late = path, log, now, late
        self.lock = threading.Lock()
        self.due: dict[str, float] = {}  # Replaced, never changed: any thread may read it.
        self.newest: set[str] = set()  # What was asked for last, maybe several at once.
        try:
            self.due = {key: float(due) for key, due in json.loads(path.read_text()).items()}
            self.miss()
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError):
            log("unreadable", file=path.name)

    def change(self, drop: set[str], add: dict[str, float] | None = None) -> bool:
        """Whether it is on disk. If not it is due all the same, but not after a restart."""
        add = {key: due for key, due in (add or {}).items() if not (  # «Каждый день до пятницы».
            (end := _LAST_DAY.search(key)) and due < math.inf
            and f"{datetime.fromtimestamp(due):%Y-%m-%d}" > end[1])}
        with self.lock:
            self.newest = {*add} - {*self.due} or self.newest
            # What comes again keeps its place: the last one stays the last.
            self.due = {key: add.get(key, due) for key, due in self.due.items()
                        if key not in drop or key in add} | add
            if saved(self.path, self.due):
                return True
            self.log("not saved", file=self.path.name)
            return False

    def latest(self, kind: str = "") -> set[str]:
        """What was asked for last: «отмени последний будильник»."""
        keys = [key for key in self.due if key.startswith(kind)]
        return self.newest.intersection(keys) or {*keys[-1:]}

    def each(self, keys: Iterable[str], move: Callable[[], object]) -> None:
        """That done with every one of these as if it were the last one. Afterwards all are."""
        moved = set[str]()
        for key in [*keys]:
            self.newest = {key}
            move()
            moved |= self.newest
        self.newest = moved

    def miss(self) -> None:
        if missed := {key for key, due in self.due.items() if due <= self.now() - self.late}:
            self.log("came due too long ago", count=len(missed))
            self.over(missed)

    def over(self, keys: set[str]) -> bool:
        """These have had their time. What comes again is due then."""
        now, again = datetime.fromtimestamp(self.now()), {}
        for key in keys:
            if match := _COMES.match(key):
                first = datetime.fromisoformat(match[2])
                again[key] = moments.following(first, match[3], now).timestamp()
        return self.change(keys, again)

    def spared(self, key: str, since: datetime, until: datetime,
               due: float = 0.0) -> dict[str, float] | None:
        """What is left of what comes again if it does not come between these: each that comes
        before that stands by itself. None if it does not come then, or only in a long time."""
        if not (match := _COMES.match(key)):
            return None
        at, first, often = datetime.fromtimestamp(due or self.due[key]), match[2], match[3]
        left = dict[str, float]()
        while at < since and len(left) < 31:
            once = f"{match[1]}{at.isoformat()}{' once' * (not match[1])}{key[match.end():]}"
            left[once] = at.timestamp()
            at = moments.following(datetime.fromisoformat(first), often, at)
        if not since <= at < until or moments.over(often, at):
            return None
        while at < until:
            at = moments.following(datetime.fromisoformat(first), often, at)
        return {**left, key: at.timestamp()}


class Alarms(Kept):
    """What one station has to ring for, and the ringing.

    `play` rings once on that station, and is told for how long an alarm has rung, or None for a
    timer; `silence` ends that sound. `attentive` has its light and its ear ready from shortly
    before, `hear` tells what was said there in the last so many seconds, `busy` whether somebody
    is talking with it right now. `finds` knows what an alarm may play: the words to find it by
    again and how she calls that, None if it is nothing or, if nothing else can be meant, why not.
    """

    def __init__(self, path: Path, play: Callable[[float | None], object],
                 silence: Callable[[], None],
                 attentive: Callable[[], AbstractContextManager[None]],
                 hear: Callable[[float], str], busy: Callable[[], bool],
                 log: Callable[..., None], closing: threading.Event,
                 now: Callable[[], float] = time.time,
                 finds: Callable[[str, bool], Sound | str | None] | None = None) -> None:
        super().__init__(path, log, now, LATE_S)
        self.play, self.silence, self.attentive = play, silence, attentive
        self.hear, self.busy, self.finds = hear, busy, finds
        self.closing = closing
        self.hushed = -ECHO_S

    def said(self, text: str) -> str | None:
        """The answer to a phrase, "" if it needs none, None if the hub is to answer it. After a
        question the phrase may be said again with the reply behind it."""
        words = _words(text)
        phrase, sound = " ".join(words), self.wakes
        if STOP.search(phrase) or sound and OFF.fullmatch(phrase):
            if self.ringing:
                self.hush("stopped by a phrase")
                return ""
            if (time.monotonic() - self.hushed < ECHO_S
                    and not re.search("таймер|будильник", phrase)):
                return ""
        now = datetime.fromtimestamp(self.now())
        rings = any(key.startswith(ALARM) for key in self.ringing)
        if rings and SNOOZE.search(phrase):
            seconds = (moments.duration(phrase) or (SNOOZE_S, ""))[0]
            self.hush("snoozed")
            return (f"Хорошо, разбужу через {moments.length(seconds)}."
                    if self.add(now + timedelta(seconds=seconds), "", sound=sound) else UNSAVED)
        named = " ".join(words[words[:1] in (["вега"], ["vega"]):])
        if (answer := timers.said(self, named)) is not None:
            return answer
        if RESET.fullmatch(named) or AGAIN.fullmatch(named) and self._sounds():
            if not rings:
                return self.tune(None)
            self.hush("stopped by a phrase")
            return ""
        if not any(word.startswith(("будильник", "разбуд")) for word in words):
            return None
        if soon := moments.ahead(named, now):
            sound = self.sound()
            if soon.due > now and not self.add(soon.due, soon.every, sound=sound):
                return UNSAVED
            return PASSED if soon.due <= now else (
                f"Разбужу {moments.spoken(soon.due, soon.every, now)}{_under(sound)}.")
        lead, order, behind = LATE.sub("", named).partition("разбуди")
        named = WHOM.sub(r"\1", f"{lead}{order}{BESIDE.sub('', behind)}")
        if MOVE.isdisjoint(words) and _shift(named) is None:
            named = VAGUE.sub("", named).strip()
        if (usual := SAME.sub("", named)) != named and {*MOVE, *CANCEL}.isdisjoint(words):
            hours = {moments.hours(datetime.fromisoformat(key.split()[1])) for key in (
                [key for key in self.newest if key.startswith(ALARM)] or self.alarms())}
            if len(hours) == 1 and moments.understood(usual, now, alarm=True)[1] is None:
                usual += f" в {hours.pop()}"
            named = usual.strip()
        words, old = named.split(), ""
        if not MOVE.isdisjoint(words) and (cut := moments.behind("с", named) or of_day(named)):
            old, named = cut  # «С семи на восемь».
        rest = on_its_day(" ".join(
            word for word in named.replace(" тот что ", " ").split() if word not in PLAIN | CANCEL
            and not word.startswith("будильник")))
        if re.search(r"громкост\w* (?:(?:у|для|звука) )*будильник|будильник (?:по)?(?:громче|тише)"
                     r"|(?:громче|тише) будильник", phrase):
            return self.volume(rest)
        if ASKS.search(phrase):
            return self.tuned()
        if not CANCEL.isdisjoint(words):
            return self.cancel(rest, not {"все", "оба"}.isdisjoint(words), now)
        stand = self.alarms()
        if "осталось" in words and stand:
            left = round(min(stand.values()).timestamp() - self.now())
            return f"До будильника {moments.length(left, within=True)}."
        if not ASK.isdisjoint(words) and "разбуди" not in words:
            return self.standing()
        moves = not MOVE.isdisjoint(words)
        shift = _shift(rest) if moves or WAY.search(rest) else None
        if (moves or shift) and not rings and (moved := self.move(old, rest, shift, now)):
            return moved
        if not moves:
            rest = re.sub(r"^(?:два|три|пару|второй|третий|новый|другой) ", "", rest)
        rest, end = not moves and moments.ends(rest) or (rest, None)
        rest = moments.steady(rest)
        but = " а " in rest  # «… а по выходным в девять».
        what, at, every = moments.understood(rest, now, alarm=True)
        plays = None
        rest, also = moments.also(rest, now) if but else (rest, "")  # Behind «под радио джаз».
        sunday = now.weekday() == 5 and now.hour > 11  # At the end of it only one day is left.
        rows = moments.apart(WEEKEND.sub(
            "в воскресенье" if sunday else "в субботу и в воскресенье", rest), alarm=True)
        rows += moments.apart(also, alarm=True) if also else []
        if (len(rows) > 1 or WEEKEND.search(rest)) and not rings and not moves:
            read = [moments.understood(each, now, alarm=True) for each in rows]
            read = moments.instead(read) if but else read
            heard = [left for left, *_ in read if left]
            if heard and len({*heard}) == 1 and not LEFT.issuperset(heard[0].split()):
                plays = self._musical(heard[0], now)
                read = [("", *each[1:]) for each in read] if isinstance(plays, tuple) else read
            times = [(when, moments.to(end, when, often or "day", now) if end else often)
                     for left, when, often in read if when and LEFT.issuperset(left.split())]
            if not any(when for _, when, _ in read) and all(
                    LEFT.issuperset(left.split()) for left, *_ in read):
                return WHEN
            if not any(often for _, often in times):
                times.sort()
            if len(times) == len(rows):
                sound = plays[0] if isinstance(plays, tuple) else self.sound()
                before = {*self.due}
                if not all(self.add(*each, sound=sound) for each in times):
                    return UNSAVED
                self.newest = {*self.due} - before
                day = [when.replace(hour=0, minute=0) for when, often in times[1:] if not often]
                if but and day:  # «Каждый день в семь, а завтра в девять».
                    key = f"{ALARM}{times[0][0].isoformat()} {times[0][1]}"
                    if kept := self.spared(key, day[0], day[0] + timedelta(days=1)):
                        self.change({key}, kept)
                told = moments.together((moments.spoken(*each, now) for each in times), but)
                return f"Разбужу {told}{_under(sound)}."
        if not LEFT.issuperset(what.split()):
            plays = self._musical(re.sub(r" ?\bпожалуйста\b", "", named), now)
            if plays is None or isinstance(plays, str):
                return plays
            sound, at, every = plays
        if at is None:
            return WHEN
        every = moments.to(end, at, every or "day", now) if end else every
        gone: set[str] = set()
        if rings:
            self.hush("moved")
        elif moves and stand:
            if len(stand) > 1:
                return f"{self.standing()} Отмените ненужный и поставьте новый."
            gone = set(stand)
            every = every or _often(*gone)
        elif plays is None:
            sound = self.sound()
        if not self.add(at, every, gone, sound):
            return UNSAVED
        return f"Разбужу {moments.spoken(at, every, now)}{_under(sound)}."

    def which(self, said: str, now: datetime, *, clock: bool = True,
              ) -> tuple[dict[str, datetime], datetime | None]:
        """The alarms that «на семь», «по будням», «завтра», «на выходные» or «первый» means, and
        until when if it is only for these days."""
        _, at, every = moments.understood(said, now, alarm=True)
        words, stand = said.split(), [*self.alarms().items()]
        day = now if "сегодня" in words else None if every or not DAY.search(
            said) else moments.understood(said, now)[1]
        since, until = datetime.min, None
        if day is not None:
            since = day.replace(hour=0, minute=0, second=0, microsecond=0)
            until = since + timedelta(days=1)
        elif not every and (within := moments.within(said, now)):
            _, since, until = within
        for number, name in enumerate(ORDER):
            if name in words:
                stand = stand[number:number + 1]
        if LAST in words:
            stand = [each for each in stand if each[0] in self.latest(ALARM)]
        if part := ITS_PART.search(said):  # «Утренний», «ближайший».
            hours = _PARTS.get(part[1], range(24))
            stand = [each for each in stand if each[1].hour in hours]
            stand = stand if part[1] in _PARTS else stand[:1]
        return {key: due for key, due in stand
                if (at is None or not clock or (due.hour, due.minute) == (at.hour, at.minute))
                and since <= due < (until or datetime.max)
                and (not every or every == _often(key))}, until

    def move(self, old: str, said: str, shift: tuple[int, str] | None, now: datetime,
             begin: datetime | None = None) -> str | None:
        """«С семи на восемь», «по будням на полчаса раньше», «на десять на семь»: the last after
        the question which one. None if there is more in it, or nothing to be moved to a time.
        «Две недели» are counted from when it begins, or from that time."""
        whole = said
        said, end = (said, None) if shift or old else moments.ending(said, now)
        stand, new = self.alarms(), "" if shift else said
        if not stand:
            return NONE if shift else None
        rows = [] if shift or old else moments.apart(said, alarm=True)
        if len(rows) == 2:
            old, new = rows if self.which(rows[0], now)[0] else reversed(rows)
        elif shift:
            old = old or shift[1]
        chosen, once = self.which(old, now) if shift or old else self.which(said, now, clock=False)
        if not chosen and old and (day := moments.within(old, now)):
            once, chosen = day[2], {  # «Субботний», if it rings every day.
                key: datetime.combine(day[1], due.time()) for key, due in stand.items()
                if self.spared(key, *day[1:]) is not None}
        if not (chosen or old):  # Another day than its own is a new one.
            chosen, once = self.which(LAST, now)[0] if LAST in said.split() else stand, None
        if not (LEFT | {*ORDER}).issuperset(" ".join(
                moments.understood(ITS_PART.sub("", each), now, alarm=True)[0]
                for each in (old, new)).split()):
            return None
        if len(chosen) > 1 and LAST in said.split() and (
                shift or moments.understood(new, now, alarm=True)[1] is None):
            last = max(chosen.values())
            self.each(chosen, lambda: self.move("", whole, shift, now, last))
            return self.standing(self.newest)  # «И так каждый день», «на час позже».
        if len(chosen) != 1:
            return (f"{self.standing()} Какой перенести?" if chosen
                    else f"Такого будильника нет. {self.standing()}")
        ((key, due),) = chosen.items()
        often, sound, dated = _often(key), self.sound(key), DAY.search(new) or "сегодня" in new
        _, at, every = moments.understood(new, now, alarm=True)
        if shift:
            at = due + timedelta(seconds=shift[0])
        elif at is None:
            _, then, every = moments.understood(new, now)
            if then is None or once and often or not (dated or every):
                return "На какое время перенести будильник?"
            at = due if str(due.weekday()) in moments.by_day(every) else datetime.combine(
                then, due.time())  # «И так каждый день».
        elif not (every or dated) and (often or due - now > timedelta(days=1)):
            at = datetime.combine(due, at.time())
        # «По будням», but only that one: the others stay.
        single = bool(often) and (once is not None or bool(dated) and not every and (
            often == "day" or often.isdigit()))
        every = "" if single else every or often
        every = moments.to(end, begin or at, every, now) if end else every
        if at <= now and every:
            at = moments.following(at, every, now)
        if at <= now:
            return "Это время уже прошло."
        if not self.add(at, every, () if single else {key}, sound):
            return UNSAVED
        if single:  # «Завтрашний на девять», «на послезавтра на девять».
            that = (due if once else at).replace(hour=0, minute=0, second=0, microsecond=0)
            self.change({key}, self.spared(key, that, that + timedelta(days=1)) or {
                key: moments.following(due, often, due).timestamp()})
        return f"Разбужу {moments.spoken(at, every, now)}{_under(sound)}."

    def _musical(self, phrase: str,
                 now: datetime) -> str | tuple[Sound | None, datetime | None, str] | None:
        """What an alarm is to play, when and how often, or the answer if that is all. None if
        nobody here knows what is meant."""
        left, at, every = moments.understood(phrase, now, alarm=True)
        for way, sure, stands in WAYS:
            if (found := way.fullmatch(left)) is None:
                continue
            sound = None
            if USUAL.fullmatch(found[1]):
                stands = True
            elif self.finds is None or (sound := self.finds(found[1], sure)) is None:
                continue
            if isinstance(sound, str):
                return sound
            if not stands or at is not None:
                return sound, at, every
            return self.tune(sound, self.latest(ALARM) if LAST in phrase.split() else None)
        return None

    def _sounds(self, of: Iterable[str] | None = None) -> set[str]:
        """The entries of what these alarms play, or any."""
        return {key for key in self.due if key.startswith(SOUND) and (
            of is None or key[len(SOUND):].partition("\t")[0] in of)}

    def sound(self, of: str = "") -> Sound | None:
        """What this alarm plays, or the next ones, None for the usual ring."""
        for key in self._sounds({of}):
            _, words, said = key.split("\t", 2)
            return words, said
        return None

    @property
    def wakes(self) -> Sound | None:
        """What the alarm plays that rings now."""
        return next(filter(None, map(self.sound, sorted(self.ringing))), None)

    def tune(self, sound: Sound | None, of: set[str] | None = None) -> str:
        """These alarms, or else all that stand, play this from now on, or the next ones if there
        are none. Without a sound all of them ring as usual."""
        every = not of
        of = of or {*self.alarms()} or {""}
        if every and self.sound():
            of.add("")
        self.change(self._sounds(of if sound else None),
                    {_entry(key, sound): math.inf for key in of} if sound else None)
        return self.tuned()

    def tuned(self) -> str:
        if any(map(self.sound, self.alarms())):
            return self.standing()
        return (f"Следующие будильники будут{_under(self.sound())}." if self.sound()
                else "На будильнике стандартный звук.")

    def change(self, drop: set[str], add: dict[str, float] | None = None) -> bool:
        """What an alarm plays goes with it."""
        return super().change(drop | self._sounds(drop - (add or {}).keys()), add)

    def spared(self, key: str, since: datetime, until: datetime,
               due: float = 0.0) -> dict[str, float] | None:
        left, sound = super().spared(key, since, until, due), self.sound(key)
        return left | {_entry(each, sound): math.inf for each in left if each != key} if (
            left and sound) else left

    def standing(self, of: set[str] | None = None) -> str:
        now = datetime.fromtimestamp(self.now())
        told = [(moments.spoken(at, _often(key), now), _under(self.sound(key)))
                for key, at in self.alarms().items() if of is None or key in of]
        alarms = [moments.together(time for time, _ in row) + under for (_, under), row in groupby(
            told, lambda each: (each[0].rpartition(" в ")[0], each[1]))]
        return f"Разбужу {'; '.join(alarms)}." if alarms else NONE

    def tonight(self) -> str:
        """When somebody who goes to bed now will be woken, if at all."""
        now = datetime.fromtimestamp(self.now())
        at = next(iter(self.alarms().values()), None)
        return (f"Разбужу {moments.spoken(at, '', now)}."
                if at is not None and at - now < timedelta(hours=14) else "")

    def alarms(self) -> dict[str, datetime]:
        return {key: datetime.fromtimestamp(due) for key, due in
                sorted(self.due.items(), key=lambda item: item[1]) if key.startswith(ALARM)}

    def add(self, at: datetime, every: str, instead: Iterable[str] = (),
            sound: Sound | None = None) -> bool:
        key = f"{ALARM}{at.isoformat()} {every}".rstrip()
        gone = {*instead, key} & self.due.keys()
        old = {key: self.due[key] for key in gone | self._sounds(gone)}
        plays = {_entry(key, sound): math.inf} if sound else {}
        if len(self.due) < MOST and self.change(set(old), {key: at.timestamp()} | plays):
            return True
        self.change({key}, old)
        return False

    def cancel(self, said: str, every: bool, now: datetime) -> str:
        """«На семь и на восемь», «все, кроме девяти тридцати»."""
        stand = self.alarms()
        said, but, spared = said.partition("кроме ")
        rows = moments.apart(" ".join(OF.get(word, word) for word in spared.split()) or said,
                             alarm=True)
        found = [self.which(row, now) for row in rows]
        if not but and (paused := self._paused(rows, [keys for keys, _ in found], now)):
            return paused
        if before := None if but else moments.behind("до", said):  # «Не буди меня до десяти».
            at = moments.understood(f"{before[1]} в {before[0]}", now, alarm=True)[1]
            if at and at.hour < 5 and before[0].split()[-1] not in PARTS:
                at += timedelta(hours=12)
            rows = [said]
            found = [({key: due for key, due in stand.items() if at and due < at}, at)]
        named = {key for keys, _ in found for key in keys}
        if but and all(keys for keys, _ in found):
            named = stand.keys() - named
        elif but:
            named = set()
        elif not (every or before or LAST in said.split()) and max(
                len(keys) for keys, _ in found) > 1:
            return f"{self.standing()} Какой отменить?"
        if not named:
            return ("Такого будильника нет. " if stand else "") + self.standing()
        chosen = {key: at for key, at in stand.items() if key in named}
        # «По будням», but not tomorrow: only that one.
        dated = {key: only for keys, only in found if only and not but for key in keys}
        self.change(named, {
            key: moments.following(at, _often(key), dated[key] - timedelta(seconds=1)).timestamp()
            for key, at in chosen.items() if key in dated and _often(key)})
        told = moments._listed([moments.spoken(at, "" if key in dated else _often(key), now)
                                for key, at in chosen.items()])
        missing = "".join(f" {row[0].upper()}{row[1:]} его нет."
                          for row, (keys, _) in zip(rows, found, strict=True) if not keys)
        if len(chosen) == 1:
            return f"Будильник {told} отменён.{missing}"
        return ("Все будильники отменены." if len(chosen) == len(stand) and not dated
                else f"Будильники {told} отменены.{missing}")

    def _paused(self, rows: list[str], found: list[dict[str, datetime]], now: datetime) -> str:
        """«Не буди меня до понедельника», «на выходных»: what comes again is left out only then.
        "" if that is about alarms that are found without it."""
        stand = self.alarms()
        spans = [(row, *span) for row in rows if (
            span := moments.pause(row, now, min(stand.values(), default=now)))]
        till = any(re.match("до|вплоть", words) for _, words, _, _ in spans)
        if len(spans) < len(rows) or not (till or any(
                not keys and any(self.spared(key, since, until) for key in stand)
                or not moments.within(row, now) and not moments.understood(row, now, alarm=True)[1]
                for (row, _, since, until), keys in zip(spans, found, strict=True))):
            return ""  # «На два дня» may be a time.
        done = False
        for row, words, since, until in spans:
            left, gone = dict[str, float](), set[str]()
            meant = self.which(" ".join(row.replace(words, " ").split()), now)[0]
            if LAST in row.split() and not any(
                    self.spared(key, since, until) or since <= meant[key] < until for key in meant):
                meant = stand  # «Каждый день в семь», «а по выходным в девять», «а завтра не надо».
            for key, due in meant.items():
                rest = self.spared(key, since, until)
                if rest is not None or not _often(key) and since <= due < until:
                    left |= rest or {}
                    gone.add(key)
            done = bool(gone and self.change(gone, left)) or done
        if not done:
            return ("Такого будильника нет. " if stand else "") + self.standing() if till else ""
        told = moments._listed([moments.then(words) for _, words, _, _ in spans])
        return f"Хорошо, {told} не разбужу."

    @property
    def loudest(self) -> int:
        """The level to which an alarm rises, 7 if nobody has chosen another."""
        return next((int(key[len(LOUDEST):]) for key in self.due if key.startswith(LOUDEST)),
                    loudness.LAST)

    def volume(self, phrase: str) -> str:
        """«Поставь громкость будильника на пять», «будильник погромче»."""
        found = re.search(rf"\b(?:(?:по)?(?:громче|тише)|максим\w+|минимум|{moments.COUNT})(?!\w)",
                          phrase)
        if found:
            said = found[0].removeprefix("по")
            level = {"громче": min(self.loudest + 1, 10), "тише": max(self.loudest - 1, 1),
                     "минимум": 1}.get(said) or (10 if said.startswith("макс") else int(
                         moments.NUMBERS.get(said, said)))
            if not 1 <= level <= 10:
                return "Громкость будильника бывает от одного до десяти."
            self.change({key for key in self.due if key.startswith(LOUDEST)},
                        {f"{LOUDEST}{level}": math.inf})
        return f"Громкость будильника {moments._spell(self.loudest)}."

    @property
    def ringing(self) -> set[str]:
        """The keys of all that rings now."""
        return {key for key, due in self.due.items() if due <= self.now()}

    @property
    def soon(self) -> bool:
        return any(due <= self.now() + SOON_S for due in self.due.values())

    def hush(self, why: str) -> None:
        """Ends what rings now; what is due later stays."""
        self.log(why)
        self.hushed = time.monotonic()
        self.over(self.ringing)
        self.silence()

    def run(self) -> None:
        """The clock, in a thread of its own."""
        while not self.closing.wait(0.2):
            if self.soon:
                with self.attentive():
                    while self.soon and not self.closing.wait(0.02):
                        if self.ringing:
                            over = threading.Event()
                            threading.Thread(target=self.listen, args=(over,), daemon=True).start()
                            self.ring()
                            over.set()

    def ring(self) -> None:
        """Over and over, until somebody says «стоп», but never for ever."""
        self.log("ringing")
        came, began = time.monotonic(), None
        while (ringing := self.ringing) and not self.closing.is_set():
            now = time.monotonic()
            elapsed = 0.0 if began is None else now - began  # A station that is off has not rung.
            if elapsed > RING_S or began is None and now - came > LATE_S:
                return self.hush("nobody stopped it")
            try:
                self.play(elapsed if all(key.startswith(ALARM) for key in ringing) else None)
                began = now if began is None else began
                spoken = time.monotonic()
                while self.ringing and self.busy() and time.monotonic() - spoken < PHRASE_S:
                    if self.closing.wait(0.05):
                        return
            except Exception as error:  # Whatever failed, the next ring may be heard.
                self.log("ring failed", error=type(error).__name__)
            self.closing.wait(now + PAUSE_S - time.monotonic())

    def listen(self, over: threading.Event) -> None:
        """What is said while it rings: the ear beside it knows fewer words, and misses many a
        «стоп» over that sound."""
        began, fails = time.monotonic(), False
        while not over.wait(HEAR_S):
            if not self.ringing:
                began = time.monotonic()  # The «стоп» that ended one does not end the next.
            if not self.ringing or self.busy():
                continue
            try:
                said = self.hear(min(time.monotonic() - began, HEARS_S))
            except Exception as error:
                if not fails:
                    self.log("not heard", error=type(error).__name__)
                fails = True
            else:
                if STOP.search(" ".join(_words(said))) and self.ringing:
                    self.hush("stopped")
