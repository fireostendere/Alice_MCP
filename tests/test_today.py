from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from alice_mcp import today

NOW = datetime(2026, 12, 27, 17)
# As the source of an article on a day is written, but none of its words.
DAY = """== Праздники и памятные дни ==
<!--
=== Национальные ===
-->'''<big>Международные</big>'''
* {{Флагификация|ООН}} — [[Международный день пробы (день)|Международный день пробы]] (2004).
* [[Старый Новый год]] — Новый год по [[юлианский календарь|другому календарю]].
* {{нп3|Всемирный день нитки||en|Thread Day}}<ref>{{Cite web|title=День ссылки}}</ref>
* второй из двух дней чего-то.
* {{Флаг ООН}} [[День секса]].
{{Флагификация|ЮНЕСКО}} — День без звёздочки.

=== Городские ===
* {{Флагификация|Страна}} — День города.
* {{Флагификация|Страна}} — Всемирный день котла (см. [[Котёл (значения)|котёл (или горшок)]]).

=== Национальные ===
* {{Флагификация|Страна}}, {{Флагификация|Россия}}, {{Флаг|Сербия}}\xa0— [[День кружки]].
* {{Флаг Кубы}} [[Куба]] — День Кубы.
* {{Флаг России}} [[Россия]]:
** День {{iw|Чайник|чайника|en|Kettle}}; отмечается с 1990 года.
** {{Флагификация|Край}} — День края.
* {{Флагификация|Страна}} — День страны.
* {{фф|Россия}}, [[Город]] — День города.
* {{фф|Россия}} — [[День ложки]] — годовщина первой ложки ВС РФ.
* {{Флагификация|Сербия}} — День блюдца. Предложен [[Кто-то, Кто|Кем-то]].

=== [[Файл:P.svg|30px]] Религиозные ===
* День, о котором здесь не говорят.
"""


@pytest.fixture
def wikipedia(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The living one: what it was asked, and what it answers."""
    site = SimpleNamespace(asked=[], says=b"{}")

    class Connection:
        def __init__(self, host: str, timeout: float) -> None:
            assert host == "ru.wikipedia.org" and timeout <= 2

        def request(self, method: str, path: str, headers: dict[str, str]) -> None:
            if isinstance(site.says, Exception):
                raise site.says
            assert method == "GET" and headers == {"User-Agent": "Mozilla/5.0"}
            site.asked.append({name: each[0] for name, each in parse_qs(
                urlsplit(path).query).items()})

        def getresponse(self) -> Any:
            return SimpleNamespace(read=lambda: site.says)

        def close(self) -> None:
            pass

    monkeypatch.setattr(today, "HTTPSConnection", Connection)
    return site


@pytest.mark.parametrize("office, says, who", [
    ("президент", "Кто-то Кто-тович", "Кто-то Кто-тович"), ("мэр", "О&#39;Кто", "О'Кто"),
    ("тренер", "Первый, Второй", ""), ("владелец", "Первый, Второй", "Первый, Второй"),
    ("мэр", "Somebody", ""), ("мэр", "", "")])
def test_who_holds_an_office_now_is_told_only_if_that_is_sure(
    wikipedia: SimpleNamespace, office: str, says: str, who: str,
) -> None:
    wikipedia.says = json.dumps({"expandtemplates": {"wikitext": says}}).encode()
    assert today.holder("Такая страна", office) == who
    assert [(each["title"], each["text"]) for each in wikipedia.asked] == [
        ("Такая страна", f"{{{{#property:{today.OFFICES[office]}}}}}")]


@pytest.mark.parametrize("says", [
    b"You are making too many requests", b"", b'{"error": {"code": "x"}}', TimeoutError()])
def test_without_the_internet_nobody_is_named(wikipedia: SimpleNamespace, says: Any) -> None:
    wikipedia.says = says
    assert today.holder("Такая страна", "президент") == ""
    assert today.holidays("какой сегодня праздник", NOW) is None
    # These are known without it.
    assert today.holidays("какой праздник седьмого января", NOW) == (
        "7 января — Рождество Христово")


def test_the_holidays_of_a_day_are_those_of_the_world_and_of_two_countries() -> None:
    assert today.kept(DAY) == {
        "": ["Международный день пробы", "Старый Новый год", "Всемирный день нитки",
             "День без звёздочки", "Всемирный день котла"],
        "Россия": ["День кружки", "День чайника",
                   "День ложки — годовщина первой ложки Вооружённых сил РФ"],
        "Сербия": ["День кружки", "День блюдца"]}


@pytest.mark.parametrize("said, page, told", [
    ("какой сегодня праздник", "27 декабря", "Сегодня в России — День кружки и День чайника, в"
     " Сербии — День кружки и День блюдца, в мире — Международный день пробы и Старый Новый год"),
    ("какой праздник двадцать седьмого декабря", "27 декабря", "27 декабря в России — День кружки"
     " и День чайника, в Сербии — День кружки и День блюдца, в мире — Международный день пробы и"
     " Старый Новый год"),
    ("что отмечают четырнадцатого января", "14 января", "14 января — Старый Новый год, в России"
     " — День кружки и День чайника, в Сербии — День кружки и День блюдца, в мире —"
     " Международный день пробы и Всемирный день нитки")])
def test_the_page_of_that_day_is_asked(
    wikipedia: SimpleNamespace, said: str, page: str, told: str,
) -> None:
    wikipedia.says = json.dumps({"parse": {"wikitext": DAY}}).encode()
    assert today.holidays(said, NOW) == told
    assert [each["page"] for each in wikipedia.asked] == [page]


@pytest.mark.parametrize("said, told", [
    ("какие завтра праздники", "Завтра в России и в Сербии — День кружки"),
    ("есть ли завтра какой то праздник", "Завтра в России и в Сербии — День кружки"),
    ("какой праздник любят дети", None), ("какие праздники в школе", None),
    ("какой сегодня день", None), ("включи джаз", None)])
def test_two_countries_with_the_same_holiday_are_named_together(
    wikipedia: SimpleNamespace, said: str, told: str | None,
) -> None:
    wikipedia.says = json.dumps({"parse": {"wikitext": (
        "=== Национальные ===\n* {{флаг|Россия}}, {{флаг|Сербия}} — День кружки")}}).encode()
    assert today.holidays(said, NOW) == told


@pytest.mark.parametrize("said, told", [
    ("какие праздники в январе", "В январе: первого — Новый год, седьмого — Рождество, "
     "четырнадцатого — Старый Новый год, девятнадцатого — Крещение, двадцать пятого — Татьянин "
     "день, двадцать седьмого — день святого Саввы в Сербии"),
    ("какие есть праздники в ноябре месяце", "В ноябре: четвёртого — День народного единства в "
     "России, одиннадцатого — День перемирия в Сербии, двадцать восьмого — День матери в России"),
    ("что отмечают в этом месяце", "В декабре: двенадцатого — День Конституции в России, двадцать "
     "пятого — католическое Рождество"),
    ("какие будут праздники в следующем месяце", "В январе: первого"),
    ("какие праздники в мае", "В мае: первого — Праздник Весны и Труда, второго — Пасха, девятого"),
    ("какой следующий праздник", "Ближайший праздник — Новый год, 1 января"),
    ("когда ближайший праздник", "Ближайший праздник — Новый год, 1 января")])
def test_the_holidays_of_a_month_need_no_internet(
    wikipedia: SimpleNamespace, said: str, told: str,
) -> None:
    assert (today.holidays(said, NOW) or "").startswith(told)
    assert not wikipedia.asked


def test_a_day_without_a_holiday_is_told_as_such(wikipedia: SimpleNamespace) -> None:
    wikipedia.says = b'{"parse": {"wikitext": "== x ==\\n* {{x}}"}}'
    assert today.holidays("праздник сегодня есть", NOW) == "Сегодня праздников не нашла"


def test_easter_moves(wikipedia: SimpleNamespace) -> None:
    assert today.holidays("какой праздник второго мая", NOW) == "2 мая — Пасха"
    assert today.holidays("какой праздник двадцатого июня", NOW) == "20 июня — Троица"
