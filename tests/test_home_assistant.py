"""Home Assistant's files refer to each other by name; a slip there is silence, not an error."""

import importlib.util
import json
import re
import sys
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from jinja2 import Environment, FileSystemLoader

from alice_mcp.satellite import UNABLE

HOME = Path(__file__).parents[1] / "integrations/home-assistant"


def names(folder: str, pattern: str) -> set[str]:
    return {name for path in (HOME / folder).iterdir()
            for name in re.findall(pattern, path.read_text(encoding="utf-8"), re.MULTILINE)}


def test_every_understood_question_has_an_answer() -> None:
    asked = names("custom_sentences/ru", r"^  (Vega\w+):$")
    assert asked and asked == names("packages", r"^  (Vega\w+):$")
    used = {name for some in names("packages", r"from 'vega\w*\.jinja' import ([\w, ]+?) ?%")
            for name in some.split(", ")}
    assert used and used <= names("custom_templates", r"^\{%- (?:macro|set) (\w+)")


def test_no_two_files_give_a_list_or_a_rule_the_same_name() -> None:
    """Home Assistant puts all of them together, and the last one would win in every file."""
    named = [name for path in (HOME / "custom_sentences/ru").iterdir()
             for name in re.findall(r"^  (vega_\w+):", path.read_text(encoding="utf-8"), re.M)]
    assert len(named) == len({*named})


def test_every_topic_of_the_news_is_loaded_kept_and_named() -> None:
    news = (HOME / "packages/vega_news.yaml").read_text(encoding="utf-8")
    topics = set(re.findall(r"^    name: Vega feed (\w+)$", news, re.MULTILINE))
    assert topics and topics == set(re.findall(r"^          - sensor\.vega_feed_(\w+)$", news,
                                               re.MULTILINE))
    kept = re.search(r"for topic in \[(.+?)\]", news)
    assert kept and topics == set(re.findall(r"'(\w+)'", kept[1]))
    assert topics == set(re.findall(r"'(\w+)': 'Новости", news))
    said = (HOME / "custom_sentences/ru/vega_news.yaml").read_text(encoding="utf-8")
    assert topics == set(re.findall(r'(?:out|topic): "(\w+)"', said))


@pytest.fixture(scope="module")
def vega() -> Any:
    """custom_templates/vega_lists.jinja with stand-ins for what Home Assistant adds to Jinja."""
    env = Environment(loader=FileSystemLoader(HOME / "custom_templates"))
    env.filters |= {"to_json": lambda value: json.dumps(value, ensure_ascii=False),
                    "from_json": json.loads}
    env.filters["regex_replace"] = lambda value, find, replace: re.sub(find, replace, value)
    env.tests["search"] = lambda value, pattern, ignorecase=False: bool(
        re.search(pattern, value, re.IGNORECASE if ignorecase else 0))
    return env.get_template("vega_lists.jinja").module


@pytest.mark.parametrize(("said", "named"), [
    ("молоко", ["Молоко"]), ("молоко хлеб и яйца", ["Молоко", "Хлеб", "Яйца"]),
    ("молоко хлеб сыр туалетную бумагу и корм для кота",
     ["Молоко", "Хлеб", "Сыр", "Туалетную бумагу", "Корм для кота"]),
    ("два литра кефира зубную пасту и батарейки",
     ["Два литра кефира", "Зубную пасту", "Батарейки"]),
    ("хлеб бородинский", ["Хлеб бородинский"]), ("10 яиц и пачку масла", ["10 яиц", "Пачку масла"]),
    ("средство для мытья посуды сыр", ["Средство для мытья посуды", "Сыр"]),
    ("мороженое бутылку красного вина", ["Мороженое", "Бутылку красного вина"]),
    ("таблетки от головной боли", ["Таблетки от головной боли"])])
def test_purchases_said_in_a_row_are_entries_of_their_own(
    vega: Any, said: str, named: list[str],
) -> None:
    assert json.loads(vega.items(said, "todo.shopping_list")) == named
    assert json.loads(vega.items(said, "todo.dela")) == [said[:1].upper() + said[1:]]


def test_entries_are_found_by_their_text_or_a_part_of_it(vega: Any) -> None:
    entries = [{"uid": uid, "summary": text} for uid, text in enumerate(
        ["Хлеб бородинский", "Два литра кефира", "Хлеб"])]
    assert json.loads(vega.chosen('["хлеб", "Кефир", "Сыр"]', entries)) == {
        "uids": [2, 1], "names": ["Хлеб", "Два литра кефира"], "missing": ["Сыр"]}
    for place, uids in (("Первое", [0]), ("Второй", [1]), ("Последнее", [2]), ("Четвертое", [])):
        assert json.loads(vega.chosen(json.dumps([place]), entries))["uids"] == uids


FACT = {"values": {"@t": "-3", "@tflt": "-3.2", "@tcflt": "-8.1", "@descr": "Пасмурно",
                   "@hum": "86", "@p": "750", "@ws": "2", "@wd": "7"},
        "@valid": "2026-12-27T15:00:00"}
STEP = {"@valid": "2026-12-28T12:00:00", "@tod": "3",
        "values": {"@t": "-1", "@pr": "0.5", "@descr": "Пасмурно, снег", "@ws": "6",
                   "@gust_speed": "11"}}
MOSCOW = {"now": "2026-12-27T17:20:00", "called": "в Москве", "village": False, "fact": FACT,
          "day": [{"@date": "2026-12-28", "@tmin": "-3", "@tmax": "-1", "@pr": "0.5",
                   "@descr": "Пасмурно, снег", "forecast": [STEP]}],
          "hourly": {"time": ["2026-12-28T12:00"], "precipitation_probability": [68]}}
DUKHOVKA = MOSCOW | {"called": "в Духовке, Курганская область,", "village": True}
SENSORS = {"living": {"sensor.warm": ("temperature", "26.5"), "sensor.damp": ("humidity", "41")},
           "study": {"sensor.broken": ("temperature", "unavailable")}, "bedroom": {}}
DAYS = [("27", "2", "7", "0", "3", "4"), ("28", "13", "14", "0.4", "5", "4"),
        ("29", "-9", "-5", "1", "4", "12"), ("30", "20", "31", "0", "2", None)]
# Their lowest and highest temperature, rain, K index, here also the lightest wind, and its gusts.
KNOWN = {"day": [{"@date": f"2026-12-{date}", "@tmin": low, "@tmax": high, "@pr": rain,
                  "@ws": "2", "@grademax": storm, "@wsmin": storm, "@wsmax": "4",
                  "@gust_speed": gusts} for date, low, high, rain, storm, gusts in DAYS],
         "far": [{"@date": f"2027-01-{date:02}", "@tmin": str(low), "@tmax": str(low + 3),
                  "@pr": rain, "@descr": sky, "@ws": "3", "@gust_speed": "8"}
                 for date, low, rain, sky in ((3, -2, "0.4", "небольшой снег"),
                                              (4, 1, "0", "ясно"), (5, 1, "3", "дождь"),
                                              (6, 0, "1", "облачно, снежные зёрна"),
                                              (11, -7, "0.5", "снег"))],
         "rates": [{"code": "EUR", "parity": 1, "exchange_middle": 117.78},
                   {"code": "HUF", "parity": 100, "exchange_middle": 32.1}],
         "Valute": {"EUR": {"Value": 87.6, "Nominal": 1}, "UAH": {"Value": 18.2, "Nominal": 10}}}


def jinja() -> Environment:
    """The home's weather and rates, the same way."""
    env = Environment(loader=FileSystemLoader(HOME / "custom_templates"),
                      extensions=["jinja2.ext.loopcontrols"])
    called = {"living": "Гостиная", "study": "Кабинет", "bedroom": "Спальня"}
    state = {name: value for some in SENSORS.values() for name, value in some.items()}
    env.filters |= {"to_json": json.dumps, "states": lambda name: state[name][1],
                    "from_json": lambda text, default=None: json.loads(text) if text else default,
                    "as_datetime": datetime.fromisoformat,
                    "regex_findall": lambda text, pattern: re.findall(pattern, text),
                    "difference": lambda some, others: [x for x in some if x not in others],
                    "intersect": lambda some, others: [x for x in some if x in others]}
    env.tests |= {"match": lambda text, pattern: bool(re.match(pattern, text)),
                  "search": lambda text, pattern: bool(re.search(pattern, text)),
                  "is_number": lambda text: text.lstrip("-").replace(".", "").isdigit(),
                  "is_state_attr": lambda name, _, kind: state[name][0] == kind}
    env.globals |= {"areas": lambda: list(called), "area_name": called.get, "timedelta": timedelta,
                    "area_entities": lambda area: list(SENSORS[area]), "zip": zip,
                    "combine": lambda one, other: one | other, "states": env.filters["states"],
                    "state_attr": lambda name, attribute: KNOWN,
                    "now": lambda: datetime(2026, 12, 27, 15, 20)}
    return env


@pytest.fixture(scope="module")
def services() -> Any:
    return jinja().get_template("vega.jinja").module


def test_a_headline_is_told_once_and_without_its_newspaper(services: Any) -> None:
    told = [("Выборы прошли спокойно – Коммерсантъ Саратов - Kommersant", "Kommersant"),
            ("Мост через Дунай открыли после ремонта // Фото", ""),
            ("После ремонта открыли мост через Дунай - РБК", "РБК")]
    assert [headline for _, headline in json.loads(str(services.headlines(
        [{"title": title, "source": {"title": paper}, "published": f"2026-12-27T1{9 - at}:00"}
         for at, (title, paper) in enumerate(told)])))] == [
        "Выборы прошли спокойно", "Мост через Дунай открыли после ремонта"]


def answer(intent: str, known: dict[str, Any], package: str = "services", **slots: Any) -> str:
    """What this package has for it, if the home's facts are these."""
    package = (HOME / f"packages/vega_{package}.yaml").read_text(encoding="utf-8")
    text = re.search(rf"^  {intent}:\n(?:    .*\n)*?      text: >-\n((?:        .*\n)+)", package,
                     re.MULTILINE)
    assert text
    env = jinja()
    env.globals["state_attr"] = lambda name, attribute: KNOWN | known
    return " ".join(env.from_string(text[1]).render(slots).split())


def test_the_news_are_five_or_as_many_as_somebody_wants() -> None:
    topics = {"world": [["2026-12-27T10:00:00", f"Новость {each}"] for each in range(8)]}
    told = [answer("VegaNews", topics, "news", topic="world", **most)
            for most in ({}, {"most": 3}, {"begins": 6}, {"begins": 11})]
    assert [text.count("Новость") for text in told] == [5, 3, 3, 0]
    assert [text.partition(".")[0] for text in told] == [
        "Новости мира", "Новости мира", "Новость 5", "Больше новостей на эту тему пока нет"]


@pytest.mark.parametrize(("code", "roubles", "told"), [
    ("EUR", 87.6, "Евро: 87 рублей 60 копеек, или 117,8 динара"),
    ("EUR", 88.0, "Евро: 88 рублей, или 117,8 динара"), ("USD", 0.4, "Доллар: 40 копеек")])
def test_no_kopecks_are_told_if_there_are_none(code: str, roubles: float, told: str) -> None:
    assert answer("VegaRates", {"Valute": {code: {"Value": roubles, "Nominal": 1}}},
                  code=code) == told


@pytest.mark.parametrize(("when", "begins"), [
    (None, "Сейчас "), ("now", "Сейчас "), ("0", "Сейчас "), ("1", "Завтра "), ("01", "Сегодня "),
    ("week", "Сегодня "), ("weekend", "Сегодня "), ("next", "На следующей неделе "),
    ("7", "Через неделю"), ("d8", "4 января "), ("n56", "Через неделю"), ("r10", "Сегодня "),
    ("r14", "Сегодня ")])
def test_every_day_that_can_be_asked_about_has_the_weather_of_that_day(
    when: str | None, begins: str,
) -> None:
    sentences = (HOME / "custom_sentences/ru/vega_services.yaml").read_text(encoding="utf-8")
    assert when is None or f'"{when}"' in sentences
    said = answer("VegaWeather", {"fact": FACT}, **({"when": when} if when else {}))
    assert said.startswith(begins), said
    assert ("следующей неделе" in said) is (when in {"next", "r10", "r14"})


@pytest.mark.parametrize(("name", "state", "unit", "told"), [
    ("температура на улице", "5.3", " °C", "Температура на улице 5,3 градуса тепла"),
    ("температура на улице", "-12.04", " °C", "Температура на улице 12 градусов мороза"),
    ("температура на улице", "unavailable", "", "Не знаю: свежих данных о погоде пока нет"),
    ("влажность в ванной", "unavailable", "", "Влажность в ванной сейчас не отвечает"),
    ("влажность в ванной", "61", " %", "Влажность в ванной 61 %"),
    ("дверь", "open", "", "Открыто"), ("принтер", "off", "", "Выключено")])
def test_a_sensor_that_is_away_is_not_told_as_it_is(
    services: Any, name: str, state: str, unit: str, told: str,
) -> None:
    said = services.stated(name, SimpleNamespace(state=state, state_with_unit=state + unit))
    assert said == told


@pytest.mark.parametrize(("asked", "told"), [
    (("temperature", "в", "гостиной"), "В гостиной 26,5 градуса"),
    (("temperature", "в", "зале"), "В зале 26,5 градуса"),  # The same room, if there is only one.
    (("humidity", "в", "гостиной"), "Влажность в гостиной 41 процент"),
    (("temperature",), "Гостиная: 26,5 градуса"),
    (("temperature", "в", "спальне"), "Не знаю: в спальне нет термометра"),
    (("temperature", "в", "кабинете"), "Не знаю: в кабинете нет термометра")])
def test_a_room_is_as_warm_as_its_thermometer_says(
    services: Any, asked: tuple[str, ...], told: str,
) -> None:
    assert services.inside(*asked) == told


def test_only_the_homes_own_rooms_are_rooms(services: Any) -> None:
    assert [services.room(said) for said in ("гостиной", "спальне", "кабинете", "москве")] == [
        "living", "bedroom", "study", ""]


@pytest.mark.parametrize(("when", "ask", "place", "told"), [
    ("now", "", MOSCOW, "В Москве сейчас 3 градуса мороза, пасмурно, ощущается как 8 градусов "
                        "мороза"),
    ("1", "", MOSCOW, "В Москве завтра от 1 до 3 градусов мороза, пасмурно, снег днём, вероятность "
                      "осадков 68 процентов"),
    ("1", "rain", MOSCOW, "Да, в Москве завтра снег днём, вероятность 68 процентов"),
    ("now", "", "", "Не знаю такого места"), ("1", "", DUKHOVKA, "В Духовке, Курганская область, "
     "завтра от 1 до 3 градусов мороза, пасмурно, снег днём, вероятность осадков 68 процентов"),
    # «Сколько градусов в духовке» is no question about a village.
    ("now", "", DUKHOVKA, "Не знаю такого места"),
    ("12", "", MOSCOW, "В Москве завтра от 1 до 3 градусов мороза, пасмурно, снег днём, "
     "вероятность осадков 68 процентов"),  # Of two days it knows one.
    ("now", "", None, "Не знаю: прогноз для других мест сейчас не загружается")])
def test_the_weather_of_a_named_place_is_told_with_its_name(
    services: Any, when: str, ask: str, place: Any, told: str,
) -> None:
    there = {"stdout": "" if place is None else json.dumps(place)}
    assert services.weather(when, 0, ask, there) == told


@pytest.mark.parametrize(("when", "told"), [
    ("0", "Сегодня магнитной бури нет"), ("1", "Завтра ожидается магнитная буря, 5 баллов из 9"),
    ("w1", "Послезавтра магнитной бури не ожидается, только небольшие возмущения"),
    ("week", "Завтра ожидается магнитная буря, 5 баллов из 9"),
    ("012", "Завтра ожидается магнитная буря, 5 баллов из 9"),
    ("w2", "В среду магнитной бури не ожидается"),
    ("weekend", "Сегодня магнитной бури нет"),
    ("w4", "Не знаю: прогноз магнитных бурь пока не загрузился")])
def test_a_magnetic_storm_is_told_from_the_highest_index_of_a_day(
    services: Any, when: str, told: str,
) -> None:
    assert services.storm(when) == told


@pytest.mark.parametrize(("when", "told"), [
    ("", "Сегодня от 2 до 7 градусов тепла: нужны тёплая куртка и шапка"),
    ("1", "Завтра от 13 до 14 градусов тепла: подойдёт лёгкая куртка или свитер, и пригодится "
          "зонт"),
    ("2", "Послезавтра от 5 до 9 градусов мороза: нужны зимняя куртка, шапка, шарф и перчатки"),
    ("w2", "В среду от 20 до 31 градуса тепла: хватит самой лёгкой одежды"),
    ("w5", "Не знаю: прогноз погоды пока не загрузился")])
def test_what_to_put_on_follows_from_the_weather(services: Any, when: str, told: str) -> None:
    assert services.clothes(when) == told


@pytest.mark.parametrize(("when", "below", "told"), [
    ("2", 0, "Да, послезавтра от 5 до 9 градусов мороза: нужны зимняя куртка, шапка, шарф и "
             "перчатки"),
    ("1", 0, "Нет, завтра от 13 до 14 градусов тепла: подойдёт лёгкая куртка или свитер, и "
             "пригодится зонт")])
def test_whether_something_is_to_be_worn(services: Any, when: str, below: int, told: str) -> None:
    assert services.clothes(when, below) == told


@pytest.mark.parametrize(("when", "told"), [
    ("1", "Завтра на 7 градусов теплее, чем сегодня: от 13 до 14 градусов тепла"),
    ("w1", "Послезавтра на 12 градусов холоднее, чем сегодня: от 5 до 9 градусов мороза"),
    ("w5", "Не знаю: прогноз погоды пока не загрузился")])
def test_a_day_is_compared_with_today(services: Any, when: str, told: str) -> None:
    assert services.warmer(when) == told


@pytest.mark.parametrize(("when", "told"), [
    ("", "Сегодня гололёда не ожидается: от 2 до 7 градусов тепла, без осадков"),
    ("2", "Послезавтра возможен гололёд: от 5 до 9 градусов мороза, осадки"),
    ("w5", "Не знаю: прогноз погоды пока не загрузился")])
def test_ice_needs_water_and_a_light_frost(services: Any, when: str, told: str) -> None:
    assert services.ice(when) == told


@pytest.mark.parametrize(("when", "today", "days"), [
    ("w45", 3, [1, 2]), ("w60", 6, [0, 1]), ("w01234", 5, [2, 3, 4, 5, 6]), ("w2", 2, [0]),
    ("next", 3, [4, 5, 6, 7, 8, 9, 10]), ("next", 6, [1, 2, 3, 4, 5, 6, 7]),
    ("d9", 3, [9]), ("n56", 3, [9, 10]), ("r3", 5, [0, 1, 2]),
    ("weekend", 3, [2, 3]), ("week", 1, [0, 1, 2, 3, 4, 5, 6]), ("02", 1, [0, 2]), ("7", 1, [7])])
def test_which_days_are_meant(services: Any, when: str, today: int, days: list[int]) -> None:
    assert json.loads(services.days_of(when, today)) == days


@pytest.mark.parametrize(("when", "ask", "told"), [
    ("d9", "", "5 января от 1 до 4 градусов тепла, дождь, но так далеко вперёд прогноз неточный"),
    ("7", "", "Через неделю, 3 января, от -2 до +1 градуса, небольшой снег"),
    ("7", "snow", "Да, через неделю, 3 января, небольшой снег"),
    ("7", "water", "Нет, через неделю, 3 января, не дождь, а небольшой снег"),
    ("d9", "snow", "Нет, 5 января не снег, а дождь"), ("d9", "rain", "Да, 5 января дождь"),
    ("d8", "snow", "Нет, 4 января снега не ожидается"),
    ("next", "snow", "Через неделю, 3 января, небольшой снег"),
    ("r12", "snow", "Через неделю, 3 января, небольшой снег. 6 января снежные зёрна"),
    ("0", "water", "Нет, сегодня дождя не ожидается"), ("01", "snow", "Снега не ожидается")])
def test_snow_is_no_rain_and_the_weather_is_known_for_two_weeks(
    services: Any, when: str, ask: str, told: str,
) -> None:
    assert services.weather(when, 0, ask) == told


def test_many_days_are_told_by_weeks(services: Any) -> None:
    later = ("На следующей неделе от -9 до +31 градуса, дождь в понедельник и во вторник, снег в "
             "воскресенье")
    assert services.weeks("next") == later
    assert services.weeks("r14") == (
        f"Сегодня от 2 до 7 градусов тепла, без осадков. {later}. Потом от 0 до 4 градусов тепла, "
        "дождь 5 января, снег 6 января. Дальше недели прогноз неточный")


def test_several_parts_of_a_day_are_told_one_after_the_other(services: Any) -> None:
    there = {"stdout": json.dumps(MOSCOW)}
    one, other = (services.weather("1", part, "", there) for part in (3, 4))
    assert one != other and services.by_parts("1", 34, "", there) == f"{one}. {other}"


@pytest.mark.parametrize(("when", "told"), [
    ("2", "Послезавтра ветер 4 метра в секунду, порывы до 12"),
    ("w2", "В среду ветер от 2 до 4 метров в секунду"),
    ("d8", "4 января ветер 3 метра в секунду, порывы до 8"),
    ("w5", "Не знаю: прогноз погоды пока не загрузился")])
def test_the_wind_of_another_day(services: Any, when: str, told: str) -> None:
    assert services.wind(when) == told


EVENING = [{"@valid": f"2026-12-{day}T{hour}:00:00", "@tod": part, "values": {
    "@t": warm, "@pr": rain, "@ws": wind, "@gust_speed": gusts, "@descr": "Ясно"}}
    for day, hour, part, warm, rain, wind, gusts in (
        (27, "13", "3", "7", "0", "1", "3"), (27, "19", "4", "3", "0", "5", "9"),
        (27, "22", "4", "2", "0", "8", "14"), (28, "01", "1", "-4", "0", "2", "2"),
        (28, "10", "2", "9", "0", "0", "0"), (28, "19", "4", "11", "1", "3", "3"))]


@pytest.mark.parametrize(("when", "part", "wind", "clothes"), [
    ("", 4, "Сегодня вечером ветер от 5 до 8 метров в секунду, порывы до 14",
     "Сегодня вечером от 2 до 3 градусов тепла: нужны тёплая куртка и шапка"),
    ("0", 1, "Сегодня ночью ветер 2 метра в секунду",
     "Сегодня ночью 4 градуса мороза: нужны зимняя куртка, шапка, шарф и перчатки"),
    ("", 2, "Завтра утром ветра нет", "Завтра утром 9 градусов тепла: нужна куртка"),
    ("1", 4, "Завтра вечером ветер 3 метра в секунду",
     "Завтра вечером 11 градусов тепла: нужна куртка, и пригодится зонт")])
def test_the_wind_and_the_clothes_of_a_part_of_the_day(
    services: Any, monkeypatch: pytest.MonkeyPatch, when: str, part: int, wind: str, clothes: str,
) -> None:
    monkeypatch.setitem(KNOWN, "day", [
        day | {"forecast": [step for step in EVENING if step["@valid"][:10] == day["@date"]]}
        for day in KNOWN["day"]])
    assert services.wind(when, part) == wind and services.clothes(when, None, part) == clothes


def test_the_wind_of_another_place(services: Any) -> None:
    there = {"stdout": json.dumps(MOSCOW)}
    assert services.wind("1", 3, there) == (
        "В Москве завтра днём ветер 6 метров в секунду, порывы до 11")
    assert services.wind("1", 0, {"stdout": '""'}) == "Не знаю такого места"


def test_what_else_is_known_of_another_place(services: Any) -> None:
    there = {"stdout": json.dumps(MOSCOW)}
    assert services.clock(there) == "В Москве сейчас 17:20"
    assert services.outside("humidity", there) == "В Москве влажность 86 процентов"
    assert services.outside("wind", there) == "В Москве ветер западный, 2 метра в секунду"


@pytest.mark.parametrize(("amount", "code", "into", "worth"), [
    (100, "EUR", "RSD", "11778 динаров"), (100, "EUR", "RUB", "8760 рублей"),
    (1000, "HUF", "RSD", "321 динар"), (2.5, "UAH", "RUB", "4,55 рубля"),
    (100, "UAH", "EUR", "2,08 евро"), (1, "HUF", "EUR", "0,0027 евро")])
def test_an_amount_of_money_is_exchanged_by_a_table_that_has_both(
    services: Any, amount: float, code: str, into: str, worth: str,
) -> None:
    assert services.money(services.exchanged(amount, code, into), into) == worth


def test_every_currency_that_is_understood_has_a_name(services: Any) -> None:
    said = (HOME / "custom_sentences/ru/vega_services.yaml").read_text(encoding="utf-8")
    codes = re.findall(r'^      - \{in: .+, out: "([A-Z]{3})"\}$', said, re.MULTILINE)
    assert len(codes) == len({*codes}) and {*codes} == {*services.MONEY}
    assert {*services.HALF} < {*codes}
    assert services.money(2.5, "PLN") == "2,5 злотого"


def test_a_currency_without_a_rate_is_not_exchanged(services: Any) -> None:
    assert services.exchanged(1, "JPY", "RUB") == ""


LAMPS = {"light.yandex": ("off", {"effect_list": ["Красный", "Теплый белый", "Вечерний", "Игра",
                                                  "Свеча", "Северное сияние", "Чтение"]}),
         "light.other": ("on", {"brightness": 128, "color_temp_kelvin": 3000}),
         "light.far": ("unavailable", {"friendly_name": "Лампа"}),
         "light.bed": ("on", {"brightness": 255, "effect_list": ["rainbow", "chase"],
                              "friendly_name": "Лампа"})}
AIR = {"hvac_modes": ["cool", "heat", "dry", "auto", "off"], "min_temp": 16, "max_temp": 30}
# Two things have one name, as at the home for which this was written.
WARM = {"climate.hall": ("off", AIR | {"fan_modes": ["auto", "low", "medium", "high"],
                                       "fan_mode": "auto", "temperature": 29}),
        "climate.bed": ("unavailable", AIR), "climate.study": ("heat", {"hvac_modes": ["heat"]}),
        "switch.study": ("unavailable", {"friendly_name": "Обогреватель"}),
        "switch.bed": ("on", {"friendly_name": "Обогреватель"}),
        "switch.pc": ("on", {"friendly_name": "Компьютер"}),
        "sensor.vega_climate": ("0", {"last": {"climate.hall": "dry"}})}
WHERE = {"hall": ["climate.hall"], "bedroom": ["climate.bed", "switch.bed"],
         "study": ["switch.study", "switch.pc", "climate.study"]}


PRESENT = datetime(2026, 12, 27, 15, 20, 31, 500000)


class States(dict[str, Any]):
    """`states.light` and `states('light.bed')`."""

    def __call__(self, name: str) -> str:
        return next((some["state"] for every in self.values() for some in every
                     if some["entity_id"] == name), "unknown")


def home(file: str, things: dict[str, tuple[str, dict[str, Any]]], **rooms: list[str]) -> Any:
    """One of custom_templates in a home with these things, in the same way."""
    env = Environment(loader=FileSystemLoader(HOME / "custom_templates"),
                      extensions=["jinja2.ext.loopcontrols"])
    called = {"study": "Кабинет", "bedroom": "Спальня", "hall": "Зал", "corridor": "Коридор",
              "yard": "Улица"}
    states = States({kind: [{"entity_id": name, "state": state, "attributes": known,
                             "name": known.get("friendly_name", name)}
                            for name, (state, known) in things.items() if name.startswith(kind)]
                     for kind in ("light", "switch", "climate", "sensor", "humidifier", "vacuum",
                                  "lock", "binary_sensor", "media_player", "automation", "event",
                                  "sun")})
    env.filters |= {"to_json": lambda value: json.dumps(value, ensure_ascii=False),
                    "from_json": json.loads,
                    "regex_findall": lambda text, pattern: re.findall(pattern, text),
                    "regex_replace": lambda text, find, put: re.sub(find, put, text),
                    "as_datetime": datetime.fromisoformat, "as_timestamp": datetime.timestamp,
                    "timestamp_local": lambda at: datetime.fromtimestamp(at).isoformat(),
                    "states": states, **dict.fromkeys(("difference", "intersect"), str)}
    env.tests |= {"match": lambda text, pattern: bool(re.match(pattern, text)),
                  "search": lambda text, pattern: bool(re.search(pattern, text)),
                  "contains": lambda some, one: one in some,
                  "is_state": lambda name, state: states(name) == state,
                  "is_number": lambda text: bool(re.fullmatch(r"-?\d+(\.\d+)?", str(text))),
                  "is_state_attr": lambda name, which, value: things[name][1].get(which) == value}
    env.globals |= {"areas": lambda: list(called), "area_name": called.get,
                    "now": lambda: PRESENT, "as_timestamp": datetime.timestamp,
                    "strptime": datetime.strptime, "timedelta": timedelta,
                    "area_entities": lambda area: rooms.get(area, []), "states": states,
                    "area_id": lambda name: next((area for area, some in rooms.items()
                                                  if name in some), None),
                    # What has the same `device` is one.
                    "device_id": lambda name: things[name][1].get("device"),
                    "device_entities": lambda device: [
                        name for name, thing in things.items() if thing[1].get("device") == device],
                    "is_state": env.tests["is_state"],
                    "state_attr": lambda name, attribute: things[name][1].get(attribute)}
    return env.get_template(file).module


@pytest.fixture(scope="module")
def light() -> Any:
    return home("vega_light.jinja", LAMPS, bedroom=["light.bed"],
                study=["sensor.warm", "light.yandex", "light.other", "light.far"])


def test_the_lamps_of_the_room_are_meant_that_is_named_or_that_heard_it(light: Any) -> None:
    study = ["light.yandex", "light.other", "light.far"]
    for said, here, meant in (("", "study", study), ("спальне", "study", ["light.bed"]),
                              ("коридоре", "study", []), ("ванной", "study", []), ("", "", []),
                              ("everywhere", "", list(LAMPS))):
        assert json.loads(light.lamps(said, here)) == meant


def test_a_lamp_with_a_name_is_the_one_of_this_room_or_the_only_one_that_answers(
    light: Any,
) -> None:
    for said, here, name, meant in (
            ("", "study", "лампа", ["light.far"]), ("спальне", "study", "лампа", ["light.bed"]),
            ("", "corridor", "лампа", ["light.bed"]), ("зале", "study", "лампа", []),
            ("", "corridor", "огни", ["light.other"])):  # That is an alias of it.
        found = ["light.other"] if name == "огни" else []
        assert json.loads(light.lamps(said, here, name, found)) == meant


def test_all_lamps_but_those_of_a_room_or_one_by_its_name(light: Any) -> None:
    for but, lamps in (("спальни", ["light.yandex", "light.other", "light.far"]),
                       ("спальне", ["light.yandex", "light.other", "light.far"]),
                       ("кабинета", ["light.bed"]), ("спальни и кабинета", []),
                       ("лампы", ["light.yandex", "light.other"]),
                       ("лампы и кабинета", [])):
        assert json.loads(light.others(but)) == lamps
    for but in ("торшера", "спальни и торшера", "кухни"):  # Nobody knows that here.
        assert json.loads(light.others(but)) == []


@pytest.mark.parametrize(("order", "dark", "told"), [
    (("on",), [], [(["yandex", "other"], {})]), (("off",), [], [(["yandex", "other"], {})]),
    (("colour", "Красный"), ["yandex"], [(["yandex"], {"effect": "Красный"}),
                                         (["other"], {"rgb_color": [255, 0, 0]})]),
    (("colour", "Теплый белый"), ["yandex"], [(["yandex"], {"effect": "Теплый белый"}),
                                              (["other"], {"color_temp_kelvin": 3400})]),
    (("colour", "Лиловый"), ["yandex"], [(["yandex", "other"], {"rgb_color": [200, 110, 255]})]),
    (("mode", "игровой"), ["yandex"], [(["yandex"], {"effect": "Игра"})]),
    (("mode", "на полную"), [], []),  # No lamp has that, and somebody else is asked.
    (("warmer",), ["yandex"], [(["yandex"], {"color_temp_kelvin": 3500}),
                               (["other"], {"color_temp_kelvin": 2700})]),
    (("brightness", "", 50), [], [(["yandex", "other"], {"brightness_pct": 50})]),
    (("brighter",), [], [(["yandex"], {"brightness_pct": 25}),
                         (["other"], {"brightness_pct": 75})]),
    (("brighter", "", 60), [], [(["yandex"], {"brightness_pct": 60}),
                                (["other"], {"brightness_pct": 100})]),
    (("dimmer",), [], [(["other"], {"brightness_pct": 25})]),  # The dark one stays dark.
    (("dimmer", "", 90), [], [(["other"], {"brightness_pct": 5})])])
def test_each_lamp_is_told_what_it_understands(
    light: Any, order: tuple[Any, ...], dark: list[str], told: list[tuple[list[str], Any]],
) -> None:
    lamps = json.loads(light.lamps("", "study"))
    assert json.loads(light.orders(lamps, *order)) == {
        "dark": [f"light.{name}" for name in dark],
        "orders": [{"lamps": [f"light.{name}" for name in some], "data": data}
                   for some, data in told]}


@pytest.mark.parametrize(("lamp", "said", "effect"), [
    ("yandex", "северного сияния", "Северное сияние"), ("yandex", "для чтения", "Чтение"),
    ("yandex", "свечи", "Свеча"), ("yandex", "как свеча", "Свеча"), ("yandex", "вечеринка", ""),
    ("yandex", "вечером", ""), ("yandex", "теплый белый", "Теплый белый"), ("yandex", "свет", ""),
    ("yandex", "сериал красный", ""),
    ("bed", "радужный", "rainbow"), ("bed", "бегущих огней", "chase"), ("other", "свеча", "")])
def test_a_mode_is_found_in_whatever_form_it_is_said(
    light: Any, lamp: str, said: str, effect: str,
) -> None:
    assert light.mode(f"light.{lamp}", said) == effect


def test_every_colour_that_is_understood_is_known(light: Any) -> None:
    said = (HOME / "custom_sentences/ru/vega_light.yaml").read_text(encoding="utf-8")
    assert {*re.findall(r'out: "([А-Я].*?)"', said)} == {*light.COLOURS, *light.WHITES}


def test_who_has_no_such_lamp_says_it_as_home_assistant_does(light: Any) -> None:
    for lamps, said, told in ((["light.bed"], "", "Выполнено"), ([], "", "Отсутствует лампа"),
                              (["light.far"], "", "Лампа не отвечает"),
                              (list(LAMPS), "everywhere", "Отсутствует лампа")):
        assert light.told(lamps, said) == told
        assert bool(UNABLE.match(told)) == told.startswith("Отсутствует")
    assert light.told(["light.bed"], "", []) == "Отсутствует лампа"  # With such a mode.


ON, COOL = ({"hvac_mode": mode} for mode in ("dry", "cool"))
COOLER = {"temperature": 23}  # Nobody is cooled by the 29 degrees that were good for heating.


@pytest.mark.parametrize(("state", "order", "told"), [
    ("off", {}, [ON]), ("off", {"mode": "cool"}, [COOL, COOLER]),
    ("off", {"degrees": 22}, [ON, {"temperature": 22}]),
    ("off", {"mode": "cool", "degrees": 10, "speed": "low"},
     [COOL, {"temperature": 16}, {"fan_mode": "low"}]),
    ("off", {"mode": "fan_only"}, []), ("off", {"speed": "turbo"}, []),
    ("off", {"do": "warmer"}, []), ("off", {"do": "stronger"}, []),
    ("off", {"do": "off"}, [{"hvac_mode": "off"}]),  # Its own remote may have turned it on.
    ("heat", {}, [{"hvac_mode": "heat"}]), ("heat", {"degrees": 22}, [{"temperature": 22}]),
    ("heat", {"speed": "high"}, [{"fan_mode": "high"}]),
    ("heat", {"mode": "cool", "speed": "high"}, [COOL, COOLER, {"fan_mode": "high"}]),
    ("heat", {"mode": "cool", "degrees": 28}, [COOL, {"temperature": 28}]),  # As was said.
    ("heat", {"do": "warmer"}, [{"temperature": 30}]),
    ("heat", {"do": "colder", "degrees": 3}, [{"temperature": 26}]),
    ("heat", {"do": "stronger"}, [{"fan_mode": "high"}]),
    ("heat", {"do": "weaker"}, [{"fan_mode": "low"}])])
def test_an_air_conditioner_goes_on_as_it_was_last_and_is_told_the_rest(
    state: str, order: dict[str, Any], told: list[dict[str, Any]],
) -> None:
    climate = home("vega_climate.jinja", WARM | {
        "climate.hall": (state, WARM["climate.hall"][1])}, **WHERE)
    got = json.loads(climate.climate("air", order.pop("do", "set"), "", "hall", **order))
    assert [one["data"] for one in got["orders"]] == told
    assert {one["thing"] for one in got["orders"]} <= {"climate.hall"}
    assert {one["action"] for one in got["orders"]} <= {
        "climate.set_hvac_mode", "climate.set_temperature", "climate.set_fan_mode"}
    assert got["told"] == ("Выполнено" if told else "Отсутствует такой режим")


@pytest.mark.parametrize(("thing", "do", "said", "here", "meant", "told"), [
    ("air", "set", "", "study", ["climate.hall"], "Выполнено"),  # The only one that answers.
    ("room", "set", "", "study", [], "Отсутствует кондиционер"),  # «Двадцать два градуса».
    ("room", "set", "", "hall", ["climate.hall"], "Выполнено"),
    ("room", "set", "зале", "study", ["climate.hall"], "Выполнено"),
    ("air", "set", "спальне", "hall", [], "Кондиционер не отвечает"),
    ("air", "off", "everywhere", "", ["climate.hall"], "Выполнено"),
    ("air", "set", "коридоре", "hall", [], "Отсутствует кондиционер"),
    ("heater", "set", "", "study", [], "Обогреватель не отвечает"),
    ("heater", "off", "спальне", "study", ["switch.bed"], "Выполнено"),
    ("heater", "off", "", "hall", ["switch.bed"], "Выполнено"),
    ("heater", "set", "", "corridor", ["switch.bed"], "Выполнено"),
    # There is no heater in the hall, but something else that heats.
    ("heater", "set", "", "hall", ["climate.hall"], "Выполнено"),
    ("heater", "set", "зале", "study", ["climate.hall"], "Выполнено"),
    ("heater", "set", "коридоре", "study", [], "Отсутствует обогреватель")])
def test_what_is_meant_is_in_this_room_or_the_only_one_that_answers(
    thing: str, do: str, said: str, here: str, meant: list[str], told: str,
) -> None:
    got = json.loads(home("vega_climate.jinja", WARM, **WHERE).climate(thing, do, said, here))
    assert [one["thing"] for one in got["orders"]] == meant and got["told"] == told
    assert bool(UNABLE.match(told)) == told.startswith("Отсутствует")
    for one in got["orders"]:
        assert one["data"] == ({} if thing == "heater" and "switch" in one["thing"] else
                               {"hvac_mode": "off" if do == "off" else
                                "heat" if thing == "heater" else "dry"})


def test_what_heats_instead_of_a_heater_is_switched_off_as_one() -> None:
    for state, thing in (("heat", "climate.hall"), ("cool", "switch.bed")):
        climate = home("vega_climate.jinja", WARM | {
            "climate.hall": (state, WARM["climate.hall"][1])}, **WHERE)
        [order] = json.loads(climate.climate("heater", "off", "", "hall"))["orders"]
        assert order["thing"] == thing


def test_cooling_keeps_the_degrees_that_can_cool() -> None:
    for degrees, told in ((26, [COOL]), (27, [COOL, COOLER]), (None, [COOL])):
        climate = home("vega_climate.jinja", WARM | {"climate.hall": (
            "off", WARM["climate.hall"][1] | {"temperature": degrees})}, **WHERE)
        got = json.loads(climate.climate("air", "set", "", "hall", "cool"))
        assert [one["data"] for one in got["orders"]] == told


HEATER, LAMP = ({"friendly_name": name} for name in ("Обогреватель", "Лампочка"))
STATE = {"light.study": ("on", LAMP), "light.bed": ("unavailable", LAMP),
         "light.night": ("unavailable", {"friendly_name": "Ночник"}),
         "light.strip": ("unknown", {"friendly_name": "Подсветка"}),
         "switch.study": ("unavailable", HEATER), "switch.bed": ("on", HEATER),
         "switch.pc": ("on", {"friendly_name": "Компьютер"}),
         "switch.print": ("off", {"friendly_name": "3d printer"}),
         "humidifier.dry": ("off", {"friendly_name": "Осушитель", "device": "dryer"}),
         "switch.ion": ("on", {"friendly_name": "Ионизатор", "device": "dryer"}),
         "vacuum.robot": ("docked", {"friendly_name": "Пылесос"}),
         "climate.hall": ("heat", AIR | {"friendly_name": "Кондиционер", "temperature": 30}),
         "climate.bed": ("unavailable", AIR | {"friendly_name": "Кондиционер"})}
STANDS = {"study": ["light.study", "switch.study", "switch.print"], "hall": ["climate.hall"],
          "bedroom": ["light.bed", "light.night", "switch.bed", "climate.bed"],
          "corridor": ["vacuum.robot"]}
# The same home with all of that switched off, with nothing on or away, and with nothing there.
OFF = {name: ("off" if state in {"on", "heat"} else state, known)
       for name, (state, known) in STATE.items()}
IDLE, GONE = ({name: (state, known) for name, (_, known) in STATE.items()}
              for state in ("off", "unavailable"))
WARMS = "Кондиционер в зале включён: обогрев, 30 градусов"
CELLS = {"sensor.a": ("12", {"friendly_name": "TS0601 Батарея", "device": "one",
                             "device_class": "battery"}),
         "sensor.b": ("21", {"friendly_name": "Термометр", "device": "one"}),
         "sensor.c": ("90", {"friendly_name": "Кнопка", "device": "two",
                             "device_class": "battery"}),
         "sensor.d": ("5", {"friendly_name": "Пылесос", "device": "robot",
                            "device_class": "battery"}),  # That one charges itself.
         "vacuum.robot": ("docked", {"friendly_name": "Пылесос", "device": "robot"})}


@pytest.mark.parametrize(("things", "thing", "name", "said", "here", "told"), [
    (STATE, "", "обогреватель", "", "study",
     "Обогреватель в спальне включён. В кабинете не отвечает"),
    (STATE, "heater", "", "спальне", "", "Обогреватель в спальне включён"),
    # There it is the air conditioner that heats.
    (STATE, "", "Обогреватель", "", "hall",
     f"Обогреватель в спальне включён. {WARMS}. Обогреватель в кабинете не отвечает"),
    (STATE, "heater", "", "зале", "study", WARMS), (STATE, "heater", "", "here", "hall", WARMS),
    (OFF, "heater", "", "зале", "study", "Кондиционер в зале выключен"),
    (OFF, "heater", "", "", "hall", "Обогреватель в спальне выключен. В кабинете не отвечает"),
    (STATE, "air", "", "", "study", f"{WARMS}. В спальне не отвечает"),
    (STATE, "light", "", "", "hall", "Свет в кабинете включён"),
    (OFF, "light", "", "", "", "Свет выключен, но лампы в спальне не отвечают"),
    (OFF, "light", "", "here", "study", "Свет здесь выключен"),
    (STATE, "light", "", "спальне", "hall", "Лампы в спальне не отвечают"),
    (STATE, "light", "", "зале", "", "В зале ламп я не вижу"),
    (STATE, "", "лампочка", "", "", "Лампочка в кабинете включена. В спальне не отвечает"),
    (STATE, "", "ночник", "", "", "Ночник в спальне не отвечает"),
    (STATE, "", "компьютер", "everywhere", "", "Компьютер включён"),
    (STATE, "printer", "", "", "", "3d printer в кабинете выключен"),
    (STATE, "printer", "", "спальне", "", "В спальне такого прибора я не вижу"),
    (STATE, "humidifier", "", "", "", "Осушитель выключен"),
    (STATE, "", "ионизатор", "", "", "Ионизатор выключен"),  # As is all that it is a part of.
    (STATE, "vacuum", "", "", "", "Пылесос стоит на базе"),
    (STATE, "", "подсветку", "", "", "Подсветка не сообщает, включена ли она"),
    ({}, "printer", "", "", "", "Отсутствует такой прибор")])  # Somebody else may know one.
def test_a_question_about_one_thing_is_answered_for_every_room_that_has_it(
    things: Any, thing: str, name: str, said: str, here: str, told: str,
) -> None:
    found = ["light.strip"] if name == "подсветку" else []  # By an alias.
    state = home("vega_state.jinja", things, **STANDS)
    assert state.told(thing, name, said, here, found) == told
    assert bool(UNABLE.match(told)) == (not things)


@pytest.mark.parametrize(("things", "said", "here", "told"), [
    # What has no room comes last: it is not «компьютер и обогреватель в спальне».
    *((STATE, said, "", "Включено: лампочка в кабинете, обогреватель в спальне, кондиционер в "
                        "зале и компьютер") for said in ("", "everywhere")),
    (STATE, "спальне", "", "В спальне включён обогреватель"),
    (STATE, "here", "study", "Здесь включена лампочка"),
    (OFF, "", "", "Всё выключено, но не отвечают обогреватель в кабинете и кондиционер в спальне"),
    (OFF, "спальне", "", "В спальне всё выключено, но не отвечает кондиционер"),
    (OFF, "зале", "", "В зале всё выключено"), (IDLE, "", "", "Всё выключено"),
    (GONE, "спальне", "", "В спальне ничего не отвечает"),
    (STATE, "ванной", "", "В ванной приборов я не вижу"),
    (IDLE | {"vacuum.robot": ("cleaning", {"friendly_name": "Пылесос"})}, "", "",
     "Включён пылесос")])
def test_what_is_on_is_told_with_its_room(things: Any, said: str, here: str, told: str) -> None:
    heard = [name for name in STATE if not name.startswith("climate")]
    assert home("vega_state.jinja", things, **STANDS).on(heard, said, here) == told


@pytest.mark.parametrize(("state", "last", "known", "told"), [
    ("off", "heat", {"temperature": 30}, "выключен, в настройках обогрев, 30 градусов"),
    ("off", "dry", {"temperature": 21}, "выключен, в настройках осушение"),
    ("off", None, {"temperature": 21}, "выключен, в настройках 21 градус"),
    ("off", None, {}, "выключен"), ("unavailable", "heat", {"temperature": 30}, "не отвечает"),
    ("cool", "heat", {"temperature": 22}, "включён: охлаждение, 22 градуса")])
def test_an_air_conditioner_tells_what_it_is_set_to(
    state: str, last: str | None, known: dict[str, Any], told: str,
) -> None:
    things = {"climate.hall": (state, AIR | {"friendly_name": "Кондиционер"} | known),
              "sensor.vega_climate": ("0", {"last": {"climate.hall": last} if last else {}})}
    said = home("vega_state.jinja", things, hall=["climate.hall"])
    assert said.told("air", "", "", "", [], True) == f"Кондиционер в зале {told}"


@pytest.mark.parametrize(("things", "before", "here", "left", "told"), [
    (STATE, "leaving", "study", ["light.study", "switch.bed", "climate.hall"],
     "Включено: лампочка в кабинете, обогреватель в спальне и кондиционер в зале"),
    (STATE, "night", "bedroom", ["light.study"], "Включена лампочка в кабинете"),
    (STATE, "night", "", ["light.study"], "Включена лампочка в кабинете"),
    (STATE, "night", "study", [], "Всё выключено"),  # Whoever sleeps there switches it off.
    (OFF, "leaving", "", [], "Всё выключено"), ({}, "leaving", "", [], "Всё выключено")])
def test_what_is_left_on_by_somebody_who_leaves_or_goes_to_bed(
    things: Any, before: str, here: str, left: list[str], told: str,
) -> None:
    heard = [name for name in things if not name.startswith("climate")]
    state = home("vega_state.jinja", things, **STANDS)
    assert json.loads(state.left(heard, before, here)) == left
    assert state.still(heard, before, here) == told


@pytest.mark.parametrize(("things", "ask", "told"), [
    (STATE, "", "Не отвечают: в спальне лампочка, ночник и кондиционер, в кабинете обогреватель. "
                "Остальное на связи"),
    (IDLE, "", "Все устройства на связи"),
    # A device is told once, by the first of its names that can be said.
    ({"sensor.a": ("unavailable", {"friendly_name": "TS0601 Battery", "device": "one"}),
      "sensor.b": ("unavailable", {"friendly_name": "Термометр", "device": "one"})}, "",
     "Не отвечает: термометр. Остальное на связи"),
    ({"sensor.a": ("unavailable", {"friendly_name": "TS0041-M008"}),
      "media_player.b": ("unavailable", {"friendly_name": "Яндекс Лайт 0a1f"})}, "",
     "Не отвечают: устройство и яндекс Лайт. Остальное на связи"),
    (CELLS, "", "Все устройства на связи. Садится батарейка: термометр, 12 процентов"),
    (CELLS, "battery", "Садится батарейка: термометр, 12 процентов"),
    (IDLE, "battery", "Батареек я не вижу"),
    ({"sensor.c": CELLS["sensor.c"]}, "battery", "Все батарейки в порядке")])
def test_what_does_not_answer_is_told(things: Any, ask: str, told: str) -> None:
    assert home("vega_state.jinja", things, **STANDS).away(ask) == told


def test_what_is_on_has_the_gender_of_its_name() -> None:
    state = home("vega_state.jinja", STATE)
    for on, names in (("включён", ("обогреватель", "верхний свет", "3d printer")),
                      ("включена", ("печь", "настольная лампа")),
                      ("включено", ("отопление", "реле насоса")),
                      ("включены", ("гирлянды", "нижние лампы"))):
        assert {state.lit(name) for name in names} == {on}


def test_an_air_conditioner_that_was_never_seen_on_is_left_to_somebody_else() -> None:
    climate = home("vega_climate.jinja", WARM | {"sensor.vega_climate": ("0", {})}, **WHERE)
    assert json.loads(climate.climate("air", "set", "", "hall")) == {
        "orders": [], "told": "Отсутствует такой режим"}


def test_small_talk_has_an_answer_to_everything_it_understands() -> None:
    talk: Any = Environment(loader=FileSystemLoader(HOME / "custom_templates")).get_template(
        "vega_talk.jinja").module
    said = (HOME / "custom_sentences/ru/vega_talk.yaml").read_text(encoding="utf-8")
    about = set(re.findall(r'about: "(\w+)"', said))
    assert "name" in about and all(talk.talk(one).strip() for one in about)
    assert "Вега" in talk.talk("name")
    assert {talk.talk("number", 3) for _ in range(200)} == {"1", "2", "3"}
    for one, two, both in (map(int, re.findall(r"\d+", talk.talk("dice"))) for _ in range(50)):
        assert one + two == both and max(one, two) < 7


@pytest.fixture(scope="module")
def cities() -> Any:
    """packages/vega_city.py, which Home Assistant runs."""
    spec = importlib.util.spec_from_file_location("vega_city", HOME / "packages/vega_city.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    with pytest.MonkeyPatch.context() as patch:  # No bytecode among the files of the home.
        patch.setattr(sys, "dont_write_bytecode", True)
        spec.loader.exec_module(module)
    return module


def listed(*places: tuple[int, str]) -> str:
    items = "".join(f'<item id="{number}" n="{name}" lat="1" lng="2" tzone="180" country_name='
                    f'"{"Сербия" if 66000 < number < 68000 else "Россия"}" '
                    f'district_name="Курганская область, Район"/>'
                    for number, name in places)
    return f"<document>{items}</document>"


@pytest.mark.parametrize(("said", "asks", "places", "called"), [
    ("москве", "москв", [(4368, "Москва"), (99999, "Москвина")], "в Москве"),
    ("нижнем новгороде", "нижний новгород", [(4355, "Нижний Новгород")], "в Нижнем Новгороде"),
    # Whatever is spelled just as it was asked comes first in the list.
    ("вене", "вен", [(2000, "Вен"), (2911, "Вена")], "в Вене"),
    ("самаре", "самар", [(50000, "Самар"), (4618, "Самара")], "в Самаре"),
    ("питере", "санкт петербург", [(4079, "Санкт-Петербург")], "в Санкт-Петербурге"),
    ("турции", "анкар", [(5168, "Анкара")], "в Анкаре"),
    ("духовке", "духовк", [(159061, "Духовка")], "в Духовке, Курганская область,"),
    ("абракадабре", "абракадабр", [], None), ("марсе", None, [(3601, "Марса")], None),
    # In the cases of Serbia's names, and of those with a vowel that comes and goes.
    ("новом пазаре", "новый пазар", [(67103, "Нови-Пазар")], "в Новом Пазаре"),
    ("врнячкой бане", "врнячкая бан", [(67071, "Врнячка-Баня")], "в Врнячкой Бане"),
    ("крагуевце", "крагуевц", [(3235, "Крагуевац")], "в Крагуевце"),
    ("кавале", "кавал", [(3300, "Кавала")], "в Кавале"),  # And no «Авала» near home.
    ("череповце", "череповц", [(4285, "Череповец")], "в Череповце"),
    ("вранье", "врань", [(68349, "Врань"), (67200, "Вранье")], "в Вранье"),
    # As the recognizer writes down by its sound what it has never read.
    ("златеборе", "златебор", [(66783, "Златибор"), (66782, "Ужице")], "в Златиборе"),
    ("златиборье", "златиборь", [(66783, "Златибор")], "в Златиборе"),
    ("златиморе", "златимор", [(66783, "Златибор")], "в Златиборе"),
    ("златибор", "златибор", [(66783, "Златибор")], "в Златиборе"),  # «Погода в златибор».
    # But these are other places, or none.
    ("байкале", "байкал", [(5700, "Байкалово")], None),
    ("горах", "гор", [(4800, "Горки"), (4900, "Горный")], None)])
def test_a_place_is_found_in_whatever_case_it_is_said(
    cities: Any, monkeypatch: Any, said: str, asks: str | None, places: list[tuple[int, str]],
    called: str | None,
) -> None:
    asked = []

    def load(host: Any, path: str, **query: Any) -> bytes:
        if "cities" in path:
            asked.append(query["startsWith"])
            return listed(*places).encode()
        if "v1" in path:
            raise OSError  # Only the probability of rain and the later days are missing, then.
        asked.append(query["city"])
        name = f' name_r="{called.split(",")[0]}"' if called and query["city"] != "2911" else ""
        return (f'<weather><location id="1"{name}><fact valid="x"><values t="-3"/></fact>'
                '<day date="a"/><day date="b"/></location></weather>').encode()

    monkeypatch.setattr(cities, "load", load)
    found = cities.weather("в", said)
    assert asked[:1] == ([asks] if asks else [])
    if called is None:
        assert found is None
        return
    if "златиб" in called.lower():
        assert cities.weather("на", said)["called"] == "на Златиборе"
    assert (found["called"], found["village"]) == (called, "," in called)
    assert found["fact"]["values"]["@t"] == "-3" and len(found["day"]) == 2


@pytest.mark.parametrize(("said", "called"), [
    ("копаонике", "на Копаонике"), ("капаонике", "на Копаонике"), ("таре", "на Таре"),
    ("дивчи барах", "на Дивчибаре"), ("фружской горе", "на Фрушкой горе")])
def test_the_weather_of_a_mountain_comes_from_its_height(
    cities: Any, services: Any, monkeypatch: Any, said: str, called: str,
) -> None:
    hours = [f"2026-12-{day}T{hour:02}:00" for day in (27, 28) for hour in range(24)]
    snows = [day_hour >= 24 + 12 for day_hour in range(48)]  # Tomorrow from noon on.

    def load(host: Any, path: str, **query: Any) -> bytes:
        if "cities" in path:
            return listed((50100, "Копаники")).encode()
        assert query["daily"]
        assert query["elevation"] == cities.HILLS[said if said == "таре" else called[3:].lower()][2]
        return json.dumps({"utc_offset_seconds": 3600, "current": {
            "time": "2026-12-27T15:15", "temperature_2m": -2.4, "apparent_temperature": -8.1,
            "relative_humidity_2m": 84, "weather_code": 3, "surface_pressure": 817.4,
            "wind_speed_10m": 4.94, "wind_direction_10m": 234}, "hourly": {
            "time": hours, "temperature_2m": [-0.4 - hour % 24 / 4 for hour in range(48)],
            "precipitation": [0.4 * snow for snow in snows],
            "precipitation_probability": [90 * snow for snow in snows],
            "weather_code": [71 if snow else 3 for snow in snows],
            "wind_speed_10m": [3.2] * 48, "wind_gusts_10m": [16.3] * 47 + [None]},
            "daily": {"time": ["2027-01-05", "2027-01-06"], "temperature_2m_min": [-6.4, None],
                      "temperature_2m_max": [-0.6, None], "precipitation_sum": [0.3, None],
                      "weather_code": [71, None], "wind_speed_10m_max": [4.2, None],
                      "wind_gusts_10m_max": [9.7, None]}}).encode()

    monkeypatch.setattr(cities, "load", load)
    there = {"stdout": json.dumps(cities.weather("на", said) | {"now": "2026-12-27T15:20:00"})}
    assert services.weather("now", 0, "", there) == (
        f"{called[0].upper()}{called[1:]} сейчас 2 градуса мороза, пасмурно, ощущается как "
        "8 градусов мороза")
    assert services.weather("1", 0, "", there) == (
        f"{called[0].upper()}{called[1:]} завтра от 0 до 6 градусов мороза, небольшой снег днём и "
        "вечером, вероятность осадков 90 процентов, порывы ветра до 16 метров в секунду")
    assert services.weather("1", 2, "rain", there) == (
        f"Нет, {called} завтра утром осадков не ожидается")
    assert services.outside("wind", there).endswith("ветер юго-западный, 5 метров в секунду")
    assert services.weather("d9", 0, "snow", there) == f"Да, {called} 5 января небольшой снег"


def test_the_days_after_the_next_seven_are_known_in_short(
    cities: Any, monkeypatch: Any, capsys: Any,
) -> None:
    monkeypatch.setattr(cities, "load", lambda host, path, **query: json.dumps({"daily": {
        "time": ["2027-01-05", "2027-01-06", "2027-01-07"], "temperature_2m_min": [-0.4, 1, None],
        "temperature_2m_max": [2.6, 3, 4], "precipitation_sum": [0.1, 2, 3],
        "weather_code": [51, 73, 3], "wind_speed_10m_max": [4.2, 3, 2],
        "wind_gusts_10m_max": [9.7, None, 5]}}).encode())
    cities.main(["--far", "44.82", "20.46"])
    assert json.loads(capsys.readouterr().out) == {"far": [
        {"@date": "2027-01-05", "@tmin": "0", "@tmax": "3", "@pr": "0", "@ws": "4",
         "@descr": "морось", "@gust_speed": "10"},
        {"@date": "2027-01-06", "@tmin": "1", "@tmax": "3", "@pr": "2.0", "@ws": "3",
         "@descr": "снег", "@gust_speed": "0"}]}


def test_the_weather_of_a_place_that_was_asked_for_is_there_at_once(
    cities: Any, monkeypatch: Any, tmp_path: Path, capsys: Any,
) -> None:
    clock, loads = [1000.0], []

    def weather(at: str, place: str) -> dict[str, object] | None:
        loads.append(f"{at} {place}")
        if place == "нигде":
            return None
        if clock[0] > 80000:
            raise OSError
        return {"called": place, "@tzone": "60", "loaded": clock[0]}

    def told(*asked: str) -> Any:
        cities.main([*asked])
        return json.loads(capsys.readouterr().out)

    monkeypatch.setattr(cities, "KEPT", tmp_path / "kept.json")
    monkeypatch.setattr(cities, "weather", weather)
    monkeypatch.setattr(cities, "time", SimpleNamespace(time=lambda: clock[0]))
    assert told("в", "новом", "саде")["loaded"] == 1000
    assert (tmp_path / "kept.json").stat().st_mode & 0o777 == 0o600
    clock[0] += cities.FRESH - 1
    known = told("в", "новом", "саде")
    assert known["loaded"] == 1000 and loads == ["в новом саде"]
    assert known["now"] == "1970-01-01T01:56:39"  # The time there goes on.
    assert told("в", "нигде") == "" and told("в", "нигде") == ""  # Nothing to keep.
    clock[0] += 2
    del loads[:]
    assert told() == 1 and loads == ["в новом саде"]  # As Home Assistant does every half hour.
    assert told("в", "новом", "саде")["loaded"] == clock[0] and len(loads) == 1
    clock[0] = 90000.0  # Without the internet it is the last one that is told.
    assert told("в", "новом", "саде")["loaded"] == 1000 + cities.FRESH + 1
    clock[0] += cities.ASKED + 1  # Nobody has asked for it any more.
    del loads[:]
    assert told() == 0 and not loads


@lru_cache
def calendars(*names: str, writes: str = "Семья Работа") -> Any:
    """The wording of the calendars, of which there are these. It is Sunday, the 27th, 15:20."""
    env = jinja()
    there = [SimpleNamespace(
        entity_id=f"calendar.{name}", name=name, state="off",
        attributes={"supported_features": 7 if name in writes else 0}) for name in names]
    env.globals |= {"strptime": datetime.strptime, "states": SimpleNamespace(calendar=there),
                    "state_attr": lambda entity, _: entity.partition(".")[2]}
    env.filters |= {"as_local": lambda at: at, "apply": lambda value, macro: macro(value),
                    "state_attr": env.globals["state_attr"]}
    env.tests["search"] = lambda text, pattern, ignorecase=False: bool(
        re.search(pattern, text, re.IGNORECASE if ignorecase else 0))
    return env.get_template("vega_agenda.jinja").module


def event(what: str, start: str, end: str = "", where: str = "") -> dict[str, str]:
    """«28 10:30» of December or a day that is taken as a whole, like «28»."""
    def at(text: str) -> str:
        day, _, hour = text.partition(" ")
        on = datetime(2026, 12, 1) + timedelta(days=int(day) - 1)
        return f"{on:%Y-%m-%d}" + f"T{hour}:00" * bool(hour)
    return {"summary": what, "start": at(start), "end": at(end or (
        f"{start[:-2]}59" if " " in start else f"{int(start) + 1}"))} | (
            {"location": where} if where else {})


DENTIST, DINNER = event("Стоматолог", "28 10:30", where="Клиника"), event("Ужин", "28 19:00")
LEAVE, BIRTH = event("Отпуск", "30", "43"), event("День рождения Маши", "31")
YOGA = [event("Йога", f"{day} 09:15") for day in (28, 30, 32, 35, 37, 39)]


@pytest.mark.parametrize(("ask", "events", "told"), [
    ("дела|27|28|сегодня|||", [], "Сегодня ничего нет."),
    ("дела|27|28|сегодня|||", [event("Врач", "27 10:00")], "Сегодня больше ничего нет."),
    ("дела|28|29|завтра||| Напомню завтра~ в семь= маме# папе", [],
     "Завтра в календаре ничего нет. Напомню завтра, в семь: маме; папе."),
    ("дела|28|29|завтра|||", [DENTIST], "Завтра в половине одиннадцатого Стоматолог."),
    ("дела|28|29|завтра|||", [DINNER, DENTIST, DINNER | {"summary": "ужин"}],
     "Завтра два дела: в половине одиннадцатого Стоматолог, в семь вечера ужин."),
    ("дела|28|29|завтра|вечером||", [DINNER, event("Кино", "28 21:45")],
     "Завтра вечером два дела: в семь вечера Ужин, без четверти десять вечера Кино."),
    ("дела|28|29|завтра|||", [event("Ночь", "27 23:00", "28 02:00"), event("Ремонт", "28")],
     "Завтра весь день Ремонт."),
    ("дела|31|32|в четверг|||", [LEAVE, BIRTH],
     "В четверг два дела: Отпуск по одиннадцатое января, День рождения Маши."),
    ("дела|27|34|в ближайшие семь дней|||", [DENTIST, LEAVE, BIRTH, DINNER],
     "В ближайшие семь дней четыре дела: завтра в половине одиннадцатого Стоматолог, в семь вечера"
     " Ужин; с тридцатого декабря по одиннадцатое января Отпуск; в четверг День рождения Маши."),
    ("дела|27|45|до конца месяца|||", YOGA,
     "По понедельникам, средам и пятницам в девять пятнадцать утра Йога."),
    ("дела|28|29|завтра|||", [event(f"Дело {n}", f"28 1{n}:05") for n in range(9)],
     "Завтра девять дел: " + ", ".join(
         f"в {hour} ноль пять Дело {n}" for n, hour in enumerate(
             "десять одиннадцать двенадцать час два три".split())) + " и ещё три."),
    ("дела|31|32|в четверг||рожден|", [BIRTH, LEAVE], "В четверг День рождения Маши."),
    ("дела|28|29|завтра||рожден|", [DENTIST], "Завтра дней рождения нет."),
    ("дела|28|29|завтра||маш|", [DENTIST], "Завтра такого в календаре нет."),
    ("было|26|27|вчера|||", [event("Врач", "26 10:00")], "Вчера в десять Врач."),
    ("было|26|27|вчера|||", [], "Вчера ничего не было."),
    ("когда|27|400|||стомат|", [DINNER, DENTIST],
     "Стоматолог: завтра в половине одиннадцатого."),
    ("когда|27|400|||отпу|", [LEAVE], "Отпуск: с тридцатого декабря по одиннадцатое января."),
    ("когда|27|400|||рожден маш|", [BIRTH], "День рождения Маши: в четверг."),
    ("когда|27|400|||дач|", [event("Дача", "38 10:00")],
     "Дача: в четверг, седьмого января, в десять."),
    ("когда|27|400|||маникюр|", [DENTIST], "В календаре такого нет."),
    ("сколько|27|400|||дач|", [event("Дача", "38 10:00")],
     "Дача: через одиннадцать дней, в четверг, седьмого января, в десять."),
    ("сколько|27|400|||стомат|", [DENTIST], "Стоматолог: завтра в половине одиннадцатого."),
    ("где|27|400|||стомат|", [DENTIST],
     "Стоматолог: завтра в половине одиннадцатого. Место: Клиника."),
    ("до|27|400|||отпу|", [LEAVE], "Отпуск: с тридцатого декабря по одиннадцатое января."),
    ("до|27|400|||стомат|", [DENTIST],
     "Стоматолог: завтра в половине одиннадцатого, закончится в десять пятьдесят девять."),
    ("где|27|400|||ужин|", [DINNER], "Ужин: завтра в семь вечера. Место не записано."),
    ("дальше|27|400|||||", [event("Праздник", "28"), event("Врач", "27 15:00"), DINNER],
     "Завтра в семь вечера Ужин."),
    ("дальше|27|400||||", [], "Впереди в календаре ничего нет."),
    ("утро|27|28|сегодня|||", [], "Ничего."),
    ("утро|27|28|сегодня|||", [event("Кино", "27 18:30")], "Сегодня в половине седьмого Кино.")])
def test_what_stands_in_the_calendars_is_told(
    ask: str, events: list[dict[str, str]], told: str,
) -> None:
    how, since, until, rest = ask.split("|", 3)
    begins, ends = (f"{datetime(2026, 12, 1) + timedelta(days=int(day) - 1):%Y%m%d%H%M}"
                    for day in (since, until))
    day, part, about, mine = rest.split("|")[:4]
    asked = "|".join((how, begins, ends, day, part, about, mine.strip()))
    half = len(events) // 2
    found = {"calendar.Семья": {"events": events[half:]}, "calendar.Дом": {"events": events[:half]}}
    assert calendars("Семья", "Дом").agenda(found, asked) == told
    if how in {"дела", "когда"} and "Напомню" not in told:  # One of them does not answer.
        assert calendars("Семья", "Дом", "Школа").agenda(found, asked) == (
            f"{told} Не отвечает календарь Школа.")


def test_without_a_calendar_it_is_told_how_to_get_one() -> None:
    ask = "дела|202612270000|202612280000|сегодня|||"
    assert "ещё не подключён" in calendars().agenda({}, ask)
    assert calendars().agenda({}, ask.replace("дела", "утро")) == "Ничего."
    assert calendars("Семья").agenda({}, ask) == "Не получилось заглянуть в календарь."
    assert "ещё не подключён" in json.loads(calendars().place(""))["told"]


@pytest.mark.parametrize(("names", "which", "into", "told"), [
    (["Семья", "Школа"], "", "calendar.Семья", ""),
    (["Семья", "Работа"], "", "", "В какой календарь записать: Семья или Работа?"),
    (["Семья", "Работа"], "семейный", "calendar.Семья", ""),
    (["Семья", "Работа"], "рабочий", "calendar.Работа", ""),
    (["Семья", "Школа"], "школьный", "", "В календарь Школа записать нельзя"),
    (["Семья", "Школа"], "маши", "", "Такого календаря нет, есть только Семья."),
    (["Школа"], "", "", "Во все календари здесь можно только заглянуть")])
def test_an_entry_goes_where_it_can_be_written(
    names: list[str], which: str, into: str, told: str,
) -> None:
    place = json.loads(calendars(*names).place(which))
    assert place["id"] == into and place["told"].startswith(told) and bool(told) != bool(into)


def named(name: str, state: str = "off", **more: Any) -> tuple[str, dict[str, Any]]:
    return state, {"friendly_name": name, **more}


WAS = {"light.one": named("Лампа у окна"), "light.two": named("Лампочка", "on"),
       "light.bed": named("Ночник"), "switch.heat": named("Обогреватель", "on"),
       "switch.far": named("Обогреватель", "unavailable"), "switch.kettle": named("Чайник"),
       "switch.ion": named("Ионизатор", "on", device="dry"),
       "switch.mute": named("Без звука", "on", device="station"),
       "assist_satellite.hall": named("Колонка", device="station"),
       "humidifier.dry": named("Осушитель", device="dry"),
       "vacuum.robot": named("Пылесос", "docked"),
       "climate.hall": named("Кондиционер", hvac_modes=["off", "cool", "heat"]),
       "automation.ring": named("Дверной звонок", "on", id="doorbell"),
       "automation.other": named("Что-то", "on", id="1")}
HEARS = [name for name in WAS if not name.startswith("climate")]
ROOMED = {"hall": ["light.one", "light.two", "climate.hall"],
          "bedroom": ["light.bed", "switch.heat"], "study": ["switch.far"]}


def history(ask: str, on: dict[str, list[tuple[str | None, str | None, bool]]],
            rings: str = "", since: str = "17 00:00", without: str = "-") -> str:
    """What is told of these times: «26 22:10», or today if that is only an hour."""
    def at(text: str | None) -> float | None:
        return text and datetime.strptime(
            f"2026-12-{text if ' ' in text else f'27 {text}'}", "%Y-%m-%d %H:%M"
        ).timestamp() or None
    things = {name: thing for name, thing in WAS.items() if without not in name}
    how, begins, ends, *rest = ask.split("|")
    ask = "|".join((how, *(f"{datetime.fromtimestamp(at(each) or 0):%Y%m%d%H%M}"
                           for each in (begins, ends)), *rest))
    words = home("vega_past.jinja", things, **ROOMED)
    meant = json.loads(words.things(HEARS, ask))
    bells = json.loads(words.bells(ask))
    args = words.about(meant, bells, ask).split()
    assert args[:2] == [str(int(at(begins) or 0)), str(int(at(ends) or 0))]
    assert args[2 + len(bells):] == [
        ",".join(f"{name}={things[name][0]}" for name in one["ids"]) for one in meant]
    told = {"since": at(since), "rings": [at(each) for each in rings.split(", ") if each],
            "on": [[(at(a), at(b), lost) for a, b, lost in on.get(one["ids"][0], [])]
                   for one in meant]}
    return str(words.past({"things": meant, "bells": bells, "told": json.dumps(told)}, ask))


ALL_DAY, NIGHT = "00:00|15:21|сегодня", "26 23:00|07:00|ночью"
EVER = "17 15:20|15:21|"


@pytest.mark.parametrize(("ask", "on", "rings", "told"), [
    (f"всё|{ALL_DAY}||||", {}, "", "Сегодня ничего: в дверь не звонили, ничего не включалось."),
    (f"всё|{ALL_DAY}||||", {}, "10:40", "Сегодня в дверь звонили в десять сорок."
     " Ничего не включалось."),
    (f"всё|{ALL_DAY}||||", {"switch.heat": [("09:15", "11:30", False)]}, "",
     "Сегодня в дверь не звонили. Обогреватель в спальне включился в девять пятнадцать утра,"
     " выключился в половине двенадцатого."),
    # What was on all the time has not been switched, and of six things four are told.
    (f"всё|{ALL_DAY}||||", {"light.one": [(None, None, False)]}, "",
     "Сегодня ничего: в дверь не звонили, ничего не включалось."),
    (f"всё|{ALL_DAY}||||", {"switch.heat": [("09:00", None, False)],
                            "light.bed": [("06:00", "06:10", False)],
                            "switch.kettle": [("08:00", "08:04", False), ("13:00", "13:04", False)],
                            "light.one": [("07:00", "08:00", False)],
                            "humidifier.dry": [("05:00", "05:30", False)],
                            "vacuum.robot": [("12:00", "12:40", False)]}, "13:05, 15:04",
     "Сегодня в дверь звонили в час ноль пять и в три ноль четыре. Чайник включался в восемь утра"
     " и в час. Пылесос начал уборку в двенадцать, закончил в двенадцать сорок. Обогреватель в"
     " спальне включился в девять утра и ещё включён. Свет в зале включился в семь утра,"
     " выключился в восемь утра. И ещё два прибора."),
    (f"дверь|{ALL_DAY}||||", {}, "", "Сегодня в дверь не звонили."),
    (f"дверь|{ALL_DAY}||||кто", {}, "10:40", "Сегодня в дверь звонили в десять сорок."
     " Кто это был, я не знаю."),
    (f"дверь|{ALL_DAY}|раз|||", {}, "10:40", "Сегодня в дверь звонили один раз, в десять сорок."),
    (f"дверь|{ALL_DAY}|раз|||", {}, "10:40, 13:05",
     "Сегодня в дверь звонили два раза: в десять сорок и в час ноль пять."),
    (f"дверь|{ALL_DAY}||||", {}, "10:00, 11:00, 12:00, 13:00, 14:00",
     "Сегодня в дверь звонили пять раз, в последний раз в два."),
    (f"дверь|{EVER}||||", {}, "26 15:00", "В последний раз в дверь звонили вчера в три."),
    (f"дверь|{EVER}||||", {}, "", "За последние десять дней в дверь не звонили."),
    (f"приборы|{NIGHT}|ran|light||", {"light.bed": [("03:05", "03:12", False)],
                                      "light.one": [(None, "26 23:40", False)]}, "",
     "Ночью свет в спальне включился в три ноль пять ночи, выключился в три двенадцать ночи."
     " Свет в зале выключился в одиннадцать сорок вечера."),
    (f"приборы|{NIGHT}|ran|||", {"switch.heat": [(None, None, False)]}, "",
     "Ночью обогреватель в спальне был включён всё это время."),
    (f"приборы|{NIGHT}|on|light||", {}, "", "Ночью свет не включался."),
    (f"приборы|{ALL_DAY}|off||спальне|", {}, "", "Сегодня в спальне ничего не выключалось."),
    (f"когда|{EVER}|on|light|зале|", {"light.one": [("26 20:31", None, False)]}, "",
     "Свет в зале включился вчера в восемь тридцать одну вечера и ещё включён."),
    # Nobody has done anything if a device that is pulled out is not heard of any more.
    (f"приборы|{ALL_DAY}||||", {"switch.heat": [(None, "05:05", True)]}, "",
     "Сегодня ничего не включалось."),
    (f"когда|{EVER}|off|heater||кто", {"switch.heat": [("24 21:00", "24 23:00", False),
                                                       ("09:00", None, False)]}, "",
     "Обогреватель в спальне выключился в четверг в одиннадцать вечера."
     " Кто это сделал, я не знаю."),
    (f"когда|{EVER}|now|heater||", {"switch.heat": [(None, None, False)]}, "",
     "Обогреватель в спальне включён дольше, чем ведётся запись."),
    (f"когда|{EVER}|now|heater||", {}, "", "Обогреватель сейчас выключен."),
    (f"когда|{EVER}|now|heater|кабинете|", {}, "", "Обогреватель в кабинете сейчас не отвечает."),
    (f"когда|{EVER}|on|heater|кабинете|", {"switch.far": [("09:00", "09:30", True)]}, "",
     "Обогреватель в кабинете включился сегодня в девять утра, перестал отвечать в половине"
     " десятого утра."),
    (f"когда|{EVER}|on|ламп окн||", {"light.one": [("09:00", "09:00", False)]}, "",
     "Лампа у окна в зале включилась ненадолго сегодня в девять утра."),
    (f"когда|{EVER}|on|ламп окн||", {}, "",
     "За последние десять дней лампа у окна в зале не включалась."),
    (f"когда|{ALL_DAY}|ran|air||", {}, "", "Сегодня кондиционер в зале не включался."),
    (f"сколько|{ALL_DAY}|ran|heater|спальне|", {"switch.heat": [
        (None, "02:20", False), ("15:00", None, False)]}, "",
     "Сегодня обогреватель в спальне работал два часа сорок одну минуту и ещё включён."),
    ("сколько|26 00:00|00:00|вчера|ran|light||", {"light.two": [], "light.one": [
        ("26 18:00", None, False)], "light.bed": [("26 07:00", "26 07:00", False)]}, "",
     "Вчера свет в зале горел шесть часов. Свет в спальне горел меньше минуты."),
    (f"раз|{ALL_DAY}|on|чайник||", {"switch.kettle": [("08:00", "08:04", False)] * 7}, "",
     "Сегодня чайник включался семь раз, в последний раз в восемь утра."),
    (f"раз|{ALL_DAY}|on|чайник||", {}, "", "Сегодня чайник не включался."),
    # Neither a part of another thing nor a switch of a voice station is a thing of its own.
    (f"когда|{EVER}|on|ионизатор||", {}, "", "Такого прибора я не вижу."),
    (f"когда|{EVER}|on|звук||", {}, "", "Такого прибора я не вижу."),
    ("всё|15 00:00|16 00:00|в позапрошлый вторник||||", {}, "",
     "Так далеко записи не идут: они есть только с семнадцатого декабря.")])
def test_what_has_been_at_home_is_told_in_words(
    ask: str, on: dict[str, list[tuple[str | None, str | None, bool]]], rings: str, told: str,
) -> None:
    assert history(ask, on, rings) == told


def test_without_a_doorbell_the_door_is_not_spoken_of() -> None:
    asks = (f"всё|{ALL_DAY}||||", f"дверь|{ALL_DAY}||||")
    assert [history(ask, {}, without="ring") for ask in asks] == [
        "Сегодня ничего не включалось.", "Дверного звонка в Home Assistant я не вижу."]


def test_what_the_recorder_does_not_give_is_said() -> None:
    words = home("vega_past.jinja", WAS, **ROOMED)
    ask = "дверь|202612270000|202612271521|сегодня||||"
    assert words.past({"things": [], "bells": ["automation.ring"], "told": ""}, ask) == (
        "Не получилось заглянуть в историю приборов.")


SUN = datetime(2026, 12, 27, 16, 10), datetime(2026, 12, 28, 7, 20, 40)


def watched(**now: Any) -> Any:
    """The home with what is waited for, as it is or with these instead."""
    def meter(kind: str, value: str) -> tuple[str, dict[str, Any]]:
        return value, {"device_class": kind}

    sun = dict(zip(("next_setting", "next_rising"), SUN, strict=True))
    valid = now.pop("valid", "2026-12-27T14:00:00")
    things: dict[str, tuple[str, dict[str, Any]]] = {
        "sensor.bed": meter("temperature", "21.5"), "sensor.damp": meter("humidity", "45"),
        "sensor.hall": meter("temperature", "unavailable"),
        "light.bed": ("off", {"friendly_name": "Лампа"}),
        "switch.kettle": ("on", {"friendly_name": "Чайник"}),
        "vacuum.one": ("docked", {"friendly_name": "Пылесос"}), "sun.sun": ("below_horizon", sun),
        "sensor.vega_facts": ("", {"known": {"fact": {
            "@valid": valid, "values": {"@t": "-10.6"}}}})}
    for name, state in now.items():
        name = name.replace("__", ".")
        things[name] = state, things[name][1]
    return home("vega_scenes.jinja", things, bedroom=["sensor.bed", "sensor.damp", "light.bed"],
                hall=["sensor.hall", "vacuum.one"], study=["switch.kettle"])


EXPOSED = ["light.bed", "switch.kettle", "vacuum.one"]


@pytest.mark.parametrize(("one", "now", "letter"), [
    *(("t|спальне|<|19", {"sensor__bed": value}, letter) for value, letter in (
        ("21.5", "н"), ("20", "н"), ("19.9", "м"), ("19.0", "м"), ("18.9", "д"),
        ("unavailable", "х"))),
    *(("h|спальне|>|60", {"sensor__damp": value}, letter) for value, letter in (
        ("60.1", "д"), ("60", "м"), ("58", "м"), ("57", "н"))),
    ("t|зале|<|19", {}, "х"), ("t|ванной|<|19", {}, "х"),
    ("t|улице|<|-10", {}, "д"), ("t|улице|<|-20", {}, "н"),
    ("t|улице|<|-10", {"valid": "2026-12-27T11:00:00"}, "х"),  # That forecast is too old.
    ("s||light|on", {}, "н"), ("s|спальне|light|on", {"light__bed": "on"}, "д"),
    ("s||чайн|off", {}, "н"), ("s||чайн|off", {"switch__kettle": "off"}, "д"),
    ("s||чайн|off", {"switch__kettle": "unavailable"}, "х"), ("s||принтер|off", {}, "х"),
    *(("s||vacuum|off", {"vacuum__one": state}, letter) for state, letter in (
        ("docked", "д"), ("cleaning", "н"), ("returning", "х"), ("error", "х")))])
def test_what_is_waited_for(one: str, now: dict[str, str], letter: str) -> None:
    sun = [str(round(at.timestamp() / 60)) for at in SUN]
    assert str(watched(**now).watch(one, EXPOSED)).split() == [letter, *sun]


def test_all_that_is_waited_for_is_told_in_one_row() -> None:
    told = str(watched().watch("t|спальне|<|19;s||light|off;t|улице|<|-10", EXPOSED))
    assert told.split()[0] == "ндд"


@pytest.mark.parametrize(("one", "told"), [
    ("t|спальне|<|19", "21.5"), ("t|улице|<|0", "-10.6"), ("t|зале|<|19", "х"),
    ("t|ванной|<|19", "нет"), ("h|спальне|>|60", "45.0"), ("h|улице|>|60", "нет"),
    ("s||vacuum|off", "off пылесос"), ("s||чайн|off|чайник", "on чайник в кабинете"),
    ("s||принтер|off", "нет")])
def test_what_it_is_now(one: str, told: str) -> None:
    assert str(watched().measure(one, EXPOSED)).strip() == told  # After a «?» she would listen.
    assert one[0] != "s" or str(watched().measure(one, [])).strip() == "нет"
