"""The phase of the moon on a day, and when the next full or new moon is: it only takes the date."""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime, timedelta
from fractions import Fraction

from alice_mcp import moments, sums

NEW, FULL = 0, 2  # Quarters of a month since the new moon.
_NEW_MOON, _MONTH = datetime(2000, 1, 6, 14, 20, 37, tzinfo=UTC), 29.530588861
_AT = ("новолуние", "первая четверть", "полнолуние", "последняя четверть")
# Days that the moon is late, for the sine of so many times the mean anomalies of the sun and of
# the moon and of the moon's distance from the node: J. Meeus, «Astronomical Algorithms», 49.
_LATE = {
    NEW: ((-.4072, 0, 1, 0), (.17241, 1, 0, 0), (.01608, 0, 2, 0), (.01039, 0, 0, 2),
          (.00739, -1, 1, 0), (-.00514, 1, 1, 0), (.00208, 2, 0, 0), (-.00111, 0, 1, -2)),
    FULL: ((-.40614, 0, 1, 0), (.17302, 1, 0, 0), (.01614, 0, 2, 0), (.01043, 0, 0, 2),
           (.00734, -1, 1, 0), (-.00515, 1, 1, 0), (.00209, 2, 0, 0), (-.00111, 0, 1, -2)),
    1: ((-.62801, 0, 1, 0), (.17172, 1, 0, 0), (-.01183, 1, 1, 0), (.00862, 0, 2, 0),
        (.00804, 0, 0, 2), (.00454, -1, 1, 0), (.00204, 2, 0, 0), (-.0018, 0, 1, -2))}
_FULL, _NEW = r"(?:полнолуни[ея]|полн(?:ая|ой) лун[аы])", r"(?:новолуни[ея]|нов(?:ая|ой) лун[аы])"
_NEXT = r"(?:следующ|ближайш)(?:ее|ая|его|ей) "
_WHEN = re.compile(rf"(?:сколько (?:еще )?(?:осталось )?(?:дней )?(?:осталось )?до"
                   rf"|(?:когда|скоро(?: ли)?)(?: у нас| будет| наступит)*"
                   rf"|как(?:ого|ое) (?:будет )?числ[ао]) (?:{_NEXT})?(?:(?P<full>{_FULL})|{_NEW})")
_IS_IT = re.compile(rf"(?P<day>сегодня|сейчас|завтра|послезавтра) (?:будет )?"
                    rf"(?:(?P<full>{_FULL})|{_NEW})")
_WHICH = re.compile(r"\b(?:какая|в какой|какова|фаз[ае]|растет|растущая|убывает|убывающая)\b")
_ASKS = re.compile(r"\b(?:какая|в какой|какова|фаз[ае]|растет|растущая|убывает|убывающая|или"
                   r"|лун[аые]|сейчас|сегодня|вечером|ночью|будет|ли|на)\b")


def quarter(number: int) -> datetime:
    """When that quarter since the new moon of January 2000 begins, to some minutes: every fourth
    from 0 on is a new moon."""
    k = number / 4
    centuries = k / 1236.85
    sun, own, node = (math.radians(at + each * k) for at, each in (
        (2.5534, 29.1053567), (201.5643, 385.81693528), (160.7108, 390.67050284)))
    kind, fading = number % 4, 1 - 0.002516 * centuries
    days = _MONTH * k + 0.00015437 * centuries ** 2
    days += sum(late * fading ** abs(suns) * math.sin(suns * sun + moons * own + nodes * node)
                for late, suns, moons, nodes in _LATE[kind if kind in _LATE else 1])
    if kind % 2:
        days += (2 - kind) * (0.00306 - 0.00038 * fading * math.cos(sun) + 0.00026 * math.cos(own))
    return _NEW_MOON + timedelta(days=days)


def last(at: datetime) -> int:
    """The number of the last quarter that has begun by then."""
    number = int((at.astimezone(UTC) - _NEW_MOON).days / _MONTH * 4) + 2
    while quarter(number) > at.astimezone(UTC):
        number -= 1
    return number


def _on(at: datetime, now: datetime) -> str:
    """«7 января, в четверг, через 8 дней»."""
    days = (at.date() - now.date()).days
    if 0 <= days < 3:
        return ("сегодня", "завтра", "послезавтра")[days]
    name = moments.DAYS[at.weekday()]
    return (f"{at.day} {moments.MONTHS[at.month - 1]}, {'во' if name.startswith('вт') else 'в'} "
            f"{name}, через {sums.amount(Fraction(days), sums.DAY)}")


def _next(kind: int, now: datetime) -> datetime:
    """The next new or full moon, or the one of today."""
    number = last(now.replace(hour=0, minute=0))
    while number % 4 != kind or quarter(number).astimezone().date() < now.date():
        number += 1
    return quarter(number).astimezone()


def answer(said: str, now: datetime) -> str | None:
    """«Какая сегодня луна», «когда полнолуние», «какая луна на Новый год», None if that is about
    something else. `now` and all that is told are the time of this computer."""
    phrase = sums.BEFORE.sub("", said.replace("ё", "е"), count=1).strip()
    if when := _WHEN.fullmatch(phrase):
        at = _next(FULL if when["full"] else NEW, now)
        return f"{_AT[FULL if when['full'] else NEW]} {_on(at, now)}.".capitalize()
    if is_it := _IS_IT.fullmatch(phrase):
        at, day = _next(kind := FULL if is_it["full"] else NEW, now), is_it["day"]
        if (at.date() - now.date()).days == {"завтра": 1, "послезавтра": 2}.get(day, 0):
            return f"Да, {'сегодня' if day == 'сейчас' else day}."
        return f"Нет, {_AT[kind]} {_on(at, now)}."
    if not (_WHICH.search(phrase) and re.search(r"\bлун[аые]\b", phrase)):
        return None
    if day := " ".join(_ASKS.sub(" ", phrase).split()):
        then = sums._date(day, now) or sums._date(day.partition(" ")[2], now)  # «В новый год».
        if then is None:
            return None
        now, today = then.replace(hour=21), now
    else:
        today = now
    number = last(now)
    begin, end = quarter(number), quarter(number + 1)
    phase = number % 4
    turn = math.pi / 2 * (phase + (now.astimezone(UTC) - begin) / (end - begin))
    share = sums.amount(Fraction(round(50 - 50 * math.cos(turn))), "процент|процента|процентов")
    lit = f"освещена на {share}"
    for kind, at in ((phase, begin), ((phase + 1) % 4, end)):
        if at.astimezone().date() == now.date():
            if kind in {NEW, FULL}:
                return f"{_AT[kind].capitalize()}."
            phase, lit = kind, f"{_AT[kind]}, освещена наполовину"
    grows = phase < FULL
    kind = FULL if grows else NEW
    return (f"{'Растущая' if grows else 'Убывающая'} луна, {lit}. "
            f"{_AT[kind].capitalize()} {_on(_next(kind, now), today)}.")
