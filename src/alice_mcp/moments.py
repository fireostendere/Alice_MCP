"""Moments and durations as people say them in Russian, and as she says them back.

«Завтра в девять утра», «по будням в восемь», «через полчаса», «на час двадцать»: the words about
the time may stand anywhere in a phrase, and what is left of it is told, too. Alarms, timers and
reminders use this; nothing here knows what a moment is for.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from functools import lru_cache
from os.path import commonprefix
from typing import NamedTuple

from alice_mcp import realtime_voice as rv

HOURS = ("двенадцать", "час", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять",
         "десять", "одиннадцать")
HALF = ("первого", "второго", "третьего", "четвертого", "пятого", "шестого", "седьмого",
        "восьмого", "девятого", "десятого", "одиннадцатого", "двенадцатого")
BEFORE = {"пяти": 5, "десяти": 10, "четверти": 15, "пятнадцати": 15, "двадцати": 20}
NAMES = {number: word for word, number in (rv.UNITS | rv.TEENS | rv.TENS).items()}

DAYS = ("понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье")
ON = ("понедельникам", "вторникам", "средам", "четвергам", "пятницам", "субботам", "воскресеньям")
WEEKDAYS, WEEKEND = "01234", "56"
# Behind «кроме».
SPARED = {"понедельника": "0", "вторника": "1", "среды": "2", "четверга": "3", "пятницы": "4",
          "субботы": "5", "воскресенья": "6", "выходных": WEEKEND, "будней": WEEKDAYS,
          "будних": WEEKDAYS, **{name: str(day) for day, name in enumerate(ON)}}
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
          "октября", "ноября", "декабря")
_NTH = (*HALF, "тринадцатого", "четырнадцатого", "пятнадцатого", "шестнадцатого",
        "семнадцатого", "восемнадцатого", "девятнадцатого", "двадцатого",
        *(f"двадцать {word}" for word in HALF[:9]), "тридцатого", "тридцать первого")
NTH = {form: number for number, word in enumerate(_NTH, 1)
       for form in (word, re.sub("ого$", "ое", word).replace("третьего", "третье"))}
_UNITS = rv.UNITS | {"одну": 1}
NUMBERS = _UNITS | rv.TEENS | rv.TENS | {"пару": 2, "полтора": 1.5, "полторы": 1.5} | {
    f"{ten} {word}": tens + unit for ten, tens in rv.TENS.items()
    for word, unit in _UNITS.items() if unit}
NUMBERS |= {"сто": 100} | {f"сто {word}": 100 + number for word, number in NUMBERS.items()
                           if number >= 1 and word not in {"пару", "полтора", "полторы"}}
# As after «с», «до» and «кроме»: «семи», «двух», «часа».
OF = {re.sub("ь$", "и", word): word for word in NAMES.values() if word.endswith("ь")} | {
    "часа": "час", "часу": "час", "одной": "одну", "двух": "два", "трех": "три",
    "четырех": "четыре", "восьми": "восемь", "сорока": "сорок", "пятидесяти": "пятьдесят",
    "ноля": "ноль", "полуночи": "двенадцать ночи", "полудня": "двенадцать дня"}
_OF = {word: form for form, word in OF.items() if word != "ноль"} | {"две": "двух"}
_NO_GREETING = r"(?<!\bс )(?<!добрым )"  # «Поздравить с днём рождения» is at no time.
PARTS = {"утром": "утра", "днем": "дня", "вечером": "вечера", "ночью": "ночи"}
# When a part of the day is over, and «сегодня вечером» comes too late.
OVER = {"утра": 12, "дня": 17, "вечера": 23}
# Parts of the day with an hour of their own.
MEALS = {"рано утром": "семь утра", "утром пораньше": "семь утра", "с утра пораньше": "семь утра",
         "под утро": "шесть утра", "к обеду": "двенадцать дня", "к вечеру": "семь вечера",
         "под вечер": "семь вечера", "в конце рабочего дня": "шесть вечера",
         "в конце дня": "семь вечера",
         "перед школой": "семь утра", "перед работой": "семь утра", "в обед": "час дня",
         "в обеденный перерыв": "час дня", "после обеда": "два часа дня",
         "после школы": "два часа дня", "после работы": "семь вечера",
         "поздно вечером": "десять вечера",
         "вечером попозже": "десять вечера", "попозже вечером": "десять вечера",
         "перед сном": "десять вечера"}
# When only a part of the day is said, or only the day.
HOUR = {"утра": 9, "дня": 13, "вечера": 19, "ночи": 23, "": 9}
TILL = {"утра": "девять утра", "обеда": "час дня", "вечера": "семь вечера",
        "ночи": "одиннадцать вечера"}  # «До утра».
_MEAL, _PART_OF = (re.compile(rf"\b(?:{'|'.join(words)})\b") for words in (MEALS, PARTS))
LEAST_M, REST_M = 5, 180  # Minutes: nothing comes more often, and less often also at night.
_ONCE = r"(?<!еще )(?<!еще один )(?:один )?раз в"
_AS_ONE = {"1d": "day", "7d": "week", "1M": "month", "12M": "year"}
FILLERS = (r"(?:(?:мне|нам|всем|пожалуйста|что(?! (?:нибудь|либо|то)\b)|о том что|про то что"
           r"|(?:чтобы|чтоб)(?! (?:\w+ ){0,2}\w+л(?:[аио]|ся|ась|ись|ось)?\b)"
           r"|нужно|надо) )*")


def clock(words: list[str]) -> tuple[int, int] | None:
    """The hour and minute in «семь тридцать утра», «половине восьмого», «без пяти восемь».

    Without a part of the day it is what a clock shows: «семь» is in the morning. The answer
    says what was understood.
    """
    part = words[-1] if words and words[-1] in {"утра", "дня", "вечера", "ночи"} else ""
    words = words[:-1] if part else words
    early = 0
    if len(words) > 2 and words[0] == "без" and words[1] in BEFORE:
        early, words = BEFORE[words[1]], words[2:]
    words = ["один" if word == "одну" or word == "час" and not at else word
             for at, word in enumerate(words)]
    if not {"час", "часа", "часов"}.isdisjoint(words):  # Otherwise «пять минут» stays a duration.
        words = [word for word in words if not re.fullmatch("час(а|ов)?|минут[аы]?", word)]
    half = re.fullmatch(r"(?:половин[ауеы]|пол) ?(\w+)", " ".join(words))
    if half and half[1] in HALF:
        words = [*_spell(HALF.index(half[1]) or 12).split(), "тридцать"]
    for size in (2, 1):  # «Двадцать два» is one hour, «двадцать тридцать» is not.
        rest = words[size:]
        if len(rest) > 1 and rest[0] == "ноль":
            rest = rest[1:]
        hour, minute = rv._number(words[:size]), rv._number(rest) if rest else 0
        if hour is None or minute is None or hour > 23 or minute > 59:
            continue
        if part in {"дня", "вечера"} and hour < 12 or part == "ночи" and 8 < hour < 12:
            hour += 12
        elif part in {"вечера", "ночи"} and hour == 12:
            hour = 0
        elif early and hour == 1 and not part:  # «Без четверти час», as «в двенадцать»: by day.
            hour = 13
        return divmod((hour * 60 + minute - early) % 1440, 60)
    return None


def _spell(number: int) -> str:
    return NAMES.get(number) or (f"{NAMES[number // 10 * 10]} {NAMES[number % 10]}"
                                 if number < 100 else str(number))


def hours(at: datetime) -> str:
    """«семь тридцать утра»: in words, whatever the voice makes of digits."""
    return " ".join([
        HOURS[at.hour % 12],
        *(["ноль"] if 0 < at.minute < 10 else []),
        *([re.sub("одна$", "одну", _spell(at.minute))] if at.minute else []),
        "ночи" if at.hour < 4 else "утра" if at.hour < 12 else "дня" if at.hour < 17 else "вечера"])


def of(at: datetime) -> str:
    """The same after «с» and «до»: «семи тридцати утра»."""
    return " ".join(_OF.get(word, word) for word in hours(at).split())


def _any(words: Iterable[str]) -> str:
    return "|".join(sorted(words, key=len, reverse=True))


def _clock(words: list[str]) -> tuple[int, int, bool] | None:
    """Where «в девять тридцать утра» stands, and whether it says more than a bare number. Of
    several the one at an edge: «зайти в два банка завтра в девять»."""
    found = []
    for start, word in enumerate(words):
        if (word in _AT or words[start - 1:start] != ["на"]) and (end := _until(words, start)):
            size = end - start - (word in _AT)
            found.append((word == "на", size < 2, min(start, len(words) - end), start, end))
    if not found:
        return None
    _, bare, _, start, end = min(found)
    return start, end, not bare


_AT = {"в", "во", "к", "на"}


def _until(words: list[str], start: int) -> int:
    """Where the time of a clock ends that begins with this word, 0 if none does."""
    if words[start + 2:start + 3] in (["раз"], ["раза"]):  # «В два раза больше».
        return 0
    first = start + (words[start] in _AT)
    if first == start and words[start] != "без" and not words[start].startswith("пол"):
        return 0
    for end in range(min(len(words), first + 7), first, -1):
        span = words[first:end]
        lone = (len(span) > 1 and span[0] != "без" and span[-2] not in {*rv.TENS, "ноль"}
                and (span[-1] in rv.UNITS or re.fullmatch(r"\d", span[-1]) is not None))
        if clock(span) is not None and not lone:  # «в девять два раза отжаться»
            return end
    return 0


def _pieces(words: list[str]) -> list[tuple[str, int, int]]:
    """What names a day or a time, and where."""
    pieces, at = [], 0
    while at < len(words):
        kind, end = "clock", _until(words, at)
        for each, pattern in _PIECES:
            if match := pattern.match(" ".join(words[at:])):
                kind, end = each, at + len(match[0].split())
        if end:
            pieces.append((kind, at, end))
        at = end or at + 1
    return pieces


def _that(words: list[str], pieces: list[tuple[str, int, int]]) -> int:
    """Where «что» begins what the reminder is about, behind a day or a time, else 0."""
    return words.index("что", pieces[0][2]) if pieces and "что" in words[pieces[0][2]:] else 0


def apart(phrase: str, *, alarm: bool = False, lone: bool = False) -> list[str]:
    """The phrase once for each of the times or days that it names in a row: «каждый день в восемь
    утра и в восемь вечера выпить таблетку», «по будням в семь, а по выходным в десять». For an
    alarm any numbers in a row are times: «на семь, семь тридцать и восемь»."""
    words = _straight(_ROW.sub(lambda row: re.sub(
        rf"(?<!\bв)(?<!\bво)(?<!\bна) (?:и )?(?=(?:{_any(DAYS)})(?!\w))", " и в ", row[0]),
        phrase)).split()
    for at in range(len(words) - 1, 0, -1):  # «В девять утра и девять вечера».
        if words[at] == "и" and any(words[end - 1] in HOUR and clock(words[at + 1:end])
                                    for end in range(at + 2, min(len(words), at + 6) + 1)):
            words.insert(at + 1, "в")
    at, bare = 0, alarm
    while at < len(words):
        if bare and _until(["в", *words[at:]], 0):
            words.insert(at, "в")
        end = _until(words, at)
        bare = alarm and (end > 0 or bare and words[at] == "и")
        at = end or at + 1
    pieces = _pieces(words)
    if about := _that(words, pieces):
        pieces = [each for each in pieces if each[2] <= about]
    for number in range(1, len(pieces)):
        (left, _, end), (right, begin, stop) = pieces[number - 1:number + 1]
        if words[end:begin] not in (["и"], ["а"]) and not (end == begin and (
                left == right == "clock" or {words[end - 1], words[stop - 1]} <= {*DAYS})):
            continue  # But «в восемь, в два и в девять», «во вторник, в среду и в пятницу».
        before, after = [pieces[number - 1]], [pieces[number]]
        for each in reversed(pieces[:number - 1]):
            if each[2] != before[0][1] or each[0] in {piece[0] for piece in before}:
                break
            before.insert(0, each)
        for each in pieces[number + 1:]:
            if each[1] != after[-1][2] or each[0] in {piece[0] for piece in after}:
                break
            after.append(each)
        ours, theirs = ({"day" if piece[0] == "day" else "time" for piece in row}
                        for row in (before, after))
        if ours.isdisjoint(theirs):
            continue
        rest = words[after[-1][2]:]
        # «Завтра и послезавтра в девять» is nine o'clock both times, and of «в семь и в восемь по
        # будням» both are on weekdays.
        late = after[0][0] != "day" and "day" not in ours and words[end:begin] != ["а"]
        shared = [word for kind, start, stop in after
                  if (late if kind == "day" else "time" not in ours) for word in words[start:stop]]
        first = [*words[:before[0][1]], *(
            word for kind, start, stop in before
            for word in (_same_half(words[start:stop], words, after) if kind == "clock"
                         else words[start:stop])), *shared, *rest]
        kept = [word for kind, start, stop in before
                if ("day" if kind == "day" else "time") not in theirs
                for word in words[start:stop]]
        second = [*words[:before[0][1]], *kept, *words[begin:after[-1][2]], *rest]
        # «В семь, в восемь и в девять»: nine comes with both, once is enough.
        one, *others = apart(" ".join(first), lone=lone or "time" in ours and {
            kind for kind, *_ in pieces[number:]} == {"clock"})
        daily = "" if "кажд" in phrase else "каждый день"
        return [*dict.fromkeys(re.sub(_MANY, daily, each) for each in (
            one, *([] if lone else apart(" ".join(second))), *others))]
    return [phrase]


def _same_half(hands: list[str], words: list[str],
               after: list[tuple[str, int, int]]) -> list[str]:
    """«В семь» before «и в восемь вечера» is in the evening, but not before «в семь вечера»."""
    then = next((words[start:stop] for kind, start, stop in after if kind == "clock"), [])
    this, that = (clock(each[each[:1] != [] and each[0] in _AT:]) for each in (hands, then))
    if this is None or that is None or hands[-1] in HOUR or then[-1] not in HOUR or not (
            0 < this[0] < 13):
        return hands
    for hour in (this[0] + 12, this[0]):
        if hour < 24 and (hour, this[1]) < that:
            return ["в", str(hour), f"{this[1]:02d}", *(
                ["утра"] if hour < 12 else ["дня"] if hour == 12 else [])]
    return hands


def understood(phrase: str, now: datetime, *, alarm: bool = False,
               ) -> tuple[str, datetime | None, str]:
    """What to say, when (None if no time was named) and how often: "", day, week, month, year,
    so many minutes, days or months («90m», «3d», «6M») or the days of the week as digits, Monday
    is 0. The hour of an alarm is the one that a clock shows, and it has no usual one."""
    if start := _SINCE.search(phrase):
        what, due, often = understood(
            f"{phrase[:start.start()]}{phrase[start.end():]}".strip(), now, alarm=alarm)
        if due and (often in {"day", "week"} or often.isdigit()):
            begins = _begins(start, now) - timedelta(seconds=1)
            return what, following(due, often, max(now, begins)), often

    def cut(pattern: str) -> re.Match[str] | None:
        nonlocal phrase
        if match := re.search(rf"\b(?:{pattern})(?!\w)", phrase):
            phrase = f"{phrase[:match.start()].rstrip()} {phrase[match.end():].lstrip()}".strip()
        return match

    phrase, every, part = _NTH_ALONE.sub(r"\g<0> числа", _straight(least(phrase))), "", ""
    whole, words = phrase, phrase.split()
    if about := _that(words, _pieces(words)):  # «Вечером, что завтра экзамен» is today.
        what, moment, every = understood(" ".join(words[:about]), now, alarm=alarm)
        return _what(" ".join([what, *words[about:]]).strip()), moment, every
    # But «в шесть выключить суп и через час достать пирог» is at six.
    if (start := re.search(r"\bчерез ", phrase)) and (lasts := duration(
            phrase[start.start():])) and not lasts[1].startswith("через ") and (
                alarm or _clock(phrase[:start.start()].split()) is None):
        # Also in the night in which the clocks are changed.
        due = datetime.fromtimestamp(now.timestamp() + lasts[0])
        return _what(f"{phrase[:start.start()]}{lasts[1]}"), due, ""
    # At night «завтра» is still this morning.
    today = (now - timedelta(hours=4)).replace(hour=0, minute=0, second=0, microsecond=0)
    day: datetime | None = None
    period = timedelta(days=7)  # Until the next such day, when the time has passed on this one.
    same = False  # «Через два дня» is at this time of day.
    eve = False  # «Первого января в двенадцать ночи» is when that day begins.
    todays = False
    working = cut("в (?:рабочее время|рабочие часы)")
    if match := cut(rf"{_ON_DAYS}"
                    rf"|кажд\w+ (?:{_any(DAYS)})(?: (?:и )?(?:кажд\w+ )?(?:{_any(DAYS)}))+"):
        every = "".join(sorted({day for word in match[0].split() for day in _WHICH.get(word, "")}))
    elif working or cut(r"(?:каждый|на|в) (?:будн\w+|рабочи\w+)(?: (?:день|дни))?"):
        every = WEEKDAYS
    elif cut("каждые выходные"):
        every = WEEKEND
    days = _any(SPARED | _WHICH)
    spared = cut(rf"(?:но )?кроме (?:по )?(?:{days})(?: (?:и )?(?:по )?(?:{days}))*")
    if spared:
        if match := cut(r"кажд\w+ (?:день|(утро|вечер))|ежедневно|по (утрам|вечерам)"):
            part = {"у": "утра", "в": "вечера"}.get((match[1] or match[2] or " ")[0], "")
        not_on = "".join((_WHICH | SPARED).get(word, "") for word in spared[0].split())
        every = "".join(day for day in every or "0123456" if day not in not_on)
    if not alarm and (match := cut(rf"(?:(?:через )?кажд\w+|{_ONCE}) (?:({COUNT}) )?"
                                   r"(?:(полчаса|минуту?ы?)|час(?:а|ов)?)")):
        count = float(NUMBERS.get(match[1], match[1] or 1)) * (
            60 if not match[2] else 30 if match[2] == "полчаса" else 1)
        if not LEAST_M <= count < 60000:
            return whole, None, ""
        awake = cut("с утра (?:и )?до (?:вечера|ночи)|в течение дня|(?:весь|целый) день")
        since = behind("с", phrase)
        if till := behind("до", since[1] if since else phrase):
            within, phrase = _span(since[0] if since else "девять утра", till[0]), till[1]
        else:
            within = "@540-1080" if working else "@540-1380" if every or awake else ""
        every = f"{round(count)}m{within}{'/' * bool(every)}{every}"
        return _what(phrase), following(now + timedelta(minutes=count), every, now), every
    if every:
        pass
    elif re.search(_MANY, phrase):
        return whole, None, ""  # «Три раза в день», but when?
    elif not alarm and (match := cut(
            rf"(?:(?:через )?кажд\w+|{_ONCE}) (?:({COUNT}) (?:дн(?:я|ей)|(недел[ьи])"
            rf"|(месяц(?:а|ев))|(года|лет))|(полгода|квартал))")):
        count = float(NUMBERS.get(match[1], match[1] or 1))
        if not 0 < count < 1000:
            return whole, None, ""
        if match[3] or match[4] or match[5]:  # The first time after so long, not tomorrow.
            count = round(count * 12 if match[4] else count if match[3]
                          else 6 if match[5] == "полгода" else 3)
            every, day = f"{count}M", _later(now, count)
        else:
            every = f"{max(round(count * (7 if match[2] else 1)), 1)}d"
        every = _AS_ONE.get(every, every)
    elif match := cut(rf"кажд\w+ (день|утро|вечер|неделю|месяц|год|{_any(DAYS)})|ежедневно"
                      rf"|{_ONCE} (день|неделю|месяц|год)|(?:по )?(утрам|вечерам)"):
        unit = {"утрам": "утро", "вечерам": "вечер"}.get(
            match[3] or "", match[1] or match[2] or "день")
        every = {"неделю": "week", "месяц": "month", "год": "year"}.get(
            unit, "week" if unit in DAYS else "day")
        part = {"утро": "утра", "вечер": "вечера"}.get(unit, "")
        if unit in DAYS:
            day = now + timedelta(days=(DAYS.index(unit) - now.weekday()) % 7)
    if match := cut(rf"через (?:({COUNT}) )?(день|дн(?:я|ей)|недел[юиь]|{_MONTHS})"
                    rf"(?:(?<=недел\w) (?:во? )?({_any(DAYS)}))?"):
        count, same = float(NUMBERS.get(match[1], match[1] or 1)), match[3] is None
        months = count * {"м": 1, "п": 6, "г": 12, "л": 12}.get(match[2][0], 0)
        day = (_later(now, int(months)) + timedelta(days=15 * (months % 1 > 0)) if months
               else now + timedelta(days=count * (7 if match[2][0] == "н" else 1)))
        if match[3]:  # «Через неделю в пятницу» is that of the week that this leads to.
            day += timedelta(days=DAYS.index(match[3]) - day.weekday())
    elif match := cut(rf"(?:{_BESIDE} )?(?:на )?({_any(NTH)}|\d{{1,2}}) (числа|{_any(MONTHS)})"
                      rf"(?: {_BESIDE})?"):
        number, month = NTH.get(match[1]) or int(match[1]), match[2]
        first, dates = now.replace(day=1), list[datetime]()
        if month == "числа" and cut("(?:в )?следующ(?:ем|его) месяц[еа]"):
            first = _later(first, 1)
        if month in MONTHS:
            first = first.replace(month=MONTHS.index(month) + 1)
        for _ in range(96):  # The next two that exist: the 29th of February, the 31st.
            if (1 <= number <= monthrange(first.year, first.month)[1]
                    and first.replace(day=number).date() >= now.date()):
                dates.append(first.replace(day=number))
            if len(dates) == 2:
                day, period = dates[0], dates[1] - dates[0]
                break
            first = _later(first, 12 if month in MONTHS else 1)
        eve = (number, month) == (1, "января")
    elif match := cut("(?:на )?(сегодня|завтра|послезавтра)"):
        after = ("сегодня", "завтра", "послезавтра").index(match[1])
        day, period = today + timedelta(days=after) if after else None, timedelta(days=1)
        todays = not after
    elif match := cut(rf"(на следующей неделе )?{_ON}({_any(DAYS)})( на следующей неделе)?"):
        after = DAYS.index(match[2]) - now.weekday()
        far = match[1] or match[3] or "следующ" in match[0]
        day = now + timedelta(days=after + 7 if far else after % 7)

    words = phrase.split()
    hands = usual = None
    if span := _clock(words):
        hands = words[span[0]:span[1]]
        hands = hands[hands[0] in {"в", "во", "к", "на"}:]
        words = words[:span[0]] + words[span[1]:]
    elif clock(words) is not None:
        hands, words = words, []
    phrase = " ".join(words)
    if hands is None and not alarm and not _PART_OF.search(_MEAL.sub("", phrase)) and (
            match := cut(_any(MEALS))):
        usual, part = clock(MEALS[match[0]].split()), MEALS[match[0]].split()[-1]
    elif match := cut(rf"{_NO_GREETING}({_any(PARTS)})|(?:с )?утра"):
        part = PARTS.get(match[1], "утра")
    if hands is None and (alarm or not (part or day or every)) or (
            day is None and not every and _DAY_OFF.match(phrase)):
        return _what(phrase), None, every
    if hands is None:
        at = [(now.hour, now.minute) if same and not part else usual or (HOUR[part], 0)]
    else:
        told = clock([*hands, part]) if part else None
        hour, minute = told or clock(hands) or (0, 0)
        sure = (alarm and not todays or bool(told) or hour in {0, *range(13, 24)}
                or hands[-1] in HOUR)
        at = ([(hour, minute)] if sure else [(hour + 12 if hour < 7 else hour, minute)]
              if day or every else [(hour, minute), ((hour + 12) % 24, minute)])
        if day and at == [(0, 0)] and hands[0] in {"двенадцать", "12"} and not eve:
            day += timedelta(days=1)  # «Тридцать первого в двенадцать ночи» ends that day.
    coming = [(day or now).replace(hour=hour, minute=minute, second=0, microsecond=0)
              + timedelta(days=days) for days in (0, 1) for hour, minute in at]
    if day is None and not every.isdigit():
        due = min(moment for moment in coming if moment > now)
        if not every and due.date() > now.date():
            if hands is None and (todays or part in {"дня", "вечера"}):  # It is evening already.
                soon = now.replace(minute=0, second=0, microsecond=0) + timedelta(
                    hours=1 + (now.minute > 30))
                over = 14 if usual in {(12, 0), (13, 0)} else OVER.get(part, 0)
                if soon.date() == now.date() and soon.hour <= over:
                    due = soon
            if todays and not alarm and due.date() > now.date() and due.hour > 3:
                return _what(phrase), None, every
        return _what(phrase), due, every
    if coming[0] <= now or every.isdigit():
        coming[0] = following(coming[0], every, now) if every else coming[0] + period
    return _what(phrase), coming[0] if coming[0] > now else None, every


def passed(phrase: str, now: datetime) -> bool:
    """Whether «сегодня в семь утра» was named when it is over."""
    return "сегодня" in phrase and understood(phrase, now)[1] is None and understood(
        phrase.replace("сегодня", ""), now)[1] is not None


AWAKE = timedelta(hours=4)  # So late somebody may still be up who says «в два» in the evening.
SURE = re.compile(r"\b(?:утр|ноч|полноч|через)")


def awake(at: datetime, said: str, now: datetime) -> datetime:
    """Nobody means five in the morning, unless that was said or is soon."""
    return at + timedelta(hours=12) if (
        0 < at.hour < 6 and at - now > AWAKE and not SURE.search(said)) else at


_ON = r"(?:во?|на) (?:(?:эт|следующ|ближайш)\w+ )?"
_MONTHS = r"месяц(?:а|ев)?|полгода|года?|лет"
_BESIDE = rf"(?:(?:на )?(?:сегодня|завтра|послезавтра)|{_ON}(?:{_any(DAYS)}))"  # The same day.


class Ahead(NamedTuple):
    what: str
    due: datetime
    every: str


_AHEAD = re.compile(
    r"(?:(?P<told>.+) )?(?P<asks>напом\w+|(?:раз)?буди(?:те?)?|(?:поставь|заведи) будильник)"
    rf"(?: (?:мне|нам|меня|нас|об этом|про это|заранее))*(?: (?P<day>{_BESIDE}))?"
    r" за (?P<long>.+?)"
    r"(?: (?:до (?:этого|него|нее|начала)(?: (?P<errand>(?:что )?(?:(?:надо|нужно|пора) )?"
    r"\w+(?:ть|ти|чь)(?:ся)?\b.*))?|(?P<how>до|что|об?|про) (?P<of>.+)))?")
_DATIVE = OF | {"двум": "два", "трем": "три", "четырем": "четыре", "полудню": "двенадцать дня"}
_BY_THEN = re.compile(rf"\bк (?:(?P<hour>{_any(_DATIVE)})(?: (?P<more>{_any(_DATIVE)}))?(?!\w)"
                 r"|(?=половин|четверт))")  # «Мне к восьми», «к половине девятого».
# Nobody goes to the theatre at seven in the morning.
_EVENING = re.compile(r"\b(?:(?P<late>театр|спектакл|кино|фильм|концерт|ужин|вечеринк|матч"
                      r"|дискотек|свидани|балет)|гост(?:и|ей)\b|собрани|ресторан)")
_TO_DO = re.compile(r"(?:^| )(?:что )?((?:(?:надо|нужно|пора) )?\w+(?:ть|ти|чь)(?:ся)?\b.*)$")
_HAS = re.compile(r"^(?:(?:у (?:меня|нас)|мне|нам|я|есть|будет|что|а|и) )+")


def _evening(begins: datetime, event: str) -> datetime:
    late = _EVENING.search(event)
    return begins + timedelta(hours=12) if late and (
        0 < begins.hour < (11 if late["late"] else 9)
        and not re.search(r"\b(?:утр|дн[яе]|ноч|через)", event)) else begins


def ahead(phrase: str, now: datetime) -> Ahead | None:
    """«У меня поезд в девять, напомни за два часа» is «поезд в девять утра» at seven. Without the
    hour of that nobody knows what is an hour before it, but a day is."""
    if not (asks := _AHEAD.fullmatch(phrase)):
        return None
    how, of = asks["how"], asks["of"]
    if of and asks["told"] and those(of, {"": asks["told"]}):
        how = of = None  # «Урок в десять, напомни за час до урока».
    event = _BY_THEN.sub(
        lambda by: f"в {_DATIVE[by['hour']]} {_DATIVE.get(by['more'], '')}".rstrip()
        if by["hour"] else "в ",
        " ".join(part for part in (asks["told"], asks["day"], of) if part))
    wakes, hour = "буди" in asks["asks"], CLOCKED.search(event)
    what, begins, every = understood(event, now, alarm=wakes)
    if begins is None or not (hour or re.match(r"(?:\w+ )?(?:д(?:ень|н)|сут|недел)", asks["long"])):
        return None
    if not wakes and not every:
        begins = awake(begins, event, now)
    if hour and not wakes:
        begins = _evening(begins, event)
    does, then, _ = understood(f"через {asks['long']}", begins)
    if then is None or does and not _TO_DO.match(does):
        return None
    due, what = begins - (then - begins), _HAS.sub("", what)
    if every and due.date() != begins.date():
        return None
    if to_do := _TO_DO.search(asks["errand"] or does or what):
        return Ahead(to_do[1], due, every)
    when = f"в {hours(begins)}"
    if due.date() != begins.date():
        when = spoken(begins, "", due)
        when = when if hour else when.rpartition(" в ")[0].rstrip(",")
    if how == "до" and not hour:
        return Ahead(f"{asks['long']} до {what}", due, every)  # «День до экзамена» says it all.
    how = {"до": f"{asks['long']} до "}.get(how or "", f"{how} " * (how not in {None, "что"}))
    return Ahead(f"{how}{what} {when}", due, every)


# «Мне надо завтра в десять позвонить в банк, напомни», «надо купить хлеб, напомни вечером».
_TOLD_FIRST = re.compile(
    r"(?P<told>.+?)(?: и)? (?:не забудь )?напом(?:н(?:и(?:те)?|ишь|ить)|инай(?:те)?)"
    r"(?: (?:мне|нам|об этом|про это|потом|обязательно|пожалуйста))*(?: (?P<when>(?!за ).+))?")
_MUST = re.compile(
    r"^(?:(?:мне|нам|я|мы|еще|а|и|ну) )*(?:(?:будет|придется|долж(?:на|ен|ны)|надо|нужно"
    r"|необходимо|пора|обязательно|хочу|хотела?|собираюсь) )+")
_INFINITIVE = re.compile(rf"(?<!\w)(?:не )?(?!(?:есть|гости|дети|почти|опять|{_any(NUMBERS)})\b)"
                         r"\w{2,}(?:ть|ти|чь)(?:ся)?\b")
# A question, somebody else, or another request.
_NO_EVENT = re.compile(
    r"\b(?:как\w*|что|где|когда|сколько|кто|че[гм]\w*|куда|почему|зачем|ты|вы|тебя|можешь|если"
    r"|(?:поза)?вчера|был[аои]?)\b"
    r"|^(?:(?:вы|в)ключ|постав|завед|разбуд|буди|скаж|расскаж|добав|запиш|найд|покаж|откр|закр"
    r"|сдела|запуст|отмен|удал|перенес|переда|отправ|напиш|прочит|засек|продолж)")


def told_first(phrase: str, now: datetime) -> tuple[str, datetime | None, str] | None:
    """A thing that is told before «напомни», when to remind of it and how often: at the time that
    is named behind «напомни», or if none is at that of what is to be done. No time if nobody has
    named one, or only that of the doctor."""
    if not (asks := _TOLD_FIRST.fullmatch(phrase)):
        return None
    told, when = asks["told"], asks["when"] or ""
    what, at, every = understood(told, now)
    thing = _MUST.sub("", what)
    if not (to_do := _INFINITIVE.match(thing)):
        thing = _HAS.sub("", what)
        if at is None or not thing or thing.count(" ") > 4 or _NO_EVENT.search(told) or (
                phrase.endswith("напомнишь")):
            return None
    at = awake(at, told, now) if at and not every else at
    at = _evening(at, told) if at and not to_do and CLOCKED.search(told) else at
    rest, due, often = understood(when, now)
    if rest and (to_do or not _INFINITIVE.search(rest)):
        return None
    if due is None:  # «Завтра концерт, напомни купить цветы».
        return rest or thing, at if to_do else None, every
    due, hour, day = awake(due, when, now), at and CLOCKED.search(told), ""
    if at and not (often or re.search(rf"\b(?:через|числа|{_any(MONTHS)})\b|{_BESIDE}", when)):
        day = spoken(at, "", now).rpartition(" в ")[0].replace(",", "")  # On the day of it.
        due = awake(understood(f"{day} {when}", now)[1] or due, when, now)
        if hour or not to_do:  # «Завтра в десять врач, напомни вечером», «напомни в девять».
            step = timedelta(hours=12 if CLOCKED.search(when) and not SURE.search(when) else 24)
            due = max((each for each in (due - step, due, due + step) if now < each < (
                at if hour else at.replace(hour=12)) and each.hour > 5), default=due)
    if at and not (every or often) and (hour or due.date() != at.date()):
        begins = f"в {hours(at)}" if due.date() == at.date() else spoken(at, "", due)
        thing = f"{begins if hour else begins.rpartition(' в ')[0]} {thing}"
    return ", ".join(filter(None, (rest, thing))), due, often or every if to_do else often


_IN = [f"{name[:-1]}(?:ь|е)?" for name in MONTHS]  # «В марте», «на январь».
_IN[4] = "ма[йе]"


def within(phrase: str, now: datetime) -> tuple[str, datetime, datetime] | None:
    """The day, the week, its end or the month that is named there, from when until when."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    monday = today - timedelta(days=today.weekday())
    if week := re.search(r"\b(?:во?|на) (?:(?P<this>эт|ближайш)\w+ |(?P<next>следующ|будущ)\w+ )?"
                         r"(?P<what>недел[юеи]|выходны[ехй]\w*)(?!\w)", phrase):
        if week["what"][0] == "в":
            since = monday + timedelta(days=12 if week["next"] else 5)
            return week[0], max(since, now), since + timedelta(days=2)
        if week["next"]:
            return week[0], monday + timedelta(days=7), monday + timedelta(days=14)
        return week[0], now, (monday if week["this"] else today) + timedelta(days=7)
    for number, name in enumerate(_IN, 1):
        if month := re.search(rf"\b(?:в|на) {name}\b", phrase):
            since = today.replace(today.year + (number < today.month), number, 1)
            return month[0], max(since, now), _later(since, 1)
    if day := re.search(
            rf"\b(?:{_BESIDE}|(?:на )?(?:{_any(NTH)})(?: (?:числа|{_any(MONTHS)}))?)", phrase):
        said = day[0].removeprefix("на ") if day[0].split()[-1] not in DAYS else day[0]
        if at := today if said == "сегодня" else understood(said, today.replace(hour=12))[1]:
            since = at.replace(hour=0, minute=0)
            return day[0], max(since, now), since + timedelta(days=1)
    return None


def _what(phrase: str) -> str:
    return re.sub(rf"^{FILLERS}", "", phrase + " ").strip()


def _later(at: datetime, months: int) -> datetime:
    """The same day so many months later, or the last one of a shorter month."""
    year, month = divmod(at.year * 12 + at.month - 1 + months, 12)
    return at.replace(year=year, month=month + 1, day=min(at.day, monthrange(year, month + 1)[1]))


def _span(since: str, till: str) -> str:
    """The minutes of the day: «с девяти до шести» ends in the evening, «с часу» begins by day."""
    begin, end = (60 * hour + minute for hour, minute in (
        clock(each.split()) or (0, 0) for each in (since, till)))
    if begin < 420 and since.split()[-1] not in HOUR:
        begin += 720
    if end <= begin < end + 720 and till.split()[-1] not in HOUR:
        end += 720
    return f"@{begin}-{end}"


def _hours(every: str) -> tuple[int, int, int, str]:
    """Of «60m@540-1080/01234» the step, the first minute of the day, how long after it the last
    one may be, and the days."""
    step, begin, end, days = re.findall(r"\d+", f"{every}{'/0123456' * ('/' not in every)}")
    return int(step), int(begin), (int(end) - int(begin)) % 1440, days


def rests(every: str, at: datetime) -> bool:
    """Whether it is left alone at that time. What comes more often than every three hours, and
    is told no hours, rests at night."""
    every = every.partition("<")[0]
    if "@" in every:
        _, begin, lasts, days = _hours(every)
        return not any(str((at - timedelta(days=ago)).weekday()) in days and (
            0 <= 1440 * ago + 60 * at.hour + at.minute - begin <= lasts + LEAST_M)
            for ago in (0, 1))
    return every[-1:] == "m" and int(every[:-1]) < REST_M and not 9 <= at.hour < 23


def following(first: datetime, every: str, now: datetime) -> datetime:
    """When something that began then and comes this often is due after `now`."""
    every = every.partition("<")[0]
    if "@" in every:
        size, begin, lasts, days = _hours(every)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return next(at for ahead in range(-1, 8) for minute in range(begin, begin + lasts + 1, size)
                    if (at := today + timedelta(days=ahead, minutes=minute)) > now
                    and str((today + timedelta(days=ahead)).weekday()) in days)
    if every[-1:] in {"m", "d"} and every[:-1].isdigit():
        step = timedelta(**{"minutes" if every[-1] == "m" else "days": int(every[:-1])})
        at = first + max(0, (now - first) // step + 1) * step
        while rests(every, at):
            at += step
        return at
    at, count = first, 0
    months = int(every[:-1]) if every[-1:] == "M" else {"month": 1, "year": 12}.get(every, 0)
    while at <= now or every.isdigit() and str(at.weekday()) not in every:
        count += months or (7 if every == "week" else 1)
        at = _later(first, count) if months else first + timedelta(days=count)
    return at


def by_day(every: str) -> str:
    """The days on which that comes, "" if it does not go by them."""
    every = every.partition("<")[0]
    return "0123456" if every == "day" else every if every.isdigit() else ""


def spare(every: str, days: str) -> str:
    """How often that comes without these days, as before if none were left."""
    return days.isdigit() and "".join(day for day in by_day(every) if day not in days) or every


def without(at: datetime, every: str, days: str) -> tuple[datetime, str]:
    """When and how often that comes if it does not on these days."""
    left = spare(every, days)
    return at if left == every or str(at.weekday()) in left else following(at, left, at), left


def weekdays(words: str) -> str:
    """The days that are named there and nothing else: «в выходные», «субботы и воскресенья»."""
    named = [(_WHICH | SPARED).get(word, "x") for word in words.split()
             if word not in {"и", "в", "во", "по", "на", "дням", "дни", "дней"}]
    return "" if "x" in named else "".join(sorted({*"".join(named)}))


def on_days(days: str) -> str:
    """As an order names them: «на каждый день», «по будням», «на каждый день кроме субботы»."""
    return "на каждый день" if len(days) == 7 else (
        "на " * (len(days) == 6) + _by(days)).replace(",", "")


def instead(rows: list[tuple[str, datetime | None, str]]) -> list[tuple[str, datetime | None, str]]:
    """«Каждый день в семь, а по выходным в девять»: at seven only on the other days."""
    (what, at, every), *others = rows
    for *_, days in others:
        if at:
            at, every = without(at, every, days)
    return [(what, at, every), *others]


def _listed(names: list[str]) -> str:
    return f"{', '.join(names[:-1])}{' и ' * (len(names) > 1)}{names[-1]}"


def _by(days: str) -> str:
    """«По будням», «по вторникам и четвергам», «каждый день, кроме среды,»."""
    if len(days) == 6:
        return f"каждый день, кроме {next(but for but, on in SPARED.items() if on not in days)},"
    return "по " + _listed({WEEKDAYS: ["будням"], WEEKEND: ["выходным"]}.get(
        days, [ON[int(number)] for number in days]))


def together(times: Iterable[str], but: bool = False) -> str:
    """«каждый день в девять утра и в девять вечера»: what `spoken` says of each. `but` is «…, а
    по выходным в десять утра»."""
    each = [*dict.fromkeys(times)]
    if but and len(each) > 1:
        return f"{each[0]}, а {together(each[1:])}"
    days = dict[str, list[str]]()
    for time in each:
        day = time.rpartition(" в ")[0]
        days.setdefault(day, []).append(time[len(day) + 1:])
    if "" in days or 1 < len(days) == len(each):
        return _listed(each)
    return ", ".join(f"{day} {_listed(hours)}" for day, hours in days.items())


# From when on something comes again: «с понедельника», «со второго января», «со следующей недели».
_OF_DAY = {name: int(day) for name, day in SPARED.items() if name[-1] in "аыя" and len(day) == 1}
_SINCE = re.compile(
    rf"\b(?:начиная )?со? (?:(?:следующ\w+ )?(?P<day>{_any(_OF_DAY)})|(?P<next>следующей недели)"
    rf"|завтра(?:шнего)? дня|(?P<date>(?:{_any(NTH)}) (?:{_any(MONTHS)}|числа)))"
    r"(?!\w| (?:по|до) ) ?")


def _begins(since: re.Match[str], now: datetime) -> datetime:
    today = (now - timedelta(hours=4)).replace(hour=0, minute=0, second=0, microsecond=0)
    if date := since["date"] and understood(since["date"], today)[1]:
        return date.replace(hour=0, minute=0)
    return today + timedelta(days=(
        7 - today.weekday() if since["next"] else 1 if not since["day"] else
        (_OF_DAY[since["day"]] - today.weekday()) % 7))


def _date(at: datetime) -> str:
    day = next(name for name, number in _OF_DAY.items() if number == at.weekday())
    return f"{day}, {_NTH[at.day - 1]} {MONTHS[at.month - 1]}"


def _from(at: datetime, every: str, now: datetime) -> str:
    """«, начиная с понедельника, …»: what comes again, but does not begin at once."""
    if every not in {"day", "week"} and not every.isdigit() or at <= following(
            at - timedelta(days=7 * ((at - now).days // 7 + 1)), every, now):
        return ""
    return f", начиная с{'о' * (_date(at)[1] in 'тр')} {_date(at)}"


def pause(phrase: str, now: datetime, first: datetime) -> tuple[str, datetime, datetime] | None:
    """As `within`, also «до понедельника» and «на три дня» of what is not to come until then:
    `first` is when it would."""
    found = [(end, phrase[:end.start()]) for end in _ENDS.finditer(phrase)]
    for end, _ in found:
        if not (end["unit"] or end["one"]):
            last = datetime.fromisoformat(to(end, now, "", now)[1:])
            return end[0], now, last + timedelta(days="включительно" in end[0] or bool(end["of"]))
    if day := within(phrase, now):
        return day
    for end, before in found:
        if not _NO_END.search(before.removesuffix("на ")):
            return end[0].removeprefix("на "), now, datetime.fromisoformat(
                to(end, first, "", now)[1:]) + timedelta(days=1)
    return None


def then(words: str) -> str:
    """«На завтра», «на субботу» and «на эту неделю» of an order, as the answer to it says that."""
    words = re.sub(r"^на (?=(?:после)?завтра|сегодня)", "", words)
    words = re.sub(rf"^на (?={_any(DAYS)})", lambda _: "во " if "вторник" in words else "в ", words)
    return re.sub(r"(?:эту|(\w+)ую) неделю$", lambda on: (
        f"{f'{on[1]}ей' if on[1] else 'этой'} неделе"), words) if words[:3] == "на " else words


def over(every: str, at: datetime) -> bool:
    """Whether that is after the last day of what comes again."""
    return f"{at:%Y-%m-%d}" > (every.partition("<")[2] or "9")


def spoken(at: datetime, every: str, now: datetime) -> str:
    """«завтра в девять утра», «каждый понедельник в семь вечера», «по будням в восемь утра»,
    «каждый час, кроме ночи»."""
    every, _, end = every.partition("<")
    if end:
        last, (when, _, hour) = datetime.fromisoformat(end), spoken(
            at, every, now).rpartition(" в ")
        date = _date(last) if last - now < timedelta(days=6) else _date(last).partition(", ")[2]
        till = f"до {date}{',' * (',' in date)} включительно"
        return f"{when} {till} в {hour}" if when else f"{hour}{',' * (',' in hour)} {till}"
    if every[-1:] == "m" or "@" in every:
        count = int(every.partition("m")[0])
        size = {"час": "каждый час", "час тридцать минут": "каждые полтора часа"}.get(
            size := length(60 * count), f"каждые {size}")
        if "@" not in every:
            return size + ", кроме ночи" * (count < REST_M)
        _, begin, lasts, on = _hours(every)
        size += f" {_by(on)}" * ("/" in every)
        since, till = (of(datetime.min + timedelta(minutes=minute))
                       for minute in (begin, begin + lasts))
        return size + (", кроме ночи" if (begin, lasts) == (540, 840) else f" с {since} до {till}")
    if every[-1:] in {"d", "M"}:
        count, small, large = int(every[:-1]), "день дня дней", "неделю недели недель"
        if every[-1] == "M":
            small, large = "месяц месяца месяцев", "год года лет"
        many, rest = divmod(count, 7 if every[-1] == "d" else 12)
        size = "полгода" if every == "6M" else (
            _counted(count, small, False) if rest else _counted(many, large, large[0] == "н"))
        return f"каждые {size}, в следующий раз {spoken(at, '', now)}"
    if every.isdigit():
        return f"{_by(every)} в {hours(at)}{_from(at, every, now)}"
    night = at - timedelta(minutes=1)  # Midnight ends a day here, too: «сегодня в двенадцать ночи».
    date = f"{_NTH[night.day - 1]} {MONTHS[night.month - 1]}"
    name = DAYS[night.weekday()]
    days = (night.date() - now.date()).days
    near = 1 if now.hour < 4 else 3  # At night «завтра» would be taken for this morning.
    day = {"day": "каждый день", "month": f"каждый месяц {_NTH[night.day - 1]} числа",
           "year": f"каждый год {date}",
           "week": f"кажд{'ое' if name[-1] == 'е' else 'ую' if name[-1] == 'у' else 'ый'} {name}",
           "": ("сегодня", "завтра", "послезавтра")[days] if days < near
           else f"{'во' if name[0] == 'в' and name[1] == 'т' else 'в'} {name}, {date}"
                f"{f' {night.year} года' * (days > 360)},"}[every]
    return f"{day} в {hours(at)}{_from(at, every, now)}"


COUNT = rf"{_any(NUMBERS)}|\d+"
_MANY = rf"\b(?!один )(?:{COUNT}) раза? в (?:час|день|сутки|неделю|месяц|год)\b"
# A time to the hour, or not longer than some hours ahead.
CLOCKED = re.compile(rf"\b(?:(?:во?|к|ровно) (?:{COUNT}|час|полдень|полночь|половин\w|четверть|без)"
                     r"|через (?:\S+ ){0,3}(?:час|минут|секунд|полчас)\w*)\b(?! раза?\b)")
_PART = (rf"(?:({COUNT}) )?(с половиной )?(?:(час)(?:а|ов|ика?|ок|очек)?"
         r"|(минут|секунд)(?:а|у|ы|ку|ки|ок|очку|очки|очек)?)(?!\w)")
# «Час двадцать», but «через час две таблетки».
_MORE = (rf"(?:{_any(word for word, number in NUMBERS.items() if number > 9)}|\d\d)(?!\w)"
         rf"|(?:{_any(_UNITS)}|\d)$")
_WHICH = {name: str(day) for names in (DAYS, ON) for day, name in enumerate(names)} | {
    "будням": WEEKDAYS, "рабочим": WEEKDAYS, "выходным": WEEKEND, "будни": WEEKDAYS,
    "выходные": WEEKEND}
_ON_DAY_ROW = rf"(?:{_any(_WHICH)})(?: (?:и )?(?:(?:по|во?) )?(?:{_any(_WHICH)}))*(?!\w)"
_ON_DAY = rf"(?:{_any(ON)}|(?:будням|рабочим|выходным)(?: дням)?)"
_ON_DAYS = rf"по {_ON_DAY}(?: (?:и )?(?:по )?{_ON_DAY})*"
_PIECES = [(kind, re.compile(rf"(?:{pattern})(?!\w)")) for kind, pattern in (
    ("clock", rf"через (?:пол ?(?:часа|часика|минуты)|(?:три )?четверт[ьи] часа|{_PART}"
              rf"(?: (?:и )?{_PART})*(?: (?:и )?(?:{_MORE}))?)"),
    ("part", r"кажд\w+ (?:утро|вечер)|(?:по )?(?:утрам|вечерам)"
             rf"|{_any(MEALS)}|{_NO_GREETING}(?:утром|днем|вечером|ночью)"),
    ("day", rf"{_ON}(?:{_any(DAYS)})|(?:на )?(?:сегодня|завтра|послезавтра)|ежедневно"
            rf"|кажд\w+ (?:день|неделю|месяц|год|выходные|{_any(DAYS)})"
            rf"|{_ON_DAYS}"
            rf"|(?:на )?(?:{_any(NTH)}|\d{{1,2}}) (?:числа|{_any(MONTHS)})"
            rf"|через (?:(?:{COUNT}) )?(?:день|дн(?:я|ей)|недел[юиь]|{_MONTHS})"))]
_UNIT = {"час": 3600, "минут": 60, "секунд": 1}
_TO = ("двенадцати", "часу", "двум", "трем", "четырем", "пяти", "шести", "семи", "восьми", "девяти",
       "десяти", "одиннадцати")
# «К семи» is a time at an edge or behind a day. Not «подойти к пяти магазинам».
_TOWARDS = re.compile(rf"(?P<free>^|\b(?:мне|нам|сегодня|завтра|послезавтра|{_any(DAYS)}) )?"
                      rf"\bк (?P<hour>{_any(_TO)})(?!\w)"
                      r"(?P<edge> часам\b| (?=(?:утра|дня|вечера|ночи)\b)|$)?")
_GEN = rf"(?:{_any(OF)})"
_SAME = [(re.compile(rf"\b(?:{said})"), plain) for said, plain in (
    (r"полночь\b", "двенадцать ночи"), (r"полдень\b", "двенадцать дня"),
    (r"(без \w+) минут\b", r"\1"),
    (r"через (?:одни )?сутки\b", "через день"), (r"через двое суток\b", "через два дня"),
    (r"через трое суток\b", "через три дня"), (r"через пол года\b", "через полгода"),
    (r"(на|через) несколько (?=минут)", r"\1 пять "), (r"(вечер|утр)(?:еч)?ком\b", r"\1ом"),
    (r"(?:[эе]так|эдак) ", ""), (r"((?:минут|час)\w*) так (?=(?:на|через|в) )", r"\1 "),
    (rf"({COUNT}|час(?:а|ов)?|утра|дня|вечера|ночи|пол(?:день|ночь)) ровно\b", r"\1"),
    (rf"через месяц ({_any(NTH)}) числа\b", r"\1 числа следующего месяца"),
    (r"час(?:ик)? полтора\b", "час"),
    (rf"((?:на|через) (?:(?:{COUNT}) )?час(?:а|ов)?) ноль ({_any(_UNITS)})(?: минут\w?)?(?!\w)",
     r"\1 \2 минут"),
    (rf"(?:где то|примерно|приблизительно|ориентировочно|скажем|ровно) "
     rf"(?=(?:на|через|во?|к|до|без) (?:{COUNT}|час|минут|секунд|пол|четверт)"
     rf"|(?:{COUNT}) (?:час|минут|секунд)|(?:час|минут)\w* )", ""),
    (r"(?:по)?ближе (?=к )", ""),
    (rf"({_any(NTH)}|\d{{1,2}})(?: числа)? каждого месяца\b", r"каждый месяц \1 числа"),
    (rf"({_any(NTH)}) ({_any(MONTHS)}) каждого года\b", r"каждый год \1 \2"),
    (rf"кажд\w+ ({_any(NTH)}) числ[оа]\b", r"каждый месяц \1 числа"))]
# «Около семи», «через около двух часов», «таймер около десяти минут».
_NEAR = re.compile(rf"\b(через )?(?:около|в районе|не (?:позже|позднее|раньше|ранее)) "
                   rf"({_GEN}(?: {_GEN})*)(?!\w)"
                   r"( минут| секунд)?")
_ROW = re.compile(
    rf"\b{_ON}(?:{_any(DAYS)})(?: (?:и )?(?:(?:во?|на) )?(?:{_any(DAYS)}))+(?!\w)")
_BEFORE_IT = re.compile(rf"\bза ((?:{COUNT}|час|минут|пол|четверт)[\w ]*?) (?=до {_GEN}(?!\w))")
# A day that nobody here can tell: better asked than taken for today.
_DAY_OFF = re.compile(r"(?:(?:мне|нам) )?(?:в|во|на) (?:\w+ )?"
                      r"(?:выходн|недел|нов\w+ год|рождеств|пасх|праздник|месяц)")
# «Тридцать первого в девять», «в понедельник одиннадцатого»: no month, but a day all the same.
_NTH_ALONE = re.compile(
    rf"^(?:(?:мне|нам|каждый месяц) )*(?:{_any(NTH)})"
    r"(?= (?:во?|без|утром|днем|вечером|ночью|\w+(?:ть|ти|чь)(?:ся)?)\b|$)"
    rf"|\b(?:во?|на) (?:{_any(DAYS)}) (?:{_any(NTH)})(?!\w| (?:числа|{_any(MONTHS)}))")
_PAST = re.compile(rf"\b(?<!через )(?:({COUNT}) минут[уы]?|четверть) ({_any(HALF)})(?!\w)")
_ABOUT = re.compile(
    rf"\b(?:({COUNT}|без \w+|половиной) )?(минут(?:ы|ок|очек)?|час(?:а|ик|очк)?(?:ов)?(?<!с)(?<!к)"
    rf"|секунд(?:ы|очек)?) ((?:на|через|(?<=ов )в) )?({COUNT})(?!\w)")
# «Минут пять шесть», «через два три часа».
_RANGE = re.compile(
    rf"(?<!\bв )\b({COUNT}) (?:или )?({COUNT})(?= (?:минут|час|секунд|дн))"
    rf"|(?<=(?:минут|часов) )((?:на |через |в )?)({COUNT}) (?:или )?({COUNT})(?!\w)")


_WEEKS = re.compile(rf"\b(?:кажд\w+|раз в|через) (?:(?:{COUNT}) )?недел")
_BY = re.compile(rf"\bпо ({_any(ON)})(?!\w| и )")
_EACH = "втор", "трет", "четверт", "пят", "шест", "седьм", "восьм", "девят", "десят"
_EACH_NTH = re.compile(rf"\bкажд\w+ ({_any(_EACH)})(?!ниц)\w+ "
                       rf"(день|неделю|месяц|год|{_any(DAYS)})(?!\w| месяца)")
_FEW = {"день": "дня", "неделю": "недели", "месяц": "месяца", "год": "года"}


# «Через час и через два», «через десять и через двадцать минут».
_NEXT = re.compile(rf"\b(через (?:(?:{COUNT}) )?(?:час|минут|полчаса)\w*"
                   rf"(?:(?: [\w ]+?)? [иа](?: [\w ]+?)?)? через (?:{COUNT}))"
                   r"(?!\w| (?:с пол|час|минут|секунд|полчас|дн|день|недел|месяц))")
_BEFORE = re.compile(rf"\b(через (?:{COUNT}))((?: и)? через (?:{COUNT}) (час|минут))")


@lru_cache(64)  # The same phrase is asked about again and again.
def _straight(phrase: str) -> str:
    """«Минут через десять» is «через десять минут», «десять минут восьмого» «семь десять»,
    «каждую вторую пятницу» «каждые две недели в пятницу»."""
    for said, plain in _SAME:
        phrase = said.sub(plain, phrase)
    phrase = _NEAR.sub(lambda told: (
        f"{told[1] or '' if told[1] or told[3] else 'в '}"
        f"{' '.join(OF[word] for word in told[2].split())}{told[3] or ''}"), phrase)
    phrase = _TOWARDS.sub(lambda told: told[0] if told["free"] is told["edge"] is None else (
        f"{told['free'] or ''}в {HOURS[_TO.index(told['hour'])]}{' ' * bool(told['edge'])}"),
        phrase)
    if before := _BEFORE_IT.search(phrase):
        phrase = _ahead(phrase, before)
    phrase = _EACH_NTH.sub(lambda told: (
        f"каждые {NAMES[2 + _EACH.index(told[1])]} "
        f"{_FEW.get(told[2]) or f'недели в {told[2]}'}"), phrase)
    if _WEEKS.search(phrase) and len(day := _BY.findall(phrase)) == 1:
        phrase = _BY.sub(f"в {DAYS[ON.index(day[0])]}", phrase)
        phrase = re.sub(r"\bчерез неделю\b", "каждые две недели", phrase)
    phrase = _NEXT.sub(lambda told: f"{told[1]} {'минут' if 'минут' in told[1] else 'час'}", phrase)
    while told := _BEFORE.search(phrase):
        phrase = f"{phrase[:told.end(1)]} {told[3]}{phrase[told.start(2):]}"
    phrase = _PAST.sub(lambda told: (
        f"{HOURS[HALF.index(told[2])]} {'ноль ' * (told[1] in _UNITS)}{told[1] or 'пятнадцать'}"),
        phrase)
    return _ABOUT.sub(lambda told: told[0] if told[1] else (
        f"{told[3] or ''}{told[4]} {re.sub('(?:ик|очк)ов', 'ов', told[2])}"), phrase.strip())


def _ahead(phrase: str, before: re.Match[str]) -> str:
    """«За десять минут до восьми» is «в 7 50»."""
    lasts, till = duration(before[1]), behind("до", phrase[before.end():])
    if not lasts or lasts[1] or not till:
        return phrase
    hour, minute = clock(till[0].split()) or (0, 0)
    at = datetime(2, 1, 1, hour, minute) - timedelta(seconds=lasts[0])
    sure = hour > 12 or till[0].split()[-1] in HOUR
    return (f"{phrase[:before.start()]}в {hours(at) if sure else f'{at.hour} {at.minute:02d}'} "
            f"{till[1]}").strip()


def weekly(phrase: str) -> str:
    """«В понедельник, среду и пятницу» of what comes again: «по понедельникам и средам и …»."""
    return _ROW.sub(lambda row: "по " + " и ".join(
        ON[DAYS.index(day)] for day in row[0].split() if day in DAYS), phrase)


_STEADY = re.compile(
    rf"\b(?:кажд\w+ (?:день|утро|вечер)|ежедневно|по (?:будням|{_any(ON)}))\b.*? а "
    rf"(?=во? (?:{_any(DAYS)})(?!\w))")


# «Но в субботу на десять», «но не по выходным», «а в субботу не надо».
_BUT_ON = re.compile(rf" но (?=(?:по|во?|на) (?:{_any(_WHICH)})(?!\w)|(?:на )?(?:после)?завтра\b)")
_BUT_NOT = re.compile(
    rf" (?:(?:но|а|только) )*(?:не (?:по|во?|на) (?P<a>{_ON_DAY_ROW})"
    rf"|(?:по|во?|на) (?P<b>{_ON_DAY_ROW}) не (?:надо|нужно|буди|напоминай)(?: меня| нас)?)$")


def steady(phrase: str) -> str:
    """«Каждый день в семь, а в субботу в девять»: every Saturday."""
    if " что " not in phrase:
        phrase = _BUT_NOT.sub(lambda off: f" кроме {off['a'] or off['b']}", phrase)
    phrase = _BUT_ON.sub(" а ", phrase)
    begins = _STEADY.search(phrase)
    return f"{phrase[:begins.end()]}{each(phrase[begins.end():])}" if begins else phrase


def each(when: str) -> str:
    """«В субботу в девять» of what comes again: every Saturday."""
    return re.sub(rf"^во? ({_any(DAYS)})(?!\w)", lambda day: f"по {ON[DAYS.index(day[1])]}",
                  weekly(when))


_ALSO = re.compile(rf"(?P<one>.+) а (?P<but>(?:(?:по|во?|на) (?:{_any(_WHICH)})"
                   r"|(?:на )?(?:завтра|послезавтра)|в эт\w+ \w+)\b.*)")


def also(phrase: str, now: datetime) -> tuple[str, str]:
    """«Каждый день в девять пить таблетки, а по выходным в десять»: the same at another time."""
    if (said := _ALSO.fullmatch(phrase)) and not understood(said["but"], now)[0]:
        return said["one"], said["but"]
    return phrase, ""


def least(phrase: str) -> str:
    """«Минут пять шесть» is «минут пять», «через два три часа» «через два часа»."""
    def first(told: re.Match[str]) -> str:
        one, other = (told[1], told[2]) if told[1] else (told[4], told[5])
        few, many = (float(NUMBERS.get(each, each)) for each in (one, other))
        return told[0] if few > many or f"{one} {other}" in NUMBERS else f"{told[3] or ''}{one}"
    return _RANGE.sub(first, phrase)


# «В девять, ой нет, в десять», «завтра, а лучше послезавтра».
_OOPS = re.compile(
    r" (?:(?:а|ой|ах|ай|упс|извини|прости|стоп|стой|погоди|подожди|хотя|или) )*"
    r"(?:нет|ой|хотя|точнее|вернее|то есть|лучше)"
    r"(?: (?:нет|точнее|вернее|то есть|лучше|давай|уж|все таки))* ")
_TIMED = rf"(?:во?|на|через|к|до|сегодня|завтра|послезавтра|{_any(PARTS)})"
_RATHER = re.compile(rf"\bне (?P<not>{_TIMED}\b[\w ]*?) а (?:лучше )?(?={_TIMED}\b)")
# An alarm, a reminder and an order, however that is heard: «отмени первая».
ORDINALS = {"перв": "первый первое первую", "втор": "второй второе вторую",
            "трет": "третий третье третью", "четверт": "четвертый четвертое четвертую",
            "пят": "пятый пятое пятую", "последн": "последний последнее последнюю"}
ENDS = r"(?:[оыи]й|[оуюеяыи]е|[ую]ю|[ая]я|(?:ь?е|о)го|ь[еюя])(?!\w)"
# «Первое, ой нет, второе напоминание», «не про хлеб, а про маму», «в спальне, нет, на кухне». But
# whoever dictates may say so.
_ONE_OF = rf"(?:{'|'.join(ORDINALS)}){ENDS}"
_NOT_THAT = re.compile(
    rf"^(?!запомни|запиши|передай|скажи|напиши|отправь|сообщи)(?P<before>(?:.* )?)(?:"
    rf"(?P<no>не )?{_ONE_OF}(?P<what>(?: (?!а\b|ой|нет|хотя|точнее|вернее|лучше|то)\w+)?)"
    rf"(?:(?(no) а )|{_OOPS.pattern})(?P<one>{_ONE_OF})(?:(?P=what)(?!\w))?"
    rf"|(?:не (?P<by>про|на|для) \w+ а |(?P<of>про|на|для) \w+{_OOPS.pattern})"
    rf"(?=(?(by)(?P=by)|(?P=of)) (?!ч[её]?м|что))"
    rf"|(?:во?|на) \w+{_OOPS.pattern}(?=(?:во?|на) (?!ч[её]?м|что)\w+$))")
# What she does every day has both hours: «включай радио не в восемь, а в девять» changes it.
_EVERY_DAY = re.compile(r"\b(?:(?:в|вы)ключай|говори|рассказывай|(?:от|за)крывай|зажигай|гаси)\b")


# What comes again comes to an end: «до пятницы», «неделю», «пять дней подряд».
_ENDS = re.compile(
    rf"(?<!\S)(?:(?:вплоть )?до (?:конца (?:\w+[ей]го |этой )?(?P<of>недели|месяца|года)"
    rf"|(?:(?:{_any(_OF_DAY)}) )?(?P<date>(?:{_any(NTH)}) (?:{_any(MONTHS)}|числа))"
    rf"|(?:(?:эт|ближайш)\w+ )?(?P<day>{_any(_OF_DAY)}))"
    rf"|(?:в течение |следующие |ближайшие |все )?(?P<count>{COUNT}"
    rf"|{_any(word for word, name in OF.items() if name in NUMBERS)})"
    r" (?P<unit>дн(?:я|ей)|недел[иь]|месяц(?:а|ев))"
    r"|(?:(?:на )?(?:всю|целую|ближайшую|весь|целый) |в течение )?(?P<one>недел[юи]|месяца?))"
    r"(?: подряд)?(?: включительно)?(?!\S)")
# «Через неделю», «каждые три дня», «в два дня», «на следующую неделю» are something else.
_NO_END = re.compile(r"(?:^| )(?:через|во?|на|за|ко?|со?|до|после|и|раз|кажд\w+|эту|этот"
                     r"|\w+(?:ый|ой|ий|ую|ые|ых)) $")


def ends(phrase: str) -> tuple[str, re.Match[str]] | None:
    """The phrase without that, and that."""
    head, that, text = phrase.partition(" что ")
    for end in _ENDS.finditer(head):
        if not (_NO_END.search(head[:end.start()]) or re.match("недели|месяца", end[0])):
            return " ".join(f"{head[:end.start()]}{head[end.end():]}{that}{text}".split()), end
    return None


_AROUND = re.compile(r"\b(?:в|на|к) (?P<part>кон|нач|сер)\w+ (?P<which>(?:эт|следующ|кажд)\w+ )?"
                     r"(?P<of>месяца|недели)(?!\w)")


def around(phrase: str, now: datetime) -> str:
    """«В конце месяца» as its day, «тридцать первого января», if no other day is named. Of a week
    that is the Friday, «в начале» the Monday."""
    head, that, text = phrase.partition(" что ")
    if (found := _AROUND.search(head)) is None or re.search(
            rf"\b(?:{_BESIDE}|числа|через|{_any(MONTHS)})(?!\w)", _AROUND.sub("", head)):
        return phrase
    which, week = (found["which"] or "")[:4], found["of"] == "недели"
    part = ("нач", "сер", "кон").index(found["part"])
    for ahead in range(which == "след", 3):  # The next one if that day is over.
        begin = now.replace(hour=9, minute=0, second=0, microsecond=0)
        if week:
            at = begin + timedelta(days=7 * ahead - begin.weekday() + 2 * part)
        else:
            begin = _later(begin.replace(day=1), ahead)
            at = (begin, begin + timedelta(days=14), _later(begin, 1) - timedelta(days=1))[part]
        if at > now:
            break
    nth = _NTH[at.day - 1]
    day = f"{nth} {MONTHS[at.month - 1]}"
    if which == "кажд":
        day = f"по {ON[2 * part]}" if week else f"каждый месяц {nth} числа"
    return f"{head[:found.start()]}{day}{head[found.end():]}{that}{text}"


def onto(phrase: str) -> str:
    """«На вечер» as the time to which something is put off: «вечером»."""
    return re.sub(r"\bна (утр|вечер)о?(?!\w)", r"\1ом", phrase)


def ending(phrase: str, now: datetime) -> tuple[str, re.Match[str] | None]:
    """The same of what is to come on other days: «на каждый день до пятницы». But what is put off
    «до пятницы» comes then."""
    if (ended := ends(phrase)) is None:
        return phrase, None
    rest, end = ended
    if understood(rest, now)[2]:
        return ended
    day = f"в {DAYS[_OF_DAY[end['day']]]}" if end["day"] else end["date"]
    return f"{rest} {day}" if day else phrase, None


def to(end: re.Match[str], first: datetime, every: str, now: datetime) -> str:
    """As often, but not after the last day: «day<2027-01-10». «Неделю» is one from the first."""
    unit = end["unit"] or end["one"]
    day = (first if unit else now).replace(hour=0, minute=0, second=0, microsecond=0)
    if unit:
        named = OF.get(end["count"], end["count"] or "1")
        count = int(NUMBERS.get(named, named))
        last = (_later(day, count) if unit[0] == "м" else
                day + timedelta(days=count * (7 if unit[0] == "н" else 1))) - timedelta(days=1)
    elif end["date"]:
        last = understood(end["date"], day)[1] or day
    elif end["day"]:
        last = day + timedelta(days=(_OF_DAY[end["day"]] - day.weekday()) % 7)
    else:
        last = day + timedelta(days=6 - day.weekday()) if end["of"] == "недели" else _later(
            day.replace(day=1, month=day.month if end["of"] == "месяца" else 12), 1
            ) - timedelta(days=1)
    return f"{every.partition('<')[0]}<{last:%Y-%m-%d}"


_WELL = re.compile(
    r"^(?:(?:ну|э+м*|ой|да|нет|а|и|так|хорошо|ладно|лучше|давай(?:те)?|наверное?|где (?:то|нибудь)"
    r"|примерно|пусть|скажем|будет|может(?: быть)?|хотя бы|это) )+(?=\S)| пожалуйста$")


def replied(said: str) -> str:
    """«Восемь» as the answer to «Когда напомнить?» is «в восемь», and so is «все» «в семь»: it is
    often heard like that."""
    now = datetime.now()
    words = _WELL.sub("", " ".join(re.findall(r"\w+", said.lower().replace("ё", "е"))))
    words = re.sub(r"\b(сред|пятниц|суббот)а\b", r"\1у", words)
    for each in (words, re.sub(r"(?<!\S)(?:на |часов )?(?:все|всем)(?!\S)", "в семь", words),
                 re.sub(rf"(?<!\S)(?=(?:{COUNT})(?!\S))", "в ", words, count=1),
                 f"в {words}", f"к {words}", f"через {words}"):
        what, at, _ = understood(f"дело {each}", now)  # Behind something it is stricter.
        if at and what == "дело":
            return each
    return said


def _is_time(words: list[str]) -> bool:
    """Whether they say when or how long, and nothing else."""
    said, now = " ".join(words), datetime.now()
    if not re.match(rf"{_TIMED}\b", said) or words[-1] in {*_AT, "до", "что"}:
        return False
    return (re.fullmatch(rf"сегодня|(?:на|через) (?:{COUNT})(?: с половиной)?", said) is not None
            or (duration(said) or (0, said))[1] == ""
            or any(at and not what for what, at, _ in (
                understood(said, now, alarm=alarm) for alarm in (True, False))))


def rather(phrase: str) -> str:
    """Only the time that somebody means in the end: «в девять, ой нет, в десять», «не завтра, а
    послезавтра»."""
    if not _EVERY_DAY.search(phrase):
        phrase = _RATHER.sub(lambda told: "" if _is_time(told["not"].split()) else told[0], phrase)
    for oops in _OOPS.finditer(phrase):
        before, after = phrase[:oops.start()].split(), phrase[oops.end():].split()
        old = next((at for at in range(max(0, len(before) - 7), len(before))
                    if _is_time(before[at:])), None)
        if old is None:
            continue
        if re.match(rf"(?:{COUNT})\b", phrase[oops.end():]):  # «На пять, ой, десять минут».
            after.insert(0, next((word for word in reversed(before[old:])
                                  if word in {*_AT, "через"}), "в"))
        if new := next((end for end in range(min(len(after), 7), 0, -1)
                        if _is_time(after[:end])), 0):
            return rather(" ".join([*before[:old], _instead(
                " ".join(before[old:]), " ".join(after[:new])), *after[new:]]))
    return _NOT_THAT.sub(
        lambda told: f"{told['before']}{told['one'] or ''}{told['what'] or ''}", phrase)


def _instead(old: str, new: str) -> str:
    """The new time with what only the old one tells: «завтра в девять утра», but «в десять»."""
    day = re.search(rf"\b{_BESIDE}(?!\w)", old)
    if not re.search(rf"\b{_BESIDE}(?!\w)", new):
        unit = re.search(
            r" (?:утра|вечера|ночи|минут\w*|секунд\w*|час\w*|дн\w+|день|недел\w*|месяц\w*)$", old)
        if unit and re.fullmatch(rf"(?:\w+ )?(?:{COUNT})", new):
            new += unit[0]
        return f"{day[0]} {new}" if day else new
    if _PART_OF.search(new) or understood(new, datetime.now(), alarm=True)[1]:
        return new
    return " ".join([new, *(old.replace(day[0], "") if day else old).split()])


def duration(phrase: str) -> tuple[int, str] | None:
    """The seconds in «час двадцать», «две с половиной минуты» or «полчаса», and the phrase
    without them. None if there is no such thing in it."""
    phrase = _straight(phrase)
    for said, plain in (("пол ?часа|полчасика", "30 минут"), ("пол ?минут[уыа]?", "30 секунд"),
                        ("три четверти часа", "45 минут"), ("четверть часа", "15 минут"),
                        ("(?:один )?час с половиной", "90 минут"),
                        ("(?:одну )?минуту с половиной", "90 секунд")):
        phrase = re.sub(rf"\b(?:{said})(?!\w)", plain, phrase)
    phrase = re.sub(r"\b(часа|часов|минуты?) (с половиной)\b", r"\2 \1", phrase)
    found = re.search(rf"\b(?:на |через )?{_PART}(?: (?:и (?:еще )?)?{_PART})*"
                      rf"(?: (?:и )?(?P<rest>{_MORE}))?", phrase)
    # shortcut: no numbers from two hundred on, until somebody sets a timer for so many minutes
    if found is None or re.search(r"\b(?:двести|триста|четыреста|\w+сот|тысяч\w?)(?: \w+)? ?$",
                                  phrase[:found.start()]):
        return None
    seconds, unit = 0.0, 0
    for count, half, hours_, less in re.findall(_PART, found[0]):
        unit = _UNIT[hours_ or less]
        seconds += (float(NUMBERS.get(count, count or 1)) + bool(half) / 2) * unit
    if (rest := found["rest"]) and unit > 1:
        seconds += float(NUMBERS.get(rest, rest)) * unit / 60  # «Час двадцать».
    left = f"{phrase[:found.start()].rstrip()} {phrase[found.end():].lstrip()}".strip()
    return round(seconds), left


def behind(word: str, phrase: str) -> tuple[str, str] | None:
    """The time of a clock behind «с», «до» or «кроме» as one names it: «семь утра» of «с семи утра
    на девять», and the phrase without that. None if there is none."""
    words = _straight(phrase).split()
    for at in (at for at, each in enumerate(words) if each == word):
        for end in range(min(len(words), at + 6), at + 1, -1):
            told = " ".join(OF.get(each, each) for each in words[at + 1:end])
            if clock(told.split()) and words[end:end + 1] not in (["минут"], ["секунд"]):
                return told, " ".join(words[:at] + words[end:])
        if word == "до" and (told := TILL.get(" ".join(words[at + 1:]), "")):
            return told, " ".join(words[:at])
    return None


def until(phrase: str, now: datetime) -> tuple[int, str] | None:
    """The seconds until «до восьми вечера» or «на восемь часов вечера», and the phrase without
    that. None if it names no such time."""
    found = behind("до", phrase)
    if named := None if found else re.search(
            rf"\bна ((?:{_any(HOURS)}|\d\d?) час(?:ов|а)? (?:утра|дня|вечера|ночи))(?!\w)", phrase):
        found = named[1], f"{phrase[:named.start()].rstrip()} {phrase[named.end():].lstrip()}"
    at = understood(f"в {found[0]}", now)[1] if found else None
    return None if at is None or found is None else (
        round((at - now).total_seconds()), found[1].strip())


def _counted(number: int, forms: str, her: bool, *, within: bool = False) -> str:
    """«Два дня», «двадцать одну минуту»."""
    last = number % 10 if number // 10 % 10 != 1 else 0
    name = forms.split()[0 if last == 1 else 1 if 1 < last < 5 else 2]
    count = _spell(number)  # «Одна», «две»: as the minutes of a clock.
    if not her:
        count = re.sub("одна$", "один", re.sub("две$", "два", count))
    elif last == 1 and within:
        name = name[:-1] + "а"
    elif last == 1:
        count = count[:-1] + "у"
    return f"{count} {name}"


def remains(seconds: int) -> str:
    """«осталось две минуты», «остался один час»."""
    said = length(seconds, within=True)
    ending = next((ending for one, ending in (("один", "ся"), ("одна", "ась"))
                   if one in said.split()[:2]), "ось")
    return f"остал{ending} {said}"


def length(seconds: int, *, within: bool = False) -> str:
    """«час двадцать минут», as after «на» and «через»; `within`, as after «осталось»."""
    if seconds >= 600:
        seconds = (seconds + 30) // 60 * 60
    said: list[str] = []
    for size, forms, her in (*[(86400, "день дня дней", False)] * (seconds >= 100 * 3600),
                             (3600, "час часа часов", False), (60, "минуту минуты минут", True),
                             (1, "секунду секунды секунд", True)):
        number, seconds = divmod(seconds, size)
        if number:
            told = _counted(number, forms, her, within=within)
            said.append(told.split()[1] if number == 1 and not (said or within) else told)
    return " ".join(said) or "меньше секунды"


def _named(text: str) -> list[str]:
    return [word for word in re.sub(r"\bпозвон", "звон", text).split()  # «Звонок в банк».
            if len(word) > 2 and word not in {"для", "под", "про", "над"}]


def stems(text: str) -> set[str]:
    """The words of a name in whatever case they are said."""
    return {word[:max(3, len(word) - 2)] for word in _named(text)}


def alike(one: str, other: str) -> bool:
    """Whether these are forms of one word: «врача» and «врачом», «таблетках» and «таблетки»."""
    same, sizes = len(commonprefix([one, other])), (len(one), len(other))
    return same >= max(3, min(sizes) - 2) and max(sizes) - same < min(same, 4)


def those(about: str, names: Mapping[str, str]) -> set[str]:
    """Whose name has all words of that, whatever their endings if nothing fits better."""
    return {key for key, name in names.items() if stems(about) <= stems(name)} or {
        key for key, name in names.items() if all(
            any(alike(word, other) for other in _named(name)) for word in _named(about))}
