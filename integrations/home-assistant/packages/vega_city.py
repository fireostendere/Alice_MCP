"""The weather and the time of a place that somebody has named, for vega_services.yaml.

    python3 vega_city.py в "нижнем новгороде"

It finds that place in Gismeteo's list, whatever case it is said in, and prints its forecast as
Home Assistant keeps that of its own city, with Open-Meteo's probability of rain, the time there
and what to call it. For a place that is not there it prints "", and nothing when it was not told.
"""

import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlencode
from xml.etree import ElementTree

GISMETEO = "/inform-service/inf_chrome/"
# What a name in the prepositional case may end with when it stands alone, the likeliest first.
ENDS = {"е": ("", "а", "я", "ь", "о", "й"), "и": ("ь", "я", "а"), "ом": ("ый", "ий", "ой", ""),
        "ем": ("ий", "ое"), "ой": ("ая",), "ей": ("яя",), "ых": ("ые", "ы"), "их": ("ие",),
        "ах": ("ы", "и", "а", "е"), "ях": ("и",)}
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
    "марсе": "", "венере": ""}
# Gismeteo has numbered the cities first and then the villages, some of them called «Духовка».
LAST_CITY, NEAR = 14800, ("Сербия", "Черногория")  # Near home small places count as much.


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


def weather(at: str, place: str) -> dict[str, object] | None:
    said, city = words(OTHERS.get(place, place)), None
    site = HTTPSConnection("services.gismeteo.ru", timeout=4)
    for start in dict.fromkeys([beginning(said), stem(said[0])] if said else []):
        if city is None or village(city):  # «Сергиев Посад» begins like no other adjective does.
            listed = load(site, f"{GISMETEO}cities/?", startsWith=start, lang="ru", count=50)
            city = chosen(said, start, [dict(item.items()) for item in
                                        ElementTree.fromstring(listed).iter("item")]) or city
    if city is None or village(city) and at == "на":
        return None
    with ThreadPoolExecutor() as both:
        rain = both.submit(load, HTTPSConnection("api.open-meteo.com", timeout=3),
                           "/v1/forecast?hourly=precipitation_probability&timezone=auto&",
                           latitude=city["lat"], longitude=city["lng"])
        there = shaped(ElementTree.fromstring(
            load(site, f"{GISMETEO}forecast/?", city=city["id"], lang="ru"))[0])
        try:
            there["hourly"] = json.loads(rain.result())["hourly"]
        except (OSError, HTTPException, ValueError, KeyError):
            pass  # The forecast is worth telling without it.
    # Whoever asks about Turkey is told «в Анкаре». Else it is as it was said: that case is right.
    called = str(there.get("@name_r", ""))
    if place not in OTHERS and words(called)[1:] != words(place):
        called = f"{at} {place.title()}"
    if village(city):
        called += f", {city['district_name'].split(',')[0] or city['country_name']},"
    now = datetime.now(UTC) + timedelta(minutes=int(city["tzone"]))
    return there | {"now": now.replace(tzinfo=None).isoformat(timespec="seconds"),
                    "called": called, "village": village(city)}


if __name__ == "__main__":
    try:
        print(json.dumps(weather(sys.argv[1], " ".join(sys.argv[2:])) or "", ensure_ascii=False))
    except (OSError, HTTPException, ElementTree.ParseError, KeyError, ValueError, IndexError):
        pass
