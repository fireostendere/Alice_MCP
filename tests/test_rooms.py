"""Words for another room, without a station."""

from __future__ import annotations

import pytest

from alice_mcp import rooms

HOME = ("кабинет", "зал", "спальня")


@pytest.mark.parametrize(("said", "to", "words"), [
    ("Передай в спальню, что чай готов.", ["спальня"], "Сообщение из кабинета: чай готов."),
    ("вега отправь сообщение в зал что пора обедать", ["зал"],
     "Сообщение из кабинета: пора обедать."),
    ("скажи в спальне что ужин готов", ["спальня"], "Сообщение из кабинета: ужин готов."),
    ("скажи всем что я ушёл", [], "Сообщение из кабинета: я ушёл."),
    ("передай жене чтобы шла ужинать", [], "Из кабинета просят, чтобы шла ужинать."),
    ("сообщи в спальню о том что приехал курьер", ["спальня"],
     "Сообщение из кабинета: приехал курьер."),
    ("спроси в спальне кто будет чай", ["спальня"], "Из кабинета спрашивают: кто будет чай?")])
def test_words_for_another_room(said: str, to: list[str], words: str) -> None:
    what = rooms.message(said, HOME)
    assert isinstance(what, rooms.Message)
    assert what.rooms == to and rooms.passed("кабинет", what) == words


@pytest.mark.parametrize("said", [
    "скажи в зале какая температура", "скажи какая температура в спальне", "передай привет",
    "скажи мне что такое любовь", "скажи честно что ты думаешь", "отправь пылесос в спальню",
    "скажи на английском что я устал", "скажи в спальне", "спроси в спальне", "включи свет"])
def test_no_message(said: str) -> None:
    assert rooms.message(said, HOME) is None


def test_what_is_missing_in_a_message_is_told_or_asked() -> None:
    assert rooms.message("передай на кухню что я еду", HOME) == (
        "Там нет моей колонки. Я есть в кабинете, в зале и в спальне.")
    assert rooms.message("отправь сообщение в спальню", HOME) == rooms.Message(["спальня"], "")


def test_what_another_station_is_to_do_is_told_without_its_room() -> None:
    assert rooms.elsewhere("включи радио рок в кабинете", HOME) == ("кабинет", "включи радио рок")
    assert rooms.elsewhere("поставь будильник в спальне на семь", HOME) == (
        "спальня", "поставь будильник на семь")
    assert rooms.elsewhere("включи радио на кухне", HOME) is None


def test_the_cases_of_a_room() -> None:
    assert [rooms.failed([room]) for room in ("гостиная", "кухня", "прихожая", "кабинет")] == [
        "Не получилось передать в гостиную.", "Не получилось передать на кухню.",
        "Не получилось передать в прихожую.", "Не получилось передать в кабинет."]
    assert [rooms.silent(room) for room in ("гостиная", "кухня", "прихожая", "кабинет")] == [
        "В гостиной никто не ответил.", "На кухне никто не ответил.",
        "В прихожей никто не ответил.", "В кабинете никто не ответил."]
    assert rooms.answered("кухня", "я буду") == "С кухни ответили: я буду."
