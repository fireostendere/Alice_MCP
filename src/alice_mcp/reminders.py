"""Reminders that a station speaks when their time comes (docs/SMART_HOME.md).

«Напомни завтра в девять утра позвонить маме»: the words about the time may stand anywhere in the
phrase, and what is left of it is said then. Like alarms they are kept here, in a small file per
station, and need neither the hub nor the internet.
"""

from __future__ import annotations

import math
import re
import threading
import time
from calendar import monthrange
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path

from alice_mcp import alarms
from alice_mcp import realtime_voice as rv

RETRY_S = 30.0  # Before a reminder that the station could not speak is tried again.
TRIES = 3  # Of one that has sounded, but whose end the station did not confirm.
MOST = 100
WHEN = "Когда напомнить? Скажите всё сразу, например: напомни завтра в девять утра позвонить маме."
WHAT = "О чём напомнить? Скажите всё сразу, например: напомни через час выключить духовку."

DAYS = ("понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье")
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
          "октября", "ноября", "декабря")
_NTH = (*alarms.HALF, "тринадцатого", "четырнадцатого", "пятнадцатого", "шестнадцатого",
        "семнадцатого", "восемнадцатого", "девятнадцатого", "двадцатого",
        *(f"двадцать {word}" for word in alarms.HALF[:9]), "тридцатого", "тридцать первого")
NTH = {word: number for number, word in enumerate(_NTH, 1)}
_UNITS = rv.UNITS | {"одну": 1}
NUMBERS = _UNITS | rv.TEENS | rv.TENS | {"пару": 2, "полтора": 1.5} | {
    f"{ten} {word}": tens + unit for ten, tens in rv.TENS.items()
    for word, unit in _UNITS.items() if unit}
PARTS = {"утром": "утра", "днем": "дня", "вечером": "вечера", "ночью": "ночи"}
# When only a part of the day is said, or only the day.
HOUR = {"утра": 9, "дня": 13, "вечера": 19, "ночи": 23, "": 9}
MAKE = {"поставь", "создай", "добавь", "сделай", "установи", "запиши"}
FILLERS = r"(?:(?:мне|нам|пожалуйста|что|чтобы|чтоб|о том что|про то что|нужно|надо) )*"


def _any(words: Iterable[str]) -> str:
    return "|".join(sorted(words, key=len, reverse=True))


def _clock(words: list[str]) -> tuple[int, int, bool] | None:
    """Where «в девять тридцать утра» stands, and whether it says more than a bare number. Of
    several the one at an edge: «зайти в два банка завтра в девять»."""
    found = []
    for start, word in enumerate(words):
        first = start + (word in {"в", "во", "к", "на"})
        if first == start and word != "без" and not word.startswith("пол"):
            continue
        for end in range(min(len(words), first + 7), first, -1):
            span = words[first:end]
            lone = (len(span) > 1 and span[0] != "без" and span[-2] not in {*rv.TENS, "ноль"}
                    and (span[-1] in rv.UNITS or re.fullmatch(r"\d", span[-1]) is not None))
            if alarms.clock(span) is not None and not lone:  # «в девять два раза отжаться»
                found.append((word == "на", len(span) < 2, min(start, len(words) - end),
                              start, end))
                break
    if not found:
        return None
    _, bare, _, start, end = min(found)
    return start, end, not bare


def understood(phrase: str, now: datetime) -> tuple[str, datetime | None, str]:
    """What to say, when (None if no time was named) and how often: "", day, week, month, year."""
    def cut(pattern: str) -> re.Match[str] | None:
        nonlocal phrase
        if match := re.search(rf"\b(?:{pattern})(?!\w)", phrase):
            phrase = f"{phrase[:match.start()].rstrip()} {phrase[match.end():].lstrip()}".strip()
        return match

    every, part = "", ""
    # At night «завтра» is still this morning.
    today = (now - timedelta(hours=4)).replace(hour=0, minute=0, second=0, microsecond=0)
    day: datetime | None = None
    period = timedelta(days=7)  # Until the next such day, when the time has passed on this one.
    same = False  # «Через два дня» is at this time of day.
    if match := cut(rf"кажд\w+ (день|утро|вечер|неделю|месяц|год|{_any(DAYS)})|ежедневно"):
        unit = match[1] or "день"
        every = {"неделю": "week", "месяц": "month", "год": "year"}.get(
            unit, "week" if unit in DAYS else "day")
        part = {"утро": "утра", "вечер": "вечера"}.get(unit, "")
        if unit in DAYS:
            day = now + timedelta(days=(DAYS.index(unit) - now.weekday()) % 7)
    if match := cut(rf"через (?:({_any(NUMBERS)}|\d+) )?(минут[уы]?|час(?:а|ов)?|полчаса|день"
                    rf"|дн(?:я|ей)|недел[юиь]|месяц(?:а|ев)?)"
                    rf"(?: (?:и )?({_any(NUMBERS)}|\d+) минут[уы]?)?"):
        count, more = (float(NUMBERS.get(word) or word or 0) for word in (match[1], match[3]))
        count = count if match[1] else 1
        if match[2].startswith(("мин", "час", "пол")):
            minutes = count * {"м": 1, "ч": 60, "п": 30}[match[2][0]] + more
            return _what(phrase), now + timedelta(minutes=minutes), every
        same = True
        day = (_later(now, int(count)) if match[2].startswith("мес")
               else now + timedelta(days=count * (7 if match[2][0] == "н" else 1)))
    elif match := cut("(?:на )?(сегодня|завтра|послезавтра)"):
        after = ("сегодня", "завтра", "послезавтра").index(match[1])
        day = today + timedelta(days=after) if after else None
    elif match := cut(rf"(?:во?|на) (?:(?:эт|следующ|ближайш)\w+ )?({_any(DAYS)})"):
        day = now + timedelta(days=(DAYS.index(match[1]) - now.weekday()) % 7)
    elif match := cut(rf"(?:на )?({_any(NTH)}|\d{{1,2}}) (числа|{_any(MONTHS)})"):
        number, month = NTH.get(match[1]) or int(match[1]), match[2]
        first = now.replace(day=1)
        if month in MONTHS:
            first = first.replace(month=MONTHS.index(month) + 1)
        for _ in range(48):  # The next one that exists: the 29th of February, the 31st.
            if (1 <= number <= monthrange(first.year, first.month)[1]
                    and first.replace(day=number).date() >= now.date()):
                day = first.replace(day=number)
                break
            first = _later(first, 12 if month in MONTHS else 1)
        period = timedelta(0)

    words = phrase.split()
    clock = None
    if span := _clock(words):
        clock = words[span[0]:span[1]]
        clock = clock[clock[0] in {"в", "во", "к", "на"}:]
        words = words[:span[0]] + words[span[1]:]
    phrase = " ".join(words)
    if match := cut(rf"(?:с )?({_any(PARTS)}|утра)"):
        part = PARTS.get(match[1], "утра")
    if clock is None and not (part or day or every):
        return _what(phrase), None, every
    if clock is None:
        at = [(now.hour, now.minute) if same and not part else (HOUR[part], 0)]
    else:
        told = alarms.clock([*clock, part]) if part else None
        hour, minute = told or alarms.clock(clock) or (0, 0)
        sure = bool(told) or hour in {0, *range(13, 24)} or clock[-1] in HOUR
        at = ([(hour, minute)] if sure else [(hour + 12 if hour < 7 else hour, minute)]
              if day or every else [(hour, minute), ((hour + 12) % 24, minute)])
    coming = [(day or now).replace(hour=hour, minute=minute, second=0, microsecond=0)
              + timedelta(days=days) for days in (0, 1) for hour, minute in at]
    if day is None:
        return _what(phrase), min(moment for moment in coming if moment > now), every
    if coming[0] <= now:
        coming[0] = _next(coming[0], every, now) if every else coming[0] + period
    return _what(phrase), coming[0] if coming[0] > now else None, every


def _what(phrase: str) -> str:
    return re.sub(rf"^{FILLERS}", "", phrase + " ").strip()


def _later(at: datetime, months: int) -> datetime:
    """The same day so many months later, or the last one of a shorter month."""
    year, month = divmod(at.year * 12 + at.month - 1 + months, 12)
    return at.replace(year=year, month=month + 1, day=min(at.day, monthrange(year, month + 1)[1]))


def _next(first: datetime, every: str, now: datetime) -> datetime:
    """When something that began then and comes this often is due after `now`."""
    at, count = first, 0
    while at <= now:
        count += {"day": 1, "week": 7, "month": 1, "year": 12}[every]
        at = (first + timedelta(days=count) if every in {"day", "week"}
              else _later(first, count))
    return at


def spoken(at: datetime, every: str, now: datetime) -> str:
    """«завтра в девять утра», «каждый понедельник в семь вечера»."""
    date = f"{_NTH[at.day - 1]} {MONTHS[at.month - 1]}"
    name = DAYS[at.weekday()]
    days = (at.date() - now.date()).days
    day = {"day": "каждый день", "month": f"каждый месяц {_NTH[at.day - 1]} числа",
           "year": f"каждый год {date}",
           "week": f"кажд{'ое' if name[-1] == 'е' else 'ую' if name[-1] == 'у' else 'ый'} {name}",
           "": ("сегодня", "завтра", "послезавтра")[days] if days < 3
           else f"{'во' if name[0] == 'в' and name[1] == 'т' else 'в'} {name}, {date},"}[every]
    return f"{day} в {alarms.hours(at)}"


def _stems(text: str) -> set[str]:
    return {word[:max(3, len(word) - 2)] for word in text.split() if len(word) > 2}


class Reminders(alarms.Kept):
    """What one station has to remind of. `tell` says it there: whether it was said, None if it
    may have been. `busy` tells whether somebody talks to the station right now."""

    def __init__(self, path: Path, tell: Callable[[str], bool | None], busy: Callable[[], bool],
                 log: Callable[..., None], closing: threading.Event,
                 now: Callable[[], float] = time.time) -> None:
        super().__init__(path, log, now, math.inf)  # Late, it is still said.
        self.tell, self.busy, self.closing = tell, busy, closing

    def said(self, text: str) -> str | None:
        """The answer to a phrase, None if it is not about reminders."""
        words = alarms._words(text)
        words = words[words[:1] in (["вега"], ["vega"]):]
        named = next((i for i, word in enumerate(words) if word.startswith("напоминани")), None)
        if words[:1] in (["напомни"], ["напомните"], ["напоминай"]):
            return self.add(" ".join(words[1:]))
        if named is not None and words[0] in MAKE:
            return self.add(" ".join(words[named + 1:]))
        if named is not None and not alarms.CANCEL.isdisjoint(words):
            return self.cancel(" ".join(words[named + 1:]), "все" in words)
        return self.standing() if named is not None or "напомнишь" in words else None

    def add(self, phrase: str) -> str:
        now = datetime.fromtimestamp(self.now())
        what, at, every = understood(phrase, now)
        if at is None or not what:
            return WHEN if at is None else WHAT
        if len(self.due) >= MOST:
            return "Напоминаний уже слишком много."
        key = f"{at.isoformat()} {every or 'once'} {what}"
        if self.change(set(), {key: at.timestamp()}):
            return f"Хорошо, напомню {spoken(at, every, now)}: {what}."
        self.change({key})
        return "Не могу сохранить напоминание, оно не поставлено."

    def standing(self) -> str:
        now = datetime.fromtimestamp(self.now())
        kept = [f"{spoken(datetime.fromtimestamp(due), self.often(key), now)}: {self.what(key)}"
                for key, due in sorted(self.due.items(), key=lambda item: item[1])]
        return f"Напомню {'; '.join(kept)}." if kept else "На этой станции напоминаний нет."

    @staticmethod
    def often(key: str) -> str:
        return key.split(" ", 2)[1].replace("once", "")

    @staticmethod
    def what(key: str) -> str:
        return key.split(" ", 2)[2]

    def cancel(self, about: str, every: bool) -> str:
        about = re.sub(r"^(?:о|об|обо|про|что|чтобы) ", "", about)
        chosen = {key for key in self.due if _stems(about) <= _stems(self.what(key))}
        if not chosen:
            return ("Такого напоминания нет. " if self.due else "") + self.standing()
        if len(chosen) > 1 and not every:
            return (f"{self.standing()} Скажите, какое удалить, "
                    "или: удали все напоминания.")
        self.change(chosen)
        return ("Все напоминания удалены." if every
                else f"Удалила напоминание: {self.what(chosen.pop())}.")

    def run(self) -> None:
        """The clock, in a thread of its own."""
        unsure: Counter[str] = Counter()
        while not self.closing.wait(0.5):
            for key, due in sorted(self.due.items(), key=lambda item: item[1]):
                if due > self.now() or self.busy() or self.closing.is_set():
                    break
                try:
                    said = self.tell(f"Напоминаю: {self.what(key)}.")
                except Exception as error:  # Whatever failed, it is tried again.
                    self.log("not reminded", error=type(error).__name__)
                    said = False
                unsure[key] += said is None
                if not said and unsure[key] < TRIES:
                    self.closing.wait(RETRY_S)
                    break
                del unsure[key]
                self.log("reminded")
                again = None
                if (every := self.often(key)) and key in self.due:  # Not deleted meanwhile.
                    began = datetime.fromisoformat(key.split(" ", 1)[0])
                    now = datetime.fromtimestamp(self.now())
                    again = {key: _next(began, every, now).timestamp()}
                self.change({key}, again)
