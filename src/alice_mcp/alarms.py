"""Timers and alarms that ring until somebody says «стоп» (docs/SMART_HOME.md).

Home Assistant keeps its timers only in memory, and alarms it does not know at all. Both are
understood, answered and kept here, in a small file per station, and rung by this program's own
clock: neither a restart nor a hub that is away loses one.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from datetime import datetime, timedelta
from pathlib import Path

from alice_mcp import loudness, moments, timers

RING_S = 600.0  # As stock Alice's `alarmTimerTimeoutSec`: whoever is there has stopped it by then.
PAUSE_S = 1.5  # So long after a ring that could not sound comes the next one.
HEAR_S, HEARS_S = 0.5, 2.0  # So often it is asked what was said so lately.
SOON_S = 15.0  # So long before it rings its light and the ear for «стоп» get ready.
PHRASE_S = 20.0  # A ring waits while somebody talks to the station, but never longer.
ECHO_S = 5.0  # The «стоп» that ended a ring may arrive once more, as a phrase.
LATE_S = 3600.0  # What came due while this program was down still rings, if not later than this.
MOST = 100  # As stock Alice's `alarmCountLimit`.
ALARM = "alarm "  # Begins the key of an alarm; then come its time and how often it comes.
LOUDEST = "loudest "  # An entry that is never due: the level to which an alarm rises.
SNOOZE_S = 600  # «Дай поспать».

# A lone «стоп» is often written «сток». «Выключи свет» must not end a ring.
STOP = re.compile(r"\b(?:сто[пк]|хватит|замолчи|прекрати|остановись|выключись)\b"
                  r"|^(?:вега |vega )?(?:выключи|отключи|останови|отмени|убери)"
                  r"(?: таймер| будильник| звук| сигнал)?$")
CANCEL = {"отмени", "отключи", "выключи", "удали", "убери", "сними", "сбрось"}
ASK = {"какие", "какой", "сколько", "когда", "есть", "стоит", "стоят", "покажи", "проверь"}
PLAIN = {"вега", "vega", "поставь", "заведи", "включи", "установи", "сделай", "создай", "добавь",
         "разбуди", "разбудить", "разбудишь", "меня", "мне", "нас", "еще", "один", "все", "всех",
         "мой", "мои", "пожалуйста", "переведи", "перенеси", "передвинь", "измени"}
DAY = re.compile(rf"\b(?:завтра|послезавтра|числа|{'|'.join(moments.DAYS + moments.MONTHS)})\b")
MOVE = {"переведи", "перенеси", "передвинь", "измени"}
SNOOZE = re.compile(r"\b(?:дай|можно|хочу)\b.*\b(?:поспать|полежать)\b"
                    r"|\bразбуди\w* .*(?:позже|через)\b"
                    r"|^(?:вега |vega )?(?:ну )?(?:дай |давай |можно )?(?:мне )?еще (?:\w+ ){0,3}"
                    r"(?:минут\w*|полчас\w*|час\w*|чуть чуть|немно\w+|чуток)$")
NONE = "На этой станции будильников нет."
UNSAVED = "Не могу сохранить будильник, он не поставлен."


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold().replace("ё", "е"))


def _often(key: str) -> str:
    """How often this alarm comes: «» is once."""
    return key[len(ALARM):].partition(" ")[2]


def saved(path: Path, content: object) -> bool:
    """Whether it is on disk now, whole: a power cut must not leave an empty file."""
    draft = path.with_suffix(".new")
    try:
        with draft.open("w") as file:
            draft.chmod(0o600)  # Nobody else's to read.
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
        self.path, self.log, self.now, self.late = path, log, now, late
        self.lock = threading.Lock()
        self.due: dict[str, float] = {}  # Replaced, never changed: any thread may read it.
        try:
            self.due = {key: float(due) for key, due in json.loads(path.read_text()).items()}
            self.miss()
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

    def miss(self) -> None:
        if missed := {key for key, due in self.due.items() if due <= self.now() - self.late}:
            self.log("came due too long ago", count=len(missed))
            self.over(missed)

    def over(self, keys: set[str]) -> bool:
        """These have had their time. What comes again is due then."""
        now, again = datetime.fromtimestamp(self.now()), {}
        for key in keys:
            if match := re.match(r"(?:alarm )?(\d{4}-\S+) (day|week|month|year|\d+)\b", key):
                first = datetime.fromisoformat(match[1])
                again[key] = moments.following(first, match[2], now).timestamp()
        return self.change(keys, again)


class Alarms(Kept):
    """What one station has to ring for, and the ringing.

    `play` rings once on that station, and is told for how long an alarm has rung, or None for a
    timer; `silence` ends that sound. `attentive` has its light and its ear ready from shortly
    before, `hear` tells what was said there in the last so many seconds, `busy` whether somebody
    is talking with it right now.
    """

    def __init__(self, path: Path, play: Callable[[float | None], object],
                 silence: Callable[[], None],
                 attentive: Callable[[], AbstractContextManager[None]],
                 hear: Callable[[float], str], busy: Callable[[], bool],
                 log: Callable[..., None], closing: threading.Event,
                 now: Callable[[], float] = time.time) -> None:
        super().__init__(path, log, now, LATE_S)
        self.play, self.silence, self.attentive = play, silence, attentive
        self.hear, self.busy = hear, busy
        self.closing = closing
        self.hushed = -ECHO_S

    def said(self, text: str) -> str | None:
        """The answer to a phrase, "" if it needs none, None if the hub is to answer it. After a
        question the phrase may be said again with the reply behind it."""
        words = _words(text)
        phrase = " ".join(words)
        if STOP.search(phrase):
            if self.ringing:
                self.hush("stopped by a phrase")
                return ""
            if (time.monotonic() - self.hushed < ECHO_S
                    and not re.search("таймер|будильник", phrase)):
                return ""
        now = datetime.fromtimestamp(self.now())
        rings = any(key.startswith(ALARM) for key in self.ringing)
        if rings and SNOOZE.search(phrase):
            seconds = (moments.duration(phrase) or (SNOOZE_S, ""))[0]
            self.hush("snoozed")
            return (f"Хорошо, разбужу через {moments.length(seconds)}."
                    if self.add(now + timedelta(seconds=seconds), "") else UNSAVED)
        named = " ".join(words[words[:1] in (["вега"], ["vega"]):])
        if (answer := timers.said(self, named)) is not None:
            return answer
        if not any(word.startswith(("будильник", "разбуд")) for word in words):
            return None
        rest = " ".join(word for word in words if word not in PLAIN | CANCEL
                        and not word.startswith("будильник"))
        if re.search(r"громкост\w* (?:(?:у|для|звука) )*будильник|будильник (?:по)?(?:громче|тише)"
                     r"|(?:громче|тише) будильник", phrase):
            return self.volume(rest)
        if re.search(r"стандартн\w+|как(?:ая|ой) (?:музыка|мелодия|звук|сигнал)", phrase):
            return "На будильнике стандартный звук."
        what, at, every = moments.understood(rest, now, alarm=True)
        if not CANCEL.isdisjoint(words):
            rest = re.sub(r"\bзавтрашн\w+", "завтра", rest)
            day = now if "сегодня" in words else None if every or not DAY.search(
                rest) else moments.understood(rest, now)[1]
            return self.cancel(at, "все" in words, day, every)
        stand = self.alarms()
        if "осталось" in words and stand:
            left = round(min(stand.values()).timestamp() - self.now())
            return f"До будильника {moments.length(left, within=True)}."
        if not ASK.isdisjoint(words):
            return self.standing()
        if set(what.split()) - {"на", "в", "с", "к"}:
            return None  # Music, or something else that is not known here.
        if at is None:
            return "На какое время поставить будильник?"
        old: set[str] = set()
        if rings:
            self.hush("moved")
        elif not MOVE.isdisjoint(words) and stand:
            if len(stand) > 1:
                return f"{self.standing()} Отмените ненужный и поставьте новый."
            old = set(stand)
            every = every or _often(*old)
        if not self.add(at, every, old):
            return UNSAVED
        return f"Разбужу {moments.spoken(at, every, now)}."

    def standing(self) -> str:
        now = datetime.fromtimestamp(self.now())
        alarms = [moments.spoken(at, _often(key), now) for key, at in self.alarms().items()]
        return f"Разбужу {'; '.join(alarms)}." if alarms else NONE

    def tonight(self) -> str:
        """When somebody who goes to bed now will be woken, if at all."""
        now = datetime.fromtimestamp(self.now())
        at = next(iter(self.alarms().values()), None)
        return (f"Разбужу {moments.spoken(at, '', now)}."
                if at is not None and at - now < timedelta(hours=14) else "")

    def alarms(self) -> dict[str, datetime]:
        return {key: datetime.fromtimestamp(due) for key, due in
                sorted(self.due.items(), key=lambda item: item[1]) if key.startswith(ALARM)}

    def add(self, at: datetime, every: str, instead: Iterable[str] = ()) -> bool:
        key = f"{ALARM}{at.isoformat()} {every}".rstrip()
        old = {key: self.due[key] for key in instead}
        if len(self.due) < MOST and self.change(set(old), {key: at.timestamp()}):
            return True
        self.change({key}, old)
        return False

    def cancel(self, wanted: datetime | None, every: bool, day: datetime | None = None,
               often: str = "") -> str:
        stand = self.alarms()
        chosen = {key: at for key, at in stand.items()
                  if (wanted is None or (at.hour, at.minute) == (wanted.hour, wanted.minute))
                  and (day is None or at.date() == day.date())
                  and (not often or often == _often(key))}
        if not chosen:
            return ("Такого будильника нет. " if stand else "") + self.standing()
        if len(chosen) > 1 and not every:
            return f"{self.standing()} Какой отменить?"
        now = datetime.fromtimestamp(self.now())
        names = [moments.spoken(at, _often(key) if day is None else "", now)
                 for key, at in chosen.items()]
        # «По будням», but not tomorrow: only that one.
        self.change(set(chosen), {key: moments.following(at, _often(key), at).timestamp()
                                  for key, at in chosen.items() if day and _often(key)})
        if len(names) == 1:
            return f"Будильник {names[0]} отменён."
        return ("Все будильники отменены." if len(chosen) == len(stand) and day is None
                else f"Будильники {' и '.join(names)} отменены.")

    @property
    def loudest(self) -> int:
        """The level to which an alarm rises, 7 if nobody has chosen another."""
        return next((int(key[len(LOUDEST):]) for key in self.due if key.startswith(LOUDEST)),
                    loudness.LAST)

    def volume(self, phrase: str) -> str:
        """«Поставь громкость будильника на пять», «будильник погромче»."""
        found = re.search(rf"\b(?:(?:по)?(?:громче|тише)|максим\w+|минимум|{moments.COUNT})(?!\w)",
                          phrase)
        if found:
            said = found[0].removeprefix("по")
            level = {"громче": min(self.loudest + 1, 10), "тише": max(self.loudest - 1, 1),
                     "минимум": 1}.get(said) or (10 if said.startswith("макс") else int(
                         moments.NUMBERS.get(said, said)))
            if not 1 <= level <= 10:
                return "Громкость будильника бывает от одного до десяти."
            self.change({key for key in self.due if key.startswith(LOUDEST)},
                        {f"{LOUDEST}{level}": math.inf})
        return f"Громкость будильника {moments._spell(self.loudest)}."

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
        self.over(self.ringing)
        self.silence()

    def run(self) -> None:
        """The clock, in a thread of its own."""
        while not self.closing.wait(0.2):
            if self.soon:
                with self.attentive():
                    while self.soon and not self.closing.wait(0.02):
                        if self.ringing:
                            over = threading.Event()
                            threading.Thread(target=self.listen, args=(over,), daemon=True).start()
                            self.ring()
                            over.set()

    def ring(self) -> None:
        """Over and over, until somebody says «стоп», but never for ever."""
        self.log("ringing")
        came, began = time.monotonic(), None
        while (ringing := self.ringing) and not self.closing.is_set():
            now = time.monotonic()
            elapsed = 0.0 if began is None else now - began  # A station that is off has not rung.
            if elapsed > RING_S or began is None and now - came > LATE_S:
                return self.hush("nobody stopped it")
            try:
                self.play(elapsed if all(key.startswith(ALARM) for key in ringing) else None)
                began = now if began is None else began
                spoken = time.monotonic()
                while self.ringing and self.busy() and time.monotonic() - spoken < PHRASE_S:
                    if self.closing.wait(0.05):
                        return
            except Exception as error:  # Whatever failed, the next ring may be heard.
                self.log("ring failed", error=type(error).__name__)
            self.closing.wait(now + PAUSE_S - time.monotonic())

    def listen(self, over: threading.Event) -> None:
        """What is said while it rings: the ear beside it knows fewer words, and misses many a
        «стоп» over that sound."""
        began, fails = time.monotonic(), False
        while not over.wait(HEAR_S):
            if not self.ringing:
                began = time.monotonic()  # The «стоп» that ended one does not end the next.
            if not self.ringing or self.busy():
                continue
            try:
                said = self.hear(min(time.monotonic() - began, HEARS_S))
            except Exception as error:
                if not fails:
                    self.log("not heard", error=type(error).__name__)
                fails = True
            else:
                if STOP.search(" ".join(_words(said))) and self.ringing:
                    self.hush("stopped")
