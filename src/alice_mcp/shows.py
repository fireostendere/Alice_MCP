"""Sounds to fall asleep to, recorded tales, books and podcasts, beside the radio and the home's
music.

What there is stands in shows.json: one line is one file, with who has made it and on which terms.
Their archive takes up to eight seconds to begin, so they are fetched once, into a folder of the
home, and played from there. A podcast is asked for its episodes when somebody wants it, and one
that is not in the list is looked for in Apple's directory by its name.
"""

from __future__ import annotations

import contextlib
import html
import ipaddress
import json
import random
import re
import socket
import threading
import urllib.request
from collections.abc import Callable, Collection, Iterable
from dataclasses import replace
from datetime import datetime
from email.utils import parsedate_to_datetime
from functools import lru_cache, partial
from http.client import HTTPException
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree

from alice_mcp import alarms, encyclopedia, internet, moments, music, radio, songs

DIRECTORY = "https://itunes.apple.com/search?media=podcast&country=ru&limit=8&term="
TIME_S, RETRY_S = 10, 3600.0
PIECE = 1 << 16
MOST = 200_000_000  # Bytes of a file: the longest tale of the list has 148 MB.
FEED = 8_000_000  # And of a feed: more is left out. Few begin with the oldest episode.
EPISODES, TITLE = 100, 150  # The newest ones, and so many letters of a title.
LEFT, BACK_S = 50, 10  # So many places are kept, and so much is said again after a break.

_TELL = r"(?:расскажи(?:те)?|рассказать|(?:по|про)чита(?:й|ть)|прочти)"
_BEGINS = (rf"(?:{music._PLAY.pattern}|{music._POLITE}(?:{music._WISH} )?{_TELL} )?"
           rf"{music._POLITE}")
# For whom that is, and when: it is the same for everybody.
_FOR = re.compile(r"\b(?:ребенку|малышу|детям|детишкам|сыну|дочке|фоном"
                  r"|для (?:сна|ребенка|малыша|детей|отдыха)|на (?:всю )?ночь|перед сном)\b")
CALM = re.compile(rf"{_BEGINS}(?:что|чего) ?нибудь (?:(?:спокойн|тих|приятн)\w+ )?"
                  r"(?:для сна|перед сном|на ночь)")
LULLABY = re.compile(rf"{_BEGINS}(?:какую ?нибудь )?колыбельн(?:ую|ые)(?: песн[юи]| музыку)?")
_OF = r"(?:шум|звуки?|пение|щебет\w*|треск|плеск|журчание|вой|раскаты)"
NATURE = re.compile(rf"{_BEGINS}(?:звуки? природы|природные звуки)")
# «Короткую» or «страшную» is more than anybody here can tell of a tale.
TALE = re.compile(
    rf"{_BEGINS}(?:(?:как(?:ую|ие) ?нибудь|одну|еще|(?:люб|добр|детск|хорош|интересн|красив|друг"
    r"|следующ|нов)(?:ую|ие|ые)) )*(?:аудио ?)?сказк[уи](?: (?:(?:про|об?) )?(?P<about>.+))?")
PODCAST = re.compile(
    rf"(?:{music._PLAY.pattern})?(?P<newest>(?:самый )?(?:последн|нов|свеж|крайн)\w+ "
    r"(?:выпуск|эпизод) )?(?P<podcast>подкаст\w? )?(?P<name>.+?)(?: последний (?:выпуск|эпизод))?")
_BOOK = r"(?:аудио ?)?(?:книг|книжк)[уи]|роман|повесть|рассказы?|поэму|пьесу|комедию"
BOOK = re.compile(
    rf"{_BEGINS}(?:начни )?(?:(?:как(?:ую|ой|ие) ?нибудь|эту|(?:мо|наш|люб|хорош|интересн|нов"
    rf"|коротк|(?P<other>друг|следующ))\w+) )*(?P<what>{_BOOK})"
    r"(?: (?:(?:про|об?) )?(?P<about>.+))?")
READ = re.compile(rf"{music._POLITE}(?:{music._WISH} )?(?:(?:по|про)чита(?:й|ть|ем)|прочти)"
                  r"(?: (?:мне|нам|вслух|что ?нибудь|интересное))*(?: (?P<about>.+))?")
# Where somebody has broken off, maybe yesterday and in another room.
GOES_ON = re.compile(
    rf"{music._POLITE}(?:{music._WISH} )?(?:(?:продолж(?:и(?:ть)?|ай|им)|дочита(?:й|ть|ем)"
    r"|дослуша(?:ть|ем))(?: (?:читать|чтение|слушать))?|чита(?:й|ем|ть) (?:дальше|далее)"
    r"|(?:дальше|далее) чита(?:й|ем|ть))"
    rf"(?: (?:(?:мо|сво|наш|эт)\w+ )?(?P<what>{_BOOK}|сказк[уи]|подкаст|выпуск))?"
    r"(?: (?P<about>.+))?")
READS = re.compile("чита|чтен|слуша")
ANEW = re.compile(r" ?\b(?:с (?:самого )?начала|сначала|заново)\b")
CHAPTER = re.compile(
    rf"(?:{music._PLAY.pattern}|{music._POLITE}(?:(?:про|по)?читай|начни|перейди (?:на|к)) )?"
    r"(?:(?:(?P<back>предыдущ|прошл)|следующ)\w+ глав\w+|(?P<nth>[\w ]+) глав[ауые]"
    r"|глав[ауые] (?:номер )?(?P<number>[\w ]+))")
IS_ON = re.compile(rf"{music._POLITE}(?:(?:какая|какую|какой|на какой|что за)"
                   r"(?: (?:это|сейчас|мы|ты))* (?:глав|книг)\w+(?: (?:это|сейчас|мы|читаешь"
                   r"|слушаем|играет|идет))*"
                   r"|что (?:(?:ты|мы|сейчас) )*(?:читаешь|слушаем)(?: сейчас)?)")
NAMES = re.compile(
    rf"{music._POLITE}(?:(?:назови|перечисли|скажи) )?(?:какие (?:(?:есть|ты|у тебя|знаешь|еще) )*"
    r"(?P<some>подкасты|сказки|(?:аудио ?)?книги)(?: (?:есть|ты|знаешь|у тебя|можешь|включить"
    r"|прочитать))*|(?:список )?(?P<list>подкастов|сказок|(?:аудио ?)?книг))")
_ANY = (r"(?:люб|друг|интересн)(?:ой|ый|ого|ую|[ыи]е)|как\w+ ?нибудь|(?:сам\w? )?выбери(?: сам\w?)?"
        r"|на твой (?:выбор|вкус)|все равно")
SOME = re.compile(rf"{_BEGINS}(?:(?P<any>{_ANY}) )*подкаст\w?(?: (?P<rather>{_ANY}))?")
WHICH_PODCAST, WHICH_BOOK = "Какой включить?", "Какую включить?"
COUNT = "перв", "втор", "трет"  # Of those that these questions name.
EPISODE = re.compile(rf"(?:{music._PLAY.pattern})?(?:(?P<back>предыдущ|прошл)|следующ)\w+ "
                     r"(?:выпуск|эпизод)(?: подкаста)?")
# Asked while a tale or a book is read.
_THIS = r"(?: (?:это|ее|его|сейчас|там|нам|эт\w+ \w+|книг\w|сказк\w|рассказ\w?))*"
READER = re.compile(rf"(?:(?:а|скажи|подскажи) )*(?:кто{_THIS} (?:читает|рассказывает|озвучи\w+"
                    rf"|диктор|чтец)|чей{_THIS} голос){_THIS}")
WROTE = re.compile(rf"(?:(?:а|скажи|подскажи) )*(?:кто{_THIS} (?:написал\w?|автор|сочинил)"
                   rf"|как\w+ автор|чь[яеи] это){_THIS}")
# For her voice. The list has them as they call themselves there.
READERS = {
    "LibriVox Volunteers": "доброволец проекта «Либривокс»", "Mark Chulsky": "Марк Чульский",
    "Anastasiia Solokha": "Анастасия Солоха", "Yakovlev Valery": "Валерий Яковлев",
    "Irena Grinberg": "Ирена Гринберг", "Hanna Ponomarenko": "Ханна Пономаренко",
    "Xenium5": "доброволец под именем Ксениум", "tovarisch": "доброволец под именем Товарищ",
    "Lika; tovarisch": "Лика и Товарищ"}
ORDERS = {"stop": "выключи|останови|выруби|отключи|заглуши|убери", "resume": "продолж(?:и|ай)"}
# What is only there for the eye, links and little pictures among it.
_MARKS = re.compile(r"https?://\S+|<[^<>]*>|[^\w\s.,:;!?()«»\"'%№+&/–—-]")
# Without anything that two programs may read in two ways.
_ADDRESS = re.compile(r"https?://[\w.-]+(:\d+)?([/?]\S*)?")


class _Turns(urllib.request.HTTPRedirectHandler):
    """An address may lead to another one, but not to any."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any,
                         newurl: str) -> urllib.request.Request | None:
        return super().redirect_request(req, fp, code, msg, headers, _checked(newurl))


def _public(host: str | None) -> bool:
    """Whether that is on the internet, and nothing at home answers there."""
    try:
        return all(ipaddress.ip_address(found[4][0]).is_global
                   for found in socket.getaddrinfo(host, None))
    except (OSError, ValueError):
        return False


def _checked(url: str) -> str:
    if not (_ADDRESS.fullmatch(url) and _public(urlsplit(url).hostname)):
        raise ValueError
    return url


def _opened(url: str) -> Any:
    return urllib.request.build_opener(_Turns).open(
        urllib.request.Request(_checked(url), headers=radio.AGENT), timeout=TIME_S)


def _read(url: str) -> bytes:
    with _opened(url) as reply:
        return bytes(reply.read(FEED))


def _plain(text: str) -> str:
    """A name or a title that anybody may have written, as she can say it."""
    text = " ".join(_MARKS.sub(" ", html.unescape(text)).split())
    return (text if len(text) <= TITLE else text[:TITLE].rpartition(" ")[0]).strip(" .,:;!?–—-")


def episodes(raw: bytes) -> list[tuple[datetime, str, str]]:
    """When each came out, its title and its address, the newest last. What is cut off or badly
    written counts as far as it goes."""
    if b"<!ENTITY" in raw or b"\0" in raw:  # One may stand for a thousand; UTF-16 would hide it.
        raise ValueError
    parser, found = ElementTree.XMLPullParser(["end"]), list[tuple[datetime, str, str]]()
    with contextlib.suppress(ElementTree.ParseError):
        for at in range(0, len(raw), PIECE):
            parser.feed(raw[at:at + PIECE])
            for event in parser.read_events():
                item: Any = event[-1]
                if item.tag != "item":
                    continue
                sound = item.find("enclosure")
                url = "" if sound is None else sound.get("url", "").strip()
                title = _plain(item.findtext("title", ""))
                with contextlib.suppress(ValueError, TypeError, OverflowError):  # No such day.
                    when = parsedate_to_datetime(item.findtext("pubDate", "")).astimezone()
                    if title and _ADDRESS.fullmatch(url):
                        found.append((when, title, url))
                item.clear()
    return sorted(found)[-EPISODES:]


def _day(at: datetime) -> str:
    year = f" {at.year} года" if at.year != datetime.now().year else ""
    return f"{moments._NTH[at.day - 1]} {moments.MONTHS[at.month - 1]}{year}"


def _straight(said: str) -> str:
    """«Сказку включи, пожалуйста» in the usual order."""
    said = " ".join(re.sub(r"\bпожалуйста\b", " ", said).split())
    return re.sub(rf"^(.+) ({music._ORDER}|{_TELL}|давай)$", r"\2 \1", said)


def _kind(what: str | None) -> str:
    """Of what somebody has named: a `tale`, an `episode`, a `chapter`, or "" for nothing."""
    return next((kind for way, kind in (("сказ", "tale"), ("подкаст|выпуск", "episode"),
                                        (".", "chapter")) if re.match(way, what or "")), "")


@lru_cache(4096)
def _keys(name: str) -> tuple[str, str]:
    """As in songs.py, but no word ends with a voice: «луг» is heard as «лук»."""
    whole, bare = songs._keys(name)
    for voiced, dull in ("bp", "vf", "gk", "dt", "zs"):
        whole, bare = (re.sub(rf"{voiced}\b", dull, key) for key in (whole, bare))
    return whole, bare


def _called(said: str, names: Iterable[str], inside: float = 0, begins: float = 0.92,
            least: float = 0.85) -> str:
    """Which of these names sounds like that, in whatever case, "" if none does so at `least`. Of
    a part of a name see radio.py."""
    whole, bare = _keys(said)
    best, _, name = max(((max(radio.like(whole, keys[0], inside, begins),
                              radio.like(bare, keys[1], inside, begins)), -place, name)
                         for place, name in enumerate(names) for keys in [_keys(name)]),
                        default=(0.0, 0, ""))
    return name if best >= least else ""


Places = dict[str, dict[str, Any]]


def _last(kind: str, left: Places) -> str:
    """The last one of this kind, or of any, that was broken off."""
    return next((name for name in reversed(left) if kind in {"", left[name]["kind"]}), "")


def _there(choice: music.Choice, left: Places, name: str) -> music.Choice:
    """The same, but from where somebody has broken off."""
    place, (_, items, _) = left.get(name, {}), choice
    for at, item in enumerate(items):
        if place and item.sources[-1] == place["url"]:
            items[at] = replace(item, since=max(place["at"] - BACK_S, 0))
            return f"Продолжаю: {item.said}.", items, at
    return choice


class Shows:
    """The list and the folder with its files, the same for all stations of this program."""

    def __init__(self, folder: Path, log: Callable[..., None], places: Path | None = None) -> None:
        self.folder, self.log, self.places = folder, log, places
        # Of each tale, book and podcast that was broken off: what of it, and how much of that was
        # heard. The last one is the newest. With a tab and the name of an owner behind it, it is
        # where that one has broken off.
        self.left: dict[str, dict[str, Any]] = {}
        with contextlib.suppress(OSError, ValueError):
            self.left = json.loads(places.read_text(encoding="utf-8")) if places else {}
        self.lock = threading.Lock()
        rows = json.loads(files("alice_mcp").joinpath("shows.json").read_text(encoding="utf-8"))
        # Their addresses, by any of their names, and what else there is a sound of.
        self.podcasts = {name: (row["said"], row["feed"]) for row in rows.pop("podcasts")
                         for name in (row["said"], *row.get("also", ()))}
        self.feeds = {name: feed for name, feed in self.podcasts.values()}
        self.asked = self._named  # What she has named when she asked which one.
        self.books = {row["said"]: row for row in rows.pop("books")}
        self.tales = {name: row["said"] for row in rows["tales"]
                      for name in (row["said"], *row.get("also", ()))}
        # Whoever says no more than such a name can only mean this.
        self.sure = {name for row in (*rows["tales"], *self.books.values()) if row.get("sure")
                     for name in (row["said"], *row.get("also", ()))}
        # How long it is told in each file who reads that for whom, before it begins.
        self.skips = {row["url"]: row.get("skips", 0.0) for row in rows["tales"]} | {
            row["url"] + file: skips for row in self.books.values()
            for file, _, *more in row["parts"] for skips in more}
        self.rows = {row["url"]: row for row in rows["tales"]} | {
            row["url"] + file: row for row in self.books.values() for file, *_ in row["parts"]}
        # What a book is called, or a story in it, also together with its writer.
        self.titles: dict[str, tuple[str, int]] = {}
        self.stories, self.signed, self.writers = set[str](), set[str](), dict[str, list[str]]()
        for book, row in self.books.items():
            who = row["by"].split()[-1]
            for name in {who, row["by"]}:
                self.writers.setdefault(name, []).append(book)
            named: dict[str, int] = {}  # The first part of each story.
            for at, (_, part, *_) in enumerate(row["parts"] if row.get("stories") else ()):
                named.setdefault(part.split(":")[0], at)
            self.stories.update(named)
            named |= dict.fromkeys((book, *row.get("also", ())), -1)
            for name, at in named.items():
                signed = f"{name} {who}", f"{who} {name}"
                self.signed.update(signed)
                self.titles |= dict.fromkeys((name, *signed), (book, at))
        self.of = {row["said"]: row["of"] for row in rows["sounds"]}
        # «Выключи звук» alone is about the loudspeaker.
        this = (r"(?:эт\w+ )?(?:сказк[уи]|(?:аудио ?)?(?:книг|книжк)[уи]|чтение|читать|рассказ"
                r"|подкаст|выпуск|колыбельн\w+|шум|звуки|пение|"
                rf"{'|'.join(self.of)}|{_OF} (?:природы|{'|'.join(self.of.values())}))")
        self.orders = [(order, re.compile(rf"{music._POLITE}(?:{ways}) {this}"))
                       for order, ways in ORDERS.items()]
        self.gentle = {row["said"] for row in rows["tales"] if row.get("gentle")}
        # Several files of one name are the parts of a tale, or one sound as good as the other.
        self.shelves: dict[str, dict[str, list[str]]] = {shelf: {} for shelf in rows}
        for shelf in rows:
            for row in rows[shelf]:
                self.shelves[shelf].setdefault(row["said"], []).append(row["url"])
        self.told = ""  # The last tale without a name: the next one is another.

    def wish(self, said: str, who: Callable[[], str] = str
             ) -> music.Choice | Callable[[], music.Choice | str] | None:
        """What these plain words in small letters want of all this, or how to fetch it. None if
        it is nothing of this, or has a name that is not in the list. `who` of the owners says
        that, if she knows."""
        said = _straight(said)
        if names := NAMES.fullmatch(said):
            return partial(self.names, names["some"] or names["list"])
        if some := SOME.fullmatch(said):
            return (partial(self.podcast, *random.choice([*self.podcasts.values()]))
                    if some["any"] or some["rather"] else self.which)
        asked = PODCAST.fullmatch(said)
        if asked and (asked["podcast"] or asked["newest"]):
            name = self._counted(asked["name"]) or _called(asked["name"], self.podcasts)
            return partial(self.podcast, *self.podcasts[name]) if name else None
        if (goes := GOES_ON.fullmatch(said)) and (
                goes["what"] or goes["about"] or READS.search(said)):
            return self._goes_on(_kind(goes["what"]), goes["about"] or "", self._left(who))
        if CALM.fullmatch(said):
            return self._pieces("calm", "спокойную музыку")
        said = " ".join(_FOR.sub(" ", said).split())
        if LULLABY.fullmatch(said):
            return self._pieces("lullabies", "колыбельную")
        sounds = list(self.shelves["sounds"])
        for name in sounds:
            if re.fullmatch(rf"{_BEGINS}(?:{name}|{_OF} (?:{self.of[name]}))", said):
                return self._sound(name, name)
        if NATURE.fullmatch(said):
            return self._sound(sounds[0], "звуки природы")
        if tale := TALE.fullmatch(said):
            return self._tale(tale["about"] or "")
        anew, said = bool(ANEW.search(said)), ANEW.sub("", said)
        if (asked := BOOK.fullmatch(said)) and (asked["about"] or "кни" in asked["what"]):
            if asked["other"] and not asked["about"]:
                return self._books
            return self._book(asked["about"] or "", anew, self._left(who))
        if asked := READ.fullmatch(said):
            return self._book(asked["about"] or "", anew, self._left(who), sure=False)
        return None

    def order(self, said: str, kind: str) -> str:
        """What is to become of something of this `kind` that is on, "" if this is not about it."""
        kind = "tale" if kind == "part" else kind
        if kind == "episode" and (episode := EPISODE.fullmatch(said)):
            return "earlier" if episode["back"] else "next"
        if kind == "chapter":
            if IS_ON.fullmatch(said):
                return "now"
            if (asked := CHAPTER.fullmatch(said)) and (nth := asked["nth"] or asked["number"]):
                number = encyclopedia.key(nth)
                return f"chapter {number}" if number.isdecimal() else ""
            if asked:
                return "earlier" if asked["back"] else "next"
        if (goes := GOES_ON.fullmatch(said)) and (what := _kind(goes["what"])):
            return "resume" if what == kind and not goes["about"] else ""
        if goes and kind in music.SPOKEN and not goes["about"] and READS.search(said):
            return "resume"
        return next((order for order, way in self.orders if way.fullmatch(said)), "")

    def names(self, of: str = "подкасты") -> str:
        some = (self._named if "подкаст" in of else random.sample(sorted(self.gentle), 6)
                if "сказ" in of else [*self.books])
        more = f" Всего книг {len(some)}." if some == [*self.books] else ""
        return f"Например, {', '.join(some[:6])}.{more}"

    def which(self, some: list[str] | None = None) -> str:
        """These, or else podcasts."""
        self.asked, asks = some or self._named, WHICH_BOOK if some else WHICH_PODCAST
        named, more = self.asked[:len(COUNT)], len(self.asked) > len(COUNT)
        return (f"Есть {', '.join(named if more else named[:-1])} и "
                f"{'другие' if more else named[-1]}. {asks}")

    def _books(self) -> str:
        return self.which(random.sample([*self.books], len(self.books)))

    def _counted(self, said: str) -> str:
        """«Вторую»: the second of those that she has just named."""
        return next((name for name, stem in zip(self.asked, COUNT, strict=False)
                     if re.fullmatch(rf"{stem}\w+", said)), "")

    def _book(self, about: str, anew: bool, left: Places,
              sure: bool = True) -> music.Choice | Callable[[], str] | None:
        """That one, or a story in it. Without a name it is the last one, if there is any. If it is
        not `sure` that a book is meant, a story needs its writer: «прочитай письма»."""
        if not about:
            last = _last("chapter", left)
            return self._opened(last, -1, anew, left) if last else self._books
        if name := self._counted(about):
            return self._opened(name, -1, anew, left) if name in self.books else None
        if writer := _called(about, self.writers, 0, 0, 0.9):
            theirs = self.writers[writer]
            return (partial(self.which, theirs) if len(theirs) > 1
                    else self._opened(theirs[0], -1, anew, left))
        if name := (sure and _called(about, self.titles, 0.97, 0.98, 0.9)
                    or self._title(about)):
            return self._opened(*self.titles[name], anew, left)
        return self._tale(about)

    def _title(self, said: str) -> str:
        """A book, or a story or a book that is named together with its writer."""
        return _called(said, self.signed, 0, 0, 0.9) or _called(
            said, self.titles.keys() - self.stories - self.signed, 0.97, 0.98, 0.9)

    def credit(self, said: str, item: music.Item) -> str:
        """Who reads or has written what is heard, if that is asked."""
        if (row := self.rows.get(item.sources[-1])) is None:
            return ""
        if READER.fullmatch(said):
            who = READERS.get(row["reader"], row["reader"])
            return f"Чита{'ют' if ' и ' in who else 'ет'} {who}."
        if not WROTE.fullmatch(said):
            return ""
        return ("Это народная сказка из собрания Александра Афанасьева."
                if row["by"] == "Александр Афанасьев" else f"Автор — {row['by']}.")

    def titled(self, said: str, who: Callable[[], str] = str) -> music.Choice | None:
        """«Включи Дюймовочку»: nobody says what that is, but it can only be a tale or a book."""
        name = _called(said, self.sure | self.signed, 0, 0, 0.9)
        return (None if not name else self._tale(name) if name in self.tales
                else self._opened(*self.titles[name], False, self._left(who)))

    def _opened(self, book: str, at: int = -1, anew: bool = False,
                left: Places | None = None) -> music.Choice:
        """From where it was left, or a story from its beginning."""
        row = self.books[book]
        items = [self._item("chapter", f"{book}, {part}" if len(row["parts"]) > 1 else book,
                            [row["url"] + file], book) for file, part, *_ in row["parts"]]
        choice = f"Включаю: {items[max(at, 0)].said}.", items, max(at, 0)
        return choice if anew or at >= 0 else _there(
            choice, self._left(str) if left is None else left, book)

    def _left(self, who: Callable[[], str]) -> Places:
        """Where they themselves have broken off, these last, and else where anybody has."""
        whose, places = who(), dict[str, Places]()
        for key, place in self.left.items():
            name, _, one = key.partition("\t")
            places.setdefault(one, {})[name] = place
        anybodys, theirs = places.get("", {}), places.get(whose, {}) if whose else {}
        return {name: anybodys[name] for name in anybodys if name not in theirs} | theirs

    def _goes_on(self, kind: str, about: str, left: Places
                 ) -> music.Choice | Callable[[], Any] | None:
        """With the last one of this kind or, if none is said, of any."""
        if about:
            if kind in {"", "chapter"} and (name := self._title(about)):
                return self._opened(self.titles[name][0], left=left)
            name = _called(about, [each for each, place in left.items()
                                   if place["kind"] != "chapter"])
        elif not (name := _last(kind, left)):
            return self._books if kind == "chapter" else None
        if name in self.books:
            return self._opened(name, left=left)
        if name in self.shelves["tales"]:
            tale = self._tale(name)
            return tale and _there(tale, left, name)
        if name:
            return lambda: _there(self.podcast(name, left[name]["feed"]), left, name)
        return None

    def leaves(self, item: music.Item, seconds: float) -> None:
        """So far somebody has heard this. If `seconds` are less than none, it is over."""
        with self.lock:
            for name in (item.of, *([f"{item.of}\t{item.whose}"] if item.whose else [])):
                self.left.pop(name, None)
                if seconds >= 0:
                    self.left[name] = {
                        "kind": "tale" if item.kind == "part" else item.kind,
                        "url": item.sources[-1], "at": round(seconds),
                        "feed": self.feeds.get(item.of, "")}
            for name in [*self.left][:-LEFT]:
                del self.left[name]
            if self.places is not None:
                alarms.saved(self.places, self.left)

    @property
    def _named(self) -> list[str]:
        return [*dict.fromkeys(name for name, _ in self.podcasts.values())]

    def podcast(self, name: str, feed: str) -> music.Choice:
        """Its episodes, beginning with the newest."""
        self.feeds[name] = feed
        found = episodes(_read(feed))
        public = {host for host in {urlsplit(url).hostname for *_, url in found} if _public(host)}
        items = [music.Item(f"выпуск от {_day(when)}: {title}", (url,), True, "episode", of=name)
                 for when, title, url in found if urlsplit(url).hostname in public]
        if not items:
            raise ValueError
        return f"Включаю подкаст {name}, {items[-1].said}.", items, len(items) - 1

    def search(self, said: str) -> music.Choice | None:
        """A podcast that is not in the list. If the directory has none of that name either, it may
        be one of the list, badly heard. None if there is nothing like it."""
        asked = PODCAST.fullmatch(_straight(said))
        if asked is None or not asked["podcast"]:
            return None
        with contextlib.suppress(OSError, HTTPException, ValueError, TypeError, KeyError,
                                 AttributeError):
            found = {_plain(row["collectionName"]): row["feedUrl"]
                     for row in json.loads(_read(DIRECTORY + quote(asked["name"])))["results"]
                     if "feedUrl" in row}
            if name := _called(asked["name"], found):
                return self.podcast(name, found[name])
            if name := _called(asked["name"], self.podcasts, least=0.75):
                return self.podcast(*self.podcasts[name])
        return None

    def _sound(self, name: str, said: str) -> music.Choice:
        """This one. «Дальше» leads to the others."""
        shelf = self.shelves["sounds"]
        return (f"Включаю {said}.", [self._item("sound", each, shelf[each]) for each in shelf],
                [*shelf].index(name))

    def _pieces(self, shelf: str, said: str) -> music.Choice:
        return f"Включаю {said}.", [self._item("music", name, self.shelves[shelf][name])
                                    for name in self._mixed(shelf, self.shelves[shelf])], 0

    def _tale(self, about: str) -> music.Choice | None:
        """That one, or else a gentle one. «Дальше» leads to others of these."""
        shelf = self.shelves["tales"]
        name = self.tales.get(_called(about, self.tales, 0.97, 0.98, 0.9), "") if about else ""
        if about and not name:
            title = _called(about, [title for title, (book, _) in self.titles.items()
                                    if self.books[book].get("tales")], 0.97, 0.98, 0.9)
            return self._opened(*self.titles[title]) if title else None
        names = [name] * bool(name) + self._mixed("tales", self.gentle - {name, self.told})
        self.told = names[0]
        return f"Включаю сказку {names[0]}.", [
            self._item("tale" if url == shelf[each][-1] else "part", each, [url], each)
            for each in names for url in shelf[each]], 0

    def _mixed(self, shelf: str, names: Collection[str]) -> list[str]:
        """In any order, but first those that begin at once."""
        return sorted(random.sample(sorted(names), len(names)), key=lambda name: not self._path(
            self.shelves[shelf][name][0]).exists())

    def _item(self, kind: str, said: str, urls: list[str], of: str = "") -> music.Item:
        there = [str(path) for path in map(self._path, urls) if path.exists()]
        return music.Item(said, (*there, *urls), kind != "sound", kind, of=of,
                          skips=self.skips.get(urls[0], 0.0))

    def _path(self, url: str) -> Path:
        return self.folder / unquote(urlsplit(url).path).rpartition("/")[2]

    def run(self, closing: threading.Event) -> None:
        """Whatever is in the list and not here yet, one file after the other."""
        urls = [url for shelf in self.shelves.values() for some in shelf.values() for url in some
                if "://" in url] + [row["url"] + file for row in self.books.values()
                                    for file, *_ in row["parts"]]
        while missing := [url for url in urls if not self._path(url).exists()]:
            for url in missing:
                if closing.is_set():
                    return
                try:
                    self._fetch(url, closing)
                except (OSError, HTTPException, ValueError) as error:
                    self.log("a show was not fetched", error=type(error).__name__)
                    if not internet.there():
                        break
            closing.wait(RETRY_S)
        self.log("shows", files=len(urls))

    def _fetch(self, url: str, closing: threading.Event) -> None:
        """The whole file or nothing of it."""
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self._path(url)
        part = path.with_name(f"{path.name}.part")
        try:
            with _opened(url) as reply, part.open("wb") as file:
                size = int(reply.headers["Content-Length"] or 0)
                if not 0 < size <= MOST:
                    raise ValueError
                while piece := reply.read(PIECE):
                    if closing.is_set():
                        return
                    file.write(piece)
                if file.tell() != size:
                    raise ValueError
            part.replace(path)
        finally:
            part.unlink(missing_ok=True)
