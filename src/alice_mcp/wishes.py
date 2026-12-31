"""«Не могла бы ты включить свет» is «включи свет»: what people say around an order.

Every parser here, the router and the hub know orders as orders. So whatever asks for one in another
way is turned into it once, before any of them. Only at the beginning of a phrase, and only before
these verbs: «можешь ли ты петь» and «надо подумать» stay what they are. So is what goes on from the
last phrase: «а в спальне?», «а завтра?».
"""

from __future__ import annotations

import re
from datetime import datetime

from alice_mcp import later, moments, places, router, wordings

_ENDS = {"ить": "(?:ить|ишь|им|ил[аи]?)", "ать": "(?:ать|аешь|аем|ал[аи]?)"}
# An order, and the same verb in «можешь …», «… ли ты», «давай …» and «хочу, чтобы ты …».
ORDERS = {
    "включи": f"включ{_ENDS['ить']}|послуша(?:ть|ем)", "выключи": f"выключ{_ENDS['ить']}",
    "отключи": f"отключ{_ENDS['ить']}", "переключи": f"переключ{_ENDS['ить']}",
    "поставь": f"постав{_ENDS['ить']}", "установи": f"установ{_ENDS['ить']}",
    "заведи": "заве(?:сти|дешь|дем|л[аи]?)", "засеки": "засе(?:чь|чешь|чем|кл[аи]?|к)",
    "сделай": f"сдел{_ENDS['ать']}", "открой": "откр(?:ыть|оешь|оем|ыл[аи]?)",
    "закрой": "закр(?:ыть|оешь|оем|ыл[аи]?)", "убери": "уб(?:рать|ерешь|ерем|рал[аи]?)",
    "прибавь": f"прибав{_ENDS['ить']}", "убавь": f"убав{_ENDS['ить']}",
    "увеличь": f"увелич{_ENDS['ить']}", "уменьши": f"уменьш{_ENDS['ить']}",
    "приглуши": f"приглуш{_ENDS['ить']}", "погаси": "пога(?:сить|сишь|сим|сил[аи]?)",
    "зажги": "за(?:жечь|жжешь|жжем|жгл[аи]|жег)", "останови": f"останов{_ENDS['ить']}",
    "запусти": "запус(?:тить|тишь|тим|тил[аи]?)", "продолжи": f"продолж{_ENDS['ить']}",
    "повтори": f"повтор{_ENDS['ить']}", "отмени": f"отмен{_ENDS['ить']}",
    "удали": f"удал{_ENDS['ить']}", "добавь": f"добав{_ENDS['ить']}",
    "запиши": "запи(?:сать|шешь|шем|сал[аи]?)", "напомни": f"напомн{_ENDS['ить']}",
    "запомни": f"запомн{_ENDS['ить']}",
    "разбуди": f"разбуд{_ENDS['ить']}", "расскажи": "расска(?:зать|жешь|жем|зал[аи]?)",
    "подскажи": "подска(?:зать|жешь|жем|зал[аи]?)", "скажи": "ска(?:зать|жешь|жем|зал[аи]?)",
    "покажи": "пока(?:зать|жешь|жем|зал[аи]?)", "узнай": f"узн{_ENDS['ать']}",
    "спроси": "спро(?:сить|сишь|сим|сил[аи]?)", "передай": "переда(?:ть|шь|дим|л[аи]?)",
    "посчитай": f"посчит{_ENDS['ать']}", "прочитай": f"прочит{_ENDS['ать']}",
    "почитай": f"почит{_ENDS['ать']}", "загадай": f"загад{_ENDS['ать']}",
    "переведи": "переве(?:сти|дешь|дем|л[аи]?)", "найди": "най(?:ти|дешь|дем)|наш(?:ел|л[аи])",
    "создай": "созда(?:ть|шь|дим|л[аи]?)", "составь": f"состав{_ENDS['ить']}",
    "измени": f"измен{_ENDS['ить']}", "поменяй": "поменя(?:ть|ешь|ем|л[аи]?)",
    "очисти": f"очист{_ENDS['ить']}", "вычеркни": "вычерк(?:нуть|нешь|нем|нул[аи]?)",
}
_KIND = (r"(?:(?:а|ну|и|эй|ка|слушай|послушай|пожалуйста|будь (?:так )?добр[аы]?|будь другом"
         r"|будьте (?:так )?добры) )*")
_ASKS = "|".join((
    r"(?:ты |вы )?(?:не )?(?:мог(?:ла|ли)? бы|с?можешь|с?можете)(?: ли)?(?: (?:ты|вы)\b)?",
    r"(?:ты |вы )?(?:не )?(?=\w+(?:ешь|ишь|ашь)\b)", r"(?:я )?тебя (?:попрошу|прошу)",
    r"(?:я )?(?:попрошу|прошу)(?: (?:тебя|вас)\b)?(?: чтобы ты\b)?", r"можно",
    r".* чтобы ты"))
# With these somebody may speak of what they do themselves: «мне нужно сделать уроки».
_OWN = "|".join((
    r"(?:мне |нам )?(?:нужно|надо|необходимо|пора)(?: бы\b)?(?: (?:мне|нам)\b)?",
    r"(?:я |мы )?(?:бы )?(?:хочу|хотим|хотел[аи]?)(?: бы\b)?",
    r"(?:мне |нам )?хо(?:чется|телось бы)", r"давай(?:те)?(?: ка\b)?(?: мы\b)?"))
THEIRS = {"открой", "закрой", "сделай", "убери", "запиши", "расскажи", "подскажи", "скажи",
          "покажи", "спроси", "передай", "посчитай", "прочитай", "почитай", "загадай", "переведи",
          "найди", "запомни", "создай", "составь", "измени", "поменяй"}
_FRAME = re.compile(rf"{_KIND}(?:{_ASKS}|(?P<own>{_OWN})) ?"
                    r"(?:(?:пожалуйста|мне|нам|сейчас|просто|лучше|еще) )*"
                    r"(?P<verb>\w+)(?: ли)?(?: (?:ты|вы))?\b *(?P<rest>.*)")
_VERBS = [(order, re.compile(f"{order}(?:те)?|{forms}")) for order, forms in ORDERS.items()]
_CALLS = re.compile(rf"{_KIND}(?=\S)")
# What the recognizer writes where people have said something else: nobody puts out a tap, and
# «Вега, сдаюсь» grows together.
_MISHEARD = [(re.compile(heard), said) for heard, said in (
    (r"^(?:вегас|vegas) (?=(?:делай|начала?о?|колько|кажи|топ|вет|пой|ледующ\w+|пасибо|даюсь"
     r"|даемся|покойной|мени)\b)", "с"), (r"^сначало$", "сначала"),
    (r"^(?:вегас|vegas) (?=(?:когда|как(?:ой|ая|ое|ие|ого)?|кто|что|чей|почему|во сколько|включи"
     r"|выключи|поставь|добавь|напомни|разбуди)\b)", ""),
    # Called from the next room, the end of her name stays before a short word, or takes its place.
    (r"^(?:(?:я|это|видео|время|[вбмпл][еи]\w{1,2}) )?\w{0,5}[пмх]ауза$", "пауза"),
    (r"^(?:я|это|видео|время|[вбмпл][еи]\w{1,2}) (?=(?:стоп|хватит|замолчи)$)", ""),
    (r"^(?:я )?замолчу$", "замолчи"),
    (r"^(?:(?:вегас|vegas) ?с?[тt]?[оo]?[пp]?|сто|софт)$", "стоп"),
    (r"^погаси кран\b", "погаси экран"), (r"^(добавь|запиши) в дело ", r"\1 в дела "),
    (r"^(добавь|запиши) список ", r"\1 в список "), (r"\bзвуки лиса\b", "звуки леса"),
    (r"^буди (?=меня|нас)", "разбуди "), (r"^напомина(?:ю|ет) ", "напоминай "),
    (r"\bкажчас\b", "каждый час"), (r"^хватим поминать\b", "хватит напоминать"),
    (r"^тиш(?:ина|[еи]н) (?=один|два|две|три)", "тише на "),
    (r"^цвет (?=на \w+ процент)", "свет "),
    (r"^(брать|взять|нужен) [лр][ие]зонт?\b", r"\1 ли зонт"), (r"^(?:в )?сочине ", "сочини "),
    (r"^((?:давай )?(?:по|сы)?играем) гордо$", r"\1 в города"), (r"^игра (?=еще )", "играй "),
    (r"^мена$", "отмена"), (r"\blo?una\b", "луна"), (r"\bщас\b", "сейчас"),
    (r"\bвысокосн", "високосн"), (r"\bмаслян?иц", "маслениц"),
    (r"^когда тро[ие]тся$", "когда троица"),
    (r"\bbitcoin\b", "биткоин"), (r"\bтемнея\b", "темнее"), (r"\bпод кастом\b", "подкастом"),
    (r"\bкак дело$", "как дела"), (r"\b(паузу|(?:по)?тише|(?:по)?громче) весь день$", r"\1 везде"),
)]
# What it makes of «ФМ» and «радио» belongs to the name beside it: «ретрофэн», «радиокнига».
_PLAYS = re.compile(r"(?:(?:включи|поставь|запусти|переключи на)|.* под) ")
_STATION = [(re.compile(heard), said) for heard, said in (
    (r"\bрадио(?!станц|канал|нян|прием|спектак|постанов|актив)(?=\w{3})", "радио "),
    (r"(?<=\w\w) ?(?:ф[эе]?[мн]|f[aeu]?[mn]|(?<= )ф)(?=$| на | в | везде)", " фм"),
    (r"^(?:де|de|дев)(?: фм| радио|$)", "ди фм"), (r"^европ?люс\b", "европа плюс"),
    (r"(?:^|\bрадио )(?:маяк|майя|мая|моя)(?=$| на | в | везде)", "радио маяк"),
)]
# No reminder, but a question: «напомни, какая завтра погода».
_REMINDS = re.compile(
    r"напомни(?:те)? (?:(?:мне|нам|пожалуйста) )*(?=(?:как(?! только)(?:ой|ая|ое|ие|ую|ого)?"
    r"|сколько|кто|где|почему|зачем|чей|котор\w+)\b)")
_JOKES = {"включи тишину": "выключи звук", "включи темноту": "выключи свет"}

_NTH = rf"(?:{moments._any(moments.NTH)})(?: (?:числа|{moments._any(moments.MONTHS)}))?"
_ANYWHERE = rf"(?:во?|на) \w*(?:{'|'.join(router.ROOMS)})\w{{0,3}}|на улице|дома"
_DAY = (rf"(?:на )?(?:сегодня|завтра|послезавтра)|утром|днем|вечером|ночью|{moments._ON}"
        rf"(?:{'|'.join(moments.DAYS)})|на (?:следующей )?недел[юе]|(?:на|в) выходны[ех]"
        rf"|(?:на )?(?:{_NTH}|новый год)")
_AND = r"(?:(?:а|и|ну|лучше|тогда|теперь|тоже|также|еще|что|как) )*"
_ALSO = r"(?: (?:тоже|также|пожалуйста|лучше))*"
_GOES_ON = re.compile(rf"(?P<no>(?:нет|ой|не (?:там|здесь|тут|в \w+)) )?{_AND}"
                      rf"(?:(?P<day>{_DAY})|(?P<room>{_ANYWHERE})|(?P<city>во? \w+(?: \w+)?))"
                      rf"{_ALSO}")
_BACK = re.compile(rf"(?:(?:а|и|ну|теперь|потом|все|пожалуйста) )*(?P<verb>{'|'.join(later.DO)})"
                   r"(?: (?:обратно|назад|его|ее|их|уже|пожалуйста))*")
# After a place near by: another one.
_MORE = re.compile(r"(?:(?:а|и|ну|есть|какие|какая|какой|какое) )*еще"
                   r"(?: (?:есть|какие|какая|какой|какое|один|одна|одно|одну|рядом))*")
# «Курс евро», «а доллара»: another one in its place.
_SWAPS = [(re.compile(rf"(?P<ask>{ask}){gone}(?P<rest>{rest})"),
           re.compile(rf"{_AND}(?:сделай )?(?P<it>{it})(?: свет| цвет)?{_ALSO}"))
          for ask, gone, rest, it in (
    ("курс ", "(?!.* к ).+", "", wordings._CASH),
    ("новости ?", ".*", "", rf"(?:про |о |об )?(?:{'|'.join(wordings._TOPICS)})\w*"),
    ("включи ", wordings._COLOUR, " свет.*", wordings._COLOUR),
    ("сколько .*", "до .+", "", "до .+"),
    ("сколько (?:будет|стоит) .+ ", f"в {wordings._CASH}", "", f"в {wordings._CASH}"))]
_CITY = (rf"(?!(?:{_DAY}|во? (?:сколько|как\w+|котор\w+))(?!\w))во? [^ ]+"
         rf"(?: (?!(?:{_DAY}|на|во?|через)(?!\w))[^ ]+)?")
_WEATHER = re.compile(r"\b(?:погод|дожд|снег|снеж|вет[ер]|температур|градус|холодно|тепло|жарко"
                      r"|зонт|осадк|гололед|оде[тв]|наде[тв])")
_BY_DAY = re.compile(rf"{_WEATHER.pattern}|\b(?:солн|праздник|рассвет|закат|восход|напоминани"
                     r"|день недели)")
# The hub knows the weather of a week by the names of its days, and nine more by how far they are.
FEASTS = {"новый год": "первого января", "рождество": "седьмого января",
          "старый новый год": "четырнадцатого января"}
_DATE = re.compile(
    rf"\b(?:(?P<eve>(?:в|на) (?:новогоднюю ночь|ночь на (?:новый год|первое января)))"
    rf"|(?:на |во? )?(?P<date>{_NTH}|(?:старый )?новый год|(?<!католическое )рождество"
    rf"|через (?:день|\w+ дн(?:я|ей))"
    rf"|(?P<named>(?:эт|ближайш|следующ)\w+ (?:{'|'.join(moments.DAYS)}))))(?!\w)")
_KEEPS = re.compile(r"\b(?:напомин|напомн|запомн|запиши|добавь|разбуди|будильник)")
# Other words for what the hub is asked of a day, of a part of it, or of now.
_WHEN = (rf"(?:на )?(?:сегодня|(?:после)?завтра)|{moments._ON}(?:{'|'.join(moments.DAYS)})"
         r"|(?:на|в) выходны[ех]")
_PART = r"утром|днем|вечером|ночью|на (?:утро|день|вечер|ночь)"
_WORDED = [(re.compile(asked), known) for asked, known in (
    (r"\b(на (?:сегодня|(?:после)?завтра))шн\w+ день\b", r"\1"),
    (r"\b(на (?:сегодня|(?:после)?завтра))шн\w+ (?=утро|вечер|ночь)", r"\1 на "),
    (r" у нас\b|^у нас ", ""),
    (rf"^((?:{_WHEN}|{_PART})(?: (?:{_WHEN}|{_PART}))*) ((?:какая|какой|сколько) .+)", r"\2 \1"))]
_SKY = re.compile(
    rf"(?:(?:(?P<day>{_WHEN})|(?P<part>{_PART})|(?P<soon>когда)"
    r"|(?P<ends>(?:за)?кончится|прекратится|перестанет(?: идти)?)"
    r"|(?P<ahead>будет|будут|станет|пойдет|начнется|ожидается)"
    r"|(?P<now>сейчас|идет|на улице|за окном)"
    r"|(?P<sky>(?:(?:по)?(?:тепл|холод)|жар[кч]|прохладн|мороз|замороз|солн|ясно|пасмурн|облачн"
    r"|туман|метел)\w*)"
    r"|(?P<wind>вет(?:ер|ра|рен)\w*)|(?P<wet>дождь?|снег)|(?P<warm>температура|градусов)"
    r"|ли|уже|скоро|очень|сильн\w+|не|там|какая|какой|сколько|воздуха|чем (?:сегодня|вчера))"
    r"(?: |$))+")
_THAN = re.compile(r"\b(?:по)?(?:теплее|теплеет|холоднее|холодает)\b")
_BY_ROOM = re.compile(
    r"\b(?:температур|градус|влажн|жарк|холодн|прохладн|тепл|душн|сыр|сух|светл|темн|тускл|ярк"
    r"|включен|выключен|горит|работает|(?:по)?громче|(?:по)?тише|громкост)")
_BY_CITY = re.compile(
    r"\b(?:погод|дожд|снег|вет[ер]|температур|градус|который час|времени|восход|закат)")


def plain(said: str) -> str:
    """The order in these words, or they as they are."""
    words = " ".join(_words(said))
    meant = _order(_corrected(words, _MISHEARD))
    if played := _PLAYS.match(meant):
        meant = played[0] + _corrected(meant[played.end():], _STATION)
    meant = _dated(wordings.known(meant))
    return said if meant == words else meant


def _dated(words: str, now: datetime | None = None) -> str:
    """«Погода первого января» is «погода в пятницу» if that is one of the next six days."""
    if _KEEPS.search(words):
        return words
    if not _WEATHER.search(words):
        return _weather(words)
    now = now or datetime.now()

    def named(date: re.Match[str]) -> str:
        said = FEASTS["новый год" if date["eve"] else date["date"]] if (
            date["eve"] or date["date"] in FEASTS) else date["date"]
        said = "в " * bool(date["named"]) + said + " числа" * (said in moments.NTH)
        at = moments.understood(said, now.replace(hour=0, minute=0))[1]
        ahead = (at.date() - now.date()).days if at else -1
        night = " ночью" if date["eve"] else ""  # «Завтра ночью» is the night after that day.
        if night and 0 < ahead < 4:
            ahead -= 1
        if at is None or not 0 <= ahead < 7 or night and ahead > 6:
            return date[0] if at is None or not 7 <= ahead < 16 or night else f"через {ahead} дней"
        day = ("сегодня", "завтра", "послезавтра")[ahead:ahead + 1] or (
            f"{'во' if at.weekday() == 1 else 'в'} {moments.DAYS[at.weekday()]}",)
        return day[0] + night

    return _weather(_DATE.sub(named, _corrected(words, _WORDED)))


def _weather(words: str) -> str:
    """This question about the weather as the hub knows it."""
    if not (asks := _SKY.fullmatch(words)):
        return words
    when = " ".join(filter(None, asks.group("day", "part")))
    if asks["wet"]:
        if asks["ends"]:  # It is told until when.
            return f"будет ли {asks['wet']} {when}".strip()
        if asks["soon"]:
            return f"будет ли {asks['wet']} на этой неделе"
        return "какая сейчас погода" if asks["now"] and not (when or asks["ahead"]) else words
    if asks["wind"] and not (asks["part"] or asks["soon"]):
        return f"какой ветер {asks['day'] or 'сегодня' * bool(asks['ahead'])}".strip()
    if asks["sky"] and asks["soon"]:
        return "погода на неделю"
    if _THAN.search(words) and "вчера" not in words and "сегодня" not in (asks["day"] or ""):
        return f"будет ли {asks['day'] or 'завтра'} теплее"
    if when and (asks["sky"] or asks["part"] and asks["warm"]):
        return f"какая погода {when}"
    if asks["sky"] and (asks["ahead"] or asks["now"]):
        return "какая погода" if asks["ahead"] else "какая сейчас погода"
    return words


def _corrected(words: str, slips: list[tuple[re.Pattern[str], str]]) -> str:
    for heard, said in slips:
        words = heard.sub(said, words)
    return words


def _order(words: str) -> str:
    if words in _JOKES:
        return _JOKES[words]
    if asks := _REMINDS.match(words):
        return words[asks.end():]
    frame = _FRAME.fullmatch(words)
    verb, _, rest = words.partition(" ")  # «Выключить свет» is an order, too.
    own = frame and frame["own"]
    if frame:
        verb, rest = frame["verb"], frame["rest"]
    for order, forms in _VERBS:
        if (frame or verb.endswith(("ть", "ти", "чь", "те"))) and forms.fullmatch(verb) and not (
                own and order in THEIRS):
            return f"{order} {rest}".strip()
    lead = _CALLS.match(words)  # «Пожалуйста, выключите свет».
    return _order(words[lead.end():]) if lead and lead.end() else words


def follow(before: str, said: str) -> str:
    """What this means after that phrase, "" if it is one of its own."""
    before, said = " ".join(_words(before)), " ".join(_words(said))
    verb, _, thing = before.partition(" ")
    if back := _BACK.fullmatch(said):
        if not thing or later.DO.get(verb, ("", ""))[1] != back["verb"]:
            return ""
        lasts = moments.duration(thing)  # «Включи свет на полчаса»: it is over now.
        return f"{back['verb']} {lasts[1] if lasts else thing}"
    if _MORE.fullmatch(said):
        return f"{before}{places.MORE}" if places.asked(before) else ""
    for asked, other in _SWAPS:
        if (old := asked.fullmatch(before)) and (new := other.fullmatch(said)):
            return wordings.known(f"{old['ask'].strip()} {new['it']}{old['rest']}")
    more = _GOES_ON.fullmatch(said)
    if more is None:
        return ""
    if more["day"]:  # «Завтра вечером», «а утром»: of the same day.
        gone = _PART if re.fullmatch(_PART, more["day"]) else _DAY
        before = _without(rf"{gone}|сейчас", before)
        return _dated(f"{before} {more['day']}") if _BY_DAY.search(before) else ""
    if more["city"]:
        if not _BY_CITY.search(before):
            return ""
        return wordings.known(f"{_without(_CITY, before)} {more['city']}")
    if not (verb in later.DO or _BY_ROOM.search(before)):
        return ""
    there = f"{_without(_ANYWHERE, before)} {more['room']}"
    return f"{later.DO[verb][1]} {thing} и {there}" if more["no"] and verb in later.DO else there


def _without(what: str, said: str) -> str:
    return " ".join(re.sub(rf"\b(?:{what})(?!\w)", " ", said).split())


def _words(said: str) -> list[str]:
    return re.findall(r"\w+", said.lower().replace("ё", "е"))
