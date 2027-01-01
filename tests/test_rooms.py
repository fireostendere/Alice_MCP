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


def test_the_living_room_has_two_names() -> None:
    what = rooms.message("передай в гостиную что обед готов", HOME)
    assert isinstance(what, rooms.Message) and what.rooms == ["зал"]
    assert rooms.elsewhere("включи джаз в зале", ("кухня", "гостиная")) == (
        "гостиная", "включи джаз")
    # A home may have both.
    what = rooms.message("передай в зал что обед готов", ("гостиная", "зал"))
    assert isinstance(what, rooms.Message) and what.rooms == ["зал"]


def test_what_another_station_is_to_do_is_told_without_its_room() -> None:
    assert rooms.elsewhere("включи радио рок в кабинете", HOME) == ("кабинет", "включи радио рок")
    assert rooms.elsewhere("поставь будильник в спальне на семь", HOME) == (
        "спальня", "поставь будильник на семь")
    assert rooms.elsewhere("выключи музыку только в спальне", HOME) == (
        "спальня", "выключи музыку")
    assert rooms.elsewhere("включи радио на кухне", HOME) is None


def test_the_cases_of_a_room() -> None:
    assert [rooms.failed([room]) for room in ("гостиная", "кухня", "прихожая", "кабинет")] == [
        "Не получилось передать в гостиную.", "Не получилось передать на кухню.",
        "Не получилось передать в прихожую.", "Не получилось передать в кабинет."]
    assert [rooms.silent(room) for room in ("гостиная", "кухня", "прихожая", "кабинет")] == [
        "В гостиной никто не ответил.", "На кухне никто не ответил.",
        "В прихожей никто не ответил.", "В кабинете никто не ответил."]
    assert rooms.answered("кухня", "я буду") == "С кухни ответили: я буду."


@pytest.mark.parametrize("said, left", [
    ("включи радио везде", "включи радио"), ("включи джаз на всех колонках", "включи джаз"),
    ("музыку везде", "музыку"), ("везде включи музыку", "включи музыку"),
    ("выключи музыку везде", "выключи музыку"), ("сделай потише везде", "сделай потише"),
    ("стоп везде", "стоп"), ("включи по всему дому радио маяк", "включи радио маяк"),
    ("включи радио маяк во всех комнатах", "включи радио маяк"),
    ("включи джаз сразу на всех станциях", "включи джаз"),
    ("включи радио на обеих колонках одновременно", "включи радио"),
    ("включи везде джаз на полчаса", "включи джаз на полчаса"),
    ("тише во всей квартире", "тише"), ("включи радио", None), ("включи радио в спальне", None),
    ("на всех парах", None), ("во всем мире", None), ("везде", None),
    ("везде и всюду", None), ("на колонке", None)])
def test_what_all_stations_are_to_do_is_known_without_that_word(
    said: str, left: str | None,
) -> None:
    assert rooms.everywhere(said) == left
