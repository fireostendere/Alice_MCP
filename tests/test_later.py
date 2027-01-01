"""Requests to the home for later, and two of them in one phrase."""

import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from alice_mcp import later

NOW = datetime(2026, 12, 23, 21, 50)  # A Wednesday.


@pytest.mark.parametrize(("said", "two"), [
    ("Запусти пылесос и включи музыку.", ["Запусти пылесос", "включи музыку"]),
    ("выключи свет, а потом включи музыку", ["выключи свет", "включи музыку"]),
    ("какая погода и какие новости", ["какая погода", "какие новости"]),
    ("включи свет и музыку и сделай громче", ["включи свет и музыку", "сделай громче"]),
    ("включи свет и запомни код от двери сорок пять",
     ["включи свет", "запомни код от двери сорок пять"]),
    ("запомни, что ключи в коробке, и выключи свет",
     ["запомни, что ключи в коробке", "выключи свет"]),
    # One verb for two things, or for two places.
    ("выключи свет и телевизор", ["выключи свет", "выключи телевизор"]),
    ("выключи свет в спальне и на кухне", ["выключи свет в спальне", "выключи свет на кухне"]),
    ("выключи музыку и свет", ["выключи музыку", "выключи свет"]),
    ("выключи радио и лампу в спальне", ["выключи радио", "выключи лампу в спальне"]),
    ("поставь таймер на пять минут и будильник на семь",
     ["поставь таймер на пять минут", "поставь будильник на семь"]),
    ("отмени таймер и будильник", ["отмени таймер", "отмени будильник"]),
    ("удали все будильники и напоминания", ["удали все будильники", "удали все напоминания"]),
    ("отмени будильник на восемь и поставь на девять",
     ["отмени будильник на восемь", "поставь будильник на девять"]),
    ("отмени таймер и поставь его на десять минут",
     ["отмени таймер", "поставь таймер на десять минут"]),
    ("включи гирлянду и ночник", ["включи гирлянду", "включи ночник"]),
    # For a while.
    ("включи ночник на полчаса", ["включи ночник", "выключи ночник через тридцать минут"]),
    ("открой окно на пять минут", ["открой окно", "закрой окно через пять минут"]),
    ("включи обогреватель на двадцать градусов на час",
     ["включи обогреватель на двадцать градусов", "выключи обогреватель через час"]),
    ("включи кондиционер в зале на охлаждение на полчаса",
     ["включи кондиционер в зале на охлаждение",
      "выключи кондиционер в зале через тридцать минут"]),
    ("включи кондиционер на тихий режим на час",
     ["включи кондиционер на тихий режим", "выключи кондиционер через час"]),
    ("включи свет на кухне на максимум на час",
     ["включи свет на кухне на максимум", "выключи свет на кухне через час"]),
    # These are one.
    *((one, []) for one in (
        "поставь таймер на час и пятнадцать минут", "включи песню лёд и пламя", "включи свет",
        "добавь в список покупок хлеб и молоко", "напомни купить хлеб и молоко",
        "включи обогреватель на двадцать пять градусов", "включи музыку на час",
        "включи таймер на пять минут", "выключи свет и телевизор через час",
        "выключи свет и все", "выключи свет и спокойной ночи",
        "выключи пылесос и не включай больше", "включи колыбельную на полчаса",
        "запомни что паспорт и права лежат в сейфе", "запомни что надо открыть и закрыть окно",
        "включи пение птиц на час", "включи что нибудь для сна на полчаса",
        "включи сказку про волка и козу", "включи музыку и песни", "включи радио и маяк",
        "включи короля и шута", "включи машу и медведя", "включи войну и мир",
        "включи тихую и спокойную музыку"))])
def test_two_requests_in_one_phrase(said: str, two: list[str]) -> None:
    assert later.parts(said) == two


@pytest.mark.parametrize(("said", "then"), [
    ("разбуди меня в семь и включи свет", "включи свет завтра в семь утра"),
    ("поставь будильник на семь тридцать по будням и включи свет в спальне",
     "включи свет в спальне по будням в семь тридцать утра"),
    ("разбуди меня в семь и включи свет в восемь", "включи свет в восемь"),
    ("разбуди меня в семь и расскажи новости", "расскажи новости")])  # That is for now.
def test_what_is_to_be_switched_with_an_alarm_waits_for_it(said: str, then: str) -> None:
    assert later.parts(said, NOW) == [said.split(" и ")[0], then]


@pytest.fixture
def kept(tmp_path: Path) -> Callable[[], later.Later]:
    return lambda: later.Later(tmp_path / "later.json", lambda words: True, lambda: False,
                               lambda *_, **__: None, threading.Event(), NOW.timestamp)


@pytest.mark.parametrize(("said", "answer", "after"), [
    ("Выключи свет через пятнадцать минут.", "выключу свет через пятнадцать минут", 15),
    ("через час выключи осушитель", "выключу осушитель через час", 60),
    ("открой шторы завтра в восемь утра", "открою шторы завтра в восемь утра", 610),
    ("выключи свет в спальне в одиннадцать вечера",
     "выключу свет в спальне сегодня в одиннадцать вечера", 70),
    ("запусти пылесос по будням в десять", "запущу пылесос по будням в десять утра", 730),
    ("включи кондиционер на двадцать четыре градуса через час",
     "включу кондиционер на двадцать четыре градуса через час", 60),
    *((other, None, 0) for other in (
        "включи свет на кухне", "включи обогреватель на двадцать пять градусов",
        "включи поздравление с днем рождения",
        "выключи через час", "включи музыку через час", "поставь таймер на час",
        "напомни через час выключить свет"))])
def test_what_is_to_wait_and_until_when(
    kept: Any, said: str, answer: str | None, after: int,
) -> None:
    waiting = kept()
    assert waiting.said(said) == (answer and f"Хорошо, {answer}.")
    assert list(kept().due.values()) == [  # It outlives a restart.
        (NOW + timedelta(minutes=after)).timestamp()] * (answer is not None)
    assert bool(waiting.thing(said)) == (answer is not None)


def test_what_waits_is_listed_and_cancelled(kept: Any) -> None:
    waiting = kept()
    assert waiting.said("какие отложенные команды") == later.NONE
    for said in ("выключи свет в десять", "открой шторы завтра в восемь утра"):
        waiting.said(said)
    standing = ("Сегодня в десять вечера выключу свет; завтра в восемь утра открою шторы.")
    assert waiting.said("какие есть отложенные команды") == standing
    assert waiting.said("отмени отложенную команду") == f"{standing} Какую отменить?"
    assert waiting.said("отмени отложенную команду про шторы") == "Отложенная команда отменена."
    assert len(waiting.due) == 1
    waiting.said("закрой окно через час")
    assert waiting.said("отмени все отложенные команды") == "Отложенные команды отменены."
    assert not kept().due


def test_the_last_one_is_the_one_that_was_asked_for_last(kept: Any) -> None:
    waiting = kept()
    for said in ("выключи свет в десять", "выключи осушитель через час"):
        waiting.said(said)
    assert waiting.said("отмени последнюю отложенную команду") == "Отложенная команда отменена."
    assert waiting.standing() == "Сегодня в десять вечера выключу свет."


def test_what_cannot_be_done_now_is_tried_again_for_an_hour(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(later.reminders, "RETRY_S", 0.01)
    clock, closing, asked = [NOW.timestamp()], threading.Event(), []

    def away(words: str) -> bool:
        asked.append(words)
        clock[0] += 1200
        return False

    waiting = later.Later(tmp_path / "later.json", away, lambda: False, lambda *_, **__: None,
                          closing, lambda: clock[0])
    waiting.said("выключи свет через час")
    clock[0] += 3600
    clockwork = threading.Thread(target=waiting.run)
    clockwork.start()
    deadline = time.monotonic() + 10
    while waiting.due and time.monotonic() < deadline:
        time.sleep(0.01)
    closing.set()
    clockwork.join()
    assert asked == ["выключи свет"] * 3 and not waiting.due


def test_a_command_that_cannot_be_saved_is_not_promised(kept: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(later.alarms, "saved", lambda *_: False)
    waiting = kept()
    assert waiting.said("выключи свет через час") == "Не могу сохранить команду, она не отложена."
    assert not waiting.due


@pytest.mark.parametrize("phrase, second", [
    ("включи свет в спальне и детской", "включи свет в детской"),
    ("выключи свет в детской и кухне", "выключи свет на кухне"),
    ("выключи обогреватель в зале и спальне", "выключи обогреватель в спальне"),
])
def test_the_second_room_needs_no_preposition_of_its_own(phrase: str, second: str) -> None:
    assert later.parts(phrase) == [phrase.partition(" и ")[0], second]
