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
from array import array
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import partial
from http.client import HTTPException
from typing import TYPE_CHECKING, Any

from alice_mcp import decoder, internet, moments, radio, songs, voice_player
from alice_mcp.core import SafetyError

if TYPE_CHECKING:
    from alice_mcp.audius import Audius
    from alice_mcp.shows import Shows

SOFTER = 20  # Decibels: as far as stock Alice turns down her own music.
SILENT = 100
PIECE = decoder.RATE // 5  # Bytes: a tenth of a second,
SAMPLES = PIECE // 2  # and so many samples.
AGAIN_S = 5.0  # After so long «назад» is the beginning of a song and not the one before it.
# What breaks off begins anew after these pauses, and is given up after the last one, or if it has
# not begun at all so long after it was asked for.
WAITS, NEVER_S, STEADY_S = (0, 1, 3, 10, 30), 10.0, 20.0
PASSED = 5  # So many stations in a row are passed over: one in sixteen of the list is silent.
BEGINS_S = 5.0  # A station that takes longer to say anything is left for its next address.
SLOW_S = 15.0  # The archive of the shows takes its time.
SPOKEN = {"tale", "part", "episode", "chapter"}
# What she says at both ends of what has an order: there is nothing after the last one.
ENDS = {"episode": ("Это самый новый выпуск.", "Более старых выпусков я не вижу."),
        "chapter": ("Это конец книги.", "Это начало книги.")}
PRESSED_S = 3.0  # What Alice plays because of the button has begun by then,
CALLED_S = 10.0  # and what she was told after her name is known.
KEEP_S, TICK_S = 30.0, 0.5
# What several stations play is read so many pieces before anybody needs them, and the last ones are
# kept for whoever joins in later. It begins with some in reserve, if they come in that time.
EARLY, KEPT_PIECES, RESERVE, RESERVE_S = 30, 150, 20, 3.0
SOON_S = 0.1  # So long a station takes to begin; by how much that was wrong is made good after it.
# Their clocks differ by up to 0.1 s an hour: after so long each begins anew, at a moment as quiet
# as this if there is one soon, and so long after another one at the earliest.
RENEW_S, QUIET, TURN_S = 1200.0, 1000, 10.0
FADE_S, FADED = 60.0, 40  # Before a timer ends it: over so long it gets softer by so many decibels.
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
_OFF = rf"{_POLITE}(?:выключи|останови|выруби|отключи|заглуши|убери) (?:эт\w+ )?"
OFF = re.compile(rf"{_OFF}(?:радио|радиостанцию|станцию|песню|трек|мелодию)")
ITS_NAME = re.compile(rf"{_OFF}(?P<it>.+)")  # «Выключи джаз».
_TITLE = rf"(?:{_RADIO}|музыку|песню|песенку|трек|мелодию)"
OTHER = re.compile(rf"(?:{_PLAY.pattern}|верни )?"
                   rf"(?:(?:(?P<back>предыдущ|прошл)|друг|следующ)\w\w {_TITLE}"
                   rf"|(?:переключи|смени|поменяй) {_TITLE})"
                   rf"|{_BARE.pattern}(?:что|чего) нибудь друго(?:е|го)")
FIRST = re.compile(
    rf"{_POLITE}(?:(?:включи|поставь|давай|сыграй|начни) )?"
    r"(?:(?:эту песню|этот трек|ее|его|песню|трек) )?"
    r"(?:еще раз|заново|сначала|с (?:самого )?начала)(?: (?:эту песню|этот трек|песню|трек))?"
    r"|повтори(?:ть)? (?:эту |этот )?(?:песню|трек)|(?:пере|от)мотай (?:на|в) (?:самое )?начало")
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
    r"|для души|уже|еще|опять|снова|здесь|тут|дома|на (?:этой )?колонке|и|или)\b")
# Of the kinds only these are music without such a word: «включи детскую» may well be a lamp.
_STYLE = re.compile(
    r"\b(?:джаз\w{0,2}|jazz|шансон\w?|классик\w|диско(?:тек\w)?|электроник\w|техно|хаус|house"
    r"|транс|дабстеп|фонк|drum and bass|lo fi|лоу ?фай|инди|indie|панк|punk|соул|soul|rnb|фанк|funk"
    r"|ретро|рэп\w?|реп\w?|rap|хип хоп|метал|блюз\w?|рок\w?|rock|поп|pop|попс\w|хиты|новинки"
    r"|баллады|клубняк|релакс|лаунд?ж|чил\w*|эмбиент|фолк|кантри|регги|звуки природы)\b")
LASTS = re.compile(r" на (?:\w+ ){0,4}(?:час|минут|полчас)\w*$")
# «С джазом», «с шумом моря», «песней»: as they are after «включи».
_WITH = [(re.compile(rf"\b(?:{said})\b"), plain) for said, plain in (
    ("музыкальн(?:ый|ым)", "музыку"), ("нашим", "наше"), (r"(\w+[кгх])им(?= радио)", r"\1ое"),
    (r"(\w+)ым(?= радио)", r"\1ое"), (r"(\w+)ым", r"\1ый"), (r"(\w+)ием", r"\1ие"),
    (r"(\w+(?:льн|ск|н|л|в|д|р)(?=ой \w+(?:ой|ей)\b)|\w+льн)ой", r"\1ую"),
    (r"(\w{3,})ой", r"\1у"), (r"(\w{3,})ей", r"\1ю"), (r"(\w+[кгхн])[ая]ми", r"\1и"),
    (r"(\w+)ами", r"\1ы"), (r"(\w{3,})(?<!альб)ом", r"\1"))]
# «Поставь другую мелодию на будильник» does not say which.
_UNNAMED = re.compile(r"друг\w+ \w+|(?:нов\w+ )?(?:звук|сигнал)|нов\w+ (?:музык|мелоди|песн)\w+")
# When it shall end. The time itself is cut out of these first.
HOW_LONG = "На сколько?"
_TIMER = r"таймер\w* (?:для )?сна"
_IT = (r"(?:(?:эту|это|всю|нашу|мою) )?(?:музык[ауи]|радио|(?:радио)?станци[юя]|песн[июя]|ее"
       r"|его|звуки?(?: \w+)?|(?:\w+ )?шум(?: \w+)?|пение птиц|треск костра|колонк[ау]|сказк[аиу]"
       r"|подкаст|колыбельн\w+|(?:аудио)?книг[ау]|воспроизведение)")
_STOP = (r"(?:(?:выключи|отключи|останови|выруби)(?:ть)?(?:сь|ся)?|заглуши|замолчи|засни|усни"
         r"|засыпай)")
SLEEP = re.compile(rf"{_POLITE}(?:(?:поставь|включи|заведи|установи|сделай) )?{_POLITE}{_TIMER}")
LASTING = re.compile(rf"{_POLITE}(?:{_STOP}(?: {_IT})?|(?:(?:пусть|пускай) )?(?:{_IT} )?(?:еще )?"
                     rf"(?:по)?игра(?:й|ет)(?: {_IT})?(?: еще)?)")
LONGER = re.compile(rf"{_POLITE}(?:продли|увеличь|добавь|прибавь)(?: еще)? (?:к )?{_TIMER}")
AWAKE = re.compile(rf"{_POLITE}(?:(?:отмени|убери|удали|сбрось|выключи|отключи|сними) {_TIMER}"
                   r"|не (?:(?:надо|нужно) )?(?:выключа|отключа|останавлива|засыпа)"
                   rf"(?:йся|ться|й {_IT}|ть {_IT}))")
LEFT = re.compile(
    rf"{_POLITE}(?:сколько (?:(?:еще|времени) )*осталось (?:времени )?(?:до (?:вы|от)ключения"
    rf"(?: {_IT})?|(?:на |у )?{_TIMER})|когда (?:ты )?(?:сама )?(?:вы|от)ключ(?:ишься|ится {_IT})"
    rf"|сколько (?:ты )?еще (?:будешь|будет) играть(?: {_IT})?)")
_MINUTES = re.compile(rf"({_TIMER}(?: на)? (?:{moments.COUNT}))$")
# What this is, is known elsewhere.
KEPT = re.compile(r"\b(?:будильник|таймер|напомин|напомн|разбуди)")
MINE = re.compile(r"\b(?:мо|сво)(?:ю|ей|его|й)\b")


@dataclass(frozen=True)
class Item:
    """Something to be played, as she says it. A file and not a stream if it is `whole`. Those of
    shows.py have a `kind`: a `sound` goes on over and over, pieces of `music` begin again after
    the last one, after a `tale` there is silence, but not after a `part` of it, an `episode` or a
    `chapter`: what that is a piece `of` is known by its name, and begins with this one `since` so
    many seconds. The first `skips` of them are no part of it, but who reads that for whom. It is
    known `whose` wish that was, if an owner has said it. A station or a streamed song that nobody
    has named is passed over if it keeps silent: a `step` in that way."""

    said: str
    sources: tuple[str, ...]
    whole: bool = False
    kind: str = ""
    step: int = 0
    of: str = ""
    since: float = 0.0
    skips: float = 0.0
    whose: str = ""

    @property
    def streamed(self) -> bool:
        """A song that has to be fetched."""
        return self.whole and not self.kind and "://" in self.sources[0]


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


def sleepy(said: str, now: datetime) -> bool:
    """Whether these plain words in small letters are about when it shall end."""
    said = _MINUTES.sub(r"\1 минут", said)
    if any(way.fullmatch(said) for way in (SLEEP, AWAKE, LEFT)):
        return True
    cut = moments.until(said, now) or moments.duration(said)
    left, at = (cut[1], now) if cut else moments.understood(said, now)[:2]
    return at is not None and any(way.fullmatch(left) for way in (SLEEP, LASTING, LONGER))


class Library:
    """All that can be played here, the same for every station of this program."""

    def __init__(self, stations: radio.Radio | None, files: songs.Songs | None,
                 shows: Shows | None = None, streams: Audius | None = None) -> None:
        self.stations, self.files, self.shows, self.streams = stations, files, shows, streams

    def run(self, closing: threading.Event) -> None:
        for each in (self.stations, self.files, self.shows, self.streams):
            if each is not None:
                threading.Thread(target=each.run, args=(closing,), daemon=True).start()

    def any(self, kind: str) -> Choice | None:
        """Music of this kind or, without one, just music: streamed songs, or else the home's own,
        or else a station's."""
        said, chosen = self.streams.choice(kind) if self.streams else ("", [])
        if chosen:
            return self._own(said, chosen, 1)
        said, chosen = songs.kind(self.files.all, kind) if self.files else ("", [])
        return self._own(said, chosen) or self.found(kind) or self.tuned(kind, kind=True)

    def instead(self, item: Item) -> Choice | None:
        """Something else of the same kind, if this was a streamed song."""
        kind = self.streams.lost(item.sources[0]) if self.streams else ""
        return self.any(kind) if kind else None

    def tuned(self, name: str, kind: bool = False) -> Choice | None:
        """A radio station by its name or its `kind`, and where «дальше» leads from there. Without
        any it is the last one."""
        known = self.stations.known if self.stations is not None else []
        places, step = list(range(len(known))), int(not name)
        if self.stations is not None and not name:
            last = self.stations.last
            place = next((at for at in places if known[at].said == last), None)
            place = radio.find(known, radio.FIRST) if place is None else place
        elif (place := None if kind else radio.find(known, name)) is None and (
                some := radio.genre(known, name)):
            places, place, step = some, some[0], 1
        if place is None:
            return None
        return (f"Включаю {known[place].said}.",
                [Item(known[at].said, known[at].sources, step=step) for at in places],
                places.index(place))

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
        return self._own(said, chosen)

    @staticmethod
    def _own(said: str, chosen: list[songs.Song], step: int = 0) -> Choice | None:
        """«Включаю джаз», but «Включаю: Фредерик Шопен»."""
        named = chosen and said in {chosen[0].said, chosen[0].artist * (" " in said)}
        return (f"Включаю{':' * bool(named)} {said}.",
                [Item(each.said, (each.path,), True, step=step) for each in chosen],
                0) if chosen else None

    def possible(self) -> str:
        """What there is to be woken by: «радио, вашу музыку или шум моря»."""
        some = [said for said, there in (
            ("радио", self.stations is not None and self.stations.known),
            ("вашу музыку", self.files is not None and self.files.all),
            ("шум моря", self.shows is not None)) if there]
        return " или ".join(filter(None, (", ".join(some[:-1]), *some[-1:])))

    def names(self) -> str:
        """Some of the stations, nothing if there are none."""
        known = self.stations.known[:6] if self.stations is not None else []
        return f"Например, {', '.join(each.said for each in known)}." if known else ""


class _Sound:
    """What a source of this item sounds like, from a process of its own."""

    def __init__(self, item: Item, source: str, seconds: float) -> None:
        self.source, self.process = source, decoder.started(
            source, f"{seconds:.1f}", *["again"] * (item.kind == "sound"),
            *["whole"] * item.streamed)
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


class Feed:
    """A sound for whoever cannot wait for it: several stations, which hear the same at the same
    moment, or an alarm. What has not come when it is to be heard ends it."""

    def __init__(self, item: Item, source: str, seconds: float) -> None:
        self.item, self.sound, self.start = item, _Sound(item, source, seconds), seconds
        self.news = threading.Condition()
        self.pieces: deque[bytes] = deque(maxlen=KEPT_PIECES)
        self.count = self.wanted = 0  # So many have come, and which one was asked for.
        self.zero: float | None = None  # When the first of them was heard, wherever that was.
        self.over = False
        self.hearers: set[Share] = set()
        self.renewed = -math.inf  # When one of them has last begun anew.
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            for piece in self.sound:
                with self.news:
                    self.pieces.append(piece)
                    self.count += 1
                    self.news.notify_all()
                    while not self.over and self.count >= self.wanted + EARLY:
                        self.news.wait()
                    if self.over:
                        break
        finally:
            with self.news:
                self.over = True
                self.news.notify_all()
            self.sound.close()

    def end(self) -> None:
        with self.news:
            self.over = True
            self.news.notify_all()
        self.sound.end()

    def piece(self, number: int, hush: threading.Event, late: float) -> bytes:
        """That one, nothing if it has not come when it is to be heard, or by `late` as long as
        nothing is."""
        with self.news:
            self.wanted = max(self.wanted, number)
            self.news.notify_all()
            while self.count <= number and not (self.over or hush.is_set()):
                due = late if self.zero is None else self.zero + number * SAMPLES / decoder.RATE
                if (left := due - time.monotonic()) <= 0:
                    break
                self.news.wait(min(left, 0.1))  # Nobody tells it of `hush`.
            back = self.count - number
            return self.pieces[-back] if 0 < back <= len(self.pieces) and not hush.is_set() else b""

    def place(self, moment: float) -> int:
        """Which sample is heard then."""
        return 0 if self.zero is None else max(0, round((moment - self.zero) * decoder.RATE))

    def behind(self, began: float) -> int:
        """How many samples a station that `began` then is behind the others. The first one sets the
        time for all."""
        with self.news:
            if self.zero is None:
                self.zero = began
            return round((began - self.zero) * decoder.RATE)

    def renews(self) -> bool:
        """Whether one of several hearers may begin anew. If all of them did at the same time,
        nobody would be left and the source would end."""
        with self.news:
            free = len(self.hearers) > 1 and time.monotonic() > self.renewed + TURN_S
            if free:
                self.renewed = time.monotonic()
            return free


class Share:
    """What one station plays of a feed. `began` tells when that was heard there first."""

    def __init__(self, feed: Feed, hush: threading.Event,
                 began: Callable[[], float | None]) -> None:
        self.feed, self.hush, self.began = feed, hush, began
        self.broke = True  # Unless it comes to its end.
        with feed.news:
            feed.hearers.add(self)

    def __iter__(self) -> Iterator[bytes]:
        feed, apart = self.feed, None
        if feed.zero is None:
            feed.piece(0, self.hush, math.inf)  # Its source is given up by itself.
            feed.piece(RESERVE, self.hush, time.monotonic() + RESERVE_S)
        late = time.monotonic() + BEGINS_S
        first = at = feed.place(time.monotonic() + SOON_S)
        while piece := feed.piece(at // SAMPLES, self.hush, late):
            yield piece[at % SAMPLES * 2:]
            at += SAMPLES - at % SAMPLES
            if apart is None and at - first >= decoder.RATE:  # A second of it is on its way.
                while (began := self.began()) is None:
                    if self.hush.wait(0.01) or time.monotonic() > late:
                        return
                apart = feed.behind(began - first / decoder.RATE)
                at += max(apart, 0)
                if apart < 0:
                    yield bytes(-apart * 2)
            if feed.zero is not None and time.monotonic() > feed.zero + at / decoder.RATE:
                return  # Only here it is late, as after a gap in the connection.
            old = (at - first) / decoder.RATE - RENEW_S
            if old > 0 and (old > RENEW_S or max(map(abs, array("h", piece))) < QUIET) and (
                    feed.renews()):
                return
        if not self.hush.is_set():
            self.broke = not feed.over or feed.sound.broke
            feed.end()

    def close(self) -> None:
        with self.feed.news:
            self.feed.hearers.discard(self)
            alone = not self.feed.hearers
        if alone:
            self.feed.end()

    end = close

    def lately(self, seconds: float) -> bytes:
        """The last of what has been heard, for a recognizer."""
        feed = self.feed
        with feed.news:
            now = 0 if feed.zero is None else (
                feed.place(time.monotonic()) // SAMPLES + 1 - feed.count + len(feed.pieces))
            pieces = list(feed.pieces)[max(now - round(seconds * 10) - 1, 0):max(now, 0)]
        samples = array("h", b"".join(pieces))
        return array("h", map(lambda *three: sum(three) // 3,
                              samples[::3], samples[1::3], samples[2::3])).tobytes()


def begun(item: Item, hush: threading.Event) -> Feed | None:
    """What it sounds like, from the first of its addresses that says anything soon. Nothing if none
    does."""
    late = time.monotonic() + BEGINS_S
    for source in item.sources:
        feed = Feed(item, source, 0)
        if feed.piece(0, hush, late):
            return feed
        feed.end()
        if hush.is_set() or time.monotonic() > late:
            break
    return None


class Group:
    """Stations that play the same, and what that is now. It was asked for at the `first`."""

    def __init__(self, first: Music) -> None:
        self.first, self.lock = first, threading.Lock()
        self.feed: Feed | None = None
        self.at = 0


class Music:
    """What one station plays, or has paused.

    `ends_hers` ends what stock Alice plays, or is about to because of the button, if that was
    pressed. `failed` hears of what could not be played, `shows` of «pause», «resume», «next»,
    «previous» and, before the first two, «pressed», and `heeds` of the words without a name that
    the station has noticed while this plays. `who` is the owner that says what is wished."""

    def __init__(self, voice: voice_player.Background, library: Library,
                 ends_hers: Callable[[bool], object], failed: Callable[[Item], object],
                 shows: Callable[[str], object], log: Callable[..., None],
                 closing: threading.Event, heeds: Callable[[str], object] = str,
                 who: Callable[[], str] = str) -> None:
        self.voice, self.library, self.ends_hers, self.heeds = voice, library, ends_hers, heeds
        self.who = who
        self.failed, self.shows, self.log, self.closing = failed, shows, log, closing
        self.lock = threading.RLock()
        self.items: list[Item] = []  # Nothing: whatever is said of music is meant for Alice.
        self.at, self.since = 0, 0.0  # Which of them, and from which second on.
        self.hush: threading.Event | None = None  # Belongs to what plays now.
        self.began: float | None = None  # When it was first heard.
        self.wanted, self.heard = 0.0, False  # Since when, and whether it has ever been heard.
        self.source: _Sound | Share | None = None
        self.ahead: _Sound | None = None  # The song after this one.
        self.group: Group | None = None  # Who plays the same.
        self.behind: dict[str, int] = {}  # Who speaks now, and how much softer this is then.
        self.pressed = self.called = -math.inf
        self.until: float | None = None  # «Выключи музыку через час».
        self.fades, self.fading = FADE_S, 0  # How long it gets softer before, and by how much now.
        self.halted = False  # It waits for the doorbell, not for «продолжи».
        self.places: dict[str, tuple[Item, float]] = {}  # Heard so far, but not written down yet.

    def wish(self, said: str, who: Callable[[], str] | None = None) -> Work | None:
        """What to do about these words: it gives what she says then. None if that is not meant
        for this, or nothing here has such a name. `who` has said them, if not here."""
        who = who or self.who
        if moments.behind("до", said):
            return None  # Two requests (later.py), and no station is called so.
        lasts = moments.duration(said) if LASTS.search(said) else None
        plain, shows = lasts[1] if lasts else said, self.library.shows
        if shows is not None and not KEPT.search(said):
            # «Продолжи мою книгу» is not about the one that somebody else of them has on here.
            other = self.items and MINE.search(plain) and who() not in {"", self.item.whose}
            if self.items and self.item.kind and not other and (
                    order := shows.order(plain, self.item.kind)):
                return partial(self.obey, order)
            if self.items and (told := shows.credit(plain, self.item)):
                return lambda: told
            if show := shows.wish(plain, who):
                seconds = lasts[0] if lasts else 0
                return (partial(self.begin, show, seconds, who=who) if isinstance(show, tuple)
                        else partial(self.fetch, show, seconds, who=who))
        what, name = ("", "") if KEPT.search(said) else asked(plain)
        if what == "next" and not self.items and re.search(rf"\b{_RADIO}\b", plain):
            what = "radio"  # «Другую станцию», and nothing plays: any.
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
        if self.plainly(said) == "выключи музыку":
            what = "off"
        ways: dict[str, Callable[[], str]] = {
            "now": self.now, "first": self.again, "off": partial(self.obey, "stop"),
            "next": partial(self.obey, "next"), "previous": partial(self.obey, "previous")}
        return ways.get(what)

    def plainly(self, said: str) -> str:
        """«Выключи джаз» or «останови маяк через час»: it is «музыку» if that is what plays."""
        what, at, _ = moments.understood(said, datetime.now())
        what = what if at and said.startswith(f"{what} ") else said
        off = ITS_NAME.fullmatch(what) if self.playing else None
        if off and (asked(f"включи {off['it']}")[0] or (name := moments.stems(off["it"])) and (
                name <= moments.stems(re.sub(r"\W+", " ", self.item.said.lower())))):
            return f"выключи музыку{said[len(what):]}"
        return said

    def bare(self, said: str) -> Work | None:
        """«Включи Кино»: this may be anything, so it is asked about when nobody knew it."""
        if self.library.shows is not None and (show := self.library.shows.search(said)):
            return lambda: partial(self.begin, show)
        ordered = _BARE.match(said) if asked(said)[0] != "radio" else None
        name = said[ordered.end():] if ordered else ""
        choice = self.library.found(name, False) if name else None
        if name and not choice and self.library.shows is not None:
            choice = self.library.shows.titled(name, self.who)
        return choice and partial(self.begin, choice)

    def wakes(self, words: str, sure: bool) -> Choice | None:
        """What an alarm plays by these plain words: what they are after «включи», or a bare name if
        it is `sure` that something to be played is meant."""
        plainly = words
        for way, plain in _WITH:
            plainly = way.sub(plain, plainly)
        choice: Choice | None = None
        for said in dict.fromkeys((plainly, words)):
            work = self.wish(f"включи {said}")
            if isinstance(work, partial) and work.func == self.begin and not work.args[1]:
                choice = work.args[0]
            elif sure and not _UNNAMED.fullmatch(said):
                choice = self.library.found(said) or self.library.tuned(said)
            if choice and choice[1][choice[2]].kind not in SPOKEN:
                return choice
        return None

    def fetch(self, show: Callable[[], Choice | str], seconds: int,
              others: Sequence[Music] = (), who: Callable[[], str] | None = None,
              ) -> str | Callable[[], str]:
        """What is not at home takes a while, and may not be wanted any more after that."""
        choice = show()
        return choice if isinstance(choice, str) else partial(
            self.begin, choice, seconds, others, who=who)

    def begin(self, choice: Choice, seconds: int = 0, others: Sequence[Music] = (),
              group: Group | None = None, who: Callable[[], str] | None = None) -> str:
        """At the same moment on the stations of these `others`, if there are any."""
        said, items, at = choice
        if group is None and items[at].of and (whose := (who or self.who)()):
            items = [replace(item, whose=whose) for item in items]
            choice = said, items, at
        if others:
            group = Group(self)
        # Where nobody has called «Вега» stock Alice has not paused.
        threading.Thread(target=self.ends_hers, daemon=True,
                         args=(group is not None and group.first is not self,)).start()
        with self.lock:
            self.play(items, at, group, items[at].since)
            if seconds:
                self._ends(seconds)
        self._tuned()
        for each in others:
            each.begin(choice, seconds, group=group)
        more = " везде" * bool(others) + (f" на {moments.length(seconds)}" if seconds else "")
        return f"{said[:-1]}{more}." if said and more else said

    def obey(self, order: str) -> str:
        """«Пауза», «дальше» and the like."""
        with self.lock:
            if order in {"pause", "stop"}:
                self.pause()
            elif order == "resume":
                self.resume()
            elif order == "now":
                return self.now()
            elif order.startswith("chapter "):
                if (at := self._chapter(int(order.split()[1]))) is None:
                    return "Такой главы здесь нет."
                self.play(self.items, at)
                return f"{self.item.said}."
            elif order in {"next", "previous", "earlier"} and self.items:
                step = 1 if order == "next" else -1
                if self.item.kind in ENDS and order != "previous" and not (
                        0 <= self.at + step < len(self.items)):
                    return ENDS[self.item.kind][step < 0]
                self.skip(step, order == "earlier")
                if self.item.kind or not self.item.whole:
                    self._tuned()
                    return f"{self.item.said[0].upper()}{self.item.said[1:]}."
            return ""

    def _chapter(self, number: int) -> int | None:
        """Where that one is: «главы 4–7» are one piece. In a book of several parts it is the one
        of the part that is read."""
        there = [at for at, each in enumerate(self.items)
                 for low, high in re.findall(r"глав[аы] (\d+)(?:–(\d+))?", each.said.lower())
                 if int(low) <= number <= int(high or low)]
        part = self.item.said.rpartition(",")[0]
        return next((at for at in there if self.items[at].said.startswith(part)),
                    there[0] if there else None)

    def wind(self, seconds: int) -> str:
        with self.lock:
            if not self.item.whole:
                return "Это нельзя перемотать."
            self.shows("next" if seconds > 0 else "previous")
            self._stop()
            self.group = None  # The others go on.
            self.since = max(self.since + seconds, 0.0)
            self._begin()
            return ""

    def lead(self, order: str, others: Sequence[Music]) -> str:
        """«Дальше везде»: what it is here is the same there. Without an order it goes on."""
        with self.lock:
            said, at, items = self.obey(order), self.at, [*self.items]
            items[at] = replace(items[at], since=self._place())
            left = 0 if order or self.until is None else round(self.until - time.monotonic())
            self._stop()  # Before it was opened for this station alone.
        return self.begin((said, items, at), max(left, 0), others)

    def takes(self, other: Music, called: bool) -> str:
        """What the `other` station plays, or has paused, goes on here and there no more. Whether
        somebody has `called` here: else stock Alice has not paused."""
        with other.lock:
            items, at, since = other.items, other.at, other._place()
            until, fades = other.until, other.fades
            other.forget()
        if not items:
            return other.now()
        threading.Thread(target=self.ends_hers, args=(not called,), daemon=True).start()
        with self.lock:
            self.play(items, at, None, since)
            self.until, self.fades = until, fades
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
        """«Выключи радио через час», «таймер сна на полчаса», «играй ещё час» and the end of that.
        After a question the phrase may be said again with the reply behind it."""
        said, left = _MINUTES.sub(r"\1 минут", said), 0.0
        if self.until is not None:
            left = max(self.until - time.monotonic(), 0)
        if AWAKE.fullmatch(said):
            self.until = None
            return "Таймер сна отменён." if "таймер" in said else "Хорошо, не выключу."
        if LEFT.fullmatch(said):
            return (f"Выключу через {moments.length(round(left))}." if left
                    else "Таймер сна не стоит.")
        if SLEEP.fullmatch(said):
            return HOW_LONG
        at, cut = None, moments.duration(said)
        if until := moments.until(said, now):
            at = (now + timedelta(seconds=until[0] + 30)).replace(second=0, microsecond=0)
        elif cut is None:
            at = moments.understood(said, now)[1]
        if cut is None and at is None:
            return "Не поняла, когда выключить."
        seconds = (at - now).total_seconds() if at else cut[0] if cut else 0
        if cut and LONGER.fullmatch(cut[1]):
            seconds = round(seconds + left)
        self._ends(seconds)
        return ("Хорошо, выключу " + (moments.spoken(at, "", now) if at
                                      else f"через {moments.length(round(seconds))}") + ".")

    def _ends(self, seconds: float) -> None:
        """So long from now on, and the last of it softer and softer."""
        self.until, self.fades = time.monotonic() + seconds, min(FADE_S, seconds)

    @property
    def playing(self) -> bool:
        return self.hush is not None

    @property
    def item(self) -> Item:
        return self.items[self.at]

    def play(self, items: list[Item], at: int = 0, group: Group | None = None,
             since: float = 0.0) -> None:
        with self.lock:
            self._stop()
            self.items, self.at, self.since, self.group = items, at, since, group
            self._begin()

    def pause(self) -> None:
        with self.lock:
            if self.playing:
                self.shows("pause")
            self._stop()
            self._next(None)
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
            self.play([replace(each, step=step or each.step) for each in self.items],
                      (self.at + step) % len(self.items))

    def forget(self) -> None:
        with self.lock:
            self._stop()
            self._next(None)
            self.until, self.items = None, []

    def soften(self, on: bool, who: str = "vega", by: int = SOFTER) -> None:
        """Behind a voice, `by` nothing where the station makes all but that softer."""
        with self.lock:
            self.behind.pop(who, None)
            if on:
                self.behind[who] = by
            self._settle()

    def _settle(self) -> None:
        now = max([self.fading, *self.behind.values()]), bool(self.behind)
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
        rest, late, noted = b"", 0.0, 0.0
        while not self.closing.is_set():
            with contextlib.suppress(queue.Empty):
                rest += self.voice.journal.get(timeout=TICK_S)
            *lines, rest = rest.split(b"\n")
            for line in lines:
                if event := EVENTS.search(line):
                    self._noticed(event)
            now = time.monotonic()
            left = math.inf if self.until is None else self.until - now
            if left < 0:
                self.log("music ends", why="timer")
                self.pause()
            with self.lock:
                fades = 0 <= left < self.fades
                self.fading = round(FADED * (1 - left / self.fades)) if fades else 0
                self._settle()
                if self.playing and now > noted + KEEP_S:
                    noted, self.places[self.item.of] = now, (self.item, self._place())
            self._note()
            if (self.items or self.voice.mode[1]) and not self.playing and now > late:
                late = now + KEEP_S
                # Without it only the button does nothing, or the ring of a Mini 1 is dark.
                with contextlib.suppress(Exception):
                    self.voice.keep()
        self.forget()
        self._note()
        self.voice.close()

    def _note(self) -> None:
        """A tale or a book goes on from there tomorrow, or in another room."""
        with self.lock:
            places, self.places = self.places, {}
        for of, place in places.items():
            if of and self.library.shows is not None:
                self.library.shows.leaves(*place)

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
        if self.began is not None and isinstance(self.source, Share):  # It may have joined in late.
            feed = self.source.feed
            return feed.start + feed.place(time.monotonic()) / decoder.RATE
        return self.since + (0 if self.began is None else time.monotonic() - self.began)

    def _begin(self) -> None:
        self.wanted, self.heard = time.monotonic(), False
        self.hush = threading.Event()
        threading.Thread(target=self._sound, args=(self.hush,), daemon=True).start()

    def _stop(self) -> None:
        hush, self.hush = self.hush, None
        if hush is not None:
            self.since, self.began = self._place(), None
            self.places[self.item.of] = self.item, self.since
            hush.set()
            self.voice.cut(hush)
            if self.source is not None:
                self.source.end()

    def _told(self, hush: threading.Event, note: str) -> None:
        with self.lock:
            if self.hush is not hush:
                return
            if note == "playing":
                if not self.heard:
                    self.log("plays", after_ms=round((time.monotonic() - self.wanted) * 1000))
                self.began, self.heard = time.monotonic(), True
                after = self.items[(self.at + 1) % len(self.items)]
                if after.streamed and self.group is None:
                    self._next(_Sound(after, after.sources[0], 0))
            elif note == "hushed":  # «Стоп» without a name, which Quasar has heard.
                self.pause()

    def _next(self, sound: _Sound | None) -> None:
        """A streamed song takes a second to begin, so it is opened before it is its turn."""
        self.ahead, before = sound, self.ahead
        if before is not None:
            before.close()

    def _opened(self, tries: int, hush: threading.Event) -> _Sound | Share:
        """What is to be played now: what the others of the group do already, if there are any."""
        def new(kind: Callable[[Item, str, float], Any]) -> Any:
            item = self.item
            self.since = max(self.since, item.skips)
            return kind(item, item.sources[tries % len(item.sources)],
                        self.since if item.whole else 0)

        ahead, self.ahead = self.ahead, None
        if ahead is not None:
            if ahead.source == self.item.sources[0] and not (self.since or self.group):
                return ahead
            ahead.close()
        if (group := self.group) is None:
            return new(_Sound)  # type: ignore[no-any-return]
        with group.lock:
            if group.feed is None or group.feed.over:
                group.feed, group.at = new(Feed), self.at
            self.at = group.at
            return Share(group.feed, hush, lambda: self.began)

    def _sound(self, hush: threading.Event) -> None:
        """One after the other, until something else is wanted."""
        tries = passed = 0
        while True:
            result: dict[str, Any] = {}
            try:
                with self.lock:
                    if self.hush is not hush:
                        return
                    self.source = source = self._opened(tries, hush)
                    item, first = self.item, self if self.group is None else self.group.first
                try:
                    # Nobody hears the first words of a tale behind hers.
                    while item.kind in SPOKEN and first.behind and not hush.wait(0.05):
                        self.wanted = time.monotonic()
                    result = self.voice.play(decoder.RATE, source, hush, partial(self._told, hush))
                finally:
                    source.close()
            except Exception as error:
                result = {"error": str(error) if isinstance(error, SafetyError)
                          else type(error).__name__}
            # Without the internet the next one of that kind would not sound, either.
            lost = (self.began is None and item.step and "://" in item.sources[0]
                    and not hush.is_set() and not internet.there())
            with self.lock:
                if self.hush is not hush:
                    return
                played = 0.0 if self.began is None else time.monotonic() - self.began
                self.since, self.began = self._place(), None
                tries, passed = 0 if played > STEADY_S else tries + 1, 0 if played else passed
                # Or nothing was in it.
                if item.whole and result.get("playback_completed") and not source.broke:
                    self.at, self.since = self.at + 1, 0.0
                    if item.kind == "music":
                        self.at %= len(self.items)
                    elif item.kind == "tale":
                        self.at = len(self.items)
                    self.places[item.of] = ((item, -1.0) if self.at == len(self.items)
                                            else (self.item, 0.0))
                elif item.step and passed < PASSED and tries >= len(item.sources) and not (
                        played if item.whole else self.heard):
                    self.at, self.since = (self.at + item.step) % len(self.items), 0.0
                    tries, passed = 0, passed + 1
                    self._tuned()
                pause = 0 if item.whole and not (item.kind or item.step) else (
                    WAITS[min(tries, len(WAITS) - 1)])
                if lost or self.at == len(self.items) or tries >= len(WAITS) or (
                        not self.heard and time.monotonic() - self.wanted + pause > NEVER_S):
                    self.log("music ends", why="end" if self.at == len(self.items) else "source",
                             heard=self.heard, **result)
                    self._next(None)
                    self.hush, self.items = None, []
                    break
            hush.wait(pause)
        if self.group is not None and self.group.first is not self:
            return
        with self.lock:
            other = None if self.group else self.library.instead(item)
            if other and not self.items:
                self.begin(other)
        if not (other or self.heard):
            self.failed(item)
