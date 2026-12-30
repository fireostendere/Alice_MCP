"""Sounds to fall asleep to, recorded tales and podcasts, beside the radio and the home's music.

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
from datetime import datetime
from email.utils import parsedate_to_datetime
from functools import partial
from http.client import HTTPException
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree

from alice_mcp import moments, music, radio, songs

DIRECTORY = "https://itunes.apple.com/search?media=podcast&country=ru&limit=8&term="
TIME_S, RETRY_S = 10, 3600.0
PIECE = 1 << 16
MOST = 200_000_000  # Bytes of a file: the longest tale of the list has 148 MB.
FEED = 8_000_000  # And of a feed: more is left out. Few begin with the oldest episode.
EPISODES, TITLE = 100, 150  # The newest ones, and so many letters of a title.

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
NAMES = re.compile(
    rf"{music._POLITE}(?:(?:назови|перечисли|скажи) )?(?:какие (?:(?:есть|ты|у тебя|знаешь) )*"
    r"подкасты(?: (?:есть|ты|знаешь|у тебя|можешь|включить))*|(?:список )?подкастов)")
_ANY = (r"(?:люб|друг|интересн)(?:ой|ый|ого|ую|[ыи]е)|как\w+ ?нибудь|(?:сам\w? )?выбери(?: сам\w?)?"
        r"|на твой (?:выбор|вкус)|все равно")
SOME = re.compile(rf"{_BEGINS}(?:(?P<any>{_ANY}) )*подкаст\w?(?: (?P<rather>{_ANY}))?")
WHICH_PODCAST = "Какой включить?"
COUNT = "первый", "второй", "третий"  # Of those that this question names.
EPISODE = re.compile(rf"(?:{music._PLAY.pattern})?(?:(?P<back>предыдущ|прошл)|следующ)\w+ "
                     r"(?:выпуск|эпизод)(?: подкаста)?")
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


def _called(said: str, names: Iterable[str], inside: float = 0, begins: float = 0.92,
            least: float = 0.85) -> str:
    """Which of these names sounds like that, in whatever case, "" if none does so at `least`. Of
    a part of a name see radio.py."""
    whole, bare = songs._keys(said)
    best, _, name = max(((max(radio.like(whole, keys[0], inside, begins),
                              radio.like(bare, keys[1], inside, begins)), -place, name)
                         for place, name in enumerate(names) for keys in [songs._keys(name)]),
                        default=(0.0, 0, ""))
    return name if best >= least else ""


class Shows:
    """The list and the folder with its files, the same for all stations of this program."""

    def __init__(self, folder: Path, log: Callable[..., None]) -> None:
        self.folder, self.log = folder, log
        rows = json.loads(files("alice_mcp").joinpath("shows.json").read_text(encoding="utf-8"))
        # Their addresses, by any of their names, and what else there is a sound of.
        self.podcasts = {name: (row["said"], row["feed"]) for row in rows.pop("podcasts")
                         for name in (row["said"], *row.get("also", ()))}
        self.of = {row["said"]: row["of"] for row in rows["sounds"]}
        # «Выключи звук» alone is about the loudspeaker.
        this = (r"(?:эт\w+ )?(?:сказк[уи]|подкаст|выпуск|колыбельн\w+|шум|звуки|пение|"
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

    def wish(self, said: str) -> music.Choice | Callable[[], music.Choice | str] | None:
        """What these plain words in small letters want of all this, or how to fetch it. None if
        it is nothing of this, or has a name that is not in the list."""
        said = _straight(said)
        if NAMES.fullmatch(said):
            return self.names
        if some := SOME.fullmatch(said):
            return (partial(self.podcast, *random.choice([*self.podcasts.values()]))
                    if some["any"] or some["rather"] else self.which)
        asked = PODCAST.fullmatch(said)
        if asked and (asked["podcast"] or asked["newest"]):
            name = asked["name"]
            name = (self._named[COUNT.index(name)] if name in COUNT
                    else _called(name, self.podcasts))
            return partial(self.podcast, *self.podcasts[name]) if name else None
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
        tale = TALE.fullmatch(said)
        return self._tale(tale["about"] or "") if tale else None

    def order(self, said: str, kind: str) -> str:
        """What is to become of something of this `kind` that is on, "" if this is not about it."""
        if kind == "episode" and (episode := EPISODE.fullmatch(said)):
            return "earlier" if episode["back"] else "next"
        return next((order for order, way in self.orders if way.fullmatch(said)), "")

    def names(self) -> str:
        return f"Например, {', '.join(self._named[:6])}."

    def which(self) -> str:
        return f"Есть {', '.join(self._named[:len(COUNT)])} и другие. {WHICH_PODCAST}"

    @property
    def _named(self) -> list[str]:
        return [*dict.fromkeys(name for name, _ in self.podcasts.values())]

    def podcast(self, name: str, feed: str) -> music.Choice:
        """Its episodes, beginning with the newest."""
        found = episodes(_read(feed))
        public = {host for host in {urlsplit(url).hostname for *_, url in found} if _public(host)}
        items = [music.Item(f"выпуск от {_day(when)}: {title}", (url,), True, "episode")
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
        name = _called(about, shelf, 0.97, 0.98, 0.9) if about else ""
        if about and not name:
            return None
        names = [name] * bool(name) + self._mixed("tales", self.gentle - {name, self.told})
        self.told = names[0]
        return f"Включаю сказку {names[0]}.", [
            self._item("tale" if url == shelf[each][-1] else "part", each, [url])
            for each in names for url in shelf[each]], 0

    def _mixed(self, shelf: str, names: Collection[str]) -> list[str]:
        """In any order, but first those that begin at once."""
        return sorted(random.sample(sorted(names), len(names)), key=lambda name: not self._path(
            self.shelves[shelf][name][0]).exists())

    def _item(self, kind: str, said: str, urls: list[str]) -> music.Item:
        there = [str(path) for path in map(self._path, urls) if path.exists()]
        return music.Item(said, (*there, *urls), kind != "sound", kind)

    def _path(self, url: str) -> Path:
        return self.folder / unquote(urlsplit(url).path).rpartition("/")[2]

    def run(self, closing: threading.Event) -> None:
        """Whatever is in the list and not here yet, one file after the other."""
        urls = [url for shelf in self.shelves.values() for some in shelf.values() for url in some
                if "://" in url]
        while missing := [url for url in urls if not self._path(url).exists()]:
            for url in missing:
                if closing.is_set():
                    return
                try:
                    self._fetch(url, closing)
                except (OSError, HTTPException, ValueError) as error:
                    self.log("a show was not fetched", error=type(error).__name__)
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
