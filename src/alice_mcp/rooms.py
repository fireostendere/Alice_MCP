"""What is said in one room and meant for another, as stock Alice passes messages on: «передай в
спальню, что чай готов», «скажи всем, что я ушёл». She brings an answer back, too («спроси в
спальне, кто будет чай»), and what the station there is to do needs nobody to go there: «включи
радио рок в кабинете», «поставь будильник в спальне на семь» (docs/SMART_HOME.md)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple

from alice_mcp.encyclopedia import stem

WHAT, SURE, NIGHT = "Что передать?", "Сейчас ночь. Всё равно передать?", "Хорошо, не передаю."
DONE, ALONE = "Передала.", "Других станций у меня нет."
YES = re.compile(r"\b(?:да|ага|угу|давай|конечно|передай|передавай|можно)\b")
_POLITE = r"(?:(?:а|и|ну|вега|пожалуйста|там)\b\W*)*"
_ALL = (r"(?:всем|везде|всему дому|по всему дому|во все комнаты|во всех комнатах"
        r"|на (?:все|других|другие) (?:колонк|станци)\w+|на всех (?:колонк|станци)\w+)")
_FAMILY = (r"(?:жене|мужу|маме|папе|сыну|дочке|дочери|детям|реб[её]нку|бабушке|дедушке|брату|сестре"
           r"|любимой|любимому|своим|домашним|им|ей|ему)")
_SAID = re.compile(
    rf"\W*{_POLITE}(?:(?P<asks>спроси|узнай)|(?P<sends>передай|сообщи|объяви|отправь|пошли)"
    r"|скажи)(?:те)?\b\W*"
    rf"{_POLITE}(?P<message>сообщени[ея]\b\W*)?(?:(?:в|во|на) (?P<room>\w+)|(?P<all>{_ALL})"
    rf"|(?P<who>{_FAMILY}))\b(?:\W*\b(?:о том\W+)?(?P<that>что|чтобы)\b)?\W*(?P<words>.*?)\W*",
    re.IGNORECASE)
_THERE = re.compile(r" ?\b(?:только )?(?:в|во|на) (\w+)\b")
_EVERYWHERE = re.compile(
    r" ?\b(?:(?:сразу|одновременно) )?(?:везде|всюду|повсюду|по всему дому|во всем доме"
    r"|(?:по|во) всей квартире|во всех комнатах|на (?:всех|обеих|обоих) (?:колонк|станци)\w+)"
    r"(?: (?:сразу|одновременно))?\b")
_LIVING = stem("гостиная"), stem("зал")  # Few homes have both.
_NA = re.compile("кухн|балкон|веранд|двор|улиц|чердак|дач")


class Message(NamedTuple):
    """To these rooms, all others if there are none; `asks` whether somebody shall answer there."""

    rooms: list[str]
    words: str
    wish: bool = False  # «Чтобы шли ужинать».
    asks: bool = False


def known(room: str, rooms: Iterable[str]) -> str | None:
    """Which of them that is, in whatever case."""
    asked, there = stem(room.lower().replace("ё", "е")), {stem(each): each for each in rooms}
    other = dict(zip(_LIVING, reversed(_LIVING), strict=True)).get(asked, "")
    return there.get(asked) or there.get(other)


def message(said: str, rooms: Iterable[str]) -> Message | str | None:
    """What is to be passed on, or why it cannot be. None if this is something else, like «скажи в
    спальне какая температура»."""
    if (found := _SAID.fullmatch(said)) is None:
        return None
    named, sends = found["room"], found["sends"] or found["message"]
    if not (sends or found["asks"] or found["that"] or found["all"]):
        return None
    room = named and known(named, rooms)
    if named and not room:
        return (f"Там нет моей колонки. Я есть {_list(rooms)}."
                if sends and (found["that"] or found["message"]) else None)
    if found["asks"] and not (room and found["words"]):
        return None
    if not (sends or found["words"]):
        return None
    return Message([room] if room else [], found["words"],
                   (found["that"] or "").lower() == "чтобы", bool(found["asks"]))


def elsewhere(words: str, rooms: Iterable[str]) -> tuple[str, str] | None:
    """The other room that these name, and what is left of them without it."""
    for found in _THERE.finditer(words):
        if room := known(found[1], rooms):
            return room, " ".join(f"{words[:found.start()]} {words[found.end():]}".split())
    return None


def everywhere(words: str) -> str | None:
    """What is left without «везде», None if that is not there, or is all."""
    left, there = _EVERYWHERE.subn("", words)
    return left.strip() or None if there == 1 else None


def passed(room: str, what: Message) -> str:
    """How that begins in the other room."""
    begin = f"{'С' if _NA.match(room) else 'Из'} {_of(room)}" if room else "Из другой комнаты"
    if what.asks:
        return f"{begin} спрашивают: {what.words}?"
    return f"{begin} просят, чтобы {what.words}." if what.wish else (
        f"Сообщение {begin[0].lower()}{begin[1:]}: {what.words}.")


def answered(room: str, words: str) -> str:
    return f"{'С' if _NA.match(room) else 'Из'} {_of(room)} ответили: {words}."


def silent(room: str) -> str:
    return f"{_in(room).capitalize()} никто не ответил."


def failed(rooms: Iterable[str]) -> str:
    return f"Не получилось передать {' и '.join(map(_into, rooms))}."


def _of(room: str) -> str:
    """«Спальни», «гостиной», «кабинета»."""
    for ending, other in (("жая", "жей"), ("ая", "ой"), ("я", "и"), ("ь", "и"), ("ка", "ки"),
                          ("а", "ы")):
        if room.endswith(ending):
            return room.removesuffix(ending) + other
    return room + "а"


def _into(room: str) -> str:
    """«В спальню», «на кухню», «в кабинет»."""
    for ending, other in (("ая", "ую"), ("я", "ю"), ("а", "у")):
        if room.endswith(ending):
            room = room.removesuffix(ending) + other
            break
    return f"{'на' if _NA.match(room) else 'в'} {room}"


def _in(room: str) -> str:
    """«В спальне», «на кухне», «в кабинете»."""
    for ending, other in (("жая", "жей"), ("ая", "ой"), ("я", "е"), ("ь", "и"), ("а", "е")):
        if room.endswith(ending):
            room = room.removesuffix(ending) + other
            break
    else:
        room += "е"
    return f"{'на' if _NA.match(room) else 'в'} {room}"


def _list(rooms: Iterable[str]) -> str:
    *most, last = map(_in, rooms)
    return f"{', '.join(most)} и {last}" if most else last
