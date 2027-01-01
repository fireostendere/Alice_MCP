"""«А завтра?», «и в спальне», «нет, на десять», «и хлеб», «а когда он умер?»: what goes on.

Whoever has just asked for something says of the next thing only what is new. Here that becomes a
whole request again, so that nobody who carries one out has to remember the last one. Whatever may
be a request of its own stays that.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from alice_mcp import (
    encyclopedia,
    later,
    moments,
    places,
    router,
    station_commands,
    sums,
    today,
    wishes,
    wordings,
)

_ANYWHERE = rf"(?:во?|на) \w*(?:{'|'.join(router.ROOMS)})\w{{0,3}}|на улице|дома"
_PART = r"утром|днем|вечером|ночью|на (?:утро|день|вечер|ночь)"
_DAY = (rf"(?:на )?(?:сегодня|завтра|послезавтра)|сейчас|{_PART}|{moments._ON}"
        rf"(?:{'|'.join(moments.DAYS)})|на (?:следующей )?недел[юе]|(?:на|в) выходны[ех]"
        rf"|(?:на )?(?:{wishes._NTH}|новый год)")
_CITY = (rf"(?!(?:{_DAY}|во? (?:сколько|как\w+|котор\w+))(?!\w))во? [^ ]+"
         rf"(?: (?!(?:{_DAY}|на|во?|через)(?!\w))[^ ]+)?")
_AND = r"(?:(?:(?:а|и|ну)(?: (?:что|как))?|лучше|тогда|теперь|тоже|также|еще) )*"
_ALSO = r"(?: (?:тоже|также|пожалуйста|лучше))*"
_GOES_ON = re.compile(rf"(?P<no>(?:нет|ой|не (?:там|здесь|тут|в \w+)) )?{_AND}(?P<it>.+?){_ALSO}")
_PIECE = re.compile(rf"(?:(?P<day>{_DAY})|(?P<room>{_ANYWHERE})|(?P<city>{_CITY}))(?: |$)")
_BY_DAY = re.compile(rf"{wishes._WEATHER.pattern}|\b(?:солн|праздник|рассвет|закат|восход|заход"
                     r"|напоминани|день недели|число)")
_BY_CITY = re.compile(
    r"\b(?:погод|дожд|снег|вет[ер]|температур|градус|который час|времени|восход|закат)")
# There «дождь» or «завтра» is something else.
_TOLD = re.compile(r"(?:вруби|запусти|сыграй|спой|рас|про|по)?(?:скажи|читай)|напомин|запомн|запиши"
                   r"|добавь")
_BY_ROOM = re.compile(
    r"\b(?:температур|градус|влажн|жарк|холодн|прохладн|тепл|душн|сыр|сух|светл|темн|тускл|ярк"
    r"|включен|выключен|горит|работает|(?:по)?громче|(?:по)?тише|громкост)")

# «Нет, на десять», «а лучше рок», «не на пять, а на семь»: that is wanted instead of the last one.
_RATHER = re.compile(
    r"(?:(?:а|и|ну|да|давай) )*(?:(?:нет|ой|лучше|точнее|вернее|тогда|теперь|не (?:\w+ ){1,3}?а)"
    r"(?: (?:а|и|уже|давай))* )+(?P<it>.+?)(?: (?:пожалуйста|лучше))*")
# «И хлеб», «ещё один на семь»: that is wanted, too.
_MORE = re.compile(r"(?:(?:а|ну|да) )*(?:и|еще|также)"
                   r"(?: (?:и|еще|один|одну|одно|также|туда|туда же))* (?P<it>.+?)"
                   r"(?: (?:пожалуйста|тоже|также))*")
_UNDO = re.compile(
    r"(?:(?:а|ну|нет|ой) )*(?:отмен(?:и|а)|убери|не надо|не нужно|верни)"
    r"(?: (?:все|его|ее|их|это|пожалуйста))*(?: (?:обратно|назад|как было))?")
_BACK = re.compile(rf"(?:(?:а|и|ну|теперь|потом|все|пожалуйста) )*(?P<verb>{'|'.join(later.DO)})"
                   r"(?: (?:обратно|назад|его|ее|их|уже|пожалуйста))*")
# After a place near by: another one.
_NEXT = re.compile(r"(?:(?:а|и|ну|есть|какие|какая|какой|какое) )*еще"
                   r"(?: (?:есть|какие|какая|какой|какое|один|одна|одно|одну|рядом))*")
# «Ещё чуть-чуть» repeats what is done by steps, and «ещё раз» what comes out anew each time.
_AGAIN = re.compile(r"(?:(?:а|и|ну|давай|сделай) )*еще"
                    r"(?: (?:раз\w*|чуть|чуток|немного|немножко|пожалуйста))*")
_STEPS = re.compile(r"громче|тише|ярче|темнее|тусклее|теплее|холоднее|\b(?:приглуши|прибавь|убавь"
                    r"|перемотай|монетк|кубик|случайн)|^(?:дальше|назад|следующ|предыдущ)")
_LIGHTER = re.compile(rf"{_AND}(?:(?:сделай|чуть|немного) )*(?:по)?(?P<way>ярче|темнее|тусклее"
                      r"|теплее|холоднее)")
_LIGHT = re.compile(r"\b(?:свет|ламп|яркост|люстр)")
# What this station keeps for later, and how it is told that the last of that shall be otherwise.
_KEPT = [(re.compile(way), change, last) for way, change, last in (
    (r"(?:засеки|отсчитай|(?:.* )?таймер)\b", "измени", "последний таймер"),
    (r"(?:разбуди|(?:.* )?будильник)\b", "перенеси", "последний будильник"),
    (r"(?:напомни|напоминай|(?:.* )?напоминание)\b", "перенеси", "последнее напоминание"))]
_ASKED = re.compile(r"(?:как|скольк|когда|есть|что|покаж|отмен|удал|убер)")  # Nothing was set then.
_DROP = "отмени последнюю отложенную команду"
_LIST = re.compile(r"\b(?:спис\w+ |из )(?P<a>покупок|дел)\b|\bв (?P<b>покупки|дела)\b"
                   r"|^какие .*\b(?P<c>дела|покупки)$")
_PUTS = r"(?:добавь|запиши|внеси|занеси|допиши)"
# These are kept elsewhere, or are to be done and not to be written down: «убери квартиру».
_NO_THING = re.compile(rf"{_LIST.pattern}|\b(?:таймер|будильник|напоминани|спис|календар|встреч"
                       r"|событи|мероприяти|пункт|примечани|замет|звук|свет|ламп|квартир|комнат)")
# One word in the place of another: «курс евро», «а доллара».
_SWAPS = [(re.compile(rf"(?P<ask>{ask}){gone}(?P<rest>{rest})"),
           re.compile(rf"{_AND}(?:нет )?(?:сделай )?(?P<it>{it})(?: свет| цвет)?{_ALSO}"))
          for ask, gone, rest, it in (
    ("курс ", "(?!.* к ).+", "", wordings._CASH),
    ("новости ?", ".*", "", rf"(?:про |о |об )?(?:{'|'.join(wordings._TOPICS)})\w*"),
    ("включи ", wordings._COLOUR, " свет.*", wordings._COLOUR),
    ("(?:сколько|как далеко|какое расстояние) .*", "до .+", "", "до .+"),
    ("сколько (?:будет|стоит) .+ ", f"в {wordings._CASH}", "", f"в {wordings._CASH}"),
    (r"сколько (?!времени|будет)\w+ ", "во? .+", "", r"во? (?!скольк|как|котор|ч[те])\w+"),
    ("(?:во сколько|когда) (?:(?:сегодня|завтра|будет) )*", r"(?:закат|заход|восход|рассвет)\w*",
     ".*", "(?:закат|заход|восход|рассвет)"),
    (r"(?!напомни)\w+ (?:\w+ )*?", "(?:про|обо?) .+", "", r"(?:про|обо?) .+"),
    (r"(?:прочитай|почитай|расскажи|включи) (?:\w+ )?(?:стих\w*|стихотворени\w+|басн\w+|сказк\w+"
     r"|рассказ\w*) ", r"(?!про |обо? ).+", "", r"(?<=\bа )(?!про |обо? |еще ?)\w+(?: \w+)?"))]
_THINGS = re.compile(r"\b(?:свет|ламп|люстр|ночник|гирлянд|подсветк|кондиционер|обогреват|осушит"
                     r"|увлажн|вентил|пылесос|принтер|компьютер|штор|телевизор)")
_NUMBER = re.compile(
    r"(?:(?:а|и|ну|нет|ой|лучше|теперь|тогда|давай|сделай|поставь|точнее|пусть|будет) )*"
    rf"(?P<on>(?:на|от|через) )?(?P<it>{moments.COUNT})(?: (?:процент|градус)\w*)?")
_WAITS = re.compile(rf"\b(?:через|во?|к) (?:{moments.COUNT}|час|полчаса)\b")  # That is a time.
_SUM = [(re.compile(rf"(?:(?:а|и|ну|теперь|потом|еще) )*(?:{way})(?: (?:это|все|еще|на|к этому"
                    r"|от этого))* (?P<it>.+)"), sign) for way, sign in (
    ("плюс|прибавь|прибавить|добавь", "плюс"), ("минус|отними|отнять|вычти", "минус"),
    ("умножь|умножить|помножь", "умножить на"),
    ("раздели|разделить|подели|поделить", "разделить на"))]


# «А когда он умер», «а какое там население»: whom or which place that means.
_HE = re.compile(r"(?<!и )\b(?:(?P<at>у|об?|обо|про|на|из) )?(?:он|она|оно|они|н?его|н?ее|н?их"
                 r"|н?ему|н?ей|н?им|нем|(?P<there>там|туда))\b")
_ASKS = re.compile(r"(?:(?:в|от|на|из|за|с|по) )?(?:кто|ко[гм]\w*|что|че[гм]\w*|чем|как\w*|когда"
                   r"|где|куда|откуда|сколько|почему|зачем|чей|чья)\b|расскажи\b")
_DETAILS = re.compile(r"(?:(?:расскажи|еще|мне|по|а) )*(?:(?:по)?подробн\w+|расскажи еще"
                      r"|еще расскажи)(?: (?:расскажи|пожалуйста|про это|об этом))*")
# What the home is asked for with one word, and what is said to somebody else.
_THEIRS = re.compile(rf"(?:{encyclopedia.OWN.pattern})(?!\w)|(?:музык|радио|песн|врем|дат[аы]|свет"
                     r"|громк|курс|анекдот|сказк|загадк|стих|игр|температур|влажност|ветер|дожд"
                     r"|снег|дела|спис|ламп)\w*|(?:если|теперь|еще|ладно|хорошо|понятно|ясно|да"
                     r"|нет|по\w+(?:ее|ей|же|ше)|ближе|дальше|раньше|позже)\b")
_PEOPLE = {"автор", "композитор", "исполнитель", "режиссёр", "основатель", "владелец", "тренер",
           "король", "муж", "жена", "отец", "мать"} | set(today.OFFICES)
_PLACES = {"столица", "родина", "страна"}
_WHOLE = {"кто он": "кто такой", "кто она": "кто такая", "где он": "где находится",
          "где она": "где находится", "где оно": "где находится"}


@lru_cache(4)  # While somebody speaks this is asked again and again.
def known(before: str, said: str, told: str = "", book: Path | None = None,
          now: datetime | None = None) -> str:
    """What this means after that phrase, to which she has answered so; "" if it is one of its
    own. The book is the encyclopedia."""
    before, said = (" ".join(wishes._words(each)) for each in (before, said))
    now = now or datetime.now()
    if (two := later.parts(before, now)) and later.AND.search(before) and not (
            places.asked(before)):  # «Где аптека и когда она закроется» is one question.
        if _UNDO.fullmatch(said):
            undone = [known(each, said, now=now) for each in two]
            return " и ".join(undone) if all(undone) else ""
        if later.WAKES.match(two[0]):
            return ""  # «Разбуди меня в семь и включи свет», «нет, в восемь»: that is both.
        before = known(*two, book=book, now=now) or two[1]  # «Кто такой Пушкин и когда он умер».
    for rule in (_kept, _listed, _delayed, _undone, _stepped, _reckoned, _swapped, _placed, _other):
        if means := rule(before, said, now):
            return means
    with contextlib.suppress(sqlite3.Error):
        return _about(book, before, said, told, now) if book else ""
    return ""


def _named(thing: str, most: int = 5) -> bool:
    """Whether that is only the name of something: no order, no question, no «и всё»."""
    return len(thing.split()) <= most and not (
        re.match(rf"(?!что ?(?:нибудь|то)\b){later.START.pattern}", thing)
        or later.NOTHING.match(thing) or re.match(
            r"(?:во?|на|со?|ко?|за|до|от|я|мы|ты|вы|он|она|они|это|так|тут|там|уже|хочу|надо|если"
            r"|потому|поэтому|все|раз)\b", thing))


def _length(said: str, before: str) -> int:
    """How long that is, 0 if it says something else. «На десять»: of what the last one was."""
    if bare := re.fullmatch(rf"(?:(?:на|через) )?({moments.COUNT})", said):
        unit = re.search(r"\b(?:час|секунд)", before)
        said = f"{bare[1]} {unit[0] if unit else 'минут'}"
    length, rest = moments.duration(said) or (0, "")
    return length if rest.strip() in {"", "на"} else 0


def _kept(before: str, said: str, now: datetime) -> str:
    """After a timer, an alarm or a reminder that was set just now."""
    change, last = next((row[1:] for row in _KEPT if row[0].match(before)), ("", ""))
    if not last or _ASKED.match(before):
        return ""
    if _UNDO.fullmatch(said):
        return f"отмени {last}"
    rather, more = _RATHER.fullmatch(said), _MORE.fullmatch(said)
    if not (way := rather or more):
        return ""
    if change == "измени":
        if not (length := _length(way["it"], before)):
            return ""
        return (f"{f'{change} {last}' if rather else 'поставь таймер'} на "
                f"{moments.length(length)}")
    what, at, _ = moments.understood(way["it"], now)
    if at is None or what:
        return ""
    if rather:
        return f"{change} {last} {way['it']}"
    if "напомин" in last:
        return f"напомни {way['it']} {moments.understood(before.partition(' ')[2], now)[0]}"
    return f"{'разбуди меня' if before.startswith('разбуди') else 'поставь будильник'} {way['it']}"


def _listed(before: str, said: str, _now: datetime) -> str:
    """After something about a list: «и хлеб», «добавь туда сыр», «очисти его»."""
    if not (which := _LIST.search(before)):
        return ""
    name = "дел" if (which["a"] or which["b"] or which["c"]).startswith("дел") else "покупок"
    if re.fullmatch(rf"{_AND}очисти(?: (?:его|все|список))?", said):
        return f"очисти список {name}"
    if _NO_THING.search(said):
        return ""
    if put := re.match(rf"{_PUTS} ", before):
        thing = " ".join(_LIST.sub("", before[put.end():]).split()).removesuffix(" в")
        if _UNDO.fullmatch(said):
            return f"удали {thing} из списка {name}"
    if gone := re.fullmatch(rf"{_AND}(?:удали|убери|вычеркни|сотри)(?: оттуда| еще)* (.+)", said):
        return f"удали {gone[1]} из списка {name}" if _named(gone[1]) else ""
    more = re.fullmatch(rf"{_AND}{_PUTS}(?: (?:туда|еще|и|также))* (?P<it>.+)", said) or (
        put and _MORE.fullmatch(said))
    if not more or not _named(more["it"]) or station_commands.understood(said) or (
            moments.duration(more["it"])):
        return ""
    return f"добавь {more['it']} в список {name}"


def _delayed(before: str, said: str, now: datetime) -> str:
    """After what is to be switched later, or only for a while, which is also a thing for later."""
    two = later.parts(before, now)
    then, at, _ = later.Later.asked(two[1] if two else before, now)
    if at is None:
        return ""
    what, when = two[0] if two else then, before.split()
    for word in what.split():
        when.remove(word)
    back, new = _BACK.fullmatch(said), _RATHER.fullmatch(said)
    length = _length(new["it"], before) if new else 0
    if two and not _THINGS.search(then):  # Music ends by itself, that is no thing for later.
        return f"выключи музыку через {moments.length(length)}" if length else _undone(
            what, said, now)
    if _UNDO.fullmatch(said) or two and back and then.startswith(back["verb"]):
        return f"{_DROP} и {then}" if two else _DROP
    if back:  # «Выключи свет через час», «а теперь включи».
        return _undone(what, said, now)
    if new:
        if length and (two or when[0] == "через"):
            return f"{_DROP} и {then} через {moments.length(length)}"
        time, old = new["it"], " ".join(when)
        rest, other, _ = moments.understood(time, now)
        if other and not (rest or two):
            if moments.understood(time, now, alarm=True)[1] is None:  # Only the day is another.
                time = f"{time} {_without(_DAY, old)}"
            elif not re.search(rf"\b(?:{_DAY})(?!\w)|через|(?:утра|дня|вечера|ночи)$", time):
                day = re.search(rf"\b(?:{_DAY})(?!\w)", old)
                part = re.search(r"(?:утра|дня|вечера|ночи)$", old)
                time = " ".join([*(day and [day[0]] or []), time, *(part and [part[0]] or [])])
            return f"{_DROP} и {then} {time}"
    for rule in (_placed, _other):
        if means := rule(what, said, now):
            *wrong, wanted = means.split(" и ")
            return f"{f'{_DROP} и ' * bool(wrong and not two)}{wanted} {' '.join(when)}"
    return ""


def _undone(before: str, said: str, _now: datetime) -> str:
    """«Выключи обратно», «верни», «не надо» after something was switched."""
    verb, _, thing = before.partition(" ")
    back, undo = _BACK.fullmatch(said), later.DO.get(verb, ("", ""))[1]
    if not (thing and undo) or not (undo == back["verb"] if back else _UNDO.fullmatch(said)):
        return ""
    if back or _THINGS.search(thing):
        return f"{undo} {thing}"
    return "" if verb not in {"включи", "запусти"} or "верни" in said else "выключи музыку"


def _stepped(before: str, said: str, _now: datetime) -> str:
    if _NEXT.fullmatch(said) and places.asked(before):
        return f"{before}{places.MORE}"
    if _AGAIN.fullmatch(said):
        return before if _STEPS.search(before) else ""
    room = re.search(rf"\b(?:{_ANYWHERE})(?!\w)", before)
    if (lighter := _LIGHTER.fullmatch(said)) and room and _LIGHT.search(before):
        return f"сделай свет {lighter['way']} {room[0]}"  # Without a room it is known as it is.
    return ""


def _reckoned(before: str, said: str, now: datetime) -> str:
    """Another number in the last phrase, or what is done with the result."""
    for way, sign in _SUM:
        if then := way.fullmatch(said):
            result = re.fullmatch(r"(?:минус )?\d+", (sums.answer(before, now) or "").lower())
            whole = f"сколько будет {result[0]} {sign} {then['it']}" if result else ""
            return whole if whole and sums.answer(whole, now) else ""
    if not (new := _NUMBER.fullmatch(said)) or _WAITS.search(before):
        return ""
    old = re.search(rf"\b{new['on'] or ''}(?:{moments.COUNT})(?!\w)", before)
    if new["on"] == "на " and old is None:  # «Яркость 50 процентов», «а теперь на 30».
        old = re.search(rf"\b(?P<on>)(?:{moments.COUNT})(?!\w)", before)
    if old is None or not new["on"] and re.search(r"\b(?:в|к|до)$", before[:old.start()].strip()):
        return ""
    on = "" if "on" in old.groupdict() else new["on"] or ""
    return f"{before[:old.start()]}{on}{new['it']}{before[old.end():]}"


def _swapped(before: str, said: str, _now: datetime) -> str:
    for asked, other in _SWAPS:
        if (old := asked.fullmatch(before)) and (new := other.fullmatch(said)) and (
                not _THEIRS.match(new["it"]) or old["ask"].startswith("новости")):
            return wordings.known(f"{old['ask'].strip()} {new['it']}{old['rest']}")
    return ""


def _placed(before: str, said: str, _now: datetime) -> str:
    """Another day, room or town, or two of these."""
    more = _GOES_ON.fullmatch(said)
    assert more
    verb, _, thing = before.partition(" ")
    asks = not later.DO.get(verb) and not _TOLD.match(before)
    rest, found = more["it"], []
    while rest and (piece := _PIECE.match(rest)):
        found.append(piece)
        rest = rest[piece.end():]
    if rest or not found:
        return _weather(before, said) if asks else ""
    if found[0]["room"]:
        if len(found) > 1 or not (verb in later.DO or _BY_ROOM.search(before)):
            return ""
        there = f"{_without(_ANYWHERE, before)} {found[0]['room']}"
        return (f"{later.DO[verb][1]} {thing} и {there}" if more["no"] and verb in later.DO
                else there)
    means = before
    for piece in found:
        if not asks or piece["room"] or not (
                _BY_DAY if piece["day"] else _BY_CITY).search(before):
            return ""
        if piece["day"]:  # «Завтра вечером», «а утром»: of the same day.
            means = _without(_PART if re.fullmatch(_PART, piece["day"]) else rf"{_DAY}|сейчас",
                             means)
        else:
            means = _without(_CITY, means)
        means = f"{means} {piece['day'] or piece['city']}"
    return wordings.known(wishes._dated(means))


def _weather(before: str, said: str) -> str:
    """«Какая погода завтра», «а ветер»: of the same day."""
    asks = wishes.plain(re.sub(r"^(?:(?:а|и|ну) )+", "", said))
    days = " ".join(day[0] for day in re.finditer(rf"\b(?:{_DAY})(?!\w)", before))
    if not (days and re.match("(?:а|и|ну) ", said) and len(said.split()) < 7
            and wishes._WEATHER.search(before) and wishes._WEATHER.search(asks)) or (
            re.search(rf"\b(?:{_DAY})(?!\w)", asks)):
        return ""
    return f"{asks} {days}"


def _other(before: str, said: str, _now: datetime) -> str:
    """Another thing with the same verb, too or instead."""
    verb, _, thing = before.partition(" ")
    if verb in later.DO and (more := _MORE.fullmatch(said)) and _named(more["it"], 4) and (
            not moments.duration(more["it"])):
        return f"{verb} {more['it']}"
    if verb in {"включи", "поставь", "запусти"} and (
            new := _RATHER.fullmatch(said)) and _named(new["it"]) and not _LIGHTER.fullmatch(said):
        wanted = f"{verb} {new['it']}"
        return f"{later.DO[verb][1]} {thing} и {wanted}" if (
            verb in later.DO and _THINGS.search(thing)) else wanted
    return ""


def _without(what: str, said: str) -> str:
    return " ".join(re.sub(rf"\b(?:{what})(?!\w)", " ", said).split())


def _about(book: Path, before: str, said: str, told: str, now: datetime) -> str:
    """After a question about the world: with the name that this leaves out, or with another."""
    if (asked := encyclopedia.asked(before)) is None or not asked[2]:
        return ""
    head, fact, name = asked
    words = re.sub(r"^(?:(?:а|и|ну) )+", "", said)
    if _DETAILS.fullmatch(words) or not fact and _AGAIN.fullmatch(said):
        # Whoever has heard the whole article wants more than that.
        return f"расскажи подробн{'ее' if encyclopedia.STORY.match(before) else 'о'} про {name}"
    if (he := _HE.search(words)) and _ASKS.match(words) and len(words.split()) < 7:
        # «Как там погода» means the weather here, but «а какая там погода» after a place that one.
        hub = he["there"] and re.search(rf"{wishes._WEATHER.pattern}|\b(?:улиц|врем)", words)
        if hub and (words == said or not (
                fact in _PLACES | {"население", "площадь"} or " наход" in head)):
            return ""
        if fact in (_PLACES if he["there"] else _PEOPLE):  # She has just said who that is.
            told = told.rpartition(" — ")[2].strip(" .")
            name = told if told[:1].isupper() and "," not in told and len(told.split()) < 6 else ""
        at = he["at"] or ("во" if re.match("[вф][^аеиоуыэюя]", name) else "в") * bool(he["there"])
        rest = f"{words[:he.start()]} {words[he.end():]}".strip()
        if " " not in rest:  # «А когда он» is not over yet.
            rest = _WHOLE.get(words, "")
        rest = " ".join(f"{rest} {at} {name}".lower().split()) if name and rest else ""
        return wishes.plain(rest) if hub else rest
    when = re.match(rf"(?:{encyclopedia._WHEN}|где|от чего|отчего|почему) ", head)
    if when and fact and re.fullmatch("где|когда|кто|кем|как|почему|зачем|от чего", words):
        return f"{words} {head[when.end():]}{name}"
    for whole in (words, f"{when[0]}{words}" if when else ""):  # «А площадь», «а когда умер»,
        other = encyclopedia.asked(f"{whole} ")  # «а умер».
        if other and not other[2] and (other[1] or whole.startswith("где")):
            return f"{whole} {name}"
    if words == said or _THEIRS.match(words) or re.match(_ANYWHERE, words) or not _named(
            re.sub("^(?:во?|на|у) ", "", words), 4):
        return ""
    # «Сколько весит слон», «а бегемот»: if that is not known here, whoever is asked gets it whole.
    return f"{head}{words}" if fact or encyclopedia.answer(book, f"{head}{words}", now) else ""
