"""Timers and alarms that ring until somebody says «стоп» (docs/SMART_HOME.md).

Home Assistant understands timers and answers for them, but keeps them only in its memory;
alarms it does not know at all. Both are kept here, in a small file per station, and rung by
this program's own clock: neither a restart nor a hub that is away loses one. Alarms are also
understood and answered here, so only what is on disk is ever called set.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from alice_mcp import realtime_voice as rv

RING_S = 600.0  # As stock Alice's `alarmTimerTimeoutSec`: whoever is there has stopped it by then.
PAUSE_S = 1.5  # So long after a ring that could not sound comes the next one.
SOON_S = 15.0  # So long before it rings its light and the ear for «стоп» get ready.
PHRASE_S = 20.0  # A ring waits while somebody talks to the station, but never longer.
ECHO_S = 5.0  # The «стоп» that ended a ring may arrive once more, through the hub.
LATE_S = 3600.0  # What came due while this program was down still rings, if not later than this.
GRACE_S = 2.0  # The hub reports the end of its timers. Without it they ring this much later.
MOST = 100  # As stock Alice's `alarmCountLimit`.
ALARM = "alarm "  # Begins the key of an alarm. The key of a timer is the hub's id for it.

# A lone «стоп» is often written «сток». «Выключи свет» must not end a ring.
STOP = re.compile(r"\b(?:сто[пк]|хватит|замолчи|прекрати|остановись|выключись)\b"
                  r"|^(?:вега |vega )?(?:выключи|отключи|останови|отмени|убери)"
                  r"(?: таймер| будильник| звук| сигнал)?$")
CANCEL = {"отмени", "отключи", "выключи", "удали", "убери", "сними", "сбрось"}
ASK = {"какие", "какой", "сколько", "когда", "есть", "стоит", "стоят", "покажи", "проверь"}
PLAIN = {"вега", "vega", "поставь", "заведи", "включи", "установи", "сделай", "разбуди", "меня",
         "мне", "еще", "будильник", "будильники", "все", "мой", "мои", "на", "в", "завтра",
         "сегодня", "пожалуйста"}
HINT = ("Не поняла, будильник не изменён. Я ставлю его на одно время, "
        "например: поставь будильник на семь тридцать утра.")
HOURS = ("двенадцать", "час", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять",
         "десять", "одиннадцать")
HALF = ("первого", "второго", "третьего", "четвертого", "пятого", "шестого", "седьмого",
        "восьмого", "девятого", "десятого", "одиннадцатого", "двенадцатого")
BEFORE = {"пяти": 5, "десяти": 10, "четверти": 15, "пятнадцати": 15, "двадцати": 20}
NAMES = {number: word for word, number in (rv.UNITS | rv.TEENS | rv.TENS).items()}


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold().replace("ё", "е"))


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
    if words[:1] == ["час"]:
        words = ["один", *words[1:]]
    if not {"час", "часа", "часов"}.isdisjoint(words):  # Otherwise «пять минут» stays a duration.
        words = [word for word in words if not re.fullmatch("час(а|ов)?|минут[аы]?", word)]
    half = re.fullmatch(r"(?:половин[ауе]|пол) ?(\w+)", " ".join(words))
    if half and half[1] in HALF:
        words = [*_spell(HALF.index(half[1])).split(), "тридцать"]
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
        return divmod((hour * 60 + minute - early) % 1440, 60)
    return None


def _spell(number: int) -> str:
    return NAMES.get(number) or f"{NAMES[number // 10 * 10]} {NAMES[number % 10]}"


def hours(at: datetime) -> str:
    """«семь тридцать утра»: in words, whatever the voice makes of digits."""
    return " ".join([
        HOURS[at.hour % 12],
        *(["ноль"] if 0 < at.minute < 10 else []), *([_spell(at.minute)] if at.minute else []),
        "ночи" if at.hour < 4 else "утра" if at.hour < 12 else "дня" if at.hour < 17 else "вечера"])


def spoken(at: datetime, now: datetime) -> str:
    """«завтра, семь тридцать утра»."""
    return ("сегодня, " if at.date() == now.date() else "завтра, ") + hours(at)


def saved(path: Path, content: object) -> bool:
    """Whether it is on disk now, whole: a power cut must not leave an empty file."""
    draft = path.with_suffix(".new")
    try:
        with draft.open("w") as file:
            json.dump(content, file)
            file.flush()
            os.fsync(file.fileno())
        draft.replace(path)
    except OSError:
        return False
    return True


class Kept:
    """What one station must not forget, by name and time, in a small private file."""

    def __init__(self, path: Path, log: Callable[..., None], now: Callable[[], float],
                 late: float) -> None:
        self.path, self.log, self.now = path, log, now
        self.lock = threading.Lock()
        self.due: dict[str, float] = {}  # Replaced, never changed: any thread may read it.
        try:
            known = {key: float(due) for key, due in json.loads(path.read_text()).items()}
            self.due = {key: due for key, due in known.items() if due > now() - late}
            if len(self.due) < len(known):
                log("came due too long ago", count=len(known) - len(self.due))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError):
            log("unreadable", file=path.name)

    def change(self, drop: set[str], add: dict[str, float] | None = None) -> bool:
        """Whether it is on disk. If not it is due all the same, but not after a restart."""
        with self.lock:
            self.due = {key: due for key, due in self.due.items() if key not in drop} | (add or {})
            if saved(self.path, self.due):
                return True
            self.log("not saved", file=self.path.name)
            return False


class Alarms(Kept):
    """What one station has to ring for, and the ringing.

    `play` rings once on that station, and is told for how long an alarm has rung, or None for a
    timer; `silence` ends that sound. `attentive` has its light and its ear ready from shortly
    before, `hear` tells what was said there in the last seconds, `busy` whether somebody is
    talking with it right now.
    """

    def __init__(self, path: Path, play: Callable[[float | None], object],
                 silence: Callable[[], None],
                 attentive: Callable[[], AbstractContextManager[None]], hear: Callable[[], str],
                 busy: Callable[[], bool], log: Callable[..., None], closing: threading.Event,
                 now: Callable[[], float] = time.time) -> None:
        super().__init__(path, log, now, LATE_S)
        self.play, self.silence, self.attentive = play, silence, attentive
        self.hear, self.busy = hear, busy
        self.closing = closing
        self.hushed = -ECHO_S

    def timer(self, kind: str, data: dict[str, Any]) -> None:
        """What the hub reports of its timers."""
        # shortcut: a hub that restarted has forgotten them: they ring, but can no longer be
        # cancelled or asked for; understand timers here as well if that happens often.
        key, left = data["id"], data.get("total_seconds", 0)
        if (type(key) is not str or type(left) is not int or not 0 <= left <= 10**6
                or key not in self.due and len(self.due) >= MOST):
            raise ValueError
        if kind == "timer-cancelled" or not data.get("is_active", True):
            self.change({key})  # Paused: it is reported anew when it goes on.
        else:
            wait = 0 if kind == "timer-finished" else left + GRACE_S
            self.change(set(), {key: self.now() + wait})

    def said(self, text: str) -> str | None:
        """The answer to a phrase, "" if it needs none, None if the hub is to answer it."""
        words = _words(text)
        if (STOP.search(" ".join(words))
                and (self.ringing or time.monotonic() - self.hushed < ECHO_S)):
            if self.ringing:
                self.hush("stopped through the hub")
            return ""
        if not any(word.startswith(("будильник", "разбуди")) for word in words):
            return None
        rest = [word for word in words if word not in PLAIN | CANCEL]
        at = clock(rest)
        if at is None and rest and ASK.isdisjoint(words):
            return HINT
        if not CANCEL.isdisjoint(words):
            return self.cancel(at, "все" in words)
        if at is not None:
            return self.add(*at, "завтра" in words)
        return self.standing() if rest else HINT

    def standing(self) -> str:
        now = datetime.fromtimestamp(self.now())
        alarms = [spoken(at, now) for at in self.alarms().values()]
        return f"Стоит: {'; '.join(alarms)}." if alarms else "На этой станции будильников нет."

    def alarms(self) -> dict[str, datetime]:
        return {key: datetime.fromtimestamp(due) for key, due in
                sorted(self.due.items(), key=lambda item: item[1]) if key.startswith(ALARM)}

    def add(self, hour: int, minute: int, tomorrow: bool) -> str:
        now = datetime.fromtimestamp(self.now())
        at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if at <= now or tomorrow and now.hour >= 4:  # At night «завтра» is still this morning.
            at += timedelta(days=1)
        key = ALARM + at.isoformat()
        if self.change(set(), {key: at.timestamp()}):
            return f"Будильник на {spoken(at, now)}."
        self.change({key})
        return "Не могу сохранить будильник, он не поставлен."

    def cancel(self, wanted: tuple[int, int] | None, every: bool) -> str:
        stand = self.alarms()
        chosen = {key: at for key, at in stand.items()
                  if wanted in (None, (at.hour, at.minute))}
        if not chosen:
            return ("Такого будильника нет. " if stand else "") + self.standing()
        if len(chosen) > 1 and not every:
            return f"{self.standing()} Скажите, какой отменить, или: отмени все будильники."
        self.change(set(chosen))
        if every:
            return "Все будильники отменены."
        (at,) = chosen.values()
        return f"Отменён будильник на {spoken(at, datetime.fromtimestamp(self.now()))}."

    @property
    def ringing(self) -> set[str]:
        """The keys of all that rings now."""
        return {key for key, due in self.due.items() if due <= self.now()}

    @property
    def soon(self) -> bool:
        return any(due <= self.now() + SOON_S for due in self.due.values())

    def hush(self, why: str) -> None:
        """Ends what rings now; what is due later stays."""
        self.log(why)
        self.hushed = time.monotonic()
        self.change(self.ringing)
        self.silence()

    def run(self) -> None:
        """The clock, in a thread of its own."""
        while not self.closing.wait(0.2):
            if self.soon:
                with self.attentive():
                    while self.soon and not self.closing.wait(0.02):
                        if self.ringing:
                            self.ring()

    def ring(self) -> None:
        """Over and over, until somebody says «стоп», but never for ever."""
        self.log("ringing")
        began = time.monotonic()
        while (ringing := self.ringing) and not self.closing.is_set():
            elapsed = time.monotonic() - began
            if elapsed > RING_S:
                return self.hush("nobody stopped it")
            try:
                self.play(elapsed if all(key.startswith(ALARM) for key in ringing) else None)
                threading.Thread(target=self.listen, daemon=True).start()
                spoken = time.monotonic()
                while self.ringing and self.busy() and time.monotonic() - spoken < PHRASE_S:
                    if self.closing.wait(0.05):
                        return
            except Exception as error:  # Whatever failed, the next ring may be heard.
                self.log("ring failed", error=type(error).__name__)
            self.closing.wait(began + elapsed + PAUSE_S - time.monotonic())

    def listen(self) -> None:
        """What was said over the last ring: the ear beside it knows fewer words. The next one
        does not wait for this."""
        try:
            stop = STOP.search(" ".join(_words(self.hear())))
        except Exception as error:
            self.log("not heard", error=type(error).__name__)
        else:
            if stop and self.ringing:
                self.hush("stopped")
