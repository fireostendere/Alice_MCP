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
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from alice_mcp import alarms, countdown, moments

RETRY_S = 30.0  # Before a reminder that the station could not speak is tried again.
TRIES = 3  # Of one that has sounded, but whose end the station did not confirm.
MOST = 100
WHEN, WHAT = "Когда напомнить?", "О чём напомнить?"
NONE = "На этой станции напоминаний нет."
MAKE = {"поставь", "создай", "добавь", "сделай", "установи", "запиши"}
ASKS = {"напомни", "напомните", "напоминай"}
POLITE = {"а", "ну", "и", "пожалуйста", "ты", "мне"}
ENOUGH = re.compile(
    r"(?:(?:больше )?не (?:надо )?напомина(?:й|йте|ть)|(?:хватит|перестань|прекрати) напоминать)"
    r"(?: больше)?(?: мне| нам)?(?: больше)?(?: (.+))?")
# «Напоминай в девять» is every day, but not if a day or a time from now is named, too.
ONCE = re.compile(
    rf"\b(?:через|сегодня|завтра|послезавтра|числа|недел\w+|{'|'.join(moments.MONTHS)}"
    rf"|{'|'.join(moments.DAYS)})\b")


class Reminders(alarms.Kept):
    """What one station has to remind of. `tell` says it there: whether it was said, None if it
    may have been, and so does `count`, which counts the last seconds before a time. `busy` tells
    whether somebody talks to the station right now."""

    says, done = "Напоминаю: {}.", "reminded"
    late = math.inf  # It is still said.

    def __init__(self, path: Path, tell: Callable[[str], bool | None], busy: Callable[[], bool],
                 log: Callable[..., None], closing: threading.Event,
                 now: Callable[[], float] = time.time,
                 count: Callable[[float], bool | None] | None = None) -> None:
        super().__init__(path, log, now, self.late)
        self.tell, self.busy, self.closing, self.count = tell, busy, closing, count

    def said(self, text: str) -> str | None:
        """The answer to a phrase, None if it is not about reminders."""
        words = alarms._words(text)
        words = words[words[:1] in (["вега"], ["vega"]):]
        named = next((i for i, word in enumerate(words) if word.startswith("напоминани")), None)
        if "спасибо" in words:
            return None
        if enough := ENOUGH.fullmatch(" ".join(words)):
            return self.cancel(enough[1] or "", False)
        asked = next((i for i, word in enumerate(words) if word in ASKS), None)
        if asked is not None:  # «Завтра в девять напомни …»: only words about the time before it.
            before = [word for word in words[:asked] if word not in POLITE]
            if not before or not moments.understood(" ".join(before), datetime.now())[0]:
                return self.add(" ".join([*before, *words[asked + 1:]]),
                                words[asked] == "напоминай")
        if named is not None and words[0] in MAKE:
            return self.add(" ".join(words[named + 1:]))
        if named is not None and not alarms.MOVE.isdisjoint(words):
            return self.move(" ".join(words[named + 1:]))
        if named is not None and not alarms.CANCEL.isdisjoint(words):
            return self.cancel(" ".join(words[named + 1:]), "все" in words)
        return self.standing() if named is not None or "напомнишь" in words else None

    def add(self, phrase: str, again: bool = False) -> str:
        now = datetime.fromtimestamp(self.now())
        if again:
            phrase = re.sub(r"\bчерез день\b", "каждые два дня", phrase)

        def read(said: str) -> tuple[str, datetime | None, str]:
            what, at, every = moments.understood(said, now)
            return (moments.understood(f"каждый день {said}", now)
                    if again and at and not every and not ONCE.search(said) else
                    (what, at, every))

        times, due, rows = [], {}, [read(each) for each in moments.apart(phrase)]
        if len({what for what, _, _ in rows}) > 1:  # «Завтра в шесть: поезд в семь и в восемь.»
            rows = [read(phrase)]
        for what, at, every in rows:
            if at is None or not what:
                return WHEN if at is None else WHAT
            times.append(moments.spoken(at, every, now))
            due[f"{at.isoformat()} {every or 'once'} {what}"] = at.timestamp()
        if len(self.due) + len(due) > MOST:
            return "Напоминаний уже слишком много."
        if self.change(set(), due):
            return f"Хорошо, напомню {moments.together(times)}: {what}."
        self.change({*due})
        return "Не могу сохранить напоминание, оно не поставлено."

    def counts(self, wanted: bool) -> bool:
        """Whether it is on disk that the last seconds of this year are to be counted, or not."""
        year = datetime(datetime.fromtimestamp(self.now()).year + 1, 1, 1)
        return self.change({key for key in self.due if self.what(key) == countdown.WHAT}, {
            f"{year.isoformat()} once {countdown.WHAT}": year.timestamp() - countdown.EARLY_S
        } if wanted else None)

    def standing(self) -> str:
        return self.told() or NONE

    def today(self) -> str:
        """What is still due before midnight."""
        now = datetime.fromtimestamp(self.now())
        return self.told(datetime.combine(now + timedelta(days=1), datetime.min.time()).timestamp())

    def told(self, until: float = math.inf) -> str:
        now = datetime.fromtimestamp(self.now())
        kept = [f"{moments.spoken(datetime.fromtimestamp(due), self.often(key), now)}: "
                f"{self.what(key)}"
                for key, due in sorted(self.due.items(), key=lambda item: item[1]) if due < until]
        return f"Напомню {'; '.join(kept)}." if kept else ""

    @staticmethod
    def often(key: str) -> str:
        return key.split(" ", 2)[1].replace("once", "")

    @staticmethod
    def what(key: str) -> str:
        return key.split(" ", 2)[2]

    def chosen(self, about: str) -> set[str]:
        """Those that this is about: by their words, or by their time or only the day of that."""
        about = re.sub(r"^(?:о|об|обо|про|что|чтобы) ", "", about)
        found = {key for key in self.due if moments.stems(about) <= moments.stems(self.what(key))}
        what, at, _ = moments.understood(about, datetime.fromtimestamp(self.now()))
        if found or at is None:
            return found
        there = {key for key in self.due if moments.stems(what) <= moments.stems(self.what(key))}
        return {key for key in there if self.due[key] == at.timestamp()} or {
            key for key in there if datetime.fromtimestamp(self.due[key]).date() == at.date()}

    def move(self, phrase: str) -> str:
        now = datetime.fromtimestamp(self.now())
        what, at, every = moments.understood(phrase, now)
        chosen = self.chosen(re.sub(r" (?:на|с|со)$", "", what))
        if len(chosen) != 1:
            return f"{self.standing()} Какое перенести?" if chosen else self.standing()
        if at is None:
            return "На какое время перенести?"
        key = chosen.pop()
        every, words = every or self.often(key), self.what(key)
        self.change({key}, {f"{at.isoformat()} {every or 'once'} {words}": at.timestamp()})
        return f"Хорошо, напомню {moments.spoken(at, every, now)}: {words}."

    def cancel(self, about: str, every: bool) -> str:
        chosen = self.chosen(about)
        if not chosen:
            return ("Такого напоминания нет. " if self.due else "") + self.standing()
        if len({self.what(key) for key in chosen}) > 1 and not every:
            return f"{self.standing()} Какое удалить?"
        self.change(chosen)
        return ("Все напоминания удалены." if every
                else f"Удалила напоминание: {self.what(chosen.pop())}.")

    def run(self) -> None:
        """The clock, in a thread of its own."""
        unsure: Counter[str] = Counter()
        while not self.closing.wait(0.5):
            self.miss()
            for key, due in sorted(self.due.items(), key=lambda item: item[1]):
                if due > self.now() or self.busy() or self.closing.is_set():
                    break
                what = self.what(key)
                count = self.count if what == countdown.WHAT else None
                gone = count and self.now() > due + countdown.EARLY_S + countdown.LATE_S
                if gone or moments.rests(self.often(key), datetime.fromtimestamp(self.now())):
                    self.over({key})  # It is too late for this one.
                    break
                try:  # Nobody wants to hear a part of the countdown twice.
                    said = (count(datetime.fromisoformat(key.split()[0]).timestamp()) is not False
                            if count else self.tell(self.says.format(what)))
                except Exception as error:  # Whatever failed, it is tried again.
                    self.log(f"not {self.done}", error=type(error).__name__)
                    said = False
                unsure[key] += said is None
                if not said and unsure[key] < TRIES:
                    self.closing.wait(1 if count else RETRY_S)
                    break
                del unsure[key]
                self.log(self.done)
                if key in self.due:  # Not deleted meanwhile.
                    self.over({key})
