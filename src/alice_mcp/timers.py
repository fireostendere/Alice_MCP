"""Timers as stock Alice has them: several at once, each with a number, a pause and maybe a name.

«Поставь таймер на пиццу на десять минут», «сколько осталось», «поставь первый таймер на паузу»,
«добавь к таймеру пять минут». They lie in the same file as the alarms of the station, whose clock
rings for both. An answer that ends with a question waits for a reply, which then ends the phrase.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from alice_mcp import moments

if TYPE_CHECKING:
    from alice_mcp.alarms import Kept

# Begins the key of a timer. Then come when it was set, how long it is, what was left of it when it
# was paused, or a dash, and its name.
TIMER = "timer "
LONGEST_S = 24 * 3600
MOST = 20
NONE = "Сейчас таймеров нет."
LONG = "Таймер можно поставить не больше чем на сутки."

ABOUT = re.compile(r"\bтаймер|^(?:засеки|засечь|отсчитай) "
                   r"|^заведи (?:мне |нам )?(?:на|для) (?!.*будильник)(?=.*(?:минут|секунд|полчас))"
                   r"|^сколько (?:(?:времени|минут|еще|там|же) )*осталось(?: времени| еще)*$")
# «Сколько ещё варить пасту», «паста скоро будет готова»: a timer, if one is for that. The rest of
# the phrase is what for.
WAITS = re.compile(r"\b(?:осталось|еще|скоро|там|готов\w*)\b")
_WAITS = re.compile(r"\b(?:а|ну|что|со?|сколько|когда|скоро|долго|как|там|еще|же|ли|уже|времени"
                    r"|осталось|буд[еу]т|готов\w*|вар\w+|печ\w+|жар\w+|ждать|до|для|наш\w*"
                    r"|мо[йяеи])\b")
# «Отмени пасту», if one of them is for that.
_NAMED = re.compile(r"(?:отмени|сбрось|удали|убери|останови) (?:для |на |про )?(\w+)")
KINDS = [(kind, re.compile(rf"\b(?:{pattern})")) for kind, pattern in (
    ("resume", r"продолж|возобнов|с паузы"),
    ("pause", r"пауз|приостанов|останов|притормоз|стоп\b"),
    ("more", r"увелич|продли|(?:добав|прибав|накин)\w+ .*таймеру"),
    ("less", r"уменьш|убав|сократ|отним|убери .*\b(?:от|из|с|у) (?:\w+ )?таймера"),
    ("change", r"(?:измен|помен|смен|перестав|перевед|перенес)\w*\b(?!.*\b(?:звук|мелоди|сигнал))"),
    ("cancel", r"отмен|отключ|выключ|удал|убер|убра|сним|сбрось|сбрас|сотр|отбой"
               r"|не (?:нуж|надо\b)"),
    ("ask", r"как(?:ой|ие)|сколько|когда|есть|стоит|стоят|покажи|проверь|перечисли|назови"
            r"|установлен|что с|осталось|состояние"))]
# With a length this sets one, and the rest is what for: «на десять минут выключить суп».
SETS = re.compile(r"(?:поставь|заведи|установи|запусти|засеки|включи|сделай)\b"
                  r"|таймер .*(?:отключ|выключ|удал|убра)\w*ть \w")
AT = re.compile(r"\bна (?=(?:\w+ ){1,3}(?:утра|вечера|ночи)\b)")  # But «на два дня» is a length.
HOW = re.compile(r"(?:а )?как (?:\w+ )?\w+(?:ть|ти)\b")  # «Как поставить таймер» sets none.
LEAVE = re.compile(r"\bне (?:(?:надо|нужно) )?(?:отмен|отключ|выключ|удал|убир|сбрас|сним"
                   r"|останавл|трог)")
# «Два таймера на пять и на десять минут». Of one timer only «на … и на …» makes several.
SEVERAL = re.compile(rf"\b(?:({moments.COUNT}) таймер(?:а|ов)|таймеры)\b")
PAUSED = {"pause": False, "resume": True}  # To which of them these can be done.
NUMBERS = [re.compile(rf"\b(?:{word}|номер {digit}\b)") for word, digit in (
    ("перв", "(?:1|один)"), ("втор", "(?:2|два)"), ("трет", "(?:3|три)"),
    ("четверт", "(?:4|четыре)"), (r"пят(?:ый|ого|ому|ом|ым)\b", "(?:5|пять)"))]
ORDER = "Первый", "Второй", "Третий", "Четвёртый", "Пятый"
# «Поставь пять минут».
BARE = re.compile(r"(?:поставь|отмерь|засекай)(?: (?:мне|нам|на|еще|пожалуйста))*")
# «Пятиминутный таймер».
SIZED = re.compile(rf"\b(?:({'|'.join(moments.OF)}|полутора|полу)? ?(минут|час|секунд)(?:н|ов)\w+)"
                   r"(?= (?:\w+ )?таймер)")
# What is said before the order, if it does not tell what for: «дорогая, поставь таймер».
LEAD = re.compile(r"^(?!(?:на|для|под|к|ко|про) )(?:\w+ )+?"
                  r"(?=(?:поставь|заведи|установи|запусти|засеки|засекай|включи|сделай|отмерь)\b)")
# «… и ещё один на пять», «… а потом на десять».
ANOTHER = re.compile(
    rf"(\b(?:минут|секунд|час|полчас)\w*|\bна (?:{moments.COUNT})),? (?:и |а )?(?:(?:потом|затем"
    r"|один|второй|другой|третий|таймер|еще(?= (?:на|один|таймер|второй|потом)\b)) )+(?:на )?"
    rf"(?=(?:{moments.COUNT}|час|пол|минут)\b)")
# What is told beside it: «… я в душ», «… и потом сама скажи».
ASIDE = re.compile(r" (?:я|мы|он|она|они|а то|потому что|чтобы? (?:я|мы|не)"
                   r"|если (?:можешь|не|можно)"
                   r"|пока|и (?:потом|сама|скажи|предупреди|не|ни))\b.*")
PLACE = re.compile(r"\bв (?=(?:спальн|кабинет|зал|гостин|детск|ванн|коридор|прихож|туалет))")
# All that is no part of a name.
PLAIN = re.compile(
    r"(?:таймер|постав|завед|включ|запус|установ|сдела|созда|добав|прибав|накин|засек|засеч|отсчит"
    r"|отмен|отключ|выключ|удал|убер|убра|убав|сним|сбро|сбра|сотр|пауз|приостан|останов"
    r"|притормоз|продолж|продли|возобнов|увелич|уменьш|сократ|отним|оста[лн]|провер|покаж|перечисл"
    r"|измен|помен|смен|перестав|перевед|перенес"
    r"|назов|назван|имен|называ|запущен|нов|перв|втор|трет|четверт|последн|пожалуйст|как)\w*"
    r"|пят(?:ый|ого|ому|ом|ым)|мне|нам|меня|мой|мои|моего|еще|один|давай|нужен|нужно|надо|под|с|по"
    r"|уже|готов[аоы]?|который|время|времени|сколько|когда|есть|стоит|стоят|скажи|что|чтобы?|все|всех|оба|обоих|до"
    r"|к|у|из|от|в|и|конца|там|же"
    r"|номер|состояние|стоп|отбой|не|больше|спасибо|это|хочу|ладно|хорошо|окей|давайте|так|ну|ка"
    r"|можно|бы|быстр\w+|срочно|скорее|просто|обычн\w+|звонок|сейчас|сразу|теперь")


@dataclass(frozen=True)
class Timer:
    key: str
    length: int  # As it was set,
    left: int  # and what is left of it now, in seconds.
    paused: bool
    name: str  # As it was said: «на пиццу».


def standing(kept: Kept) -> list[Timer]:
    """In the order in which they were set."""
    found = []
    for key, due in sorted(kept.due.items()):
        if key.startswith(TIMER):
            _, _, length, paused, name = key.split(" ", 4)
            left = int(paused) if paused != "-" else max(0, math.ceil(due - kept.now()))
            found.append(Timer(key, int(length), left, paused != "-", name))
    return found


def said(kept: Kept, phrase: str) -> str | None:
    """The answer to a phrase, None if it is not about timers."""
    stand = standing(kept)
    now = datetime.fromtimestamp(kept.now())
    phrase = SIZED.sub(lambda told: (
        f"на {moments.OF.get(told[1], told[1] or '')} {told[2]}".replace("полу час", "полчаса")
        .replace("полу ", "пол").replace("полутора", "полтора")), phrase)
    if not SEVERAL.search(phrase):
        phrase = moments.least(ANOTHER.sub(r"\1 и на ", phrase))
    length, rest = (moments.until(AT.sub("до ", phrase), now) or moments.until(phrase, now)
                    or moments.duration(phrase) or (0, phrase))
    longer = stand and length and re.fullmatch(
        "(?:еще )?(?:добавь|прибавь|накинь)(?: еще)?", rest)
    bare = BARE.fullmatch(rest) and re.search(r"минут|секунд|полчаса", phrase)
    if HOW.match(phrase):
        return None
    if (off := _NAMED.fullmatch(phrase)) and moments.stems(off[1]) and (
            meant := _called([timer for timer in stand if timer.name], off[1])):
        kept.change({timer.key for timer in meant})
        return "Таймеры отменены." if len(meant) > 1 else f"{_title(stand, meant[0])} отменён."
    if not (longer or bare or ABOUT.search(phrase)):
        name = _WAITS.sub("", phrase) if WAITS.search(phrase) else ""
        meant = _called(stand, name) if moments.stems(name) else []
        return _all(stand, meant) if meant else None
    if LEAVE.search(phrase):
        return _all(stand) if stand else NONE
    kind = "more" if longer else next(
        (kind for kind, pattern in KINDS if pattern.search(phrase)), "set")
    if kind == "cancel" and length and SETS.match(phrase):
        kind = "set"
    if kind == "set":
        phrase, rest = LEAD.sub("", phrase), LEAD.sub("", rest)
        return _set(kept, len(stand), _several(phrase) or [_one(length, rest)])
    if not stand:
        return NONE
    chosen = _chosen(stand, rest, 0 if kind in {"more", "less", "change"} else length,
                     kept.latest(TIMER))
    if not chosen:
        return f"Такого таймера нет. {_all(stand)}"
    if kind == "ask":
        return _all(stand, chosen)
    if kind in {"more", "less", "change"} and not length:
        return "На сколько?"
    if kind in PAUSED:
        chosen = [timer for timer in chosen if timer.paused is PAUSED[kind]]
        if not chosen:
            return "Таймер уже на паузе." if kind == "pause" else "Таймер и так идёт."
    if len(chosen) > 1 and not re.search(
            rf"\b(?:все|всех|оба|обоих|таймеры{'|последн.*' * (kind == 'cancel')})\b", phrase):
        return f"{_all(stand, chosen)} Какой из них?"
    if kind == "cancel":
        kept.change({timer.key for timer in chosen})
        return ("Таймеры отменены." if len(chosen) > 1
                else f"{_title(stand, chosen[0])} отменён.")
    changed = {}
    for timer in chosen:
        left = length if kind == "change" else (
            timer.left + {"more": length, "less": -length}.get(kind, 0))
        if left <= 0:
            return f"Столько не осталось. {_all(stand, [timer])}"
        if left > LONGEST_S:
            return LONG
        paused = kind == "pause" or timer.paused and kind != "resume"
        key = (f"{TIMER}{timer.key.split(' ')[1]} {length if kind == 'change' else timer.length} "
               f"{left if paused else '-'} {timer.name}")
        changed[key] = math.inf if paused else kept.now() + left
    kept.change({timer.key for timer in chosen}, changed)
    stand = standing(kept)
    chosen = [timer for timer in stand if timer.key in changed]
    if kind == "change" and len(chosen) == 1:
        title = _title(stand, chosen[0])
        return f"Теперь {title[0].lower()}{title[1:]} на {moments.length(length)}."
    return _all(stand, chosen) if len(chosen) > 1 else _state(stand, chosen[0])


def _set(kept: Kept, count: int, new: list[tuple[int, str]]) -> str:
    if not all(length for length, _ in new):
        return "На сколько поставить таймер?"
    if max(new)[0] > LONGEST_S:
        return LONG
    if count + len(new) > MOST:
        return "Таймеров уже слишком много."
    now = kept.now()
    kept.change(set(), {f"{TIMER}{now + at / 100:.2f} {length} - {name}": now + length
                        for at, (length, name) in enumerate(new)})
    told = moments._listed([f"{name}{' ' * bool(name)}на {moments.length(length)}"
                            for length, name in new])
    return f"Поставила таймер{'ы' * (len(new) > 1)} {told}."


def _one(length: int, rest: str) -> tuple[int, str]:
    if not length and (bare := re.search(
            rf"\b(?:(?:на|таймер) |(?<!номер )(?!од))({moments.COUNT})( с половиной)?"
            r"(?=$| (?:для|под|на)\b)", rest)):
        length = round(60 * (float(moments.NUMBERS.get(bare[1], bare[1])) + bool(bare[2]) / 2))
        rest = rest[:bare.start()] + rest[bare.end():]
    return length, _name(rest)


def _several(phrase: str) -> list[tuple[int, str]]:
    """The length and the name of each, if there are to be more than one."""
    many, number = SEVERAL.search(phrase), rf"\b(?:{moments.COUNT})(?!\w)"
    if many is None and " и на " not in phrase:
        return []
    found: list[tuple[float, str, str]] = []  # How long, in which unit if one was said, what for.
    name, behind = "", False  # Whether what for comes behind how long.
    parts = re.split(r"\b(и на|и|на)\b", SEVERAL.sub(" ", phrase, count=1))
    for before, part in zip(["", *parts[1::2]], parts[::2], strict=True):
        seconds, rest = moments.duration(part) or (0, part)
        words = _name(re.sub(number, " ", rest))
        first = not re.match(rf"\W*{number}", part)
        if words and first:
            name = "на " * before.endswith("на") + words
        if words and found and not (seconds or re.search(rf"{number}\W*$", rest)) and (
                behind or not any(what for *_, what in found)):
            behind, (length, unit, _) = True, found[-1]
            found[-1], name = (length, unit, name), ""
            continue
        mine = name if first or not words else words
        if seconds or not words or re.search(rf"{number}\W*$|^\W*{number} (?:для|под)\b", rest):
            found += [(float(moments.NUMBERS.get(each, each)), "", mine)
                      for each in re.findall(number, rest)]
        if seconds:
            said = re.search("час|мин|сек", part)
            found.append((seconds, said[0] if said else "час", mine))
        if seconds or re.search(number, rest):
            name = ""
    units = [unit for _, unit, _ in found]
    new = []
    for at, (length, unit, name) in enumerate(found):
        if not unit:  # «На пять и на десять минут», «на час и на два».
            unit = next(filter(None, [*units[at:], *reversed(units[:at])]), "мин")
            unit = "мин" if unit == "час" and length > 12 else unit
            length *= {"час": 3600, "мин": 60, "сек": 1}[unit]
        new.append((round(length), name))
    if len(new) == 1:  # «Два таймера на пять минут».
        count = many[1] if many else None
        return new * int(moments.NUMBERS.get(count, count)) if count else []
    return new


def _name(rest: str) -> str:
    rest = re.sub(r"\bномер \w+", "", ASIDE.sub("", rest))
    words = [word for word in PLACE.sub("в_", rest).split()
             if not PLAIN.fullmatch(word)]
    while words and words[-1] in {"на", "для"}:
        words.pop()
    return " ".join(words).replace("_", " ")


def _chosen(stand: list[Timer], rest: str, length: int, last: set[str]) -> list[Timer]:
    """Those that the words mean: by number, by the length they were set to or by name."""
    for at, number in enumerate(NUMBERS):
        if number.search(rest):
            return stand[at:at + 1]
    if re.search(r"\bпоследн", rest):
        return [timer for timer in stand if timer.key in last]
    return _called([timer for timer in stand if not length or timer.length == length], _name(rest))


def _called(stand: list[Timer], name: str) -> list[Timer]:
    keys = moments.those(name, {timer.key: timer.name for timer in stand})
    return [timer for timer in stand if timer.key in keys]


def _title(stand: list[Timer], timer: Timer) -> str:
    if timer.name:
        return f"Таймер {timer.name}"
    at = [each.key for each in stand].index(timer.key)
    return f"{ORDER[at]} таймер" if 1 < len(stand) and at < len(ORDER) else "Таймер"


def _state(stand: list[Timer], timer: Timer) -> str:
    title, left = _title(stand, timer), moments.remains(timer.left)
    if timer.paused:
        return f"{title} на паузе, {left}."
    return f"{left.capitalize()}." if title == "Таймер" else f"{title}: {left}."


def _all(stand: list[Timer], chosen: list[Timer] | None = None) -> str:
    """«Первый, на пиццу, на десять минут: осталось пять минут; второй…»"""
    if len(stand) == 1:
        return _state(stand, stand[0])
    lines = [f"{ORDER[at] if at < len(ORDER) else 'Ещё один'}, "
             f"{timer.name}{', ' * bool(timer.name)}на {moments.length(timer.length)}: "
             f"{'на паузе, ' * timer.paused}{moments.remains(timer.left)}"
             for at, timer in enumerate(stand) if chosen is None or timer in chosen]
    return f"{'; '.join([lines[0], *(line[0].lower() + line[1:] for line in lines[1:])])}."
