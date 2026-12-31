"""What is near the home and whether it is open: «где ближайшая аптека», «какие кафе рядом»
(docs/SMART_HOME.md).

The file is made by scripts/places.py from OpenStreetMap, for a whole city at once. Where in it the
home is only this program knows: nobody is asked anything, and nothing of it is logged. Whatever
names more than a kind of place and «рядом» is somebody else's question.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from fractions import Fraction
from functools import cache
from math import cos, hypot, radians
from pathlib import Path
from typing import NamedTuple

from alice_mcp import moments, sums


class Kind(NamedTuple):
    said: str  # How people call it, in any case.
    ends: str  # The gender, as in _ENDS.
    one: str
    many: str
    of: tuple[str, ...]  # What it is called in the file.


_STOP = "останов(?:ка|ки|ку|ке|ок)"
_SHOP = "магазин(?:а|у|е|ы|ов|чик)?"
KINDS = {
    "pharmacy": Kind("аптек[аиуе]?", "f", "аптека", "аптеки", ("pharmacy",)),
    "supermarket": Kind("супермаркет(?:а|у|е|ы|ов)?", "m", "супермаркет", "супермаркеты",
                        ("supermarket",)),
    "grocery": Kind(rf"(?:продуктов\w+ )?{_SHOP}|продуктовый", "m", "продуктовый магазин",
                    "продуктовые магазины", ("supermarket", "convenience")),
    "atm": Kind("банкомат(?:а|у|е|ы|ов)?", "m", "банкомат", "банкоматы", ("atm",)),
    "cafe": Kind("кафе|кафешк[аиуе]|кофейн[яиюе]|кофеен", "n", "кафе", "кафе", ("cafe",)),
    "restaurant": Kind("ресторан(?:а|у|е|ы|ов|чик)?", "m", "ресторан", "рестораны",
                       ("restaurant",)),
    "bakery": Kind("пекарн[яиюе]|пекарен|булочн(?:ая|ую|ой|ые|ых)", "f", "пекарня", "пекарни",
                   ("bakery",)),
    "post": Kind(r"почт[аыуе]|почтов\w+ отделени[ея]|отделени[ея] почты", "f", "почта", "почты",
                 ("post_office",)),
    "clinic": Kind("поликлиник[аиуе]?", "f", "поликлиника", "поликлиники", ("clinic",)),
    "hospital": Kind("больниц[аыуе]?", "f", "больница", "больницы", ("hospital",)),
    "fuel": Kind("(?:авто|бензо)?заправ(?:к[аиуе]|ок)|бензоколонк[аиуе]|азс", "f", "заправка",
                 "заправки", ("fuel",)),
    "hairdresser": Kind("парикмахерск(?:ая|ую|ой|ие|их)", "f", "парикмахерская", "парикмахерские",
                        ("hairdresser",)),
    "vet": Kind(r"ветеринар(?:а|ы|ов)?|ветеринарн\w+(?: клиник[аиуе])?|ветклиник[аиуе]", "f",
                "ветеринарная клиника", "ветеринарные клиники", ("veterinary",)),
    "pet": Kind(rf"зоо ?{_SHOP}", "m", "зоомагазин", "зоомагазины", ("pet",)),
    "florist": Kind(rf"цвет(?:ы|ов)|цветочн(?:ый|ого|ые|ых)(?: {_SHOP})?|{_SHOP} цветов", "m",
                    "цветочный магазин", "цветочные магазины", ("florist",)),
    "hardware": Kind(rf"хозяйственн(?:ый|ого|ые|ых)(?: {_SHOP})?|хозмаг", "m",
                     "хозяйственный магазин", "хозяйственные магазины", ("hardware",)),
    "park": Kind("парк(?:а|и|у|е|ов)?", "m", "парк", "парки", ("park",)),
    "playground": Kind("детск(?:ая|ую|ой|ие|их) площад(?:ка|ки|ку|ке|ок)", "f",
                       "детская площадка", "детские площадки", ("playground",)),
    "stop": Kind(_STOP, "f", "остановка", "остановки", ("bus_stop", "tram_stop")),
    "bus": Kind(rf"автобусн\w+ {_STOP}|{_STOP} автобус(?:а|ов)", "f", "автобусная остановка",
                "автобусные остановки", ("bus_stop",)),
    "tram": Kind(rf"трамвайн\w+ {_STOP}|{_STOP} трамва(?:я|ев)", "f", "трамвайная остановка",
                 "трамвайные остановки", ("tram_stop",))}
TIMELESS = {"park", "playground", "stop", "bus", "tram"}  # Nobody asks when they are open.
_ENDS = {"f": ("ая", "ая", "а"), "m": ("ий", "ый", ""), "n": ("ее", "ое", "о")}

_NEAR = (r"(?:самы?[йяео]?\w? )?ближайш\w+|рядом|поблизости|недалеко|неподалеку"
         r"|по соседству|(?:около|возле) (?:дома|нас|меня)|(?:где|есть)(?: ли)? (?:тут|здесь)")
_OPEN, _ROUND = r"работа(?:ет|ют)|открыт[аоы]?", r"круглосуточн\w+"
_ASKS = "где|как(?:ая|ой|ое|ие|ую)|есть|сейчас|сегодня|еще"
_UNTIL = "до скольки|до какого (?:часа|времени)|во сколько|когда"
_TURNS = "(?:за|от)кр(?:ыва|о)[ею]тся"
_REST = (r"а|и|ну|вега|скажи|подскажи|найди|покажи|назови|посоветуй|пожалуйста|мне|нам|ли|тут"
         r"|здесь|у нас|(?:с|к) (?:дом[оу]м?|нами?)|от (?:дома|нас)|он[аои]?|находится|находятся"
         r"|нуж(?:ен|на|но|ны)|ищу|можно|купить|(?:ты )?(?:не )?знаешь")
_AROUND = rf"(?:(?:{_NEAR}|{_OPEN}|{_ROUND}|{_ASKS}|{_UNTIL}|{_TURNS}|{_REST})(?: |$))*"
_ASKED = {name: re.compile(rf"{_AROUND}(?:{kind.said})(?: |$){_AROUND}")
          for name, kind in KINDS.items()}
MORE = " а еще"  # Behind a question as often as somebody has asked for another one (wishes.py).


class Question(NamedTuple):
    kind: str
    sort: str = ""  # Only what is «open» now, or «round» the clock.
    many: bool = False
    more: int = 0


def asked(words: str) -> Question | None:
    """What kind of place these words look for near the home, None if they say anything else."""
    phrase = words
    while phrase.endswith(MORE):
        phrase = phrase.removesuffix(MORE)
    kind = next((name for name, about in _ASKED.items() if about.fullmatch(phrase)), None)
    near, opens, turns, always, asks, until = (
        re.search(rf"\b(?:{those})\b", phrase)
        for those in (_NEAR, _OPEN, _TURNS, _ROUND, _ASKS, _UNTIL))
    if kind is None or not (near or always or opens and asks or (opens or turns) and until):
        return None
    return Question(kind, "round" if always else "open" if opens and not until else "",
                    bool(re.search(r"\b(?:какие|ближайши[ех])\b", phrase)),
                    (len(words) - len(phrase)) // len(MORE))


# The common part of https://wiki.openstreetmap.org/wiki/Key:opening_hours.
_DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su", "PH")
_DAY, _SPAN = f"(?:{'|'.join(_DAYS)})", r"\d\d?:[0-5]\d ?- ?\d\d?:[0-5]\d"
_RULE = re.compile(rf" ?(?P<days>{_DAY}(?: ?[-,] ?{_DAY})*)? ?"
                   rf"(?P<times>{_SPAN}(?: ?, ?{_SPAN})*|off|closed) ?(?P<end>[;,]|$)")
HOLIDAY, DAY = _DAYS.index("PH"), 24 * 60


def _week(hours: str) -> dict[int, list[tuple[int, int]]] | None:
    """From which minute to which on each day; None if there is more in it than is known here."""
    hours = "Mo-Su,PH 00:00-24:00" if hours == "24/7" else " ".join(hours.split())
    week: dict[int, list[tuple[int, int]]] = {}
    at, adds = 0, False
    while at < len(hours):
        if (rule := _RULE.match(hours, at)) is None:
            return None
        spans = []
        for times in re.findall(_SPAN, rule["times"]):
            hour, minute, last, end = map(int, re.findall(r"\d+", times))
            start, end = hour * 60 + minute, last * 60 + end
            if start > DAY or end > 2 * DAY:
                return None
            spans.append((start, end + DAY * (end <= start)))
        for some in (rule["days"] or "Mo-Su").replace(" ", "").split(","):
            first, *to = map(_DAYS.index, some.split("-"))
            if len(to) > 1 or to and HOLIDAY in {first, *to}:
                return None
            for day in range(first, first + (to[0] - first) % 7 + 1 if to else first + 1):
                day = day if first == HOLIDAY else day % 7
                week[day] = [*(week.get(day, []) if adds and spans else []), *spans]
        at, adds = rule.end(), rule["end"] == ","  # After «;» a day begins anew.
    if all(week.get(day) == [(0, DAY)] for day in range(7)):
        week.setdefault(HOLIDAY, week[0])
    return week if any(week.values()) or len(week) > 6 else None  # «PH off» alone tells nothing.


# Those of the state; a Sunday among them is made up for on the next working day.
_STATE = {(1, 1), (1, 2), (2, 15), (2, 16), (5, 1), (5, 2), (11, 11)}


@cache
def holiday(day: date) -> bool:
    """A public holiday of Serbia, «PH» in the hours of a place."""
    def named(day: date) -> bool:
        return (day.month, day.day) in _STATE | {(1, 7)} or -2 <= (
            day - sums.easter(day.year).date()).days <= 1

    before = day - timedelta(days=1)
    while not named(day) and named(before):
        if before.weekday() == 6 and (before.month, before.day) in _STATE:
            return True
        before -= timedelta(days=1)
    return named(day)


class Opening(NamedTuple):
    open: bool
    until: datetime | None  # None: always, or nobody knows until when it is closed.


def opening(hours: str, now: datetime) -> Opening | None:
    """Whether a place is open and when that changes, None if it is not known for sure."""
    if (week := _week(hours)) is None:
        return None
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    spans, unknown = list[tuple[datetime, datetime]](), list[datetime]()
    for day in (midnight + timedelta(days=days) for days in range(-1, 8)):
        kind = HOLIDAY if holiday(day.date()) else day.weekday()
        if kind == HOLIDAY and HOLIDAY not in week:
            unknown.append(day)  # Many are closed then, and do not say so.
        spans += [(day + timedelta(minutes=start), day + timedelta(minutes=end))
                  for start, end in sorted(week.get(kind, []))]
    until = now
    for start, end in spans:
        if start <= until < end:
            until = end
    if until > now:
        return Opening(True, until if until < now + timedelta(days=7) else None)
    if midnight in unknown:
        return None
    opens = next((start for start, _ in spans if start > now), None)
    return Opening(False, None if opens and any(now < day < opens for day in unknown) else opens)


_NUMBERS = {number: word for word, number in reversed(sums.NUMBERS.items())}


def _number(number: int) -> str:
    """«Четыреста пятьдесят»."""
    if number in _NUMBERS:
        return _NUMBERS[number]
    part = 10 ** (len(str(number)) - 1)
    return f"{_NUMBERS[number // part * part]} {_number(number % part)}"


def far(metres: float) -> str:
    """As a person says it: «четыреста метров», «полтора километра»."""
    step = 10 if metres < 95 else 50
    if (near := max(10, round(metres / step) * step)) < 1000:
        return f"{_number(near)} метров"
    whole, half = divmod(round(metres / 500), 2)
    if whole == 1:
        return "полтора километра" if half else "километр"
    if whole >= 10:
        whole, half = round(metres / 1000), 0
    said = sums.amount(Fraction(whole), "километр|километра|километров").split()
    return f"{_number(whole)}{' с половиной' * half} {said[1]}"


NEAR = 1000  # Metres: a shop of the same chain that is not farther than so much is as good.


class Place(NamedTuple):
    way: float  # In metres, as the crow flies.
    name: str
    street: str
    hours: str


def position(text: str) -> tuple[float, float]:
    """«12.5,-30.25»: the latitude and the longitude of a home."""
    north, east = map(float, text.split(","))
    if not (abs(north) <= 90 and abs(east) <= 180):
        raise ValueError
    return north, east


class Places:
    """All places of one city, as they are seen from one home."""

    def __init__(self, path: Path, home: tuple[float, float]) -> None:
        north, east = home
        self.places = {kind: sorted(Place(
            111195 * hypot(lat - north, (lon - east) * cos(radians(north))), *rest)
            for lat, lon, *rest in rows)
            for kind, rows in json.loads(path.read_text(encoding="utf-8"))["places"].items()}
        if min(place.way for places in self.places.values() for place in places) > 50_000:
            raise ValueError  # Latitude and longitude have been mixed up, or that is another city.

    def answer(self, asked: Question, now: datetime) -> str:
        """The nearest one, and if that is closed the nearest that is open, too; or three."""
        kind, (near, opens, shut) = KINDS[asked.kind], _ENDS[KINDS[asked.kind].ends]
        left = sorted(place for each in kind.of for place in self.places.get(each, []))
        if "bus_stop" in kind.of or "tram_stop" in kind.of:  # One on either side of a street.
            names: dict[str, Place] = {}
            left = [place for place in left if names.setdefault(place.name, place) is place]
        if not left:
            return "Рядом ничего не нашла."
        known = {place: opening(place.hours, now) for place in left}
        lead, sort = "", "" if asked.kind in TIMELESS else asked.sort
        if sort:
            fits = [place for place in left if (state := known[place]) and state.open
                    and (sort == "open" or state.until is None)]
            if not fits:
                lead = f"{'Открытых сейчас' if sort == 'open' else 'Круглосуточных'} не нашла. "
                sort = ""
            left = fits or left
        for _ in range(asked.more + 1):
            many, opened = 3 if asked.many else 1, None
            told, left = left[:many], left[many:]
            if told and not asked.many and (state := known[told[0]]) and not state.open:
                opened = next((place for place in left if (state := known[place]) and state.open),
                              None)
            if opened:
                left.remove(opened)
                chain = opened.name == told[0].name and opened.way < told[0].way + NEAR
                told = [opened] if chain else [*told, opened]
        if not told:
            return "Больше ничего не нашла."
        if asked.many:
            these = "; ".join(
                f"{place.name or place.street or 'без названия'}, {far(place.way)}"
                + (f", закрыт{shut}" if (state := known[place]) and not state.open else "")
                for place in told)
            only = {"open": "открытые ", "round": "круглосуточные "}.get(sort, "")
            begin = "Ещё" if asked.more else f"Ближайшие {only}{kind.many}"
            return f"{'' if asked.more else lead}{begin}: {these}."

        def hours(place: Place, says: bool) -> str:
            """After «ближайшая открытая» it `says` so already."""
            state = known[place]
            if state is None:
                usual = holiday(now.date()) and _week(place.hours)
                return "" if asked.kind in TIMELESS else (
                    f"Часы работы {'в праздник ' if usual else ''}не указаны.")
            if state.until is None:
                return ("" if sort == "round" else "Работает круглосуточно.") if state.open else (
                    f"Сейчас закрыт{shut}.")
            when = moments.spoken(state.until, "", now).removeprefix("сегодня ")
            if state.open:
                return f"Закроется {when}." if says else f"Открыт{shut}, закроется {when}."
            return f"Закрыт{shut}, откроется {when}."

        only, said = {"open": f"открыт{opens} ", "round": f"круглосуточн{opens} "}.get(sort, ""), []
        for place in told:
            begin = f"Ближайш{near} {only}{kind.one}"
            if place is opened:
                begin = f"Ближайш{near} открыт{opens}" + f" {kind.one}" * (len(told) == 1)
            if asked.more and place is told[0]:
                begin = "Ещё"
            where = ", ".join(filter(None, (
                place.name, f"примерно {far(place.way)}", place.street)))
            says = begin != "Ещё" and (place is opened or sort == "open")
            said.append(f"{begin}: {where}. {hours(place, says)}".strip())
        return ("" if asked.more else lead) + " ".join(said)
