#!/usr/bin/env python3
"""Makes the file that «Вега» answers «где ближайшая аптека» from.

    python scripts/places.py Београд belgrade.json

The city is called as on https://www.openstreetmap.org. A public Overpass server is asked for it
once and as a whole: a question about the surroundings of a home would tell where that is, so there
is none, and where the home is only the program knows that reads the file. The data are
© OpenStreetMap contributors, under the Open Database License
(https://www.openstreetmap.org/copyright), and so is the file that is made of them: whoever passes
it on must say so.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from math import cos, hypot, radians
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# It serves any project (https://overpass.private.coffee); overpass-api.de wants to know who asks.
SERVER = "https://overpass.private.coffee/api/interpreter"
AGENT = {"User-Agent": "Mozilla/5.0"}
ABOUT = ("© OpenStreetMap contributors, Open Database License (ODbL) 1.0, "
         "https://www.openstreetmap.org/copyright")
# What each kind is called on the map; alice_mcp/places.py knows how people call it.
KINDS = {("amenity", value): value for value in (
    "pharmacy", "atm", "cafe", "restaurant", "post_office", "hospital", "fuel", "veterinary")} | {
    ("amenity", "clinic"): "clinic", ("amenity", "doctors"): "clinic"} | {
    ("shop", value): value for value in (
        "supermarket", "convenience", "bakery", "hairdresser", "pet", "florist", "hardware")} | {
    ("shop", "doityourself"): "hardware", ("shop", "houseware"): "hardware",
    ("leisure", "park"): "park", ("leisure", "playground"): "playground",
    ("highway", "bus_stop"): "bus_stop", ("railway", "tram_stop"): "tram_stop"}
STREETS = ("trunk|primary|secondary|tertiary|unclassified|residential|living_street|pedestrian"
           "|service|footway")
# A clinic of one doctor or for one organ is none that everybody goes to.
FOR_ALL = re.compile(r"дом\w* здрав|dom\w* zdrav|здравствен\w+ (?:станиц|цент)|амбулант|ambulant"
                     r"|поликлини|poliklini", re.IGNORECASE)
BESIDE = 60  # Metres from a street without which nobody calls a place by it.
CELL = 200  # Metres: streets are looked for only near by.

# Serbian as a Russian voice reads it. The Latin letters first,
SERBIAN = dict(zip("abcčćdđefghijklmnoprsštuvzž", "абцчћдђефгхијклмнопрсштувзж", strict=True))
# then those that Russian does not have. «Ј» and a vowel are one letter, but after a consonant.
VOWEL = "аеиоуэ"
LETTERS = tuple((re.compile(old), new) for old, new in (
    ("^е|(?<=[аоу])е", "э"),
    (rf"(?<=[^{VOWEL}\W])ј(?=[{VOWEL}])", "ьј"),
    ("ја", "я"), ("је", "е"), ("ју", "ю"), ("ји", "и"), ("ј", "й"),
    ("ља", "ля"), ("љо", "лё"), ("љу", "лю"), ("љ(?=[еи])", "л"), ("љ", "ль"),
    ("ња", "ня"), ("њо", "нё"), ("њу", "ню"), ("њ(?=[еи])", "н"), ("њ", "нь"),
    ("[ђџ]", "дж"), ("ћ", "ч")))
# «C» is «ц» in «Cvet», «crna», «Milica», «Metalac» and «car», and «к» in «Casa» and «Organic».
PLAIN = ((re.compile("(?<=v)ic$"), "ić"), (re.compile(
    "c(?![eiv]|r[nv]|ka|a$|$|ar(?:a|ica|sk.*|stv.*)?$)|(?<=i)c$"), "k"))
ACCENTS = str.maketrans("éèêëàáâäóòôöíìîïúùûüñç", "eeeeaaaaooooiiiiuuuuns")
# A word that no Serbian one looks like is read rather as an English one,
FOREIGN = re.compile(r"[qwxy]|[cst]h|ph|ck(?!a)|ee|oo|ou|ea(?=[a-z])|tion|([a-z])\1")
ENGLISH = tuple((re.compile(old), new) for old, new in (
    ("sch|sh", "ш"), ("tch|ch", "ч"), ("ph", "ф"), ("tion", "шн"), ("th", "т"),
    ("que$|ck|q", "к"), ("wh?", "в"), ("x", "кс"),
    ("ya", "ја"), ("ye", "је"), ("yu|you", "ју"), ("^yo", "јо"), ("y", "и"),
    ("oo|ou", "у"), ("ee|ea", "и"), ("c(?=[eiy])", "с"), ("c", "к"), ("(?<![iln])j", "дж"),
    (r"([a-z])\1", r"\1")))
# and these are too well known for that.
SAID = dict(pair.split("=") for pair in """
and=энд asia=азия banca=банка barbershop=барбершоп beauty=бьюти belgrade=белград black=блэк
blue=блу by=бай cafe=кафе caffe=кафе care=кэр center=центр city=сити club=клаб coffee=кофи
creative=креатив cuisine=кюизин cup=кап cut=кат dream=дрим drive=драйв flower=флауэр free=фри
fresh=фреш garden=гарден go=гоу hair=хэйр happy=хэппи home=хоум house=хаус java=джава
kitchen=китчен life=лайф line=лайн lounge=лаундж love=лав lucky=лаки mc=мак medica=медика
money=мани mr=мистер my=май new=нью office=офис one=уан petit=пти pharmacy=фармаси pizza=пицца
place=плейс play=плэй point=пойнт price=прайс prime=прайм pub=паб queen=куин service=сервис
snack=снэк soul=соул space=спейс specialty=спешиалти store=стор street=стрит style=стайл
sushi=суши the=зэ time=тайм trade=трейд urban=урбан wine=вайн world=уорлд
""".split())
# A street that is called after somebody, and any other name.
OF = {"i": "Первого", "ii": "Второго", "iii": "Третьего", "dr": "Доктора", "др": "Доктора"}
IS = {"i": "1", "ii": "2", "iii": "3", "dr": "Доктор", "др": "Доктор"}
TYPED = re.compile(r"булевар|трг|кей|пут\b|друм|пролаз|прилаз|сквер|плато|сокаче|обала|мост\b"
                   r"|венац|стаза|алея|променада|магистрала|улица|шеталиште|населе", re.IGNORECASE)


def _word(found: re.Match[str]) -> str:
    word = found[0]
    said = word.lower()
    if said in SAID:
        said = SAID[said]
    else:
        if FOREIGN.search(said) and not re.search("[čćšžđ]", said):
            for pattern, new in ENGLISH:
                said = pattern.sub(new, said)
        elif not re.search("[čćšžđ]", said):
            for pattern, new in PLAIN:
                said = pattern.sub(new, said)
        for old, new in (("dž", "џ"), ("lj", "љ"), ("nj", "њ")):
            said = said.replace(old, new)
        said = "".join(SERBIAN.get(letter, letter) for letter in said)
        for pattern, new in LETTERS:
            said = pattern.sub(new, said)
    if len(word) > 1 and word.isupper() and not re.search(rf"[^{VOWEL}яёюьй][{VOWEL}яёю]", said):
        return said.upper()  # «ОТП» is spelled, «НИС» is not.
    return said[0].upper() + said[1:] if word[0].isupper() else said


def spoken(name: str, short: dict[str, str] = IS) -> str:
    """A name in Russian letters, without what is only there for the eye."""
    name = (re.sub(r"\s*[/(].*", "", name) or name).translate(ACCENTS)
    name = re.sub(r"\b(I{1,3}|[DdДд][rр])\b\.?", lambda found: short[found[1].lower()], name)
    name = re.sub(r"\s*&\s*", " и ", re.sub(r"\s*\+", " плюс", name))
    name = re.sub(r"(?<=[a-zа-я])(?=[A-ZА-Я])|(?<=\d)(?=[^\W\d])", " ", name)  # DriveCafe.
    name = re.sub(r"[^\W\d_]+", _word, re.sub(r"[„”“\"'’«»]", "", name))
    return " ".join(re.sub(r"(?<=\d)\.|[.,:;!|]+(?= |$)", "", name).split())


def street(name: str) -> str:
    """«улица Войводе Степе», «Булевар ослободженя»."""
    said = spoken(name, OF)
    return said if TYPED.search(said) else f"улица {said}"


class Streets:
    """All streets of the city, by the cells through which they lead."""

    def __init__(self, ways: Iterable[dict[str, Any]], north: float) -> None:
        self.east = cos(radians(north))
        self.cells = defaultdict[tuple[int, int], list[tuple[Any, Any, str]]](list)
        for way in ways:
            line = [self.metres(point["lat"], point["lon"]) for point in way["geometry"]]
            for start, end in zip(line, line[1:], strict=False):
                (left, right), (low, high) = (sorted(int(both // CELL) for both in pair)
                                              for pair in zip(start, end, strict=True))
                for x in range(left, right + 1):
                    for y in range(low, high + 1):
                        self.cells[x, y].append((start, end, way["tags"]["name"]))

    def metres(self, lat: float, lon: float) -> tuple[float, float]:
        return 111195 * lon * self.east, 111195 * lat

    def beside(self, lat: float, lon: float) -> str:
        """The nearest one, "" if none is near."""
        x, y = here = self.metres(lat, lon)
        near = [(_way(here, start, end), name) for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                for start, end, name in self.cells.get((int(x // CELL) + dx, int(y // CELL) + dy),
                                                       ())]
        way, name = min(near, default=(BESIDE + 1, ""))
        return name if way <= BESIDE else ""


def _way(here: tuple[float, float], start: tuple[float, float], end: tuple[float, float]) -> float:
    """From a point to a line."""
    (x, y), (dx, dy) = ((there[0] - start[0], there[1] - start[1]) for there in (here, end))
    along = max(0.0, min(1.0, (x * dx + y * dy) / (dx * dx + dy * dy or 1)))
    return hypot(x - along * dx, y - along * dy)


def _cyrillic(text: str | None) -> bool:
    return bool(text and re.search("[а-яђјљњћџ]", text.lower()))


def collected(elements: list[dict[str, Any]]) -> dict[str, list[list[Any]]]:
    """The places of each kind: where, what it is called, in which street and when it is open."""
    ways = [each for each in elements if "geometry" in each]
    rows, some = defaultdict[str, list[list[Any]]](list), list[tuple[str, dict[str, Any], Any]]()
    known = defaultdict[str, Counter[str]](Counter)  # How the names in Latin letters sound.
    for each in elements:
        tags = each.get("tags", {})
        kind = next((KINDS[pair] for pair in tags.items() if pair in KINDS), "")
        name = tags.get("name", "")
        if tags.get("amenity") == "bank" and tags.get("atm") == "yes":
            kind = "atm"
        if kind == "park" and not name or "geometry" in each or not kind:
            continue  # A park without a name is a lawn.
        if tags.get("amenity") in {"clinic", "doctors", "hospital"} and FOR_ALL.search(name):
            kind = "clinic"
        elif kind == "clinic":
            continue
        some.append((kind, tags, each.get("center", each)))
        if _cyrillic(tags.get("name:sr")):
            known[name.lower()][tags["name:sr"]] += 1
    streets = Streets(ways, some[0][2]["lat"] if some else 0)
    for kind, tags, at in some:
        lat, lon = round(at["lat"], 5), round(at["lon"], 5)
        name = tags.get("name") or tags.get("brand") or kind == "atm" and tags.get("operator") or ""
        if not _cyrillic(name):
            (name, _), = known[name.lower()].most_common(1) or [(name, 0)]
        if kind == "post_office" and re.match(r"\d{5}\b", name):
            name = ""  # It is the postcode.
        stop, where = kind.endswith("stop"), ""
        if "addr:street" in tags and not stop:
            where = street(tags["addr:street"])
        elif not stop and (beside := streets.beside(lat, lon)):
            where = f"рядом {street(beside)}"
        hours = "" if tags.get("amenity") == "bank" else tags.get("opening_hours", "")
        said = spoken(name, OF if stop or kind == "park" else IS)
        rows[kind].append([lat, lon, said, where, hours])
    return dict(rows)


def query(city: str) -> str:
    """All of these in this city. Never «around» anything."""
    values = defaultdict[str, list[str]](list)
    for key, value in KINDS:
        values[key].append(value)
    some = "".join(f'nwr(area.city)["{key}"~"^({"|".join(each)})$"];'
                   for key, each in values.items())
    name = json.dumps(city, ensure_ascii=False)
    return ('[out:json][timeout:180][maxsize:268435456];'
            f'area["boundary"="administrative"]["name"={name}]->.city;'
            f'({some}nwr(area.city)["amenity"="bank"]["atm"="yes"];);out tags center;'
            f'way(area.city)["highway"~"^({STREETS})$"]["name"];out tags geom;')


def main() -> None:
    city, target = sys.argv[1:]
    try:
        with urlopen(Request(SERVER, urlencode({"data": query(city)}).encode(), AGENT),
                     timeout=300) as reply:
            told = json.loads(reply.read())
    except HTTPError as error:
        raise SystemExit(f"The server refused ({error.code}); it may be busy, try again later"
                         ) from None
    if "remark" in told:
        raise SystemExit(f"The server has not finished: {told['remark']}")
    if not (rows := collected(told["elements"])):
        raise SystemExit("There is nothing in a city of that name")
    Path(target).write_text(json.dumps({
        "about": ABOUT, "city": city, "date": told["osm3s"]["timestamp_osm_base"][:10],
        "places": rows}, ensure_ascii=False), encoding="utf-8")
    print(", ".join(f"{kind} {len(each)}" for kind, each in rows.items()))


if __name__ == "__main__":
    main()
