"""«Что было дома?»: rings at the door and what was switched on, from what Home Assistant keeps
anyway (docs/SMART_HOME.md).

«Что было, пока меня не было», «когда звонили в дверь», «сколько сегодня работал обогреватель»:
what is asked and about which time gets understood here, and the hub looks it up (vega_past.yaml).
Who was at home, came, went, asked or said something is never told, and nothing is written down
for this.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from functools import partial
from typing import NamedTuple

from alice_mcp import agenda, moments, router

# What the hub gets: these words, and behind them what stands between the bars.
LOOK = "вега история "
LOST = "Не получилось заглянуть в историю приборов."
PEOPLE = ("Кто был дома и что говорил, я не рассказываю: только о звонках в дверь"
          " и о том, что включалось.")
KEPT = timedelta(days=10)  # So far back Home Assistant remembers by itself.

_DAY = timedelta(days=1)
_ME = "(?:меня|нас|никого)"
_AWAY = (rf"(?:пока (?:{_ME} (?:тут |здесь )?не было|(?:я|мы) (?!спа|леж|сид|болт|разгов)(?:не )?"
         r"\w+л[аи]?с?[ья]?(?: (?:на|в|у|по|за|из|к|с|со) \w+(?: \w+)?)?)"
         r"|(?:(?:с тех пор )?как|когда) (?:я|мы) у(?:шел|шла|шли|ехал[аи]?)"
         rf"|без {_ME}|в (?:мо|наш)\w+ отсутстви\w|после (?:мо|наш)\w+ (?:ухода|отъезда))")
_ASLEEP = r"пока (?:(?:я|мы|все) )?спал[аи]?(?: все)?"
_LAST = (rf"за (?:(?:последн|эт|прошедш)\w+ )?(?:(?P<count>{moments.COUNT}) )?"
         r"(?P<of>час(?:а|ов|ик)?|полчаса|минут[уы]?|сут(?:ки|ок)|дн(?:я|ей|и)|недел[юиь])")
# Where a part of a day begins and how long it lasts.
_PARTS = {"утр": ("утром", 4, 8), "дн": ("днём", 12, 6), "веч": ("вечером", 17, 7),
          "ноч": ("ночью", 23, 8)}
_PART = (r"(?:(?:с )?(утр|дн|веч)(?:ом|ем|ером)|(?:эт\w+ )?(ноч)ью"
         r"|за (?:эт\w+ )?(утр|веч|ноч)(?:о|ер|ь))")
_SINCE = {"утра": ("с утра", 4), "обеда": ("с обеда", 13)}


class Span(NamedTuple):
    """From when until when, how she names that, and the other words; `named` by whoever asks."""

    since: datetime
    until: datetime
    name: str
    rest: str
    named: str = ""  # "away" for «пока меня не было».


def _from(at: datetime, now: datetime) -> str:
    """«С девяти утра», «с понедельника, с девяти утра»."""
    days = (now.date() - at.date()).days
    day = "" if not days else "со вчерашнего дня, " if days == 1 else (
        f"с{'о' * (at.weekday() == 1)} {agenda._OF_DAY[at.weekday()]}, " if days < 7 else
        f"с {agenda._date(at)}, ")
    return f"{day}с {moments.of(at)}"


def span(words: str, now: datetime, left: datetime | None = None) -> Span:
    """Today if nothing else is named. `left` is when somebody has said «я ухожу»."""
    today = (now - timedelta(hours=4)).replace(hour=0, minute=0, second=0, microsecond=0)
    found, rest = agenda._cut(_AWAY, words)
    if found:
        since = left if left and left < now else today + timedelta(hours=9)
        if not left and not timedelta(hours=2) < now - since < timedelta(hours=16):
            since = (now - timedelta(hours=12)).replace(minute=0, second=0, microsecond=0)
        return Span(since, now, _from(since, now), rest, "away")
    words = agenda._cut(_ASLEEP, words)[1] + " ночью" if re.search(_ASLEEP, words) else words
    found, rest = agenda._cut(_LAST, words)
    if found and (found["count"] or found["of"][0] != "д" or "последн" in found[0]):
        count = float(moments.NUMBERS.get(found["count"], found["count"] or 1))
        if found["of"][0] in "чпм":
            long = timedelta(seconds=(moments.duration(found[0][3:]) or (3600, ""))[0])
            name = moments.length(round(long.total_seconds()))
            name = f"последн{'ий' if name == 'час' else 'ие'} {name}"
        else:
            days = round(count * (7 if found["of"][0] == "н" else 1))
            long = _DAY * days
            name = {1: "последние сутки", 7: "последнюю неделю"}.get(
                days) or f"последние {moments._counted(days, 'день дня дней', False)}"
        return Span(now - long, now, f"за {name}", rest, "yes")
    words = re.sub(r"\bза (?:весь |целый )?день\b", "сегодня", words)
    words = re.sub(r"\b(сегодня|вчера)шн\w+ (?=утр|дн|веч|ноч)", r"\1 ", words)
    found, rest = agenda._cut(rf"с (?:само\w+ )?({'|'.join(_SINCE)})", words)
    if found:
        name, hour = _SINCE[found[1]]
        return Span(today + timedelta(hours=hour), now, name, rest, "yes")
    since, until, name, rest, named = _day(words, today, now)
    found, rest = agenda._cut(_PART, rest)
    if found:
        part, begin, long_ = _PARTS[next(filter(None, found.groups()))]
        near = name in {"сегодня", "вчера"}
        if begin == 23 and near:  # The last one, also «вчера ночью».
            since, name = now.replace(hour=0, minute=0, second=0, microsecond=0), ""
        since += timedelta(hours=begin)
        if since > now:
            since, name = since - _DAY, "вчера" if begin != 23 else ""
        return Span(since, min(since + timedelta(hours=long_), now), f"{name} {part}".strip(),
                    rest, "yes")
    if begins := moments.behind("с", rest):
        ends = moments.behind("до", begins[1])
        hours = moments._span(begins[0], ends[0] if ends else "двенадцать ночи")[1:].split("-")
        midnight = since + _DAY
        since, until = (since + timedelta(minutes=int(each)) for each in hours)
        until = until if ends else midnight
        if since > now:
            since, until, name = since - _DAY, until - _DAY, "вчера"
        name += f" с {moments.of(since)}" + f" до {moments.of(until)}" * bool(ends)
        return Span(since, min(until, now), name, ends[1] if ends else begins[1], "yes")
    return Span(since, min(until, now), name, rest, "yes" * named)


def _day(words: str, today: datetime, now: datetime) -> tuple[datetime, datetime, str, str, bool]:
    """A day or some days before this one."""
    found, rest = agenda._cut(r"(?:на|за) (?P<last>прошл\w+|эт\w+) недел[еюи]", words)
    if found:
        monday = today - _DAY * today.weekday()
        last = found["last"][0] == "п"
        return (monday - 7 * _DAY * last, monday + 7 * _DAY * (not last),
                "на прошлой неделе" if last else "на этой неделе", rest, True)
    found, rest = agenda._cut(rf"(?:(?P<count>{moments.COUNT}) )?(?P<of>день|дня|дней|недел[юи]"
                              r"|месяц(?:а|ев)?) назад", words)
    if found:
        since = today - _DAY * agenda._LONG[found["of"][0]][0] * round(
            float(moments.NUMBERS.get(found["count"], found["count"] or 1)))
        return since, since + _DAY, agenda._named(since, now, now - since > 7 * _DAY), rest, True
    words = re.sub(r"\b(?:прошл\w+|минувш\w+) ", "", words)
    found, rest = agenda._cut(r"(?:в|на) (?:эт\w+ )?выходн\w+", words)
    if found:
        since = today - _DAY * ((today.weekday() + 2) % 7)
        return since, since + 2 * _DAY, "в выходные", rest, True
    if not (days := agenda._days(words, today + timedelta(hours=12))):
        return today, today + _DAY, "сегодня", words, False
    since, until, name, rest = days
    if until - since > 7 * _DAY:  # «В декабре».
        since = since.replace(day=1)
    if "завтра" not in words and (since > today or since == today and "сегодня" not in words):
        if until - since > 7 * _DAY or re.search(moments._any(moments.NTH), words):
            since, until = (moments._later(at, -12) for at in (since, until))
        else:  # «В субботу» is the last one.
            back = 7 * _DAY * (1 + (since - 7 * _DAY >= today))
            since, until = since - back, until - back
            name = agenda._named(since, now)
    return since, until, name, rest, True


class Ask(NamedTuple):
    """«Всё», «дверь», «приборы», or of one thing «когда», «сколько» and «раз»; `did` tells whether
    that is about switching it "on" or "off", or about its being on: "ran", or "now"."""

    how: str
    span: Span
    did: str = ""
    thing: str = ""  # A kind, or the beginnings of the words of its name.
    room: str = ""
    who: bool = False


_ROOM = rf"(?:во?|на|из) (?P<room>{router._ROOM.pattern})"
_HOME = r"(?:(?:у (?:меня|нас) )?(?:дома|в (?:доме|квартире))|у нас|здесь|тут)"
_KINDS = [(kind, re.compile(way)) for kind, way in (
    ("light", r"(?:весь )?(?:свет\w?|освещени\w|ламп(?:а|у|ы|очк\w+)|люстр\w)"),
    ("air", r"(?:кондиционер\w?|кондей|сплит(?: систем\w)?)"),
    ("heater", r"(?:обогревател\w|радиатор\w?|конвектор\w?)"),
    ("humidifier", r"(?:увлажнител|осушител)\w"),
    ("vacuum", r"(?:робот )?пылесос\w?"))]
_NAMED = re.compile(  # By the name that it has in Home Assistant.
    r"(?!перв|втор|трет|нов|стар|ваш)(?:(?:\w+(?:[ыио]й|[аую]я|[ую]ю|[ыи]е)|умн\w+|смарт) ){0,2}"
    r"(?:свет|ламп|люстр|торшер|ночник|светильник|гирлянд|подсветк|кондиционер|обогреват|радиатор"
    r"|конвектор|осушит|увлажн|вентил|вытяжк|пылесос|принтер|компьютер|телевизор|чайник|кофевар|кофемашин|бойлер|камин|утюг|розетк"
    r"|стиральн\w+ машин|стиралк|очистител)\w*(?: \w+)?")
_DID = [(did, re.compile(rf"\b(?:{way})(?!\w)")) for did, way in (
    ("off", r"(?:(?:вы|от)ключ|(?:по)?гас|(?:по)?туш)\w*л(?:а|о|и|ся|ась|ось|ись)?|погас"),
    ("on", r"(?:(?:под|в)ключ|зажиг|заж[её]?г|запуск|запуст)\w*л(?:а|о|и|ся|ась|ось|ись)?"),
    ("ran", r"(?:был[аои]? )?включен[аоы]?|(?:(?:про|по|от)?работ|(?:про)?гор|свети|(?:про)?гре"
            r"|охлажд|(?:по)?убира|убра|(?:про)?пылесос|(?:про)?суши|увлажн|осуш)\w*"
            r"(?:л(?:а|о|и|ся|ась|ось|ись)?|ет|ит|ят|ют)"))]
_NOW = re.compile(r"\b(?:включен[аоы]?|\w+(?:ет|ит|ят|ют))$")  # Not «был включён».
_LONG_AGO = (r"давно(?: ли)?|с как(?:ого|их) (?:времени|часа|пор)|сколько(?: времени)? уже"
             r"|уже сколько(?: времени)?")
_ASKS = [(how, re.compile(rf"\b(?:{way})(?!\w)")) for how, way in (
    ("раз", r"сколько раз|как часто"),
    ("когда", rf"когда|во сколько|в котором часу|{_LONG_AGO}"),
    ("сколько", r"сколько(?: (?:времени|часов|минут|по времени))?|(?:как )?долго(?: ли)?"),
    ("приборы", r"(?:что|чего)(?: (?:нибудь|то|либо))?(?: из (?:техники|приборов))?|где"
                r"|в как(?:ой|их) комнат\w+"
                r"|как(?:ие|ой|ая|ую)(?: (?:были|из))?"
                r"(?: (?:приборы|устройства|техник[ау]|приборов|устройств))?"))]
_IDLE = re.compile(r"(?:(?:\b(?:ли|уже|еще|там|то|же|сам\w?|вообще|именно|примерно|точно|мне|нам|не"
                   r"|меня|нас|я|мы|кто (?:нибудь|то)|кто|и|а|за|был[аои]?|все"
                   r"|всего|у|раз)(?!\w)) ?)+")
_LATEST = re.compile(r"\b(?:в )?последн(?:ий|ее) (?:раз|время)\b")

_RANG = re.compile(
    r"(?:(?:(?:по)?звон(?:ил[аи]?|ок|к[иа]|ков)|дверн\w+|в|двер[ьи]|у|к|на|был[аои]?|кто|нибудь|то"
    r"|никто|не|ли|когда|во сколько|в котором часу|сколько|много|раз|последн\w+|срабатывал|сработал"
    r"|приходил[аи]?|пришел|приехал|заходил[аи]?|курьер\w*|доставк\w|гости|гостей|почтальон|мне"
    r"|нам|нас|еще|уже|там|часто|как|а|и)(?: |$))+")
_HAPPENED = re.compile(
    r"(?:(?:что|чего|как|нибудь|то|интересн\w+|важн\w+|нов\w+|особенн\w+|было|были|происходило"
    r"|произошло|случил[оа]сь|случалось|творилось|делалось|я|мы|пропустил[аи]?|прош(?:ел|ла|ло)"
    r"|день|ночь|там|все|ли|и|а|за)(?: |$))+")
_EVENTS = re.compile(r"\b(?:был[оаи]|происходило|произошло|случил[оа]сь|случалось|творилось"
                     r"|делалось|нов\w+|пропустил[аи]?|прош(?:ел|ла|ло))\b")
_CAME = (r"(?:(?:при|у|вы)(?:шел|шла|шли|ходил\w?|ехал\w?|езжал\w?)|верну(?:лся|лась|лись)"
         r"|возвращал(?:ся|ась|ись))")
_SAID = r"(?:делал|говорил|сказал|спрашивал|спросил|просил|попросил|слушал|смотрел)\w?"


def _someone(words: str, rest: str, at: Span) -> bool:
    """Whether that is about who was at home, came, went or said something; the `rest` of these
    words names no place."""
    family = any(map(agenda._family, words.split())) or bool(
        re.search(r"\bкто (?:нибудь|то)\b|\bдети\b|\bгости\b", words))
    if re.search(rf"\b{_CAME}\b", words):
        when = re.match(r"(?:а )?(?:когда|во сколько|в котором часу|давно)\b", words)
        return bool(when and family or (when or re.search(r"\b(?:кто|ли)\b", words)) and re.search(
            r"\b(?:домой|из дома|с работы|из школы)\b", words))
    if re.search(rf"\b{_SAID}\b", words):
        return bool(re.search(r"\b(?:у тебя|тебя|тебе)\b", words) and re.match(
            r"(?:а )?(?:о чем|что|кто)\b(?! (?:я|мы)\b)", words)
            or (family or at.named == "away") and re.match(r"(?:а )?(?:что|кто|о чем)\b", words)
            and len(words.split()) < 5)
    return (rest != words or at.named == "away") and bool(re.fullmatch(
        r"(?:(?:а|ли|еще|там|вообще|все|кто|нибудь|то|был[аи]?|оставал\w+|находил\w+|за?ходил[аи]?"
        r"|входил[аи]?|сидел[аи]?|спал[аи]?|один|одна)(?: |$))+", rest)
        and re.search(r"\bкто\b", rest) and re.search(r"\w+л[аи]?\b", rest)
        or family and re.fullmatch(r"(?:был[аи]?(?: ли)? \w+|\w+ был[аи]?)", rest))


def asked(words: str, now: datetime, left: datetime | None = None) -> Ask | None:
    """What somebody wants to know of what has been. None if it is about something else."""
    words = agenda._bare(words)
    at = span(words, now, left)
    room, rest = agenda._cut(_ROOM, at.rest)
    there = room["room"] if room else ""
    if at.since > now:
        return None
    if _someone(at.rest, agenda._cut(_HOME, rest)[1], at):
        return Ask("люди", at)
    if _RANG.fullmatch(rest) and not room:
        door = "двер" in rest and re.search(
            r"звонил|звонк|\bбыл|\bсраб|\bкогда|скольк|последн", rest)
        who = bool(re.search(r"\b(?:кто(?! нибудь| то)|приходил|заходил|пришел|приехал)", rest))
        if door or re.search("приходил|заходил|курьер", rest) or (
                re.search("звонил|звонк", rest) and "мне" not in rest and (
                    at.named == "away" or re.search("кто нибудь|сколько раз", rest))):
            last = re.search(r"\b(?:когда|последн\w+|во сколько|в котором часу)\b", rest)
            if last and not at.named:
                at = at._replace(since=now - KEPT, until=now, name="")
            return Ask("дверь", at, "раз" if re.search("(?<!во )сколько", rest) else "", who=who)
    home, rest = agenda._cut(_HOME, rest)
    if (home or at.named == "away") and not room and _HAPPENED.fullmatch(rest) and (
            _EVENTS.search(rest)) and re.search(r"\b(?:что|как|чего|ли)\b", rest):
        if "пропустил" in rest and not at.named:
            at = span("пока меня не было", now, left)
        return Ask("всё", at)
    return _device(rest, at, there, bool(home), now)


def _device(rest: str, at: Span, room: str, home: bool, now: datetime) -> Ask | None:
    latest = _LATEST.search(rest)
    rest = _LATEST.sub(" ", rest)
    how = next(((how, found) for how, way in _ASKS if (found := way.search(rest))), None)
    if how:
        rest = f"{rest[:how[1].start()]} {rest[how[1].end():]}"
    did = next(((did, found) for did, way in _DID if (found := way.search(rest))), None)
    if not did:
        return None
    off_too = "и " in rest and _DID[0][1].search(rest) and _DID[1][1].search(rest)
    what = re.sub(rf"{_DID[0][1].pattern}|{_DID[1][1].pattern}|{_DID[2][1].pattern}", " ", rest)
    what = " ".join(_IDLE.sub(" ", " ".join(what.split())).split())
    kind = next((kind for kind, way in _KINDS if way.fullmatch(what)), "")
    if what and not kind:
        if not _NAMED.fullmatch(what):
            return None
        kind = " ".join(map(agenda._begins, what.split()))
    which, done = how[0] if how else "", "" if off_too else did[0]
    who = bool(re.search(r"\bкто\b(?! нибудь| то)", rest))
    if _NOW.search(did[1][0]) and not did[1][0].startswith("был"):  # «Давно горит свет?»
        if not how or not re.fullmatch(_LONG_AGO, how[1][0]):
            return None
        done = "now"
    elif not how and not at.named and (  # «Выключил ли я свет» is about what is on now.
            not who and not re.search(r"\bли\b", rest) or re.search(r"\b(?:я|мы|ты)\b", rest)):
        return None
    if which == "приборы" and (  # «Что ещё не погасили» is about what is on now, too.
            not (at.named or home or room or done != "ran") or re.search(r"\bне\b", rest)):
        return None
    if not kind:
        if which == "приборы" and "гор" in did[1][0]:
            kind = "light"
        elif which != "приборы" and not re.search(r"\bчто (?:нибудь|то)\b", rest):
            return None
    if not which:
        which = "когда" if kind else "приборы"
    if not at.named and (which == "когда" or latest):
        at = at._replace(since=now - KEPT, until=now, name="")
    return Ask(which, at, done, kind, room, who)


def another(before: str, said: str, now: datetime) -> str:
    """«А вчера», «а в спальне», «а кондиционер», «а в дверь» after a question of these."""
    words = re.sub(r"^(?:(?:а|и|ну|тогда|теперь) )+", "", said)
    if words == said or not (last := asked(before, now)) or last.how == "люди":
        return ""
    before = agenda._bare(before)
    if re.fullmatch(r"(?:в дверь|дверь)(?: звонили)?", words):
        return f"звонили ли в дверь {'' if last.span.named == 'away' else last.span.name}".strip()
    at = span(words, now)
    if at.named and not at.rest:
        rest = span(before, now).rest
        return f"{rest} {'дома ' * (last.how == 'всё' and 'дома' not in rest)}{words}"
    room, rest = agenda._cut(_ROOM, words)
    if room and not rest and last.how not in {"дверь", "всё"}:
        return f"{agenda._cut(_ROOM, before)[1]} {words}"
    if last.thing and (new := next((way for _, way in _KINDS if way.fullmatch(words)), None)):
        for _, way in _KINDS:
            before = way.sub(words, before, count=1)
        return before if new.search(before) else ""
    return ""


class Past:
    """What one station knows of what has been at home: `hub` looks it up and tells it there;
    `others` are the same of the other stations."""

    def __init__(self, hub: Callable[..., str | None],
                 others: Callable[[], Iterable[Past]] = tuple,
                 now: Callable[[], datetime] = datetime.now) -> None:
        self.hub, self.others, self.now = hub, others, now
        self.left: datetime | None = None  # «Я ухожу»: only in the memory of this program.

    def leaves(self) -> None:
        self.left = self.now()

    def wish(self, words: str) -> Callable[[], str] | None:
        left = max(filter(None, (each.left for each in (self, *self.others()))), default=None)
        ask = asked(words, self.now(), left)
        if ask is None:
            return None
        return (lambda: PEOPLE) if ask.how == "люди" else partial(self.look, ask)

    def look(self, ask: Ask) -> str:
        """The hub answers that itself."""
        at = ask.span
        until = (at.until + timedelta(seconds=59.999999)).replace(second=0, microsecond=0)
        return "" if self.hub(agenda._bars(
            LOOK, ask.how, at.since, until, at.name, ask.did, ask.thing, ask.room,
            "кто" * ask.who)) else LOST
