"""What a copy of the encyclopedia cannot know: who holds an office now, and what a day is kept for.

«Кто президент Сербии», «какой сегодня праздник». The living Wikipedia is asked, 0.2 to 0.5 s, with
no account. It gets the title of an article, a country or a date, and nothing else that was said.
"""

from __future__ import annotations

import html
import json
import re
from contextlib import closing, suppress
from datetime import datetime, timedelta
from http.client import HTTPException, HTTPSConnection
from typing import Any
from urllib.parse import urlencode

from alice_mcp import aloud, moments, sums

TIME_S = 2  # For each step of a request.
OFFICES = {"президент": "P35", "премьер-министр": "P6", "король": "P35", "мэр": "P6",
           "губернатор": "P6", "тренер": "P286", "владелец": "P127"}  # As Wikidata has them.
HERE = {"Россия": "в России", "Сербия": "в Сербии"}  # Whose holidays are told.
WORLD = {"ООН", "ЮНЕСКО", "ВОЗ", "Мир"}  # As if they had a flag, too.
# The lists of a day leave these out, or have them among a hundred saints. Some move with Easter.
FEASTS = {
    (1, 1): "Новый год", (1, 7): "Рождество Христово", (1, 14): "Старый Новый год",
    (1, 19): "Крещение Господне", (4, 7): "Благовещение", (5, 1): "Праздник Весны и Труда",
    (8, 19): "Преображение Господне", (8, 28): "Успение Богородицы", (10, 14): "Покров",
    (12, 25): "католическое Рождество"}
NAMED = re.compile("день|дни|праздник|год|ночь|канун|рождество|видовдан", re.I)
UNSAID = re.compile("минет|бдсм|секс|полов|порно|контрацеп|менструа|свищ", re.I)  # In a family.
# What a whole month is asked for. Whatever only one of the two countries keeps says which.
MONTHS: tuple[dict[int, str], ...] = (
    {1: "Новый год", 7: "Рождество", 14: "Старый Новый год", 19: "Крещение", 25: "Татьянин день",
     27: "день святого Саввы в Сербии"},
    {14: "День святого Валентина", 15: "Сретение, а в Сербии ещё и День государственности",
     23: "День защитника Отечества"},
    {8: "Международный женский день"},
    {1: "День смеха", 7: "Благовещение", 12: "День космонавтики"},
    {1: "Праздник Весны и Труда", 9: "День Победы", 24: "День славянской письменности"},
    {1: "День защиты детей", 12: "День России", 28: "Видовдан в Сербии"},
    {7: "день Ивана Купалы", 8: "День семьи, любви и верности"},
    {14: "Медовый Спас", 19: "Яблочный Спас", 29: "Ореховый Спас"},
    {1: "День знаний", 15: "День сербского единства"},
    {5: "День учителя", 14: "Покров", 31: "Хэллоуин"},
    {4: "День народного единства в России", 11: "День перемирия в Сербии"},
    {12: "День Конституции в России", 25: "католическое Рождество"})
MOVABLE = {-7: "Вербное воскресенье", 0: "Пасха", 39: "Вознесение Господне", 49: "Троица"}

DAYS = {"позавчера": -2, "вчера": -1, "": 0, "сегодня": 0, "завтра": 1, "послезавтра": 2}
KEEPS = re.compile(r"\b(?:праздник\w*|праздну(?:ют|ем|ется)|отмеча(?:ют|ем|ется))\b")
LEFT_OUT = re.compile(
    r"\b(?:вега|а|и|скажи|подскажи|расскажи|мне|пожалуйста|как(?:ой|ие|ого)|что|за|есть|ли|то|нибудь"
    r"|сейчас|был|была|были|будет|будут|это|у нас|в (?:мире|россии|сербии))\b")
# The source of a page: remarks, footnotes, pictures, flags, words of other Wikipedias, links and
# brackets.
FLAG = re.compile("\x01(.*?)\x02")
MARKUP = tuple((re.compile(pattern, re.S | re.I), so) for pattern, so in (
    ("\xa0|&nbsp;", " "),
    (r"<!--.*?-->|<ref[^>]*/>|<ref.*?</ref>|</?\w[^>]*>|'''?", ""),
    (r"\[\[файл:flag[^]]*\]\]|\{\{флаг ([^}]*)\}\}", "\x01\\1\x02"),
    (r"\[\[:?(?:файл|категория):[^]]*\]\]", ""),
    (r"\{\{(?:флагификация|фф|флаг)\|([^|}]*)[^}]*\}\}", "\x01\\1\x02"),
    (r"\{\{(?:iw|нп\d?|не переведено[^|}]*)\|([^|}]*)(?:\|\|[^}]*|\|)?\}\}", r"\1"),
    (r"\{\{(?:iw|нп\d?|не переведено[^|}]*)\|[^|}]*\|([^|}]+)[^}]*\}\}", r"\1"),
    (r"\{\{[^{}]*\}\}", ""), (r"\[\[(?:[^]|]*\|)?([^]]*)\]\]", r"\1"),
    *[(r" ?\([^()\n]*\)", "")] * 2,
    (r"\bВС\b", "Вооружённых сил")))  # The voice reads it as a Sunday.


def _asked(query: dict[str, str]) -> dict[str, Any]:
    """{} without an answer."""
    with suppress(OSError, HTTPException, ValueError), closing(
            HTTPSConnection("ru.wikipedia.org", timeout=TIME_S)) as site:
        about = urlencode({"format": "json", "formatversion": "2", **query})
        site.request("GET", f"/w/api.php?{about}", headers={"User-Agent": "Mozilla/5.0"})
        return dict(json.loads(site.getresponse().read()))
    return {}


def holder(title: str, office: str) -> str:
    """Who that is there today, "" if it is not known for sure."""
    told = _asked({"action": "expandtemplates", "prop": "wikitext", "title": title,
                   "text": f"{{{{#property:{OFFICES[office]}}}}}"})
    who = html.unescape(told.get("expandtemplates", {}).get("wikitext", ""))
    # Several of them: nobody has noted when the others left.
    one = office == "владелец" or ", " not in who
    return who if one and re.search("[а-я]", who.lower()) else ""


def kept(source: str) -> dict[str, list[str]]:
    """What a day is kept for in the world, "", and in the countries of HERE."""
    for pattern, so in MARKUP:
        source = pattern.sub(so, source)
    found: dict[str, list[str]] = {"": [], **{country: [] for country in HERE}}
    of_one, over = False, [""]
    for line in source.split("\n"):
        if re.match("[=;]", line):
            if re.search("религ|именин", line.lower()):
                break
            of_one = bool(re.search("национ|профес|регион|государ", line.lower()))
        elif line.startswith(("*", "\x01")):
            flags, what = FLAG.findall(line), line.rpartition("\x02")[2].strip("* ,:—")
            where, dash, rest = what.partition(" — ")
            if where in HERE:  # «Россия — День …».
                flags, what = [*flags, where], rest
            elif dash and not NAMED.search(where):  # A town.
                flags, what = [where], rest
            if not line.startswith("**"):
                over = [] if what else flags  # «Россия:», and what it keeps comes below.
            flags = flags or over
            world = WORLD & {*flags} if flags else not of_one
            world = world or what.startswith(("Международный", "Всемирный"))
            what = re.split(r"[.;](?: |$)", what.partition(" — ")[0] if world else what)[0]
            if not NAMED.search(what) or not what[0].isupper() or UNSAID.search(what):
                continue
            for country, some in found.items():
                if (country in flags if country else world) and what not in some:
                    some.append(what)
    return found


def _month(year: int, month: int) -> dict[datetime, str]:
    """Its holidays in their order."""
    feasts = {datetime(year, month, day): name for day, name in MONTHS[month - 1].items()}
    for days, name in MOVABLE.items():
        if (at := sums.easter(year) + timedelta(days=days)).month == month:
            feasts[at] = f"{feasts[at]} и {name}" if at in feasts else name
    for number, which, name in ((10, 2, "День отца"), (11, -1, "День матери")):
        if month == number:
            feasts[sums.sunday(year, month, which)] = f"{name} в России"
    return dict(sorted(feasts.items()))


def _months(name: str, now: datetime) -> str | None:
    """«В январе», «в этом месяце», and which one comes next; None if it is none of these."""
    if re.fullmatch(r"(?:когда )?(?:(?:(?:самый )?ближайш|следующ)\w+|скоро|впереди)", name):
        for ahead in range(2):
            month = now.month + ahead
            for at, feast in _month(now.year + month // 13, (month - 1) % 12 + 1).items():
                if at > now:
                    return (f"Ближайший праздник — {feast}, "
                            f"{at.day} {moments.MONTHS[at.month - 1]}")
    if not (asked := re.fullmatch(r"(?:в|на) (?:(эт|следующ)\w+ месяце|(\w+)е(?: месяце)?)", name)):
        return None
    number = now.month + (asked[1] == "следующ") if asked[1] else next(
        (at for at, each in enumerate(moments.MONTHS, 1) if each[:-1] == asked[2]), 0)
    if not number:
        return None
    number = (number - 1) % 12 + 1
    told = ", ".join(f"{aloud.nth(at.day, 'ого')} — {feast}" for at, feast in _month(
        now.year + (number < now.month), number).items())
    return f"В {moments.MONTHS[number - 1][:-1]}е: {told}"


def holidays(phrase: str, now: datetime) -> str | None:
    """«Какой сегодня праздник», «что отмечают двенадцатого июня»; None if that is not asked."""
    if not KEEPS.search(phrase):
        return None
    name = " ".join(LEFT_OUT.sub(" ", KEEPS.sub(" ", phrase)).split())
    if told_of := _months(name, now):
        return told_of
    if name in DAYS:
        day, name = now + timedelta(days=DAYS[name]), name or "сегодня"
    else:
        what, at, every = moments.understood(name, now.replace(hour=0))  # Or today is over.
        if what or every or at is None:
            return None
        day, name = at, f"{at.day} {moments.MONTHS[at.month - 1]}"
    source = _asked({"action": "parse", "prop": "wikitext", "section": "1",
                     "page": f"{day.day} {moments.MONTHS[day.month - 1]}"}).get(
                         "parse", {}).get("wikitext", "")
    found = kept(source)
    feasts = [feast for feast in (FEASTS.get((day.month, day.day)), MOVABLE.get(
        (day.date() - sums.easter(day.year).date()).days)) if feast]
    world = [each for each in found[""] if not each.startswith(tuple(feasts))]
    parts: dict[str, str] = {}
    for where, some in (("", feasts), *((place, found[country][:2])
                                        for country, place in HERE.items()), ("в мире", world[:2])):
        told = " и ".join(filter(None, [", ".join(some[:-1]), *some[-1:]]))
        parts[told] = f"{parts[told]} и {where}" if told in parts else where
    kept_for = ", ".join(f"{where} — {told}".strip() for told, where in parts.items() if told)
    if not kept_for and not source:
        return None
    return f"{name[0].upper()}{name[1:]} {kept_for or 'праздников не нашла'}"
