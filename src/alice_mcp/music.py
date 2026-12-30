"""Radio and the home's own music on a station, without Yandex: what is asked for, and its player.

It sounds beside stock Alice, who knows nothing of it. So this listens to what her program notes in
its log: while she is called, thinks or speaks the music is softer, what she begins to play takes
its place, and the button of a Mini 3 or Mini 3 Pro is meant for whatever was played last.
"""

from __future__ import annotations

import contextlib
import math
import queue
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from http.client import HTTPException
from typing import TYPE_CHECKING, Any

from alice_mcp import decoder, moments, radio, songs, voice_player
from alice_mcp.core import SafetyError

if TYPE_CHECKING:
    from alice_mcp.shows import Shows

SOFTER = 20  # Decibels: as far as stock Alice turns down her own music.
SILENT = 100
PIECE = decoder.RATE // 5  # Bytes: a tenth of a second.
AGAIN_S = 5.0  # After so long «назад» is the beginning of a song and not the one before it.
# What breaks off begins anew after these pauses, and is given up after the last one, or if it has
# not begun at all so long after it was asked for.
WAITS, NEVER_S, STEADY_S = (0, 1, 3, 10, 30), 10.0, 20.0
BEGINS_S = 5.0  # A station that takes longer to say anything is left for its next address.
SLOW_S = 15.0  # The archive of the shows takes its time.
SPOKEN = {"tale", "part", "episode"}
PRESSED_S = 3.0  # What Alice plays because of the button has begun by then,
CALLED_S = 10.0  # and what she was told after her name is known.
KEEP_S, TICK_S = 30.0, 0.5
EVENTS = re.compile(
    rb"onAliceStateChanged: (?P<state>[A-Z]+)|(?P<called>onPhraseSpotted: )"
    rb"|(?P<stopped>Parsed frames=\[personal_assistant\.scenarios\.player\.(?:pause|stop))"
    rb"|(?P<pressed>Button click: activate\b)|(?P<hers>Music session changed to player_start)"
    rb"|Command phrase spotted: (?P<spotted>.+)")

_POLITE = r"(?:(?:а|ну|и|вега|пожалуйста|мне|нам|сейчас|просто|тогда|лучше) )*"
_ORDER = (r"(?:включи(?:ть)?|включай|вруби|врубай|запусти|поставь|заведи|сыграй|проиграй"
          r"|воспроизведи|переключи(?:сь|ть)? на|послушать|послушаем|слушать)")
_WISH = (r"(?:(?:я )?(?:хочу|хотим|хочется)|можно|можешь|давай(?:те)?|найди|открой"
         r"|пусть (?:(?:по)?играет|будет))")
_PLAY = re.compile(rf"{_POLITE}(?:{_WISH} {_POLITE}(?:{_ORDER} )?|{_ORDER} ){_POLITE}")
_BARE = re.compile(rf"{_POLITE}(?:(?:{_WISH} {_POLITE})?{_ORDER}|(?:за|по)?играй) {_POLITE}")
_RADIO = r"(?:радио|radio|радиостанци[юия]|радиоканал|станци[юия])"
_SOME = (r"(?:(?:какое|какую|что|любое|любую) ?нибудь|любое|любую|интернет|онлайн|обычное|другое"
         r"|другую)")
# Stations that everybody calls so, without «радио».
_NAMED = re.compile(
    rf"\b(?:{_RADIO}|\w+радио|фм|fm|эф эм|европ\w \w*плюс|серебрян\w+ дожд\w+|монте карло"
    r"|говорит москва|комсомольск\w+ правд\w+|студи\w двадцать один)\b")
_NOW = r"(?:(?:это|сейчас|у тебя|тут|там|у нас|по радио|на радио|вообще) ?)*"
_THING = (r"(?:песня|песенка|музыка|мелодия|композиция|трек|группа|исполнитель|певец|певица|радио"
          r"|радиостанция|станция)")
_SOUNDS = r"(?:играет|звучит|поет|включен\w)"
NOW = re.compile(  # Not «что включено», which may be the heater.
    rf"{_POLITE}(?:(?:скажи|подскажи|напомни) )?"
    rf"(?:что {_NOW}(?:игра(?:ет)?|звучит|поет|за {_THING}) ?{_NOW}{_SOUNDS}? ?{_NOW}"
    rf"|кто {_NOW}(?:поет|играет|исполняет) ?{_NOW}(?:эту песню|песню)?"
    rf"|как(?:ая|ое|ой) {_NOW}{_THING} ?{_NOW}{_SOUNDS}? ?{_NOW}"
    rf"|как {_NOW}называется {_NOW}(?:эта|этот)? ?{_THING})")
NAMES = re.compile(
    rf"{_POLITE}(?:(?:назови|перечисли|скажи) )?(?:как(?:ие|ое) (?:{_NOW}|есть |ты |знаешь )*"
    r"(?:радио|радиостанции|станции)(?: (?:есть|ты|знаешь|у тебя|можешь|включить|бывают|доступны))*"
    r"|(?:список )?радиостанци[йи])")
OFF = re.compile(rf"{_POLITE}(?:выключи|останови|выруби|отключи|заглуши|убери) "
                 r"(?:эт[оу] )?(?:радио|радиостанцию|станцию|песню|трек|мелодию)")
_TITLE = rf"(?:{_RADIO}|музыку|песню|песенку|трек|мелодию)"
OTHER = re.compile(rf"(?:{_PLAY.pattern})?(?:(?:(?P<back>предыдущ|прошл)|друг|следующ)\w\w {_TITLE}"
                   rf"|(?:переключи|смени|поменяй) {_TITLE})"
                   rf"|{_BARE.pattern}(?:что|чего) нибудь друго(?:е|го)")
FIRST = re.compile(
    rf"{_POLITE}(?:(?:включи|поставь|давай|сыграй) )?"
    r"(?:(?:эту песню|этот трек|ее|его|песню|трек) )?"
    r"(?:еще раз|заново|сначала|с (?:самого )?начала)(?: (?:эту песню|этот трек|песню|трек))?"
    r"|повтори(?:ть)? (?:эту |этот )?(?:песню|трек)")
WIND_S = 30
WIND = re.compile(rf"{_POLITE}(?:(?:пере|про|от)мота(?:й(?:те)?|ть)(?: (?:еще|немного|чуть чуть))*"
                  r"(?: (?:вперед|назад))?|(?:вперед|назад))")
ALL = re.compile(
    r"(?:(?:мою|мои|свою|нашу|наши|домашнюю|любую|какую ?нибудь|всю|все) )*"
    r"(?:музыку|песни|треки|песню|музон|плейлист|мелодию)"
    r"(?: (?:с|из|на) (?:моего |нашего |моей )?(?:сервера|компьютера|компа|диска|папки|коллекции"
    r"|библиотеки))?")
KIND = re.compile(r"(?:(?P<title>песню|трек|композицию|мелодию)|(?P<album>альбом)"
                  r"|(?P<artist>группу|исполнителя|певца|певицу|песни|музыку|треки)) ")
_MUSIC = r"\b(?:музы(?:к|чк)\w|музон\w?|пес(?:н\w|ен|енк\w|енок)|мелоди\w|трек\w?)\b"
# What asks for it, too, if music is all that is left. «Сделай музыку тихой» is about the volume.
_WANTED = re.compile(r"\b(?:нужн[ао]|надо|сделай(?!.*\b(?:тих|негромк|фон))|(?:за|по)?играй"
                     r"|поставить|включим|поставим)\b")
_SOME_OF_IT = r"\b(?:что|чего|как(?:ую|ие|ое|ой)) ?нибудь\b"
# Words that say no more about it than that somebody wants some.
_ANY = re.compile(
    rf"{_MUSIC}|{_SOME_OF_IT}|\b(?:(?:хорош|приятн|красив|классн|нормальн|крут|клев|отличн)\w+"
    r"|люб(?:ую|ые)|всякую|немного|в стиле|годов|послушать|пожалуйста|музыкальное|под настроение"
    r"|для души|уже|еще|опять|снова|здесь|тут|дома|на (?:этой )?колонке)\b")
# Of the kinds only these are music without such a word: «включи детскую» may well be a lamp.
_STYLE = re.compile(
    r"\b(?:джаз\w{0,2}|jazz|шансон\w?|классик\w|диско(?:тек\w)?|электроник\w|техно|хаус|house"
    r"|транс|дабстеп|фонк|drum and bass|lo fi|лоу ?фай|инди|indie|панк|punk|соул|soul|rnb|фанк|funk"
    r"|ретро|рэп\w?|реп\w?|rap|хип хоп|метал|блюз\w?|рок\w?|rock|поп|pop|попс\w|хиты|новинки"
    r"|баллады|клубняк|релакс|лаунд?ж|чил\w*|эмбиент|фолк|кантри|регги|звуки природы)\b")
LASTS = re.compile(r" на (?:\w+ ){0,4}(?:час|минут|полчас)\w*$")
# What this is, is known elsewhere.
KEPT = re.compile(r"\b(?:будильник|таймер|напомин|напомн|разбуди)")


@dataclass(frozen=True)
class Item:
    """Something to be played, as she says it. A file and not a stream if it is `whole`. Those of
    shows.py have a `kind`: a `sound` goes on over and over, pieces of `music` begin again after
    the last one, after a `tale` there is silence, but not after a `part` of it or an `episode`."""

    said: str
    sources: tuple[str, ...]
    whole: bool = False
    kind: str = ""


Choice = tuple[str, list[Item], int]  # What she says, all of it, and with which one it begins.
Work = Callable[[], "str | Callable[[], str]"]  # What she says after it, or what is left to do.


def asked(said: str) -> tuple[str, str]:
    """What is wanted of the player in these plain words in small letters: `now`, `names`, `off`,
    `next`, `previous`, `first`, `radio` with its name, `music` with what of it, `any` with its
    kind, or nothing."""
    if not _PLAY.match(said):  # «Музыку включи».
        said = re.sub(rf"^(.+) ({_ORDER}|давай)$", r"\2 \1", said)
    for what, way in (("now", NOW), ("names", NAMES), ("off", OFF), ("first", FIRST)):
        if way.fullmatch(said):
            return what, ""
    if other := OTHER.fullmatch(said):
        return "previous" if other["back"] else "next", ""
    ordered = _PLAY.match(said)
    rest = said[ordered.end():] if ordered else re.sub(f"^{_POLITE}", "", said)
    if _NAMED.search(rest) and (ordered or re.match(r"(?:радио|radio)\b", rest)):
        return "radio", " ".join(re.sub(rf"\b(?:{_RADIO}|{_SOME}|пожалуйста)\b", " ", rest).split())
    if ordered or _WANTED.search(rest) or rest in {"музыку", "музыка"}:
        kind = _kind(_WANTED.sub("", rest), bool(_BARE.match(said)))
        if kind is not None:
            return "any", kind
    if ordered and (ALL.fullmatch(rest) or KIND.match(rest)):
        return "music", "" if ALL.fullmatch(rest) else rest
    return "", ""


def _kind(said: str, plays: bool) -> str | None:
    """Which kind of music these words mean, "" if any will do, None if they may mean more. If it is
    said that something shall `plays`, «что-нибудь» is music, too."""
    left = kind = " ".join(_ANY.sub(" ", said).split())
    for each, _ in radio.MUSIC:
        left = each.sub("", left)
    told = re.search(_MUSIC, said) or _STYLE.search(kind) or plays and re.search(_SOME_OF_IT, said)
    return kind if told and not left.strip() else None


def wound(said: str) -> int:
    """By how many seconds what plays is to be wound, 0 if these words do not mean that. «Назад»
    alone is the song before this one."""
    lasts = moments.duration(said)
    rest = lasts[1] if lasts else said
    if not WIND.fullmatch(rest) or not (lasts or "мота" in rest):
        return 0
    return (lasts[0] if lasts else WIND_S) * (-1 if re.search("назад|отмота", rest) else 1)


class Library:
    """All that can be played here, the same for every station of this program."""

    def __init__(self, stations: radio.Radio | None, files: songs.Songs | None,
                 shows: Shows | None = None) -> None:
        self.stations, self.files, self.shows = stations, files, shows

    def run(self, closing: threading.Event) -> None:
        for each in (self.stations, self.files, self.shows):
            if each is not None:
                threading.Thread(target=each.run, args=(closing,), daemon=True).start()

    def any(self, kind: str) -> Choice | None:
        """Music of this kind or, without one, just music: the home's own, or else a station's."""
        return self.found(kind) or self.tuned(kind, kind=True)

    def tuned(self, name: str, kind: bool = False) -> Choice | None:
        """A radio station by its name or its `kind`, and where «дальше» leads from there. Without
        any it is the last one."""
        known = self.stations.known if self.stations is not None else []
        places = list(range(len(known)))
        if self.stations is not None and not name:
            last = self.stations.last
            place = next((at for at in places if known[at].said == last), None)
            place = radio.find(known, radio.FIRST) if place is None else place
        elif (place := None if kind else radio.find(known, name)) is None and (
                some := radio.genre(known, name)):
            places, place = some, some[0]
        if place is None:
            return None
        return (f"Включаю {known[place].said}.",
                [Item(known[at].said, known[at].sources) for at in places], places.index(place))

    def found(self, wish: str, sure: bool = True) -> Choice | None:
        """Of the home's own files, see songs.py."""
        if self.files is None:
            return None
        self.files.stirred.set()
        said, chosen = ("", []) if wish else ("вашу музыку", songs.shuffled(self.files.all))
        if kind := KIND.match(wish):
            said, chosen = songs.find(
                self.files.names, wish[kind.end():], str(kind.lastgroup), sure)
        if wish and not chosen:  # «Группу крови» is no group.
            said, chosen = songs.find(self.files.names, wish, sure=sure)
        return (f"Включаю{':' * (chosen[0].said == said)} {said}.",
                [Item(each.said, (each.path,), True) for each in chosen], 0) if chosen else None

    def names(self) -> str:
        """Some of the stations, nothing if there are none."""
        known = self.stations.known[:6] if self.stations is not None else []
        return f"Например, {', '.join(each.said for each in known)}." if known else ""


class _Sound:
    """What a source of this item sounds like, from a process of its own."""

    def __init__(self, item: Item, source: str, seconds: float) -> None:
        self.process = decoder.started(
            source, f"{seconds:.1f}", *["again"] * (item.kind == "sound"))
        self.late = threading.Timer(SLOW_S if item.kind else BEGINS_S, self.end)
        self.far, self.broke = "://" in source, False

    def __iter__(self) -> Iterator[bytes]:
        assert self.process.stdout is not None
        if self.far:  # A disk may have to wake up first.
            self.late.start()
        while piece := self.process.stdout.read(PIECE):
            self.late.cancel()
            yield piece
        self.broke = self.far and bool(self.process.wait())  # That was not the end of it.

    def end(self) -> None:
        self.process.kill()

    def close(self) -> None:
        self.late.cancel()
        self.end()
        assert self.process.stdout is not None
        self.process.stdout.close()
        self.process.wait()


class Music:
    """What one station plays, or has paused.

    `ends_hers` ends what stock Alice plays, or is about to because of the button, if that was
    pressed. `failed` hears of what could not be played, `shows` of «pause», «resume», «next»,
    «previous» and, before the first two, «pressed», and `heeds` of the words without a name that
    the station has noticed while this plays."""

    def __init__(self, voice: voice_player.Background, library: Library,
                 ends_hers: Callable[[bool], object], failed: Callable[[Item], object],
                 shows: Callable[[str], object], log: Callable[..., None],
                 closing: threading.Event, heeds: Callable[[str], object] = str) -> None:
        self.voice, self.library, self.ends_hers, self.heeds = voice, library, ends_hers, heeds
        self.failed, self.shows, self.log, self.closing = failed, shows, log, closing
        self.lock = threading.RLock()
        self.items: list[Item] = []  # Nothing: whatever is said of music is meant for Alice.
        self.at, self.since = 0, 0.0  # Which of them, and from which second on.
        self.hush: threading.Event | None = None  # Belongs to what plays now.
        self.began: float | None = None  # When it was first heard.
        self.wanted, self.heard = 0.0, False  # Since when, and whether it has ever been heard.
        self.source: _Sound | None = None
        self.behind: dict[str, int] = {}  # Who speaks now, and how much softer this is then.
        self.pressed = self.called = -math.inf
        self.until: float | None = None  # «Выключи музыку через час».
        self.halted = False  # It waits for the doorbell, not for «продолжи».

    def wish(self, said: str) -> Work | None:
        """What to do about these words: it gives what she says then. None if that is not meant
        for this, or nothing here has such a name."""
        lasts = moments.duration(said) if LASTS.search(said) else None
        plain, shows = lasts[1] if lasts else said, self.library.shows
        if shows is not None and not KEPT.search(said):
            if self.items and self.item.kind and (order := shows.order(plain, self.item.kind)):
                return partial(self.obey, order)
            if show := shows.wish(plain):
                seconds = lasts[0] if lasts else 0
                return (partial(self.begin, show, seconds) if isinstance(show, tuple)
                        else partial(self.fetch, show, seconds))
        what, name = ("", "") if KEPT.search(said) else asked(plain)
        if what in {"radio", "music", "any"}:
            choice = (self.library.tuned(name) if what == "radio" else self.library.found(name)
                      if what == "music" else self.library.any(name))
            return choice and partial(self.begin, choice, lasts[0] if lasts else 0)
        if what == "names":
            return self.library.names if self.library.names() else None
        if self.items and (seconds := wound(said)):
            return partial(self.wind, seconds)
        if not self.items or what == "first" and not self.item.whole:
            return None
        ways: dict[str, Callable[[], str]] = {
            "now": self.now, "first": self.again, "off": partial(self.obey, "stop"),
            "next": partial(self.obey, "next"), "previous": partial(self.obey, "previous")}
        return ways.get(what)

    def bare(self, said: str) -> Work | None:
        """«Включи Кино»: this may be anything, so it is asked about when nobody knew it."""
        if self.library.shows is not None and (show := self.library.shows.search(said)):
            return lambda: partial(self.begin, show)
        ordered = _BARE.match(said) if asked(said)[0] != "radio" else None
        choice = self.library.found(said[ordered.end():], False) if ordered else None
        return choice and partial(self.begin, choice)

    def fetch(self, show: Callable[[], Choice | str], seconds: int) -> str | Callable[[], str]:
        """What is not at home takes a while, and may not be wanted any more after that."""
        choice = show()
        return choice if isinstance(choice, str) else partial(self.begin, choice, seconds)

    def begin(self, choice: Choice, seconds: int = 0) -> str:
        said, items, at = choice
        threading.Thread(target=self.ends_hers, args=(False,), daemon=True).start()
        with self.lock:
            self.play(items, at)
            if seconds:
                self.until = time.monotonic() + seconds
        self._tuned()
        return f"{said[:-1]} на {moments.length(seconds)}." if seconds else said

    def obey(self, order: str) -> str:
        """«Пауза», «дальше» and the like."""
        with self.lock:
            if order in {"pause", "stop"}:
                self.pause()
            elif order == "resume":
                self.resume()
            elif order in {"next", "previous", "earlier"} and self.items:
                step = 1 if order == "next" else -1
                if self.item.kind == "episode" and order != "previous" and not (
                        0 <= self.at + step < len(self.items)):
                    return ("Это самый новый выпуск." if step > 0
                            else "Более старых выпусков я не вижу.")
                self.skip(step, order == "earlier")
                if self.item.kind or not self.item.whole:
                    self._tuned()
                    return f"{self.item.said[0].upper()}{self.item.said[1:]}."
            return ""

    def wind(self, seconds: int) -> str:
        with self.lock:
            if not self.item.whole:
                return "Это нельзя перемотать."
            self.shows("next" if seconds > 0 else "previous")
            self._stop()
            self.since = max(self.since + seconds, 0.0)
            self._begin()
            return ""

    def means(self, order: str) -> bool:
        """Whether such an order is meant for this and not for Alice."""
        return self.playing if order in {"pause", "stop"} else bool(
            self.items) and order in {"resume", "next", "previous"}

    def now(self) -> str:
        with self.lock:
            if not self.items:
                return "Сейчас ничего не играет."
            item, title = self.item, ""
        if not (item.whole or item.kind):
            with contextlib.suppress(OSError, ValueError, HTTPException):
                title = radio.now(item.sources[0]).replace(" - ", ", ")
        return f"Играет {item.said}.{f' {title}.' * bool(title)}"

    def again(self) -> str:
        with self.lock:
            if self.items:
                self.play(self.items, self.at)
            return ""

    def sleeps(self, said: str, now: datetime) -> str:
        """«Выключи радио через час», «таймер сна на полчаса» and the end of that."""
        if re.match(r"(?:отмени|убери|удали|сбрось|выключи|отключи) таймер", said):
            self.until = None
            return "Таймер сна отменён."
        span = moments.duration(said)
        at = None if span else moments.understood(said, now)[1]
        if span is None and at is None:
            return "Не поняла, когда выключить."
        self.until = time.monotonic() + (span[0] if at is None and span else (
            (at or now) - now).total_seconds())
        return ("Хорошо, выключу "
                + (moments.spoken(at, "", now) if at else f"через {moments.length(span[0])}" if span
                   else "") + ".")

    @property
    def playing(self) -> bool:
        return self.hush is not None

    @property
    def item(self) -> Item:
        return self.items[self.at]

    def play(self, items: list[Item], at: int = 0) -> None:
        with self.lock:
            self._stop()
            self.items, self.at, self.since = items, at, 0.0
            self._begin()

    def pause(self) -> None:
        with self.lock:
            if self.playing:
                self.shows("pause")
            self._stop()
            self.until, self.halted = None, False

    def resume(self) -> None:
        with self.lock:
            if self.items and not self.playing:
                self.shows("resume")
                self._begin()

    def skip(self, step: int, sure: bool = False) -> None:
        with self.lock:
            self.shows("next" if step > 0 else "previous")
            if step < 0 and self.item.whole and self._place() > AGAIN_S and not sure:
                step = 0
            self.play(self.items, (self.at + step) % len(self.items))

    def forget(self) -> None:
        with self.lock:
            self._stop()
            self.until, self.items = None, []

    def soften(self, on: bool, who: str = "vega", by: int = SOFTER) -> None:
        """Behind a voice, `by` nothing where the station makes all but that softer."""
        with self.lock:
            self.behind.pop(who, None)
            if on:
                self.behind[who] = by
            now = max(self.behind.values(), default=0), bool(self.behind)
            if now != (self.voice.softer, self.voice.dark):
                self.voice.soften(*now)

    def halt(self, on: bool) -> None:
        """While the doorbell rings a song waits, and what is broadcast is not heard."""
        with self.lock:
            self.soften(on, by=SILENT)
            if on and self.playing and self.item.whole:
                self._stop()
                self.halted = True
            elif not on and self.halted:
                self.halted = False
                if self.items and not self.playing:
                    self._begin()

    def run(self) -> None:
        """What the station notes, and what is to be done in time."""
        rest, late = b"", 0.0
        while not self.closing.is_set():
            with contextlib.suppress(queue.Empty):
                rest += self.voice.journal.get(timeout=TICK_S)
            *lines, rest = rest.split(b"\n")
            for line in lines:
                if event := EVENTS.search(line):
                    self._noticed(event)
            now = time.monotonic()
            if self.until is not None and now > self.until:
                self.log("music ends", why="timer")
                self.pause()
            if (self.items or self.voice.mode[1]) and not self.playing and now > late:
                late = now + KEEP_S
                # Without it only the button does nothing, or the ring of a Mini 1 is dark.
                with contextlib.suppress(Exception):
                    self.voice.keep()
        self.forget()
        self.voice.close()

    def _noticed(self, event: re.Match[bytes]) -> None:
        now = time.monotonic()
        if event["state"]:
            self.soften(event["state"] != b"IDLE", "alice")
        elif event["called"]:
            self.called = now
        elif not self.items:
            pass
        elif event["spotted"]:
            self.heeds(event["spotted"].decode(errors="replace").strip())
        elif event["stopped"]:
            # «Алиса, стоп». What this program types for itself comes without her name.
            if now - self.called < CALLED_S:
                self.pause()
        elif event["pressed"] or now - self.pressed < PRESSED_S:
            if event["pressed"]:
                self.pressed = now
                self.shows("pressed")
                self.pause() if self.playing else self.resume()
                self.log("button", plays=self.playing)
            threading.Thread(target=self.ends_hers, args=(True,), daemon=True).start()
        else:
            self.log("music ends", why="alice")
            self.forget()

    def _tuned(self) -> None:
        """«Включи радио» means this one from now on."""
        if self.library.stations is not None and self.items and not (
                self.item.whole or self.item.kind):
            self.library.stations.chosen(self.item.said)

    def _place(self) -> float:
        return self.since + (0 if self.began is None else time.monotonic() - self.began)

    def _begin(self) -> None:
        self.wanted, self.heard = time.monotonic(), False
        self.hush = threading.Event()
        threading.Thread(target=self._sound, args=(self.hush,), daemon=True).start()

    def _stop(self) -> None:
        hush, self.hush = self.hush, None
        if hush is not None:
            self.since, self.began = self._place(), None
            hush.set()
            self.voice.cut(hush)
            if self.source is not None:
                self.source.end()

    def _told(self, hush: threading.Event, note: str) -> None:
        with self.lock:
            if self.hush is not hush:
                return
            if note == "playing":
                self.began, self.heard = time.monotonic(), True
            elif note == "hushed":  # «Стоп» without a name, which Quasar has heard.
                self.pause()

    def _sound(self, hush: threading.Event) -> None:
        """One after the other, until something else is wanted."""
        tries = 0
        while True:
            result: dict[str, Any] = {}
            try:
                with self.lock:
                    if self.hush is not hush:
                        return
                    item = self.item
                    self.source = source = _Sound(item, item.sources[tries % len(item.sources)],
                                                  self.since if item.whole else 0)
                try:
                    # Nobody hears the first words of a tale behind hers.
                    while item.kind in SPOKEN and self.behind and not hush.wait(0.05):
                        self.wanted = time.monotonic()
                    result = self.voice.play(decoder.RATE, source, hush, partial(self._told, hush))
                finally:
                    source.close()
            except Exception as error:
                result = {"error": str(error) if isinstance(error, SafetyError)
                          else type(error).__name__}
            with self.lock:
                if self.hush is not hush:
                    return
                played = 0.0 if self.began is None else time.monotonic() - self.began
                self.since, self.began = self._place(), None
                tries = 0 if played > STEADY_S else tries + 1
                # Or nothing was in it.
                if item.whole and result.get("playback_completed") and not source.broke:
                    self.at, self.since = self.at + 1, 0.0
                    if item.kind == "music":
                        self.at %= len(self.items)
                    elif item.kind == "tale":
                        self.at = len(self.items)
                if self.at == len(self.items) or tries >= len(WAITS) or not self.heard and (
                        time.monotonic() - self.wanted > NEVER_S):
                    self.log("music ends", why="end" if self.at == len(self.items) else "source",
                             heard=self.heard, **result)
                    self.hush, self.items = None, []
                    break
            hush.wait(0 if item.whole and not item.kind else WAITS[tries])
        if not self.heard:
            self.failed(item)
