"""The weather and the time of a place that somebody has named, for vega_services.yaml.

    python3 vega_city.py в "нижнем новгороде"

It finds that place in Gismeteo's list, whatever case it is said in, and prints its forecast as
Home Assistant keeps that of its own city, with Open-Meteo's probability of rain, the time there
and what to call it. For a place that is not there it prints "", and nothing when it was not told.
Some mountains that Gismeteo does not have are told from Open-Meteo alone.

    python3 vega_city.py --far 44.82 20.46

The next sixteen days there in short, from Open-Meteo: Gismeteo knows seven.

    python3 vega_city.py

What somebody has asked for within two weeks is loaded anew, to be there at once the next time.
"""

import json
import os
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from xml.etree import ElementTree

GISMETEO = "/inform-service/inf_chrome/"
# What a name in the prepositional case may end with when it stands alone, the likeliest first.
ENDS = {"е": ("", "а", "я", "ь", "о", "й"), "и": ("ь", "я", "а"), "це": ("ац", "ец"),
        "ом": ("ый", "ий", "ой", "", "и", "о"), "ем": ("ий", "ое", "и"), "ой": ("ая", "а"),
        "ей": ("яя",), "ых": ("ые", "ы"), "их": ("ие",), "ах": ("ы", "и", "а", "е"), "ях": ("и",)}
# What the recognizer mixes up in a name that it has never read: «в златеборе».
SOUNDS = str.maketrans("оеэыяю", "аииииу", "ьъй")
# What people call otherwise than Gismeteo does; of a country it is the capital. "" is no place.
OTHERS = {
    "питере": "санкт-петербург", "питер": "санкт-петербург", "петербурге": "санкт-петербург",
    "спб": "санкт-петербург", "екб": "екатеринбург",
    "ростове": "ростов-на-дону", "нижнем": "нижний новгород", "челнах": "набережные челны",
    "орле": "орел", "екате": "екатеринбург", "новом саде": "нови-сад", "анталии": "анталья",
    "алании": "аланья", "гоа": "гоа панаджи", "бали": "денпасар", "шарме": "шарм-эль-шейх",
    "вегасе": "лас-вегас", "подмосковье": "москва", "крыму": "симферополь", "урале": "екатеринбург",
    "алтае": "барнаул", "камчатке": "петропавловск-камчатский", "сахалине": "южно-сахалинск",
    "татарстане": "казань", "башкирии": "уфа", "дагестане": "махачкала", "чечне": "грозный",
    "карелии": "петрозаводск", "россии": "москва", "беларуси": "минск", "белоруссии": "минск",
    "украине": "киев", "казахстане": "астана", "узбекистане": "ташкент", "грузии": "тбилиси",
    "армении": "ереван", "азербайджане": "баку", "сербии": "белград", "черногории": "подгорица",
    "хорватии": "загреб", "словении": "любляна", "боснии": "сараево", "македонии": "скопье",
    "албании": "тирана", "болгарии": "софия", "румынии": "бухарест", "венгрии": "будапешт",
    "греции": "афины", "турции": "анкара", "кипре": "никосия", "крите": "ираклион",
    "италии": "рим", "испании": "мадрид", "португалии": "лиссабон", "франции": "париж",
    "германии": "берлин", "австрии": "вена", "швейцарии": "берн", "чехии": "прага",
    "словакии": "братислава", "польше": "варшава", "англии": "лондон", "великобритании": "лондон",
    "ирландии": "дублин", "исландии": "рейкьявик", "норвегии": "осло", "швеции": "стокгольм",
    "финляндии": "хельсинки", "дании": "копенгаген", "голландии": "амстердам",
    "нидерландах": "амстердам", "бельгии": "брюссель", "литве": "вильнюс", "латвии": "рига",
    "эстонии": "таллин", "молдавии": "кишинев", "египте": "каир", "израиле": "иерусалим",
    "эмиратах": "дубай", "оаэ": "дубай", "катаре": "доха", "тунисе": "тунис", "марокко": "рабат",
    "индии": "дели", "таиланде": "бангкок", "тайланде": "бангкок", "вьетнаме": "ханой",
    "китае": "пекин", "японии": "токио", "корее": "сеул", "индонезии": "джакарта",
    "мальдивах": "мале", "австралии": "канберра", "сша": "вашингтон", "америке": "вашингтон",
    "канаде": "оттава", "мексике": "мехико", "кубе": "гавана", "доминикане": "санто-доминго",
    "бразилии": "бразилиа", "аргентине": "буэнос-айрес", "мире": "", "море": "",
    "марсе": "", "венере": "", "аду": "", "кино": "", "апреле": "",
    "санторини": "санторини фира", "тенерифе": "санта-крус-де-тенерифе",
    # What the recognizer makes of some names, where Gismeteo's search does not find them.
    "санторине": "санторини фира", "герцег нови": "херцег-нови", "герцегнове": "херцег-нови",
    "герцогнове": "херцег-нови", "валево": "вальево", "ршаце": "вршац", "авранье": "вранье",
    "вране": "вранье", "пероте": "пирот", "перроте": "пирот", "лизковаце": "лесковац",
    "трибине": "требинье", "оранжеловаце": "аранджеловац", "оранжоваце": "аранджеловац",
    "ахриде": "охрид", "мастаре": "мостар", "темешуаре": "тимишоара", "арне": "варна",
    "энзбруке": "инсбрук", "фружской горе": "фрушкой горе", "пружской горе": "фрушкой горе",
    "дипчи баре": "дивчибаре"}
# Mountains near home where people go: the place there, and how high it lies.
HILLS = {"копаонике": (43.286, 20.808, 1770), "таре": (43.905, 19.47, 1050),
         "дивчибаре": (44.104, 19.993, 980), "златаре": (43.42, 19.83, 1230),
         "авале": (44.688, 20.516, 480), "фрушкой горе": (45.155, 19.85, 480),
         "старой планине": (43.376, 22.612, 1500), "дурмиторе": (43.154, 19.123, 1450),
         "яхорине": (43.736, 18.565, 1580), "голии": (43.339, 20.281, 1500),
         "бьелашнице": (43.704, 18.259, 1300), "космае": (44.472, 20.571, 480),
         "власине": (42.706, 22.337, 1210)}
# The weather by its number in the tables of the WMO.
SKY = {0: "ясно", 1: "малооблачно", 2: "облачно", 3: "пасмурно", 45: "туман", 48: "туман",
       51: "морось", 53: "морось", 55: "морось", 56: "ледяная морось", 57: "ледяная морось",
       61: "небольшой дождь", 63: "дождь", 65: "сильный дождь", 66: "ледяной дождь",
       67: "ледяной дождь", 71: "небольшой снег", 73: "снег", 75: "сильный снег",
       77: "снежная крупа", 80: "ливень", 81: "ливень", 82: "сильный ливень", 85: "снегопад",
       86: "сильный снегопад", 95: "гроза", 96: "гроза с градом", 99: "гроза с градом"}
# Gismeteo has numbered the cities first and then the villages, some of them called «Духовка».
LAST_CITY, NEAR = 14800, ("Сербия", "Черногория")  # Near home small places count as much.
# Of each place when somebody last asked for it, when it was loaded, and what was told. Home
# Assistant loads them every half hour.
KEPT, MOST = Path(tempfile.gettempdir()) / "vega_city.json", 10
FRESH, ASKED = 40 * 60, 14 * 24 * 3600


def words(name: str) -> list[str]:
    return re.findall(r"\w+", name.lower().replace("ё", "е"))


def forms(word: str) -> set[str]:
    """The word itself, and what it may be in the nominative case."""
    return {word} | {word[:-len(end)] + other for end, others in ENDS.items()
                     if len(word) > len(end) + 1 and word.endswith(end) for other in others}


def beginning(said: list[str]) -> str:
    """How the name of the place begins, whatever its last ending is."""
    first = [re.sub("[кгхжшчщ]ый$", lambda end: f"{end[0][0]}ий", word[:-2] + ENDS[word[-2:]][0])
             if word[-2:] in ENDS else re.sub("е$", "", word) for word in said[:-1]]
    return " ".join([*first, stem(said[-1])])


def stem(word: str) -> str:
    return re.sub(r"(?:[аяеиоуыюь]|[оеы][мйх]|[аия]х)$", "", word) or word


def starts(said: list[str]) -> dict[str, None]:
    """What to look for, the likeliest first."""
    first = beginning(said)
    serbian = [f"{stem(said[0])}и {stem(said[-1])}"] * (len(said) > 1)  # «В новом пазаре».
    return dict.fromkeys([first, re.sub("(?<=[^аеиоуыэюяц ])ц$", "ац", first), *serbian,  # «Шабце».
                          stem(said[0])])


def same(one: list[str], other: list[str]) -> float:
    """How much two names sound the same, whatever their last endings are: 1 is all."""
    return SequenceMatcher(None, *(re.sub(r"(.)\1", r"\1", "".join(map(stem, name)).translate(
        SOUNDS)) for name in (one, other))).ratio()


def alike(said: list[str], place: dict[str, str]) -> float:
    """How much the name of the place sounds like this, 0 if that is not enough."""
    how = same(said, words(place["n"]))
    return how if how >= (0.8 if place["country_name"] in NEAR else 0.87) else 0


def load(host: HTTPSConnection, path: str, **query: object) -> bytes:
    host.request("GET", path + urlencode(query), headers={"User-Agent": "Mozilla/5.0"})
    answer = host.getresponse()
    if answer.status != 200:
        raise OSError
    return answer.read()


def village(place: dict[str, str]) -> bool:
    return int(place["id"]) > LAST_CITY and place["country_name"] not in NEAR


def chosen(said: list[str], start: str, found: list[dict[str, str]]) -> dict[str, str] | None:
    """The place that is called so. Gismeteo names big ones first, but before them whatever is
    spelled just as it was asked: «Вен» before «Вена»."""
    named = [forms(word) for word in said]
    called = [place for place in found if len(words(place["n"])) == len(named) and all(
        word in some for word, some in zip(words(place["n"]), named, strict=True))]
    big = [place for place in found[:6] if words(place["n"]) != words(start)]
    return min(called, key=lambda place: (village(place), place not in big), default=None)


def shaped(element: ElementTree.Element) -> dict[str, object]:
    """As Home Assistant's `rest` makes JSON of XML."""
    inner: dict[str, list[object]] = {}
    for child in element:
        inner.setdefault(child.tag, []).append(shaped(child))
    return {f"@{key}": value for key, value in element.items()} | {
        tag: some if len(some) > 1 else some[0] for tag, some in inner.items()}


def far(lat: object, lng: object, **more: object) -> dict[str, Any]:
    """What Open-Meteo knows of that place: `far` are sixteen days in Gismeteo's shape."""
    told = json.loads(load(
        HTTPSConnection("api.open-meteo.com", timeout=4), "/v1/forecast?", latitude=lat,
        longitude=lng, timezone="auto", forecast_days=16, wind_speed_unit="ms",
        daily="temperature_2m_min,temperature_2m_max,precipitation_sum,weather_code,"
              "wind_speed_10m_max,wind_gusts_10m_max",
        **{"hourly": "precipitation_probability"} | more))
    return told | {"far": [
        {"@date": date, "@tmin": str(round(low)), "@tmax": str(round(high)),
         "@pr": f"{rain:.1f}" if rain >= 0.2 and code > 48 else "0", "@ws": str(round(wind or 0)),
         "@descr": SKY.get(code, "облачно"), "@gust_speed": str(round(gusts or 0))}
        for date, low, high, rain, code, wind, gusts in zip(*(told["daily"][name] for name in (
            "time", "temperature_2m_min", "temperature_2m_max", "precipitation_sum",
            "weather_code", "wind_speed_10m_max", "wind_gusts_10m_max")), strict=True)
        if None not in (low, high, rain, code)]}


def above(name: str) -> dict[str, object]:
    """The weather of a mountain, in the shape that Gismeteo's has."""
    lat, lng, height = HILLS[name]
    told = far(
        lat, lng, elevation=height,
        current="temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,"
                "surface_pressure,wind_speed_10m,wind_direction_10m",
        hourly="temperature_2m,precipitation,precipitation_probability,weather_code,"
               "wind_speed_10m,wind_gusts_10m")
    now, hourly = told["current"], {name: some[:7 * 24] for name, some in told["hourly"].items()}

    def part(since: int, until: int) -> dict[str, str]:
        warm, rain, codes, wind, gusts = ([some for some in hourly[name][since:until]
                                           if some is not None] or [0] for name in (
            "temperature_2m", "precipitation", "weather_code", "wind_speed_10m", "wind_gusts_10m"))
        wet = sum(rain) >= 0.2
        codes = [code for code in codes if (code > 48) == wet] or codes
        return {"@t": str(round(sum(warm) / len(warm))), "@tmin": str(round(min(warm))),
                "@tmax": str(round(max(warm))), "@pr": f"{sum(rain):.1f}" if wet else "0",
                "@descr": SKY.get(max(codes) if wet else sorted(codes)[len(codes) // 2], "облачно"),
                "@ws": str(round(max(wind))), "@gust_speed": str(round(max(gusts)))}

    days = []
    for first in range(0, len(hourly["time"]), 24):
        date = hourly["time"][first][:10]
        steps = [{"@valid": f"{date}T{6 * tod + 3:02}:00:00", "@tod": f"{tod + 1}",
                  "values": part(first + 6 * tod, first + 6 * tod + 6)} for tod in range(4)]
        days.append({"@date": date, "forecast": steps} | part(first, first + 24))
    return {"called": f"на {name.capitalize()}", "village": False, "day": days,
            "@tzone": told["utc_offset_seconds"] // 60, "hourly": hourly, "far": told["far"],
            "fact": {"@valid": f"{now['time']}:00", "values": {
                "@t": str(round(now["temperature_2m"])), "@tcflt": str(now["apparent_temperature"]),
                "@descr": SKY.get(now["weather_code"], "облачно"),
                "@hum": str(now["relative_humidity_2m"]),
                "@p": str(round(now["surface_pressure"] * 0.75006)),
                "@ws": str(round(now["wind_speed_10m"])),
                "@wd": str(round(now["wind_direction_10m"] / 45) % 8 + 1)}}}


def weather(at: str, place: str) -> dict[str, object] | None:
    place = " ".join(words(place))
    said, city = words(OTHERS.get(place, place)), None
    hill = max(HILLS, key=lambda name: same(said, words(name)))
    if (near := same(said, words(hill))) == 1:
        return above(hill)
    site, seen = HTTPSConnection("services.gismeteo.ru", timeout=4), []
    for start in starts(said) if said else ():
        if city is None or village(city):  # «Сергиев Посад» begins like no other adjective does.
            listed = load(site, f"{GISMETEO}cities/?", startsWith=start, lang="ru", count=50)
            found = [dict(item.items()) for item in ElementTree.fromstring(listed).iter("item")]
            city, seen = chosen(said, start, found) or city, seen + found
    if city is None and near > 0.87:  # «Златиборе» is as near as that to «Златаре».
        return above(hill)
    misheard = max((each for each in seen if city is None and not village(each)),
                   key=lambda each: alike(said, each), default=None)
    if misheard and alike(said, misheard):
        city = misheard
    if city is None or village(city) and at == "на" and place not in OTHERS:
        return None
    with ThreadPoolExecutor() as both:
        later = both.submit(far, city["lat"], city["lng"])
        there = shaped(ElementTree.fromstring(
            load(site, f"{GISMETEO}forecast/?", city=city["id"], lang="ru"))[0])
        try:
            there |= {name: later.result()[name] for name in ("hourly", "far")}
        except (OSError, HTTPException, ValueError, KeyError):
            pass  # The forecast is worth telling without it.
    # Whoever asks about Turkey is told «в Анкаре». Else it is as it was said: that case is right.
    called = str(there.get("@name_r") or f"{at} {city['n']}")
    if place not in OTHERS and words(called)[1:] != said:
        if city is not misheard and said != words(city["n"]):
            called = f"{at} {place.title()}"
        elif at == "на":
            called = f"на {called.partition(' ')[2]}"
    if village(city):
        called += f", {city['district_name'].split(',')[0] or city['country_name']},"
    unsure = village(city) or city is misheard and city["country_name"] not in NEAR
    return there | {"called": called, "village": unsure, "@tzone": city["tzone"]}


def kept() -> dict[str, list[Any]]:
    try:
        return json.loads(KEPT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def keep(place: str, *news: object) -> None:
    latest = sorted((kept() | {place: news}).items(), key=lambda each: each[1][0])[-MOST:]
    new = KEPT.with_suffix(f".{os.getpid()}")
    with open(os.open(new, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600), "w",
              encoding="utf-8") as file:
        json.dump(dict(latest), file, ensure_ascii=False)
    new.replace(KEPT)


def main(asked: list[str]) -> None:
    if asked[:1] == ["--far"]:
        print(json.dumps({"far": far(*asked[1:])["far"]}, ensure_ascii=False))
        return
    now, there = time.time(), None
    places = [" ".join(asked)] if asked else [
        place for place, (last, _, _) in kept().items() if now - last < ASKED]
    for place in places:
        last, loaded, there = kept().get(place, (now, 0, None))
        if not (asked and there) or now - loaded > FRESH:
            try:
                there, loaded = weather(*place.split(" ", 1)) or "", now
            except (OSError, HTTPException, ElementTree.ParseError, LookupError, ValueError,
                    TypeError):
                pass  # The last one is better than none.
        if there:
            keep(place, now if asked else last, loaded, there)
    if not asked:
        print(len(places))
    elif there is not None:
        clock = datetime.fromtimestamp(now, UTC) + timedelta(
            minutes=int(there["@tzone"]) if there else 0)
        print(json.dumps(there and there | {
            "now": clock.replace(tzinfo=None).isoformat(timespec="seconds")}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
