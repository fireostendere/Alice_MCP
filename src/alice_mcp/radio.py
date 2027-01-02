"""Radio stations of the internet and how people call them: no account, no cloud of Yandex.

The list comes from radio-browser.info, which anybody may use and add to: for the countries of this
home, the most heard first. It is kept here and made anew once a week; what is listened to is told
to nobody but the station itself. A name is found by its sound, for the recognizer writes «релакс
эф эм» or «монте карло» where the list has Relax FM and Monte Carlo.
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from http.client import HTTPException
from pathlib import Path
from typing import Any

from alice_mcp import alarms, encyclopedia

SERVERS = ("https://de1.api.radio-browser.info", "https://fi1.api.radio-browser.info")
MOST = 1000  # Of each country.
WEEK_S, RETRY_S = 7 * 86400, 3600
AGENT = {"User-Agent": "Mozilla/5.0"}
FIRST = "европа плюс"  # What is on before anybody has named one.
_LETTERS = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя", (
    "a", "b", "v", "g", "d", "e", "e", "j", "z", "i", "i", "k", "l", "m", "n", "o", "p", "r", "s",
    "t", "u", "f", "h", "c", "c", "s", "s", "", "i", "", "e", "u", "a"), strict=True)) | dict(
        zip("čćšžđ", "ccsjj", strict=True))
# Whatever is written in Latin letters sounds rather like this to somebody who speaks Russian.
_LATIN = tuple((re.compile(old), new) for old, new in (
    ("sch|sh", "s"), ("zh", "j"), ("kh", "h"), ("ts|tz", "c"), ("ph", "f"), ("ck|q", "k"),
    ("ch", "c"), ("th", "t"), ("w", "v"), ("x+", "ks"), ("oo|ou", "u"), ("ee|ea", "i"),
    ("y(?=[aou])", ""), ("y", "i"), ("c(?=[eiy])", "s"), ("c(?!$)(?=[^eiy])|c$", "k")))
# Words whose letters say nothing about their sound, or that are written in several ways.
_SAID = {"love": "lav", "like": "laik", "dance": "dens", "jazz": "djaz", "energy": "enerdji",
         "house": "haus", "night": "nait", "business": "biznes", "lounge": "launj", "deep": "dip",
         "club": "klab", "cafe": "kafe", "time": "taim", "smooth": "smus", "one": "van",
         "nrj": "enerdji", "news": "nus", "nashe": "nase", "world": "vorld", "summer": "samer",
         "funk": "fank", "black": "blek", "life": "laif", "nice": "nais", "white": "vait",
         "live": "laiv", "euro": "evro", "europe": "evrop", "europa": "evropa", "mayak": "maak",
         "coffee": "kofe", "lady": "ledi", "michael": "maikl", "jackson": "djekson", "окей": "ok",
         "эс": "s", "эхо": "eho"}
# A name that is spelled: «ди эф эм», «ти ди ай».
_SPELLED = {"эй": "a", "би": "b", "си": "c", "ди": "d", "дэ": "d", "эф": "f", "джи": "g",
            "эйч": "h", "ай": "i", "джей": "j", "кей": "k", "ка": "k", "эл": "l", "эль": "l",
            "эм": "m", "эн": "n", "пи": "p", "ар": "r", "эр": "r", "эс": "s", "ти": "t",
            "тэ": "t", "ви": "v", "икс": "x", "фм": "fm"}
_LETTER = "|".join(_SPELLED)
# These say no more than that it is a station, or how it is sent.
_IDLE = re.compile(
    r"радио(?:станци\w+)?|радыё|radio(?:station)?|radyo|fm|фм|эфэм|online|онлайн|stream|поток"
    r"|канал|станци\w+|основной|main|mix|aac|mp3|flac|hdr|hq|hd|https?|kbps|kbs|кбит|мгц|the|ru"
    r"|х|ые|128|192|256|320")
_PARTS = re.compile(r"[|/()\[\]«»\"*:;,]| [-–—]+ ")
_WAVE = re.compile(r"\b24/7\b|\b101\.ru\b|\b\d{2,3}[.,]\d\b|\b\d{2,3}(?= ?(?:fm|фм|мгц)\b)",
                   re.IGNORECASE)
# What is only there for the eye.
_MARKS = re.compile(
    rf"(?:{_WAVE.pattern})|\b(?:\d+ ?(?:kbps|kbs|k|кбит\S*|aac)|aac\+?|mp3|flac|hq|hdr|stream"
    r"|online|мгц|mhz)(?!\w)|[^\w\s.,&'+-]", re.IGNORECASE)


def _kinds(*rows: tuple[str, str]) -> tuple[tuple[re.Pattern[str], re.Pattern[str]], ...]:
    """What people call a kind of station, and what the list does."""
    return tuple((re.compile(rf"\b(?:{said})\b"), re.compile(rf"\b(?<!\b[ckj]-)(?:{tags})\b"))
                 for said, tags in rows)


# The recognizer writes some of these in Latin letters.
MUSIC = _kinds(
    (r"джаз\w{0,5}|jazz", "jazz|джаз"), (r"шансон\w{0,3}", "chanson|shanson|шансон"),
    (r"классическ\w+ рок\w?", "classic rock"),
    (r"классик\w{1,2}|классическ\w+(?! рок)", r"classical|классическ\w+|классика"),
    (r"(?:танцевальн|клубн|(?:по)?весел|бодр|энергичн|ритмичн|зажигательн)\w+|клубняк\w?"
     r"|для (?:танцев|вечеринки|праздника|уборки|настроения)|под (?:танцы|уборку)", "dance|party"),
    (r"диско(?:тек\w)?", "disco|дискотека"), (r"итало", "italo"), (r"транс", "trance"),
    (r"дип хаус|deep house", "deep house"),  # The longer name first: what is left is more.
    (r"электронн\w+|электроник\w|техно|хаус|house", "electronic|techno|house"),
    (r"дабстеп", "dubstep"), (r"фонк", "phonk|фонк"),
    (r"драм энд бе?йс\w?|drum and bass", r"drum ?(?:and|n|&) ?bass|dnb"),
    (r"lo fi|лоу ?фай|для (?:работы|учебы|чтения)|под (?:работу|учебу|чтение)", "lo-?fi"),
    (r"инди|indie|альтернатив\w+", "indie|alternative"), (r"панк\w?|punk", "punk|панк"),
    (r"соул|soul|rnb|эр эн би", "soul|r'?n'?b"), (r"фанк\w?|funk", "funk"),
    (r"детск\w+|для (?:детей|детишек|ребенка|малыш\w*)|детям|ребенку", r"kids|children|детск\w+"),
    (r"ретро|стар(?:ы[ейх]|ую|о[ейм]|инн\w+)", "retro|oldies|ретро"),
    (r"семидесят\w+", "70s|1970s|70e"), (r"восьмидесят\w+", "80s|1980s|80e|80-х"),
    (r"девяност\w+", "90s|1990s|90e|90-х"), (r"двухтысячн\w+|нулевых", "2000s|00s"),
    (r"рэп\w?|реп\w?|rap|хип|хоп", "hip-hop|hip hop|rap|рэп"),
    (r"метал|металла?", "metal|метал"), (r"блюз\w{0,4}", "blues|блюз"),
    (r"рок\w?|роков\w+|rock", "rock|рок"), (r"[kк] pop|(?:к|кей) поп|корейск\w+", "k-pop"),
    (r"(?<!\b[kк] )(?<!\bкей )(?:поп|pop)|попс\w{1,4}", "pop|поп"),
    (r"хит(?:ы|ов|ами)?|(?:популярн|современн|модн)\w+|нов(?:ая|ую|ые|ых|инки|инок)",
     "hits|хит|top 40"),
    (r"(?:(?:по)?спокойн|тих|негромк|легк|расслабляющ|фонов|медитативн)\w+|фоном|на фон\w?"
     r"|чил\w*(?: аут\w?)?|релакс\w?|лаунд?ж|эмбиент|перед сном|на ночь"
     r"|для (?:сна|медитации|йоги|отдыха|гостей|ужина|обеда|завтрака|фона|души|готовки)"
     r"|под (?:ужин|обед|завтрак|готовку|йогу|сон|кофе|вино)",
     "relax|chillout|lounge|ambient|релакс"),
    (r"(?:грустн|печальн|медленн|лирическ|душевн)\w+|баллад\w?", r"ballads?|slow|баллад\w*"),
    (r"(?:для )?романтич\w+(?: (?:ужин|вечер|свидани)\w+)?|для (?:свидания|романтики)",
     r"love|romantic|романтич\w+"),
    (r"инструментальн\w+|без слов", "instrumental"), (r"гитарн\w+|на гитаре", r"guitar|гитар\w*"),
    (r"фортепианн\w+|на (?:пианино|фортепиано|рояле)", "piano|фортепиано"),
    (r"для (?:тренировки|спорта|фитнеса|бега|зарядки)|под (?:тренировку|зарядку)",
     "fitness|workout"),
    (r"новогодн\w+|рождественск\w+", r"christmas|новый год|новогод\w+"),
    (r"народн\w+|фолк\w?", r"folk|народн\w+|narodna"), (r"кантри", "country|кантри"),
    (r"бардовск\w+|бардов|под гитару", r"бард\w*|авторск\w+"), (r"регги", "reggae|регги"),
    (r"сербск\w+", r"serbian|srps\w+|narodna"), (r"балканск\w+", "balkan"),
    (r"русск\w+", r"russian|русск\w+"), (r"советск\w+|ссср", r"советск\w+|ссср"),
    (r"(?:зарубежн|иностранн|английск|западн)\w+", r"international|english|зарубежн\w+"),
    (r"цыганск\w+", r"gypsy|цыганск\w+"), (r"латин\w+", r"latin\w*"),
    (r"звуки природы", "природы"))
KINDS = (*MUSIC, *_kinds(
    (r"новост\w+", r"news|новост\w+|вести"), (r"разговорн\w+", "talk"),
    (r"юмор\w*", "humor|humour|comedy|юмор")))
_NOW = re.compile(rb"StreamTitle='(.*?)';(?:\w|\0|$)", re.DOTALL)


def key(text: str) -> str:
    """How that sounds, in whichever letters: «релакс» and Relax, «двести два» and 202."""
    text = re.sub(rf"\b(?:{_LETTER})(?: (?:{_LETTER}))+\b", lambda spelled: "".join(
        _SPELLED[name] for name in spelled[0].split()), _WAVE.sub(" ", text.lower()))
    # «D FM» is how DFM may be heard, and «джем ф м» any of the others.
    text = re.sub(r"\b([a-z]) (?=fm\b)|\bф м\b", r"\1", text)
    sounds: list[str] = []
    before = 0
    for word in re.findall(r"\d+|[^\W\d_]+", text.replace("ё", "е")):
        number = 0 if _IDLE.fullmatch(word) else int(word) if word.isdecimal() else (
            encyclopedia.number(word) or 0)
        if number and before % 10 ** len(str(number)) == 0 < before:  # «Двадцать один».
            before += number
            sounds[-1] = str(before)
            continue
        before = number
        if number:
            word = str(number)
        elif _IDLE.fullmatch(word):
            continue
        elif word in _SAID:
            word = _SAID[word]
        elif re.search("[a-z]", word):
            for old, new in _LATIN:
                word = old.sub(new, word)
        sounds.append("".join(_LETTERS.get(letter, letter) for letter in word))
    return re.sub(r"([a-z])\1+", r"\1", " ".join(sounds))


def like(said: str, name: str, inside: float = 0.84, begins: float = 0.92) -> float:
    """How much one key is like another. A part of a name counts less: «Рекорд Техно» `begins` with
    «рекорд», «токинг» is `inside` of Modern Talking. Another number is another name."""
    if not said or not name:
        return 0.0
    here, words, size = SequenceMatcher(None, "", said, autojunk=False), name.split(), len(
        said.split())
    numbers, best = re.findall(r"\d+", said), 0.0
    parts = [(name, 1.0), *((" ".join(words[at:at + size]), inside if at else begins)
                            for at in range(len(words) - size + 1))]
    for part, sure in parts:
        here.set_seq1(part)
        if min(here.real_quick_ratio(), here.quick_ratio()) * sure > best and (
                not numbers or numbers == re.findall(r"\d+", part)):
            best = max(best, here.ratio() * sure)
    return best


def enough(said: str) -> float:
    """How much a name must be like this key to be meant by it."""
    return 0.8 if len(said) > 5 else 0.85


@dataclass(frozen=True)
class Station:
    """One name, as the list writes it, and where it sounds: the most heard address first."""

    name: str
    sources: tuple[str, ...]
    keys: tuple[str, ...]
    tags: str

    @property
    def said(self) -> str:
        """As she says it."""
        name = " ".join(_MARKS.sub(" ", self.name).split()).strip(" .,-+")
        name = " ".join(word.capitalize() if len(word) > 4 and word.isupper() else word
                        for word in name.split())
        return name if re.search(r"радио|radio|\b(?:fm|фм)\b", name, re.IGNORECASE) else (
            f"радио {name}")


def stations(rows: list[dict[str, Any]]) -> list[Station]:
    """The rows of the list, the most heard first, with the doubles of a name under one of them."""
    known: dict[str, Station] = {}
    for row in rows:
        name, url = str(row["name"]).strip(), str(row["url"])
        parts = [part.strip(" -–—.!") for part in _PARTS.split(_WAVE.sub(" ", name))]
        keys = tuple(dict.fromkeys(filter(None, map(key, (name, *parts)))))
        if not keys or not url.startswith(("http://", "https://")):
            continue
        first = next((part for part in parts if key(part)), name)
        same = known.get(key(first))
        if same is None:
            known[key(first)] = Station(first, (url,), keys, str(row["tags"]).lower())
        elif url not in same.sources and len(same.sources) < 3 and keys[0] in same.keys:
            known[key(first)] = Station(same.name, (*same.sources, url), same.keys, same.tags)
    return list(known.values())


def find(known: list[Station], said: str) -> int | None:
    """Which of them is meant."""
    wanted = key(said)
    best = max(((max(like(wanted, name) * (1 if at < 2 else 0.95)
                     for at, name in enumerate(station.keys)), -place)
                for place, station in enumerate(known)), default=(0.0, 0))
    return -best[1] if best[0] >= enough(wanted) else None


def genre(known: list[Station], said: str) -> list[int]:
    """All that are of every kind that is named: the most heard first, but rather those that are
    called so. Whoever claims to be of any kind comes last, and is not believed to be of two."""
    wanted, places = [tags for asked, tags in KINDS if asked.search(said)], list[tuple[int, int]]()
    for place, station in enumerate(known):
        name, claims = station.name.lower(), station.tags.count(",") > 3
        if not wanted or claims and wanted[1:]:
            continue
        if all(tags.search(f"{station.tags} {name}") for tags in wanted):
            unlikely = claims + sum(not tags.search(name) for tags in wanted)
            places.append(((place + 1) * 10 ** unlikely, place))
    return [place for _, place in sorted(places)]


def now(source: str) -> str:
    """What this station says that it plays, mostly «artist - title»: half of them do."""
    request = urllib.request.Request(source, headers={**AGENT, "Icy-MetaData": "1"})
    with urllib.request.urlopen(request, timeout=4) as stream:
        every = int(stream.headers.get("icy-metaint") or 0)
        if not 0 < every <= 1 << 17:
            return ""
        stream.read(every)
        told = _NOW.search(stream.read(stream.read(1)[0] * 16))
    if told is None:
        return ""
    try:
        text = told[1].decode()
    except UnicodeError:
        text = told[1].decode("cp1251", "replace")
    text = re.sub(r"[_\s]+", " ", re.sub(r" - \d+:\d\d$|\([^()]*\)|\[[^][]*\]", "", text)).strip()
    return text if re.fullmatch(r"[^{}<>]*\w[^{}<>]* - [^{}<>]*\w[^{}<>]*", text) else ""


class Radio:
    """The list, the same for all stations of this program, and which one was on last."""

    def __init__(self, path: Path, countries: list[str], log: Callable[..., None]) -> None:
        self.path, self.countries, self.log = path, countries, log
        self.known: list[Station] = []
        self.rows: list[dict[str, Any]] = []
        self.last, self.since = "", 0.0
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            kept = json.loads(path.read_text(encoding="utf-8"))
            self.known, self.last = stations(kept["stations"]), str(kept["last"])
            self.since, self.rows = float(kept["since"]), kept["stations"]

    def run(self, closing: threading.Event) -> None:
        while not closing.wait(max(self.since + WEEK_S - time.time(), 0)):
            try:
                rows = self._fetched()
                self.known, self.rows, self.since = stations(rows), rows, time.time()
                self._keep()
                self.log("radio stations", count=len(self.known))
            except (OSError, ValueError, KeyError, TypeError) as error:
                self.log("no list of radio stations", error=type(error).__name__)
                self.since = time.time() - WEEK_S + RETRY_S

    def chosen(self, said: str) -> None:
        """This one is on, by the name that she gives it."""
        if said != self.last:
            self.last = said
            self._keep()

    def _keep(self) -> None:
        alarms.saved(self.path, {"since": self.since, "last": self.last, "stations": self.rows})

    def _fetched(self) -> list[dict[str, Any]]:
        for server in SERVERS:
            with contextlib.suppress(OSError, ValueError, HTTPException):
                rows = []
                for country in self.countries:
                    with urllib.request.urlopen(urllib.request.Request(
                            f"{server}/json/stations/search?countrycode={country}&hidebroken=true"
                            f"&order=clickcount&reverse=true&limit={MOST}", headers=AGENT),
                            timeout=20) as reply:
                        rows += json.load(reply)
                return [{"name": row["name"], "url": row["url_resolved"] or row["url"],
                         "tags": row["tags"]}
                        for row in sorted(rows, key=lambda row: -int(row["clickcount"]))]
        raise OSError
