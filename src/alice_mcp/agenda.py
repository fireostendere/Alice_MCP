"""The family's calendar by voice, whichever calendars Home Assistant has (docs/SMART_HOME.md).

«Что у меня завтра», «когда у меня стоматолог», «добавь в календарь ужин в субботу в семь»: when
that is gets understood here, and the hub looks it up or writes it down (vega_agenda.yaml).
Whatever is about somebody's plans is told nobody else, also if it was not understood.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from typing import NamedTuple

from alice_mcp import encyclopedia, herself, moments, reminders

# What the hub gets: these words, and behind them what stands between the bars.
LOOK, PUT = "вега календарь ", "вега запись в календарь "
DONE, NOTHING = "Записано", "Ничего"  # What it answers that is not said like that.
# The sentences of Home Assistant lose these on the way; the hub puts them back.
_STOPS = str.maketrans(":;,", "=#~", ".")
LOST = "Не получилось заглянуть в календарь."
UNSAVED = "Не получилось записать в календарь."
ABSENT = "Календарь ещё не подключён"  # So begins what the hub says then (vega_agenda.jinja).
SILENT = "Календарь не ответил. Посмотрите, пожалуйста, есть ли там эта запись."
CANNOT = "Менять и удалять записи я не умею, это можно сделать в самом календаре."
REPEATS = "Повторять записи я не умею, это можно настроить в самом календаре."
WHAT, WHEN, HOUR = "Что записать?", "На какой день и время?", "На какое время?"
QUESTIONS = 4  # So often she looks for what is missing.
AHEAD = timedelta(days=400)  # So far «когда у меня отпуск» is looked for.

_DAYS, _MONTHS = moments._any(moments.DAYS), moments._any(moments.MONTHS)
_NTH = moments._any(moments.NTH)
_OF_DAY = ("понедельника", "вторника", "среды", "четверга", "пятницы", "субботы", "воскресенья")
_US = (r"у (?:меня|нас)|мо(?:й|я|е|и|ю|его|ей|ем|их|им)|наш(?:а|е|и|у|его|ей|ем|их|им)?"
       r"|я|мы|меня|нас|мне|нам")
_DIARY = r"(?:календар|ежедневник|планировщик)\w*"
_MEETS = r"(?:встреч|событи|мероприяти)\w*"
# Somebody at home: «что у Маши завтра», but not «у правительства».
_FAMILY = {encyclopedia.stem(name) for name in encyclopedia.OURS} | set(map(
    encyclopedia.stem, "муж жена сын дочка дочь дети ребенок брат сестра тетя дядя".split()))

# «Иванова» is somebody else.
_SURNAME = re.compile(r"(?!яков)\w{3,}[ео]в(?:а|у|ой|ы|ым)?")

_LEAD = re.compile(
    r"(?:(?:а|и|ну|так|вега|слушай|послушай|скажи|подскажи|расскажи|покажи|прочитай|прочти|зачитай"
    r"|дай|перечисли|назови|посмотри|глянь|загляни|проверь|узнай|открой|пожалуйста|мне|нам"
    r"|еще|кстати|короче|интересно|ка|там|помнишь|(?:ты )?не (?:знаешь|помнишь)|ты (?:знаешь"
    r"|помнишь)|(?:мне |нам )?(?:надо|нужно) (?:знать|узнать|понять|посмотреть)"
    r"|(?:я )?(?:хочу|хотел[аи]? бы) (?:знать|узнать|понять|посмотреть|услышать)"
    r"|напомни(?= (?:мне |нам )?(?:когда|во сколько) у (?:меня|нас)\b)"  # Else she reminds of it.
    r"|(?:ты )?(?:можешь|могла бы)(?: ты)? (?:сказать|рассказать|посмотреть|проверить)"
    r"|сообщи|(?:полный )?спис(?:ок|ком)(?= (?:всех |моих |наших )*(?:встреч|событий|дел на"
    r"|мероприятий)))(?: |$))+")
_TAIL = re.compile(r"(?: (?:пожалуйста|вега|скажи|напомни|не знаешь))+$")


def _cut(pattern: str, words: str) -> tuple[re.Match[str] | None, str]:
    """What there is of that, and the rest."""
    found = re.search(rf"\b(?:{pattern})(?!\w)", words)
    return found, " ".join(f"{words[:found.start()]} {words[found.end():]}".split()
                           ) if found else words


def _bare(words: str) -> str:
    """Without what stands before and behind a request and says nothing."""
    words = _LEAD.sub("", words, count=1) if _LEAD.match(words) else words
    return _TAIL.sub("", words)


def _family(name: str) -> bool:
    return encyclopedia.stem(name) in _FAMILY and not _SURNAME.fullmatch(name)


def _dated(words: str) -> str:
    """«На пятнадцатое» is a day of the month, and so is «пятнадцатого», but for «в половине»."""
    return re.sub(rf"(?<!половине )(?<!половину )\b(на (?:{_NTH})|(?:двадцать |тридцать )?\w+ого)"
                  r"(?: число)?(?= и\b|$)",
                  lambda one: f"{one[1]} числа" if one[1].removeprefix("на ") in moments.NTH
                  else one[0], words)


def _begins(word: str) -> str:
    """What a word has in every case: «врач» for «врачу», «ол» for «Олей»."""
    return word[:-2] if len(word) > 4 else re.sub("(?<=..)[аеиоуыэюяйь]+$", "", word)


class When(NamedTuple):
    """From when until when, as she names that day and the part of it, and the other words."""

    since: datetime
    until: datetime
    day: str
    part: str
    rest: str
    named: bool


_HOURS = {"утр": ("утром", 4, 12), "дн": ("днём", 12, 18),
          "веч": ("вечером", 17, 24), "ноч": ("ночью", 22, 30), "после": ("после обеда", 13, 18),
          "до": ("до обеда", 0, 13)}
_PART = (r"(?:с )?(?P<of>утр|дн|веч)(?:а|ом|ем|ером)|(?P<by>ноч)ью"
         r"|на (?P<on>утр|веч|ноч)(?:о|ь|ер)|(?P<meal>до|после) обеда")
_LONG = {"д": (1, "день дня дней", False), "н": (7, "неделю недели недель", True),
         "м": (30, "месяц месяца месяцев", False)}


def _date(at: datetime) -> str:
    return f"{moments._NTH[at.day - 1]} {moments.MONTHS[at.month - 1]}"


def _named(at: datetime, now: datetime, by_date: bool = False) -> str:
    ahead = (at.date() - now.date()).days
    name = f"{'во' if at.weekday() == 1 else 'в'} {moments.DAYS[at.weekday()]}"
    return ({-2: "позавчера", -1: "вчера", 0: "сегодня", 1: "завтра", 2: "послезавтра"}.get(ahead)
            or (_date(at) if by_date else name if ahead < 7 else f"{name} {_date(at)}"))


def _days(words: str, now: datetime) -> tuple[datetime, datetime, str, str] | None:
    """The days that are named there: from when, until when, how she calls them, and the rest."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    monday = today + timedelta(days=7 - today.weekday())
    found, rest = _cut(r"до конца (?:этой |этого )?(?P<of>дня|недели|месяца)", words)
    if found:
        return today, {"д": today + timedelta(days=1), "н": monday, "м": moments._later(
            today.replace(day=1), 1)}[found["of"][0]], f"до конца {found['of']}", rest
    found, rest = _cut(
        rf"(?:на|в|за) (?:(?P<near>ближайш)\w+ )?(?:(?P<count>{moments.COUNT}) )?"
        r"(?P<of>дн(?:и|я|ей)|недел[юиь]|месяц(?:а|ев)?)(?: вперед)?", words)
    if found and (found["near"] or found["count"] or found["of"] == "месяц"):
        size, forms, her = _LONG[found["of"][0]]
        count = round(float(moments.NUMBERS.get(found["count"], found["count"] or (
            3 if size == 1 else 1))))
        name = moments._counted(count, forms, her)
        name = f"в ближайшие {name}" if count > 1 else (
            f"в ближайш{'ую' if her else 'ий'} {name.split()[1]}")
        return today, today + timedelta(days=size * count), name, rest
    found, rest = _cut(r"(?:в|на) (?:(?:эт|текущ)\w+|(?P<next>следующ)\w+) месяце?", words)
    if found:
        first = today.replace(day=1)
        since = moments._later(first, 1) if found["next"] else today
        return (since, moments._later(first, 2 if found["next"] else 1),
                f"в {'следующем' if found['next'] else 'этом'} месяце", rest)
    found, rest = _cut("на (?:весь )?день(?! рожд)", words)
    if found:
        return today, today + timedelta(days=1), "сегодня", rest
    found, rest = _cut("(?:в|на) конце? (?:этой )?недели", words)
    if found:
        return max(monday - timedelta(days=3), today), monday, "в конце недели", rest
    found, rest = _cut("(?P<two>поза)?вчера", words)
    if found:
        since = today - timedelta(days=2 if found["two"] else 1)
        return since, since + timedelta(days=1), found[0], rest
    found, rest = _cut(rf"через (?:(?:{moments.COUNT}) )?(?:день|дн(?:я|ей)|недел[юиь]"
                       rf"|месяц(?:а|ев)?)(?: во? (?:{_DAYS}))?", words)
    if found and (at := moments.understood(found[0], now.replace(hour=12))[1]):
        since = at.replace(hour=0, minute=0, second=0, microsecond=0)
        return since, since + timedelta(days=1), _named(since, now, True), rest
    # At night «завтра» and «в субботу» may still be this morning, as in moments.py.
    near = re.search(rf"завтра|\b(?:{_DAYS})\b", words)
    if not (days := moments.within(words, now - timedelta(hours=4 * bool(near)))):
        return None
    said, since, until = days
    since = since.replace(hour=0, minute=0, second=0, microsecond=0)
    rest = " ".join(words.replace(said, " ", 1).split())
    if re.search(r"\bнедел", said):
        name = ("на следующей неделе" if re.search("следу|буду", said) else
                "на этой неделе" if re.search("эт", said) else "в ближайшие семь дней")
    elif "выходн" in said:
        name = f"в {'следующие ' * bool(re.search('следу|буду', said))}выходные"
    elif until - since > timedelta(days=2):
        name = f"в {moments.MONTHS[since.month - 1][:-1]}е"
    else:
        name = _named(since, now, not re.search(_DAYS, said))
    more = re.fullmatch(r"(?P<before>.*?)\bи(?P<behind> .*)", rest)
    if more and (also := _days(f"{more['before']}{more['behind']}", now)) and (
            until - since <= timedelta(days=2)):  # «В субботу и в воскресенье».
        return min(since, also[0]), max(until, also[1]), f"{name} и {also[2]}", also[3]
    return since, until, name, rest


def when(words: str, now: datetime) -> When:
    """Today if nothing else is named."""
    words = re.sub(r"\b(?:на )?(сегодня|завтра)шн\w+(?: день)?\b", r"\1", _dated(words))
    words = re.sub(rf"({moments._ON}(?:{_DAYS}) и )(?=(?:{_DAYS})(?!\w))", r"\1в ", words)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days = _days(words, now)
    since, until, day, words = days or (today, today + timedelta(days=1), "сегодня", words)
    found, words = _cut(_PART, words)
    part = ""
    if found:
        part, begin, end = _HOURS[next(filter(None, found.groups()))]
        if not days and now >= today + timedelta(hours=end):  # «Что у меня утром», in the evening.
            since, until, day = since + timedelta(days=1), until + timedelta(days=1), "завтра"
    if until - since > timedelta(days=2):
        return When(since, until, day, "", words, True)
    if since_ := moments.behind("с", words):
        till = moments.behind("до", since_[1])
        begin_, end_ = map(int, moments._span(since_[0], till[0] if till else "двенадцать ночи")[
            1:].split("-"))
        rest = till[1] if till else since_[1]
        from_, to = since + timedelta(minutes=begin_), since + timedelta(minutes=end_)
        return When(from_, to, day, f"с {moments.of(from_)} до {moments.of(to)}", rest, True)
    if clock := moments._clock(words.split()):
        said = words.split()
        hands = said[clock[0] + (said[clock[0]] in moments._AT):clock[1]]
        hour, minute = moments.clock([*hands, *(
            [moments.PARTS[part.replace("ё", "е")]] if part in {"утром", "днём", "вечером"}
            and hands[-1] not in moments.HOUR else [])]) or (0, 0)
        hour += 12 * (0 < hour < 7 and not part and hands[-1] not in moments.HOUR)
        at = since.replace(hour=hour, minute=minute)
        return When(at, at + timedelta(hours=1), day, f"в {moments.hours(at)}",
                    " ".join(said[:clock[0]] + said[clock[1]:]), True)
    if part:
        since, until = since + timedelta(hours=begin), since + timedelta(hours=end)
    return When(since, until, day, part, words, bool(days or part))


class Look(NamedTuple):
    """What the hub is to tell: «дела» of some days, «когда» something is, what comes «дальше»."""

    how: str
    when: When
    about: str = ""  # The beginnings of the words that it must have.


_PLANS = (rf"план\w*|повестк\w+|распоряд\w+|расписани\w+|график\w*|запланир\w+|намеч\w+"
          rf"|предсто\w+|совещани\w+|{_MEETS}")
_BAG = re.compile(
    rf"(?:(?:{_US}|{_PLANS}|дел(?:а|о|ом)?|ок(?:но|ошко)|запис(?:ь|и|ей)|занят\w*|свобод\w+"
    r"|врем\w+|дня|дней|день|что|чем|чего|когда|(?:до|с) скольк\w+|как(?:ие|ой|ая|ое|их|ов\w?)?"
    r"|сколько|много|есть|ли|там|то|нибудь|либо|ничего|нет|ждет|ожидает|происходит|делаю|делаем"
    r"|делать|буд(?:ет|ут|у|ем)|был[аои]?|назначен\w*|записан\w*|отмечен\w*|стоит|стоят|ближайш\w+"
    r"|следующ\w+|дальше|потом|все|весь|всего|уже|еще|перв\w+|последн\w+|долж(?:ен|на|ны)|сделать"
    r"|нужно|надо|важн\w+|интересн\w+|вообще|именно|на|в|во|и|о|об|по|из|же)(?: |$))+")
_ASKS = re.compile(r"\b(?:что|чем|чего|как\w*|сколько|много|есть|ли|свобод\w+|занят[аы]?)\b"
                   r"|^(?:план|повестк|распоряд|расписани|график|мо[йяеи]|наш)")
_ANYTHING = re.compile(r"(?:есть |будет |намечается )*(?:ли )?(?:уже )?что (?:нибудь|то|либо)"
                       r"(?: (?:есть|будет|намечается|запланировано))*")
_NEXT = re.compile(r"\b(?:дальше|потом|следующ\w+|ближайш(?:ая|ее|ий|ую))\b")
_ONE_DAY = re.compile(r"\b(?:план|планам?|плану|повестк\w+|распоряд\w+|расписани\w+|график\w*"
                      r"|свобод\w+|занят[аы]?)\b")
_WHEN = (r"когда|где|(?:во|на|ко?|до) скольк\w+|в котором часу|какого(?: числа)?"
         r"|(?:в|на|к) как(?:ое|ой|ую|ому)(?: (?:время|день|дату|числ\w+|час\w*))?")
_IDLE = re.compile(
    rf"\b(?:{_US}|ли|там|то|будет|будут|был[аои]?|нач(?:ина|н)[её]?\w*|назначен\w*|запланир\w+"
    r"|записан\w*|стоит|следующ\w+|ближайш\w+|ид(?:у|ем|ти)|еду|едем|ехать|это|эт[аои]|опять|снова"
    r"|по плану|нужно|надо|день недели|время|точно|именно|же|сейчас|скоро)\b")
# What may be called otherwise in the calendar: «во сколько встреча с Петром».
_CALLED = re.compile(rf"\b(?:{_MEETS}|запис(?:ь|и)|при[её]м\w*|визит\w*)\b")
_BORN = r"(?:день|дни|дней|дня|дням) рождени\w"
_WHOSE_BORN = re.compile(r"(?:(?:у кого|чей|чьи|чья|кто|как\w+|что|есть|ли|сколько|когда|ближайш\w+"
                         r"|следующ\w+|скоро|буд(?:ет|ут)|у нас|в семье|там|нибудь|то|из|наших|и"
                         r"|празднует|отмечает|именинник\w*)(?: |$))+")
# What nobody has to call «у меня» to have it in a calendar.
_THINGS = re.compile(
    r"(?:(?:родительск|рабоч|общ|делов|школьн|классн)\w+ )?(?:встреч|трениров|стоматолог|врач"
    r"|доктор|прием|собрани|совещани|созвон|планерк|занят|урок|кружок|репетиц|маникюр|стрижк"
    r"|парикмахер|массаж|консультац|отпуск|экзамен|йог|танц|бассейн|фитнес|логопед|репетитор"
    r"|ветеринар|запись|событи|мероприяти)\w*(?: (?:со?|ко?|у|по|на) \w+(?: \w+)?)?"
    # Of these there are others than ours, too: they need a day.
    r"|(?P<day>(?:свидани|ужин|обед|концерт|вечеринк|свадьб|поездк|экскурси)\w*(?: со? \w+)?)")
_ANY_OF = re.compile(
    r"^(?:(?:есть|будет) ли (?:(?:у|со) (?:меня|нас|мной|нами) )?)(?!что\b|как\w+\b)")
_FOREIGN = re.compile(  # What is on the way, and what somebody has done.
    r"\b(?:заказ|доставк|доставят|курьер|еда\b|еду\b|письм|почт|мейл|хочу|чтобы|что\b|если\b|скажи"
    r"|передай|я (?:\w+ ){0,3}\w+(?:[аеиоуыя]л)(?:а|ся|ась)?\b(?<!был)(?<!была))")
# What others here know better, or nobody has in a calendar.
_OTHERS = re.compile(
    r"\b(?:погод|дожд|снег|снеж|солнц|закат|восход|рассвет|темне|светае|мороз|праздник|пасх"
    r"|новый год|рождеств|маслениц|лето|зима|осень|весна|затмен|полнолун|будильник|таймер|напомин"
    r"|таблет|лекарств|автобус|такси|поезд\b|матч|выбор|свет\b|воду|вода|отоплен|разбуд|подним"
    r"|включ|выключ|откл|просып|просн|встаю|встаем|ложусь|музык|песн|фильм|сериал|радио|новост"
    r"|спис|покупк|уборк|пылесос|сообщени|лидер|президент|чемпионат)|\w(?:ть|ти|чь|ться|тись|чься)\b")


def asked(words: str, now: datetime) -> Look | None:
    """What somebody wants to know of the calendar. None if it is about something else."""
    words = _bare(words)
    diary, words = _cut(rf"(?:(?:в|во|на|из|по) )?(?:(?:мо|наш|сво|эт|семейн|общ)\w* )*{_DIARY}",
                        words)
    words, whose = _bare(words) if diary else words, ""
    for at in re.finditer(r"\bу (\w+)", words):
        if _family(at[1]):
            whose, words = _begins(at[1]), f"{words[:at.start()]}у нас{words[at.end():]}"
            break
    span = when(words, now)
    rest, ours = span.rest, bool(diary or re.search(rf"\b(?:{_US})\b", words))
    born, left = _cut(_BORN, rest)
    if born:
        return _born(left, span, whose, now)
    ever = When(now, now + AHEAD, "", "", "", False)
    if re.search(r"\bбыл[аои]?\b", rest) and not span.named:
        ever = When(now - AHEAD, now, "", "", "", False)
    moment = (_ANY_OF.match(rest) or re.match(rf"(?:{_WHEN}) ", f"{rest} ")
              or re.search(rf" (?:{_WHEN})$", rest))
    if moment and not re.search(
            r"\b(?:свобод|занят(?!и)|план|расписани|ок(?:но|ошко)\b)", rest[moment.end():]):
        what = " ".join(_IDLE.sub(" ", rest.replace(moment[0].strip(), " ", 1)).split())
        known = _CALLED.sub(" ", what).split()
        if not known and not whose and (not what and ours and "где" not in moment[0]
                                        or re.fullmatch(_MEETS, what)):
            return Look("дальше", span if span.named else ever)
        about = [_begins(each) for each in known or what.split() if len(each) > 2]
        thing, sure = _THINGS.fullmatch(what), moment[0].split()[0] not in {"есть", "будет", "где"}
        if "где" in moment[0] and not (  # «Где стоматолог» may mean the nearest one.
                thing and (ours or span.named or re.match(_MEETS, what))):
            return None
        if (_OTHERS.search(what) or _FOREIGN.search(rest) or len(what.split()) > 5
                or not (what or whose)
                or not (ours and sure or thing and (span.named or not thing["day"]))):
            return None
        return Look("где" if "где" in moment[0] else "когда", span if span.named else ever,
                    " ".join(filter(None, [*about, whose])))
    if rest and not _BAG.fullmatch(rest):
        return None
    plans = re.search(rf"\b(?:{_PLANS})\b", rest)
    if _NEXT.search(rest) and not span.named and "какие" not in rest and (ours or plans):
        return Look("дальше", ever)
    if not diary:
        if _ANYTHING.fullmatch(rest) and span.named:
            return Look("дела", span, whose)
        if not _ASKS.search(rest) or not plans and not (ours and span.named):
            return None
        if not plans and re.search(r"\b(?:дел[ао]?|сделать)\b", rest) and span.day == "сегодня":
            return None  # Those are in the list.
        if plans and not (ours or span.named or re.search(r"\b(?:план|встреч)", rest)):
            return None
    if not span.named and not _ONE_DAY.search(rest):
        span = when("в ближайшие семь дней", now)
    past = re.search(r"\bбыл[аои]?\b", rest) or span.until <= now
    return Look("было" if past else "дела", span, whose)


def _born(left: str, span: When, whose: str, now: datetime) -> Look | None:
    """Whose birthday it is, or when that of somebody at home is."""
    ever = When(now, now + AHEAD, "", "", "", False)
    if not whose:
        name = re.sub(rf"\b(?:{_WHEN}|{_US}|ближайш\w+|следующ\w+|будет)\b", " ", left).split()
        if len(name) == 1 and _family(name[0]) and re.search(rf"\b(?:{_WHEN})\b", left):
            whose, left = _begins(name[0]), "когда"
    if not whose and re.fullmatch(_WHEN, left):
        return None  # Whose?
    asks = _WHOSE_BORN.fullmatch(left) or re.fullmatch(rf"(?:(?:{_WHEN}|{_US})(?: |$))+", left)
    if not asks or not re.search(
            rf"\b(?:{_WHEN}|у кого|чей|чьи|кто|как\w+|есть|ли|сколько)\b", left):
        return None
    if span.named and not re.search(r"\bкогда\b", left):
        return Look("дела", span, f"рожден {whose}".strip())
    return Look("когда", ever, f"рожден {whose}".strip())


# --- What is written down ---
_FRAME = (r"(?:(?:я |мы |мне |нам |ты )?(?:не )?(?:хочу|хотим|хотел[аи]? бы|надо|нужно|прошу|давай"
          r"|можешь|сможешь|могла бы|можно)(?: ты| мне| нам| тебя)? )?")
_MAKE = re.compile(
    rf"{_FRAME}(?P<verb>добав(?:ь|ить|им)|запи(?:ши|сать|шем)|внес(?:и|ти|ем)|занес(?:и|ти|ем)"
    r"|впи(?:ши|сать)|постав(?:ь|ить|им)|созда(?:й|ть|дим)|заплан(?:ируй|ировать|ируем)"
    r"|назнач(?:ь|ить|им)|установи(?:ть|м)?|помет(?:ь|ить)|отмет(?:ь|ить|им)|сдела(?:й|ть)|забей"
    r"|вбей|заведи)(?:те)?(?: (?:пожалуйста|мне|нам|еще))*(?P<what>(?: .+)?)")
_NEW = re.compile(rf"(?:нов(?:ая|ое) )(?P<what>{_MEETS}.*)")
_BEHIND = re.compile(  # «Завтра в два стоматолог, запиши в календарь».
    r"(?:у (?:меня|нас) )?(?P<what>(?!напомни|разбуди).+?)(?: и)? (?P<verb>запиши|добавь|внеси"
    rf"|занеси|отметь|поставь)(?: (?:это|ее|его|мне|пожалуйста))*"
    rf"(?P<into> (?:во?|на) (?:\w+ )?{_DIARY})")
_INTO = (rf"(?:во?|на) (?:(?:мо|наш|сво|эт|гугл|google|общ)\w* )?(?:(?P<which>\w+(?:[ыи]й|ой)) )?"
         rf"(?:{_DIARY}|расписание)(?: (?P<whose>\w+))?")
_EVENT = re.compile(r"^(?:(?:нов|одн)\w+ )?(?:событи[ея]|мероприяти[ея]|запись|пометку|отметку)"
                    r"(?: (?:под названием|о том|про|обо?))?(?!\w) ?")
_MEETING = re.compile(r"^ ?(?:(?:нов|важн|рабоч|делов)\w+ )*(?:встреч|событи|мероприяти|созвон"
                      r"|собрани|совещани|планерк|тренировк|урок|занятие|репетиц)")
_PRIVATE = re.compile(r"\b(?:запись к|прием|визит|врач|стоматолог|стрижк|маникюр|массаж|обед|ужин"
                      r"|завтрак|свидани|свадьб|вечеринк|экскурси|концерт|поездк|отпуск|командировк"
                      r"|рождени|годовщин|юбиле)")
_ELSEWHERE = re.compile(r"\b(?:спис|заметк|напомин|уведомл|оповещ|будильник|таймер|музык|песн"
                        r"|маршрут|дела\b|дело\b|задач|покупки|сообщени|поздравлен|письм)")
# What takes a day as a whole if nobody tells an hour.
_WHOLE = re.compile(r"\b(?:рожден|праздник|отпуск|каникул|выходн|годовщин|юбиле|именин|отгул"
                    r"|больничн|командиров|поездк|дежурств|приезжа|приед|уезжа|прилет|улет|день\b)")
_ALL_DAY = re.compile(r"\b(?:(?:на )?(?:весь|целый) день|без времени|не ?важно|не знаю|любое)\b")
# «Ужин завтра в семь» is in the evening, whatever a clock shows.
_LATE = re.compile(r"\b(?:ужин|кино|театр|концерт|спектакл|вечерин|гост|бар\b|ресторан|футбол|матч"
                   r"|свидани|корпоратив)")
_NEVER = re.compile(r"(?:нет|не надо|никак\w+|ничего|отмена|отмени|забудь|стоп|хватит|неважно"
                    r"|передумал\w?)\b.*")
_AGREES = re.compile(
    r"(?:(?:ну|о|ой) )*(?:да|ага|угу|хорошо|ладно|давай|конечно|можно|напомни)\b(?! не\b)")
_WELL = re.compile(
    r"(?:(?:ну|э+м*|ой|давай|наверное|где то|примерно|пусть|будет|это|часов)(?: |$))+")
_LASTS = (rf"на (?:(?:{moments.COUNT}) )?(?:полчаса|полчасика|час(?:а|ов|ик)?|минут\w*)"
          rf"(?: с половиной| (?:{moments.COUNT})(?: минут\w*)?)?(?! (?:утра|дня|вечера|ночи))")
_SPAN = (rf"со? (?P<a>{'|'.join(_OF_DAY)}|{_NTH})(?: (?P<of>{_MONTHS}|числа))?"
         rf"(?: (?:по|до) (?P<b>{_DAYS}|{'|'.join(_OF_DAY)}|{_NTH})(?: (?P<to>{_MONTHS}|числа))?)?")
_DAYS_LONG = rf"на (?:(?P<count>{moments.COUNT}) )?(?P<of>дн(?:я|ей)|день(?! рожд)|недел[юи])"


class Event(NamedTuple):
    """Nothing of it is known yet if that is None; `whole` days, up to the midnight after them."""

    title: str
    since: datetime | None
    until: datetime | None
    whole: bool | None
    every: str = ""


def written(words: str) -> tuple[str, str] | None:
    """What is to be written down and into which calendar, None if that is not wanted."""
    words = _bare(words)
    if behind := _BEHIND.fullmatch(words):
        words = f"{behind['verb']}{behind['into']} {behind['what']}"
    if not (made := _MAKE.fullmatch(words) or _NEW.fullmatch(words)):
        return None
    diary, what = _cut(_INTO, made["what"])
    which = ""
    if diary:
        which = diary["which"] or ""
        if diary["whose"]:
            if _family(diary["whose"]):
                which = diary["whose"]
            else:
                what = f"{made['what'][:diary.start('whose')]}{made['what'][diary.start('whose'):]}"
                what = _cut(_INTO.replace(r"(?: (?P<whose>\w+))?", ""), what)[1]
    elif _ELSEWHERE.search(what) or re.match(rf"{_FRAME}сдела", words):
        return None
    elif not _MEETING.match(what):  # «Запланируй уборку на субботу», «добавь ужин на пятницу».
        planned = made["verb"].startswith("заплан")
        if not (planned and _WHOLE.search(what) or (planned or _PRIVATE.search(what))
                and moments._pieces(what.split())):
            return None
    return _EVENT.sub("", what.strip()), which


def _first(day: str, of: str, now: datetime) -> datetime:
    """The next day of that name: «пятницы», «первого» of a month."""
    said = f"в {moments.DAYS[_OF_DAY.index(day)]}" if day in _OF_DAY else (
        f"в {day}" if day in moments.DAYS else f"{day} {of or 'числа'}")
    at = moments.understood(said, now.replace(hour=0, minute=0, second=0, microsecond=0))[1]
    assert at
    return at.replace(hour=0, minute=0)


def event(text: str, now: datetime) -> Event:
    """What these words want to have written down. The day is today if only an hour is named."""
    text, day = _dated(text), timedelta(days=1)
    lasting, rest = _cut(_DAYS_LONG, text)
    span, title = _cut(_SPAN, rest if lasting else text)
    if span and (span["b"] or lasting):
        since = _first(span["a"], span["of"] or span["to"] or "", now)
        if span["b"]:
            until = _first(span["b"], span["to"] or span["of"] or "", since) + day
        else:
            until = since + day * round(float(moments.NUMBERS.get(
                lasting["count"], 1))) * (7 if lasting["of"][0] == "н" else 1) if lasting else since
        return Event(_title(title), since, until, True)
    text = re.sub(_SPAN, lambda one: f"в {moments.DAYS[_OF_DAY.index(one['a'])]}" if (
        one["a"] in _OF_DAY) else one[0], text)
    long = None
    lasts, rest = _cut(_LASTS, text)
    begins = moments.behind("с", rest)
    ends = moments.behind("до", begins[1] if begins else rest)
    if lasts and (begins or moments._clock(rest.split())) and (found := moments.duration(lasts[0])):
        long, text = timedelta(seconds=found[0]), rest
    elif begins and ends or ends and moments._clock(ends[1].split()):
        text = ends[1]
    else:
        begins = ends = None
    if begins:
        text = f"{begins[1] if long else ends[1] if ends else ''} в {begins[0]}"
    whole = bool(_ALL_DAY.search(text))
    if whole:
        text = _ALL_DAY.sub("", text)
    title, at, every = moments.understood(text, now)
    hour = moments.understood(text, now, alarm=True)[1] or re.search(
        rf"\b(?:{moments._any(moments.PARTS)})\b", text)
    if at is None or not hour:  # Perhaps a day or some of them.
        days = _days(text, now)
        if days:
            whole = whole or _WHOLE.search(days[3]) is not None or days[1] - days[0] > 2 * day
            return Event(_title(days[3]), days[0], days[1], whole or None, every)
        return Event(_title(title), at and at.replace(hour=0, minute=0), None,
                     bool(at and (whole or _WHOLE.search(title))) or None, every)
    if 6 < at.hour < 12 and _LATE.search(title) and not re.search(r"\bутр", text):
        at += timedelta(hours=12)
    if ends and not long:
        minute = [int(each) for each in moments._span(
            moments.hours(at), ends[0])[1:].split("-")]
        long = timedelta(minutes=(minute[1] - minute[0]) % 1440)  # Also past midnight.
    return Event(_title(title), at, at + (long or timedelta(hours=1)), False, every)


_HEAD = re.compile(  # «Встречу с врачом» is called «встреча с врачом», but «я еду» stays.
    r"^(?P<how>(?:\w+(?:ую|юю) )*)(?!\w*(?:еду|иду|йду|везу|веду|лечу|беру|буду|могу|хочу)\b)"
    r"(?P<what>\w{2,}(?:[чкцтнрлдвсзм]у|ию)\b)")


def _title(text: str) -> str:
    text = re.sub(r"^(?:(?:что|чтобы|о том|как|про|и|на|в|меня|у (?:меня|нас))(?: |$))+"
                  r"|(?: (?:и|на|в|с|пожалуйста))+$", "", _EVENT.sub("", text.strip()))
    return _HEAD.sub(lambda head: re.sub(r"юю\b", "яя", re.sub(r"ую\b", "ая", head["how"])) + (
        head["what"][:-1] + {"у": "а", "ю": "я"}[head["what"][-1]]), text)


def told(what: Event, now: datetime) -> str:
    """When that is, as she confirms it."""
    assert what.since and what.until
    last = what.until - timedelta(days=1)
    if not what.whole:
        at = moments.spoken(what.since, "", now)
        return at if what.until - what.since == timedelta(hours=1) else (
            f"{at.rpartition(' в ')[0]} с {moments.of(what.since)} до {moments.of(what.until)}")
    if last <= what.since:
        day = moments.spoken(what.since.replace(hour=9), "", now).rpartition(" в ")[0].strip(",")
        return day + ", на весь день" * (not re.search("рожден|праздник", what.title))
    since, until = _date(what.since), re.sub("ого(?= )", "ое", _date(last)).replace(
        "третьего", "третье")
    if what.since.month == last.month:
        since = since.rpartition(" ")[0]
    return f"с {since} по {until}"


# --- What cannot be done, and what was not understood ---
_CHANGE = re.compile(
    rf"{_FRAME}(?:удали(?:ть)?|убери|убрать|отмени(?:ть)?|сотри|вычеркни|(?:по|о)чисти(?:ть)?"
    r"|освободи|перенеси|перенести|сдвинь|передвинь|переставь|измени(?:ть)?|поменяй|переименуй"
    r"|обнови|отредактируй|исправь|сбрось)(?:те)?\b.*"
    rf"\b(?:календар|расписани|{_MEETS}|запись (?:к|на|из)\b|стоматолог|врач|прием\b|созвон"
    r"|совещани|собрани|тренировк|стрижк|маникюр|свидани|отпуск).*")
_OURS = re.compile(rf"\b{_DIARY}|^(?=.*\b(?:план(?:ы|ов|ах)|запланир\w+)\b)(?=.*\b(?:{_US})\b)"
                   r"|\bмо\w+ (?:\w+ )?встреч")
_PUBLIC = re.compile(
    r"\b(?:майя|юлианск|григорианск|лунн|церковн|православн|народн|китайск|восточн|еврейск|древн"
    r"|придума|изобре|что такое|адвент|напомн|напомин|разбуд|будильник|таймер|включ|выключ|переда"
    r"|заметк|запомни|какое число|спис|правительств|римск|разниц|закажи|вызови|отправь|пошли"
    r"|напиши|позвони)")


_AGAIN = re.compile(
    r"(?:перенеси|передвинь|сдвинь|переставь|измени|исправь|поменяй|удали|убери|отмени|сотри)"
    r"(?: (?:это|ее|его|их|эту|время|встречу|запись))*(?P<when> .+)?")


def another(before: str, said: str, now: datetime) -> str:
    """«А послезавтра», «а у Маши», «а врач», «перенеси на восемь» after a request of these."""
    words = re.sub(r"^(?:(?:а|и|ну|нет|лучше|тогда|теперь|потом) )+", "", said)
    new, last = bool(written(before)), asked(before, now)
    if words == said and not _AGAIN.fullmatch(words) or not (new or last):
        return ""
    rather = _AGAIN.fullmatch(words)
    if rather and not new and " " not in words:  # «Отмени» alone is no more than «хватит».
        return ""
    if rather or new:
        when_ = (rather["when"] or "") if rather else words
        return "измени запись в календаре" if not when_ or not when(when_, now).rest else ""
    if re.fullmatch(r"(?:на|в) следующ\w+", words):
        words += " неделе"
    if whose := re.fullmatch(r"у (\w+)", words):
        if whose[1] not in {"меня", "нас"} and not _family(whose[1]):
            return ""
        return re.sub(r"\bу \w+", words, before) if re.search(r"\bу \w+", before) else (
            f"{before} {words}")
    then = when(words, now)
    if then.named and not then.rest:
        part = not _days(words, now) and (days := _days(before, now))
        return f"{when(before, now).rest} {days[2] if part and days else ''} {words}".replace(
            "  ", " ")
    return f"когда у меня {words}" if last and last.how == "когда" and (
        _THINGS.fullmatch(words)) else ""


class Agenda:
    """What one station knows of the calendars: `hub` tells it there, aloud unless it is to be
    `quiet`, and gives back the words; `ask` asks somebody and brings the reply; `reminders` are
    what she reminds of here."""

    def __init__(self, hub: Callable[..., str | None],
                 ask: Callable[[str], tuple[str, bytes] | None],
                 reminders: reminders.Reminders,
                 now: Callable[[], datetime] = datetime.now) -> None:
        self.hub, self.ask, self.reminders, self.now = hub, ask, reminders, now

    def wish(self, words: str) -> Callable[[], str] | None:
        words = _bare(words)
        if herself.asked(words) == "calendar":  # «Как добавить встречу в календарь».
            return None
        if new := written(words):
            return partial(self.write, *new)
        if _CHANGE.fullmatch(words) and not _ELSEWHERE.search(words):
            return lambda: CANNOT
        if look := asked(words, self.now()):
            return partial(self.look, look)
        if _OURS.search(words) and not _PUBLIC.search(words):
            return lambda: herself.CALENDAR
        return None

    def look(self, look: Look) -> str:
        """The hub answers that itself, and with it what she reminds of in that time."""
        days = look.when
        mine = self.reminders.told(max(days.since, self.now()), days.until) if (
            look.how == "дела" and not look.about) else ""
        told = self.hub(_bars(LOOK, look.how, days.since, days.until, days.day, days.part,
                              look.about, mine.translate(_STOPS)))
        return "" if told else " ".join(filter(None, (LOST, mine)))

    def today(self) -> str:
        """For «доброе утро»: nothing if there is nothing."""
        today = when("", self.now())
        told = self.hub(_bars(LOOK, "утро", today.since, today.until, today.day, "", "", ""),
                        quiet=True) or ""
        return "" if told.startswith(NOTHING) else told

    def write(self, text: str, which: str) -> str:
        now, whole = self.now(), False
        for _ in range(QUESTIONS):
            new = event(text, now)
            if new.every:
                return REPEATS
            question = (WHAT if not new.title else WHEN if new.since is None else
                        HOUR if new.whole is None and not whole else "")
            if not question:
                break
            if (reply := self.ask(question)) is None or not reply[0]:
                return ""
            said = _WELL.sub("", " ".join(encyclopedia.words(reply[0])), count=1)
            if question != WHAT and _ALL_DAY.search(said):
                whole, said = True, _ALL_DAY.sub("", said).strip()
            elif _NEVER.fullmatch(said):
                return "Хорошо, ничего не записала."
            if moments.clock(said.split()):
                said = f"в {said}"
            if question == WHAT:
                text = f"{said} {text}"
            elif not said or not event(said, now).title:
                text = f"{text} {said}"
        else:
            return "Не поняла, ничего не записала."
        if whole:
            new = new._replace(whole=True)
        since = new.since
        assert since
        until = new.until or since + timedelta(days=1)
        new = new._replace(until=until)
        title = f"{new.title[0].upper()}{new.title[1:]}"
        for _ in range(QUESTIONS):
            answer = self.hub(_bars(PUT, title, since, until, "дни" * bool(new.whole), which),
                              quiet=True)
            if not answer:  # None: it may have been written down all the same.
                return SILENT if answer is None else UNSAVED
            if answer.startswith(DONE):
                into = answer.removeprefix(DONE).strip(" .")
                there = f" в календарь «{into}»" if which else ""
                return f"Записала{there}: {new.title}, {told(new, now)}."
            if answer.startswith(ABSENT) and not new.whole:  # That she can do without one.
                at = moments.spoken(since, "", now)
                if (reply := self.ask(f"{ABSENT}. Напомнить об этом {at}?")) is None:
                    return ""
                agrees = _AGREES.match(" ".join(encyclopedia.words(reply[0])))
                return self.reminders.once(new.title, since) if agrees else (
                    "Хорошо, ничего не записала.")
            if not answer.endswith("?"):  # Else it is what Home Assistant says of an error.
                return answer if "календар" in answer.lower() else UNSAVED
            if (reply := self.ask(answer)) is None or not reply[0]:
                return ""
            said = " ".join(encyclopedia.words(reply[0]))
            if _NEVER.fullmatch(said):
                return "Хорошо, ничего не записала."
            which = re.sub(rf"\b(?:во?|на|{_DIARY}|давай|лучше|мой|мо[юе])\b", "", said).strip()
            which = which.partition(" ")[0]
        return UNSAVED


def _bars(begins: str, *parts: str | datetime) -> str:
    return begins + "|".join(each if isinstance(each, str) else f"{each:%Y%m%d%H%M}"
                             for each in parts)
