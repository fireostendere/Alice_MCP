"""Timers: several at once, by number, name and length, and what is answered."""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from alice_mcp import alarms, moments, timers


class Kept(alarms.Kept):
    wall = 1766600000.0

    def __init__(self, path: Path) -> None:
        super().__init__(path, lambda *a, **k: None, lambda: self.wall, 3600)

    def say(self, text: str) -> str | None:
        return timers.said(self, text)


@pytest.fixture
def kept(tmp_path: Path) -> Kept:
    return Kept(tmp_path / "kitchen.json")


@pytest.mark.parametrize(("said", "seconds", "spoken"), [
    ("час двадцать", 4800, "час двадцать минут"), ("пять минут", 300, "пять минут"),
    ("две с половиной минуты", 150, "две минуты тридцать секунд"),
    ("полчаса", 1800, "тридцать минут"), ("пол часа", 1800, "тридцать минут"),
    ("полтора часа", 5400, "час тридцать минут"), ("час с половиной", 5400, "час тридцать минут"),
    ("три минуты тридцать", 210, "три минуты тридцать секунд"),
    ("один час двадцать минут пять секунд", 4805, "час двадцать минут"),
    ("минуту", 60, "минуту"), ("двадцать одну минуту", 1260, "двадцать одну минуту"),
    ("пару минуточек", 120, "две минуты"), ("полминуты", 30, "тридцать секунд"),
    ("сто двадцать минут", 7200, "два часа"), ("90 секунд", 90, "минуту тридцать секунд"),
    ("двадцать один час", 75600, "двадцать один час"), ("час ноль минут", 3600, "час")])
def test_a_duration_is_understood_and_said(said: str, seconds: int, spoken: str) -> None:
    assert moments.duration(f"поставь таймер на {said}") == (seconds, "поставь таймер")
    assert moments.length(seconds) == spoken


@pytest.mark.parametrize(("said", "seconds"), [
    ("минут на пятнадцать", 900), ("минут десять", 600), ("минуты на две", 120),
    ("часа на полтора", 5400), ("часов пять", 18000), ("на минуту двадцать", 80),
    ("на семь минут десять", 430)])
def test_about_so_long_is_said_the_other_way_round(said: str, seconds: int) -> None:
    assert moments.duration(f"поставь таймер {said}") == (seconds, "поставь таймер")
    now = datetime(2026, 12, 28, 21)
    assert moments.understood("чай через минут десять", now)[:2] == (
        "чай", now + timedelta(minutes=10))
    assert moments.understood("чай часа через два", now)[:2] == ("чай", now + timedelta(hours=2))


@pytest.mark.parametrize(("said", "length"), [
    ("поставь таймер до восьми часов", "сорок семь минут"),
    ("поставь таймер до восьми вечера", "сорок семь минут"),
    ("таймер на восемь часов вечера", "сорок семь минут"),
    ("заведи таймер до семи утра", "одиннадцать часов сорок семь минут"),
    ("поставь таймер до полуночи", "четыре часа сорок семь минут"),
    ("поставь таймер до двух часов ночи", "шесть часов сорок семь минут"),
    ("поставь таймер до восьми тридцати вечера", "час семнадцать минут"),
    ("поставь таймер на восемь вечера", "сорок семь минут"),
    ("поставь таймер на семь тридцать вечера", "семнадцать минут"),
    ("таймер на семь утра", "одиннадцать часов сорок семь минут"),
    ("поставь таймер на восемь часов", "восемь часов")])
def test_a_timer_runs_until_the_clock_shows_that(kept: Kept, said: str, length: str) -> None:
    kept.wall = datetime(2026, 12, 28, 19, 13).timestamp()
    assert kept.say(said) == f"Поставила таймер на {length}."


def test_no_duration_is_heard_where_there_is_none() -> None:
    for said in ("таймер", "который час нет часы", "поставь таймер на пять", "минутный",
                 "поставь таймер на двести минут"):
        assert moments.duration(said) is None or "который" in said


def test_one_timer_needs_no_number(kept: Kept) -> None:
    assert kept.say("сколько осталось") == timers.NONE
    assert kept.say("поставь таймер") == "На сколько поставить таймер?"
    assert kept.due == {}
    # The reply ends the phrase.
    assert kept.say("поставь таймер на пять минут") == "Поставила таймер на пять минут."
    kept.wall += 100
    assert kept.say("сколько осталось до таймера") == "Осталось три минуты двадцать секунд."
    assert kept.say("поставь таймер на паузу") == (
        "Таймер на паузе, осталось три минуты двадцать секунд.")
    kept.wall += 1000
    assert kept.say("поставь таймер на паузу") == "Таймер уже на паузе."
    assert Kept(kept.path).say("сними таймер с паузы") == "Осталось три минуты двадцать секунд."
    kept = Kept(kept.path)
    assert kept.say("добавь ещё две минуты".replace("ё", "е")) == (
        "Осталось пять минут двадцать секунд.")
    assert kept.say("уменьши таймер на десять минут") == (
        "Столько не осталось. Осталось пять минут двадцать секунд.")
    assert kept.say("убери пять минут из таймера") == "Осталось двадцать секунд."
    assert kept.say("удали таймер") == "Таймер отменён." and kept.due == {}


def test_a_timer_is_asked_about_by_what_it_is_for(kept: Kept) -> None:
    asks = ("сколько осталось пасте", "сколько еще вариться пасте", "когда будет готова паста",
            "паста скоро", "скоро паста будет готова", "сколько там осталось до пасты",
            "а сколько еще варить пасту", "готова ли паста", "паста готова", "как там паста")
    assert [kept.say(said) for said in asks] == [None] * len(asks)  # Nobody cooks here.
    kept.say("поставь таймер на пять минут")
    kept.say("поставь таймер на пасту на десять минут")
    for said in asks:
        assert kept.say(said) == (
            "Второй, на пасту, на десять минут: осталось десять минут."), said
    for said in ("сколько варить пасту", "когда будет готов пирог", "сколько осталось рису",
                 "скоро новый год", "сколько еще будет идти дождь", "где паста", "паста",
                 "когда будет готова паста болоньезе", "добавь пасту в список покупок"):
        assert kept.say(said) is None, said


def test_several_are_told_apart(kept: Kept) -> None:
    for said in ("на пять минут", "на пиццу на десять минут", "для яиц 3 минуты"):
        assert (kept.say(f"поставь таймер {said}") or "").startswith("Поставила таймер")
        kept.wall += 60
    assert kept.say("какие таймеры установлены") == (
        "Первый, на пять минут: осталось две минуты; второй, на пиццу, на десять минут: осталось "
        "восемь минут; третий, для яиц, на три минуты: осталось две минуты.")
    assert (kept.say("отмени таймер") or "").endswith("осталось две минуты. Какой из них?")
    assert kept.say("поставь первый таймер на паузу") == (
        "Первый таймер на паузе, осталось две минуты.")
    assert kept.say("продолжи таймер") == "Первый таймер: осталось две минуты."
    assert kept.say("сколько осталось до таймера на пиццу") == (
        "Второй, на пиццу, на десять минут: осталось восемь минут.")
    assert (kept.say("отмени таймер на пасту") or "").startswith("Такого таймера нет.")
    assert kept.say("отмени таймер для пиццы") == "Таймер на пиццу отменён."
    assert kept.say("выключи второй таймер") == "Таймер для яиц отменён."
    assert kept.say("поставь ещё один таймер на час".replace("ё", "е")) == (
        "Поставила таймер на час.")
    assert kept.say("отмени таймер на пять минут") == "Первый таймер отменён."
    kept.say("засеки три минуты")
    # The reply to «Какой из них?».
    assert kept.say("отмени таймер все") == "Таймеры отменены." and kept.due == {}


@pytest.mark.parametrize(("said", "answer", "minutes"), [
    ("поставь два таймера на пять и на десять минут", "ы на пять минут и на десять минут", [5, 10]),
    ("поставь таймер на пять минут и на полчаса", "ы на пять минут и на тридцать минут", [5, 30]),
    ("заведи три таймера на пять двадцать пять и сто минут",
     "ы на пять минут, на двадцать пять минут и на час сорок минут", [5, 25, 100]),
    ("поставь на десять и на двенадцать минут два таймера",
     "ы на десять минут и на двенадцать минут", [10, 12]),
    ("поставь таймеры на час двадцать и на два",
     "ы на час двадцать минут и на два часа", [80, 120]),
    ("поставь таймер на пиццу на десять минут и на пасту на пять",
     "ы на пиццу на десять минут и на пасту на пять минут", [10, 5]),
    ("поставь два таймера на час и двадцать минут", "ы на час и на двадцать минут", [60, 20]),
    ("поставь два таймера на пять минут", "ы на пять минут и на пять минут", [5, 5]),
    # But these are one.
    ("поставь таймер на час и двадцать минут", " на час двадцать минут", [80]),
    ("поставь второй таймер на двадцать пять минут", " на двадцать пять минут", [25])])
def test_several_are_set_at_once(kept: Kept, said: str, answer: str, minutes: list[int]) -> None:
    assert kept.say(said) == f"Поставила таймер{answer}."
    assert [timer.length for timer in timers.standing(kept)] == [60 * each for each in minutes]


@pytest.mark.parametrize(("said", "answer"), [
    ("поставь таймер на пять", "Поставила таймер на пять минут."),
    ("таймер на тридцать часов", timers.LONG), ("включи свет", None), ("добавь пять минут", None),
    ("как поставить таймер", None), ("а как мне установить таймер на кофемашине", None),
    ("засеки время", "На сколько поставить таймер?"), ("удали все таймеры", timers.NONE),
    ("поставь мне пожалуйста таймер с названием пельмени на семь минут",
     "Поставила таймер пельмени на семь минут.")])
def test_what_else_is_answered(kept: Kept, said: str, answer: str | None) -> None:
    assert kept.say(said) == answer


def test_there_is_an_end_to_them(kept: Kept, monkeypatch: Any) -> None:
    monkeypatch.setattr(timers, "MOST", 1)
    kept.say("таймер на пять минут")
    kept.wall += 1
    assert kept.say("таймер на пять минут") == "Таймеров уже слишком много."


@pytest.mark.parametrize("said", [
    "не выключай таймер", "не отменяй таймер", "не надо сбрасывать таймер", "не трогай таймер"])
def test_a_timer_that_is_not_to_end_goes_on(kept: Kept, said: str) -> None:
    kept.say("поставь таймер на десять минут")
    assert "десять минут" in str(kept.say(said)) and len(timers.standing(kept)) == 1


@pytest.mark.parametrize("said, left", [
    ("таймер не нужен", 0), ("таймер отбой", 0), ("стоп таймер", 1)])
def test_a_timer_ends_in_fewer_words(kept: Kept, said: str, left: int) -> None:
    kept.say("поставь таймер на десять минут")
    assert "На сколько" not in str(kept.say(said)) and len(timers.standing(kept)) == left


@pytest.mark.parametrize(("said", "answer", "left"), [
    ("измени таймер на десять минут", "Теперь таймер на десять минут.", 600),
    ("поменяй таймер на полчаса", "Теперь таймер на тридцать минут.", 1800),
    ("переставь мне таймер на две минуты", "Теперь таймер на две минуты.", 120),
    ("измени таймер", "На сколько?", 240)])
def test_a_timer_gets_another_length(kept: Kept, said: str, answer: str, left: int) -> None:
    assert kept.say("измени таймер на десять минут") == timers.NONE
    kept.say("поставь таймер на пять минут")
    kept.wall += 60
    assert kept.say(said) == answer
    assert [timer.left for timer in timers.standing(kept)] == [left]


def test_the_last_timer_is_the_one_that_was_set_last(kept: Kept) -> None:
    kept.say("поставь таймер на пиццу на десять минут")
    kept.wall += 1
    kept.say("поставь таймер на пять минут")
    assert kept.say("измени таймер на семь минут").endswith(" Какой из них?")
    assert kept.say("измени последний таймер на семь минут") == (
        "Теперь второй таймер на семь минут.")
    assert kept.say("измени таймер на пиццу на час") == "Теперь таймер на пиццу на час."
    # One that has been changed is the last one, too.
    assert kept.say("отмени последний таймер") == "Таймер на пиццу отменён."
    kept.wall += 1
    kept.say("поставь таймеры на две и на три минуты")
    assert kept.say("отмени последний таймер") == "Таймеры отменены."
    assert [timer.length for timer in timers.standing(kept)] == [420]
