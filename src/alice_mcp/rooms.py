"""What is said in one room and meant for another, as stock Alice passes messages on: «передай в
спальню, что чай готов», «скажи всем, что я ушёл». She brings an answer back, too («спроси в
спальне, кто будет чай»), and what the station there is to do needs nobody to go there: «включи
радио рок в кабинете», «поставь будильник в спальне на семь» (docs/SMART_HOME.md)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple

from alice_mcp import router
from alice_mcp.encyclopedia import stem

WHAT, SURE, NIGHT = "Что передать?", "Сейчас ночь. Всё равно передать?", "Хорошо, не передаю."
DONE, ALONE = "Передала.", "Других станций у меня нет."
HELP = "на помощь"
# Not «нет, не передавай».
YES = re.compile(r"^(?!.*\b(?:нет|не|потом|позже|попозже|утром)\b).*"
                 r"\b(?:да|ага|угу|давай|конечно|передай|передавай|спроси|можно|срочно"
                 r"|(?:по)?звони)\b")
# What somebody asks who has not understood what was brought.
UNHEARD = re.compile(r"(?:(?:а|ой|ну|прости|извини) )*(?:а|что(?: что| там| такое)?|че|чего|как"
                     r"|кто(?: это)?|от кого|еще раз)(?: еще раз)?")
_POLITE = r"(?:(?:а|и|ну|вега|пожалуйста|там)\b\W*)*"
_ALL = (r"(?:всем|везде|всему дому|по всему дому|во все комнаты|во всех комнатах"
        r"|на (?:все|других|другие) (?:колонк|станци)\w+|на всех (?:колонк|станци)\w+)")
_FAMILY = (r"(?:жене|мужу|маме|папе|сыну|дочке|дочери|детям|реб[её]нку|бабушке|дедушке|брату|сестре"
           r"|сыновьям|дочкам|дочерям|внук(?:у|ам)|внучк(?:е|ам)|т[её]ще|тестю|свекрови|св[её]кру"
           r"|родителям|гостям|ребятам|малышу|няне|семье|любимой|любимому|своим|домашним|им|ей|ему)")
# Who is not at home, or not to be called by any message.
_NOBODY = (r"(?:меня|нас|себя|его|е[её]|их|алис\w+|вег\w+|яндекс\w*|гугл\w*|клод\w*|интернет\w*"
           r"|нейросет\w+|врач\w*|доктор\w*|полици\w+|скор\w+|пожарн\w+|мастер\w*|такси|помощь)\b")
_CALLS = re.compile(
    rf"\W*{_POLITE}(?:(?:по|со)?зови(?:те)?|созывай(?:те)?|соб(?:ери|ирай)(?:те)?"
    rf"(?=\W+(?:всех|детей|ребят|семью|домашних)\b))\b\W*{_POLITE}(?:(?:сюда|ко мне|к нам)\W+)?"
    rf"(?:(?P<help>{HELP})|(?P<whom>(?:(?:мо|наш)\w+ )?(?!{_NOBODY})\w{{3,}}"
    rf"(?: и (?:(?:мо|наш)\w+ )?(?!{_NOBODY})\w+(?:[уюая]|ей|ят))?))\b"
    r"(?:\W+(?:сюда|ко мне|к нам)\b)?(?:\W+(?:из|с) (?P<room>\w+)\b)?"
    r"(?P<to>\W+(?:\w+(?:[аяеиоуы]ть|ти|чь)(?:ся)?|на|к|ко|за|в|домой)\b.*?)?\W*", re.IGNORECASE)
_QUESTION = (r"(?:(?:где|когда|что|кто|ко(?:го|му)|ч(?:его|ему|ем)|куда|откуда|почему|зачем"
             r"|(?:во |на |до )?скольк\w+|как\w*|чь?[еёяи]й?|(?:не )?\w+ ли)\b)")
# «Спроси у Маши, где пульт», wherever somebody of that name is.
_ASKED = re.compile(
    rf"\W*{_POLITE}(?:(?:спроси|узнай|уточни)(?:те)?\b\W*{_POLITE}(?P<of>у\W+)|спроси\W+"
    r"(?=(?:(?:мо|наш)\w+ )?(?:\w+[уюая]|всех|детей|ребят|гостей|родителей)\b)(?!пожалуйста))"
    rf"(?P<whom>(?:(?:мо|наш)\w+ )?(?!{_NOBODY}|{_QUESTION})\w{{3,}})\b\W+"
    rf"(?P<words>{_QUESTION}.+?)\W*", re.IGNORECASE)
# What is asked about somebody, when it is said to them.
_YOU = {"он": "ты", "она": "ты", "ему": "тебе", "ей": "тебе", "него": "тебя", "нее": "тебя",
        "неё": "тебя", "нему": "тебе", "ней": "тебе", "ест": "ешь", "съест": "съешь",
        "даст": "дашь"}
_DOES = re.compile(r"(?!(?:(?:рас|при)?све|биле|сове|приве|омле|паке|каби|туале|интерн|буке|аппет"
                   r"|кред)\w*$)(\w{2,}[еёи])т(ся)?", re.IGNORECASE)
# «… и когда приедет» is still about him, «… и когда приедет мама» is not.
_WHEN_IS = re.compile(r"\bи (?:когда|во сколько|где|куда|почему|зачем) _(?: (?:домой|сегодня|завтра"
                      r"|во?|к|на|с))?$", re.IGNORECASE)
_SAID = re.compile(
    rf"\W*{_POLITE}(?:(?P<asks>спроси|узнай)|(?P<sends>передай|сообщи|объяви|отправь|пошли)"
    r"|скажи)(?:те)?\b\W*"
    rf"{_POLITE}(?P<message>сообщени[ея]\b\W*)?(?:(?:в|во|на) (?P<room>\w+)|(?P<all>{_ALL})"
    rf"|(?P<who>{_FAMILY}))\b(?:\W*\bпожалуйста\b)?"
    r"(?:\W*\b(?:о том\W+)?(?P<that>что|чтобы)\b)?\W*(?P<words>.*?)\W*", re.IGNORECASE)
# «… и на кухню, что ужин готов».
_ALSO = re.compile(r"(?P<joins>и )?(?:(?:в|во|на) |(?<=и ))(?P<room>\w+)\b\W*", re.IGNORECASE)
_THAT = re.compile(r"(?:пожалуйста\W+)?(?:о том\W+)?(что|чтобы)\b\W*", re.IGNORECASE)
_THERE = re.compile(r" ?\b(?:только )?(?:в|во|на) (\w+)\b")
# «Напомни в спальне через час …», but not «напомни через час проверить окно в спальне».
REMINDS = re.compile(r"(?:напомни(?:те)?|(?:\w+ ){1,3}напоминани\w+(?: есть| стоят)?)(?: мне| нам)?"
                     r" (?:в|во|на) (\w+)")
_EVERYWHERE = re.compile(
    r" ?\b(?:(?:сразу|одновременно) )?(?:везде|всюду|повсюду|по всему дому|во всем доме"
    r"|(?:по|во) всей квартире|во всех комнатах|на (?:всех|обеих|обоих) (?:колонк|станци)\w+)"
    r"(?: (?:сразу|одновременно))?\b")
_LIVING = stem("гостиная"), stem("зал")  # Few homes have both.
# What plays, as people speak of it when it is to go on in another room.
_IT = (r"(?:(?:(?:эт|мо|вс)\w+ )?(?:музык|песн|трек|радио|станци|альбом|плейлист|(?:аудио)?книг"
       r"|сказк|подкаст|звук|воспроизведени)\w*|это|ее|его|все)")
_PLACE = re.compile(
    r" ?\b(?:на колонк[уе] )?(?:(?P<here>сюда|здесь|тут|ко мне|у меня|обратно|назад"
    r"|(?:в|на) эт(?:у|ой) (?:комнат|колонк|станци)\w+)|(?P<way>в|во|на|из|с|со) (?P<room>\w+))\b")
_MOVES = re.compile(
    r"(?:я (?:пош|уш|ид|перейд)\w+ )?(?:перенес(?:и|ти)|перекинь|переведи|переключи|перемести"
    rf"|переставь|забери|(?:верни|отправь|передай)(?:те)?(?= {_IT}))(?:те)?(?P<it> {_IT})?"
    r"(?: туда)?")
_GOES_ON = re.compile(
    r"(?:(?:а|и|ну|давай|теперь) )*"
    rf"(?:продолж(?:и|ай|им|ить)(?:те)?(?: (?:играть|слушать|играй|читать))?(?: {_IT})?"
    rf"|(?:играй|слушать|читай) дальше(?: {_IT})?|(?:хочу )?дослуша(?:ть|ю|ем)(?: {_IT})?"
    rf"|пусть(?: (?:дальше|теперь|{_IT}))*(?: продолжает)? (?:игра(?:ет|ть)|звучит)(?: дальше)?)")
_SAME = re.compile(
    r"(?:включи|поставь|запусти|играй)(?:те)? (?:(?:то|ту|такую)(?: же)?(?: сам\w+)?"
    r"(?: (?:музык|песн|станци)\w+)?|эт(?:о|у|от)(?: же)?(?: сам\w+)?"
    r"(?: (?:музык|песн|трек|радио|станци|альбом|книг|сказк|подкаст)\w*)?)"
    r"(?: что(?: (?:играет|звучит|сейчас))*)?")
_NA = re.compile("кухн|балкон|веранд|двор|улиц|чердак|дач")


class Message(NamedTuple):
    """To these rooms, all others if there are none; `asks` whether somebody shall answer there."""

    rooms: list[str]
    words: str
    wish: bool = False  # «Чтобы шли ужинать».
    asks: bool = False
    whom: str = ""  # «Маши», if the question is for her alone.
    calls: bool = False  # «Всех ужинать».


class Move(NamedTuple):
    """What plays in the `source`, or wherever it does if that is None, goes on in the `target`."""

    source: str | None
    target: str
    sure: bool  # «Продолжи в спальне» may mean what was paused there.
    stays: bool  # It plays in both then.


def known(room: str, rooms: Iterable[str]) -> str | None:
    """Which of them that is, in whatever case."""
    asked, there = stem(room.lower().replace("ё", "е")), {stem(each): each for each in rooms}
    other = dict(zip(_LIVING, reversed(_LIVING), strict=True)).get(asked, "")
    return there.get(asked) or there.get(other)


def message(said: str, rooms: Iterable[str]) -> Message | str | None:
    """What is to be passed on, or why it cannot be. None if this is something else, like «скажи в
    спальне какая температура»."""
    if (found := _SAID.fullmatch(said)) is None:
        return _called(said, rooms) or _asked(said)
    named, sends = found["room"], found["sends"] or found["message"]
    that, words = found["that"], found["words"]
    there, left, joins = [named and known(named, rooms)], words, False
    while there[0] and not that and (more := _ALSO.match(left)):
        there, left, joins = [*there, known(more["room"], rooms)], left[more.end():], bool(
            more["joins"])
    then = _THAT.match(left)
    if joins and (all(there) or then):  # Else «в зале холодно» is the message.
        that, words = then[1] if then else None, left[then.end():] if then else left
    else:
        there = there[:1]
    if not (sends or found["asks"] or that or found["all"]) or re.match(
            r"кроме\b", words, re.IGNORECASE):  # Whom that leaves out nobody here knows.
        return None
    if named and not all(there):
        return nowhere(rooms) if (sends or named.lower().startswith((*router.ROOMS,))) and (
            that or found["message"]) else None
    if found["asks"] and not (named and words):
        return None
    if not (sends or words):
        return None
    return Message([room for room in dict.fromkeys(there) if room], words,
                   (that or "").lower() == "чтобы", bool(found["asks"]))


def _called(said: str, rooms: Iterable[str]) -> Message | None:
    if (found := _CALLS.fullmatch(said)) is None:
        return None
    there = known(found["room"], rooms) if found["room"] else None
    return Message([there] if there else [], f"{found['help'] or found['whom']}{found['to'] or ''}",
                   calls=True)


def _asked(said: str) -> Message | None:
    if (found := _ASKED.fullmatch(said)) is None:
        return None
    whom = found["whom"]
    if not found["of"]:  # «Сашу», «Олю».
        whom = re.sub(r"ю$", "и", re.sub(r"(?<=[гкхжшщч])у$", "и", whom))
        whom = re.sub(r"у$", "ы", whom)
    return Message([], you(found["words"]), asks=True, whom=whom)


def you(words: str) -> str:
    """«Когда он придёт» as it is said to him: «когда ты придёшь». The same if it is not about
    him, or if only he could tell: «его ключи»."""
    said = words.split()
    who = [at for at, word in enumerate(said) if word.lower() in _YOU]
    if not who or re.search(r"\b(?:его|е[её]|их)\b", words, re.IGNORECASE):
        return words
    return " ".join(
        _YOU.get(word.lower()) or (
            _DOES.sub(r"\1шь\2", word) if _DOES.fullmatch(word) and (min(
                abs(at - each) for each in who) < 3 or _WHEN_IS.search(
                    " ".join([*said[:at], "_", *said[at + 1:at + 2]]))) else word)
        for at, word in enumerate(said))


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


def moved(words: str, rooms: Iterable[str], here: str) -> Move | str | None:
    """«Перенеси музыку из зала в спальню», «продолжи здесь», «включи тут то же, что в зале»: from
    where to where, or why that cannot be."""
    places: dict[str, str | None] = {}
    left, what = words, re.search(r" что\b", words)
    for found in _PLACE.finditer(words):
        room = here if found["here"] else known(found["room"], rooms)
        if room is None and not _NA.match(found["room"]):
            continue
        end = "source" if found["way"] in {"из", "с", "со"} or (
            what and found.start() > what.start()) else "target"
        if end in places:
            return None
        places[end], left = room, left.replace(found[0], "", 1)
    left, too = re.subn(r" ?\b(?:и|тоже|также)\b", "", left.strip())
    moves, same = _MOVES.fullmatch(left), _SAME.fullmatch(left)
    if None in places.values():
        return nowhere(rooms) if moves and moves["it"] else None
    source, target = places.get("source"), places.get("target") or here
    if not places or source == target or not (moves or same or _GOES_ON.fullmatch(left) or (
            "target" in places and re.fullmatch(_IT, left))):
        return None
    return Move(source, target, bool(moves or same), bool(too or same))


def same(words: str) -> bool:
    """«Включи эту музыку», and «везде» was said, too."""
    return bool(_SAME.fullmatch(words) or _GOES_ON.fullmatch(words))


def passed(room: str, what: Message) -> str:
    """How that begins in the other room."""
    begin = whence(room)
    if what.calls:
        return f"{begin.capitalize()} зовут {what.words}."
    if what.whom:
        return f"Вопрос {begin} для {what.whom}: {what.words}?"
    if what.asks:
        return f"{begin.capitalize()} спрашивают: {what.words}?"
    return f"{begin.capitalize()} просят, чтобы {what.words}." if what.wish else (
        f"Сообщение {begin}: {what.words}.")


def answered(room: str, words: str) -> str:
    return f"{whence(room).capitalize()} ответили: {words}."


def silent(room: str, *others: str) -> str:
    return "Никто не ответил." if others else f"{within(room).capitalize()} никто не ответил."


def calm(rooms: Iterable[str], asks: bool) -> str:
    """Nobody else would hear it, and there «не беспокоить» was said."""
    there = _list(rooms)
    return (f"{there[0].upper()}{there[1:]} просили не беспокоить. "
            f"Всё равно {'спросить' if asks else 'передать'}?")


def done(said: bool, later: Iterable[str]) -> str:
    """Whether it was said anywhere, and where it waits."""
    if not (waits := [*later]):
        return DONE
    there = _list(waits)
    return (f"Передала. {there[0].upper()}{there[1:]} просили не беспокоить, там скажу позже."
            if said else "Хорошо, передам позже.")


def failed(rooms: Iterable[str]) -> str:
    return f"Не получилось передать {' и '.join(map(into, rooms))}."


def nowhere(rooms: Iterable[str]) -> str:
    return f"Там нет моей колонки. Я есть {_list(rooms)}."


def whence(room: str) -> str:
    """«Из спальни», «с кухни»."""
    return f"{'с' if _NA.match(room) else 'из'} {_of(room)}" if room else "из другой комнаты"


def _of(room: str) -> str:
    """«Спальни», «гостиной», «кабинета»."""
    for ending, other in (("жая", "жей"), ("ая", "ой"), ("я", "и"), ("ь", "и"), ("ка", "ки"),
                          ("а", "ы")):
        if room.endswith(ending):
            return room.removesuffix(ending) + other
    return room + "а"


def into(room: str) -> str:
    """«В спальню», «на кухню», «в кабинет»."""
    for ending, other in (("ая", "ую"), ("я", "ю"), ("а", "у")):
        if room.endswith(ending):
            room = room.removesuffix(ending) + other
            break
    return f"{'на' if _NA.match(room) else 'в'} {room}"


def within(room: str) -> str:
    """«В спальне», «на кухне», «в кабинете»."""
    for ending, other in (("жая", "жей"), ("ая", "ой"), ("я", "е"), ("ь", "и"), ("а", "е")):
        if room.endswith(ending):
            room = room.removesuffix(ending) + other
            break
    else:
        room += "е"
    return f"{'на' if _NA.match(room) else 'в'} {room}"


def _list(rooms: Iterable[str]) -> str:
    *most, last = map(within, rooms)
    return f"{', '.join(most)} и {last}" if most else last
