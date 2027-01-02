"""Requests to the home for later, and two of them in one phrase, as stock Alice takes them.

«Выключи свет через пятнадцать минут», «открой шторы завтра в восемь утра»: kept here like a
reminder, and asked for at that time as if somebody had said it then. «Включи ночник на полчаса»
is two requests, and so is «запусти пылесос и включи музыку» (`parts`).
"""

from __future__ import annotations

import re
from datetime import datetime

from alice_mcp import alarms, moments, reminders, router, routines, wishes, wordings

NONE = "Отложенных команд нет."
KNOWS = "знаком ли тебе"  # So the hub is asked whether it has this thing (vega_devices.yaml).
# What can wait: how she promises it, and what undoes it.
DO = {"включи": ("включу", "выключи"), "выключи": ("выключу", "включи"),
      "отключи": ("отключу", "включи"), "открой": ("открою", "закрой"),
      "закрой": ("закрою", "открой"), "запусти": ("запущу", "останови"),
      "останови": ("остановлю", "запусти"), "подними": ("подниму", "опусти"),
      "опусти": ("опущу", "подними"), "зажги": ("зажгу", "погаси"),
      "погаси": ("погашу", "зажги")}
# Only the home does: music and the like never wait, and timers have ways of their own.
_SOUNDS = (r"музык|мелоди|радио|пес[не]|сказк|подкаст|аудио|книг|трек|плейлист|альбом|шум"
           r"|колыбельн|пение|(?:что|чего) ?нибудь")
OTHER = re.compile(
    rf"\b(?:{_SOUNDS}|таймер|будильник|напомин|звук|громкост|видео|фильм|кино|сериал|мульт|канал"
    r"|новост|блюту|bluetooth|колонк|станци|погод)")
# But these, said like that, are one more thing to switch: «выключи музыку и свет».
PLAYS = re.compile(r"\w+ (?:всю |эту )?(?:музыку|радио|песню|сказку|подкаст)")
_DO = "|".join(DO)
SETS = r"(?:поставь|заведи|установи|создай|добавь)"
KEPT = r"(?:таймер|будильник|напоминание)"
ENDS = re.compile(r"(?:отмени|отключи|выключи|удали|убери|сними|сбрось) (?P<all>все )?.*"
                  r"\b(?:таймер|будильник|напоминани)")
WAKES = re.compile(rf"(?:разбуди|{SETS} (?:\w+ )*будильник)\b")
WAITS = {"включи", "открой", "подними", "запусти", "зажги"}  # For who is woken, not for the night.
_WHEN = (rf"(?:{moments.COUNT}|час\w*|пол|полчаса|полдень|полночь|половин\w+|завтра|послезавтра"
         rf"|{'|'.join(moments.DAYS)})\b")
START = re.compile(
    rf"(?:{_DO}|{SETS}|выруби|сделай|выставь|засеки|напомни|напоминай|разбуди|запиши|удали|убери|отмени|сбрось"
    r"|расскажи|скажи|покажи|найди|прочитай|почитай|спой|продолжи|переключи|перемотай|прибавь|убавь"
    r"|увеличь|уменьши|позвони|начни|сыграй|переведи|как(?:ая|ой|ое|ие|ого)|сколько|кто|что|где"
    r"|когда|(?:в|вы)ключай|(?:от|за)крывай|запускай|потуши|вруби|приглуши|оставь|закажи|вызови"
    r"|(?:по)?(?:громче|тише)|запомни|забудь|повтори|позови|спроси|помолчи|перенеси|вычеркни|отметь"
    r"|(?:под)?брось|загадай|отложи|пошути|отправь|пришли|подскажи|доложи|купи"
    r"|(?:больше )?не (?:беспоко|отвлекай|мешай|тревожь)\w*|тихий час)\b", re.IGNORECASE)
# What somebody is to be told may have an « и » of its own.
TELLS = re.compile(r"(?:(?:напиши(?! со? )|ответь(?= )|передай|позови|спроси)(?:те)?"
                   r"|скажи(?= (?:во? |на )?\w+ что\b))\b", re.IGNORECASE)
_DISH = re.compile(r"рецепт |как (?:(?:мне|нам|правильно|вкусно) )*(?:при|с|за|ис|по)?"
                   r"(?:готовить|варить|печь|жарить|тушить) ", re.IGNORECASE)
_OF_IT = re.compile(r"(?:как|сколько|кто|что|где|когда)\b", re.IGNORECASE)
# «Спроси у Маши, где пульт и где ключи» is one question to her, as two about one dish are.
_OF_ONE = re.compile(rf"{_DISH.pattern}|(?:спроси|узнай|уточни)(?:те)? ", re.IGNORECASE)
_LETTER = re.compile(r"(?:отправь|пошли|напиши)(?:те)? (?:\w+ )?(?:письмо|сообщение|смс)\b"
                     r"(?!.* что)", re.IGNORECASE)
_ITS = re.compile(r"(\w+) (?:его|ее|их)\b(.*)")
ASKS = re.compile(rf"(?:погода|новости|курс) |{_DISH.pattern}|{START.pattern}"
                  r"|(?:(?:я|мы) \w+ )?(?:уже |снова )?можно (?:снова |уже )?"
                  r"(?:беспокоить|шуметь)\b",
                  re.IGNORECASE)
# «Выключи свет, выключи музыку»: the recognizer writes no commas. Only behind a simple order.
_SIMPLE = re.compile(
    rf"(?P<one>(?:{_DO}) (?:весь |всю |эту )?(?:свет|музыку|радио|лампу|ночник|гирлянду|подсветку"
    r"|телевизор|чайник|кондиционер|обогреватель|пылесос)(?: (?:во?|на) \w+)?) "
    rf"(?P<two>(?:{_DO}|{SETS}|сделай|засеки|напомни|разбуди|скажи|расскажи|позови|помолчи)\b.+)",
    re.IGNORECASE)
# «Отмени будильник на семь, поставь на восемь», «не буди меня в семь, разбуди в девять».
_INSTEAD = re.compile(
    r"(?P<one>(?:\w+ )?(?:(?:отмени|убери|удали|выключи|отключи|сними|сбрось) (?:\w+ )?"
    r"(?:будильник|таймер|напоминани)\w*|не буди(?:те)?(?: меня| нас)?)(?: .+?)?)(?<! и)(?<! а) "
    rf"(?P<two>(?:{SETS}|разбуди|напомни|засеки)\b.+)", re.IGNORECASE)
_NOUN = (r"(?:свет|музыку|радио|сказку|лампу|ночник|гирлянду|подсветку|торшер|телевизор|чайник"
         r"|кофеварку|кофемашину|кондиционер|обогреватель|вентилятор|увлажнитель|осушитель"
         r"|вытяжку|пылесос)")
_HOW_MUCH = r"(?:по)?(?:ярче|тусклее|темнее|светлее|тише|громче|теплее|холоднее|прохладнее)"
_IN = r"(?:во?|на) \w+"
# «Выключи свет, музыку и чайник», «сделай свет ярче, а музыку тише».
_ROW = re.compile(
    rf"(?P<do>{_DO}) (?P<row>{_NOUN}(?:,? {_NOUN})+(?:,? и {_NOUN})?)"
    r"(?P<there>(?: (?:во?|на) \w+)?)"
    rf"|сделай (?:(?P<in>{_IN}) )?(?P<one>\w+ (?:{_IN} )?{_HOW_MUCH}(?: {_IN})?),? (?:а|и)"
    rf" (?P<two>\w+ (?:{_IN} )?{_HOW_MUCH}(?: {_IN})?)", re.IGNORECASE)
# «Включи на кухне радио, а в зале джаз».
BESIDE = re.compile(
    rf"(?P<one>(?P<do>{_DO}|поставь) .+?),? а (?P<there>(?:во?|на) \w+) (?P<two>.+)",
    re.IGNORECASE)
_STANDS = r"(?:будильники|таймеры|напоминания|сценарии)"
_STANDING = re.compile(
    rf"(?:(?:а|какие|покажи|назови|перечисли|прочитай|скажи|есть|ли|у меня|мои|все|сейчас|стоят"
    rf"|включены|остались) )*{_STANDS}(?: (?:и )?{_STANDS})+(?: (?:есть|стоят|у меня|сейчас))*")
AND = re.compile(r",? (?:а )?(?:и|потом|затем)(?: (?:потом|затем|ещ[её]|также|заодно))? ",
                 re.IGNORECASE)
# How something is to work, which does not matter to who switches it off: «на охлаждение».
_HOW = (rf" на (?:(?:{moments.COUNT}) (?:градус|процент)\w*|\w+ режим\w*|(?:охлажд|обогрев|нагрев"
        r"|тепл|холод|осушен|сушк|вентил|проветр|макс|мин|полную)\w*)")
# So much, or a time that begins later. A heater may well be meant to heat up to «двадцати двух».
_TO = re.compile(r"\b(?:процент|градус|(?:через|со?|после)\b)|(?:обогрев|конди|конвек|радиат|бойл"
                 r"|печ|духов|^подними|^опусти|температур|яркост|влажн|осуш|вентил|тепл\w+ пол)"
                 r"(?!.* (?:час|утра|дня|вечера|ночи|полу))")
# «Включи Короля и Шута» is one name: of two things without a verb each the home has one at least.
THING = re.compile(rf"{router._THING.pattern}|{router.NAMED.pattern}"
                   r"|\b(?:гирлянд|кофе|проектор|бра\b)")
LONGEST = 4  # Words of a second thing without a verb of its own: «и телевизор на кухне».
# But this is no thing: «выключи свет и всё» does not want everything switched off.
NOTHING = re.compile(
    r"(?:все$|не\b|ничего|спасибо|пожалуйста|хватит|спать|спокойной|доброй|(?:по)?быстр|скорее"
    r"|пусть|пускай|давай|можешь|иди|иду|пошли|пойдем|только|почему|зачем|как|проверь|посмотри"
    r"|(?:я|мы|ты)\b)")

# What is asked for by its name alone, and the question for it.
TOPICS = [(re.compile(way), asks) for way, asks in (
    (r"(?:(?:\w+(?:ая|ую|ий|ый|ей)|как|как там) )?(?:погод(?:\w|ой)|прогноз)(?: погоды)?"
     r"(?: на (?:сегодня|день|улице))?"
     r"|какая (?:сегодня |сейчас )?погода(?: сегодня| на улице)?|что (?:там )?на улице",
     "какая погода"),
    (r"(?:погод(?:\w|ой)|прогноз(?: погоды)?)"
     r"( (?:на|во?|завтра|послезавтра|утром|днем|вечером|ночью)\b.*)", r"какая погода\1"),
    (r"(?:(?:последн\w+|свеж\w+|главн\w+) )?новост\w+(?: дня)?|какие новости",
     "расскажи новости"),
    (r"новости (?:спорт|мир|полит|экон|наук|техн|войн|город|белгр|серб|росс)\w*", r"\g<0>"),
    (r"(?:точное )?время|сколько (?:сейчас )?времени|который (?:сейчас )?час", "сколько времени"),
    (r"(?:сегодняшн\w+ )?(?:число|дат[ауы]|день недели)|какое (?:сегодня )?число"
     r"|какой (?:сегодня )?день(?: недели)?", "какое сегодня число"),
    (r"(?:мо[ию] |наши )?(?:план\w*|дела|календарь|расписание)(?: на (?:сегодня|день))?"
     r"|что (?:(?:у (?:меня|нас)|там|есть|стоит|записано|запланировано) )*(?:в (?:мо[ей]м )?"
     r"календаре|на сегодня)(?: на (?:сегодня|день))?", "что у меня сегодня"),
    ("что у (?:меня|нас) сегодня", "что у меня сегодня"),
    (r"(?:мо[ию] |наши )?((?:план\w*|дела|расписание) (?:на|в) .+)", r"\1"),
    (r"температур[ауы]( .+)?", r"какая температура\1"), (r"влажность( .+)?", r"какая влажность\1"),
    (rf"({wordings._CASH})", r"курс \1"),
    (r"((?!загадай)(?:\w+ )?(?:анекдот|шутк[уи]|факт|стих\w*|сказку)(?: про \w+| дня)?)",
     r"расскажи \1"), (r"(?:загадай )?((?!загадай)(?:\w+ )?загадку(?: про \w+)?)", r"загадай \1"))]
ASKED = re.compile(r"(?:как(?:ая|ой|ое|ие)|сколько|что у|что стоит|есть ли|будет ли|нужен ли"
                   r"|нужно ли|курс)\b")
_BOTH = "который час и какое сегодня число"  # The hub tells that in one sentence.
_NAMED = re.compile(r"погод|прогноз|новост|врем[яе]|\bчас\b|числ|\bдат|температур|влажност|факт"
                    r"|анекдот|шутк|загадк|стих|сказк|план|дела\b|расписан|календар")
_LEADS = re.compile(
    r"^(?:(?:а|ну|пожалуйста|(?:под|рас)?скажи|прочитай|почитай|покажи|назови|сообщи|дай|включи|мне"
    r"|нам|про|обо?|как(?:ая|ой|ие|ое)|что (?:там )?со?|что в|сейчас|еще|заодно|сначала) )+")
_NEXT = re.compile(r"(?<!\bмои)(?<!\bнаши) (?=(?:погод|новост|курс |температур|влажност|время\b"
                   r"|(?:мои |наши )?(?:планы|расписание)\b|как(?:ая|ой|ое|ие)\b|который час"
                   r"|во сколько|сколько (?:времени|стоит|градусов)|что (?:со?|в|у (?:меня|нас)) "
                   r"|(?:нужен|будет) ли\b))")
# What the home knows, too, though one does not ask for it by its name alone.
_WHOLE = re.compile(
    r"(?:во сколько|когда) (?:(?:сегодня|завтра) )?(?:закат|рассвет|восход)(?: солнца)?"
    r"(?: сегодня| завтра)?|какой (?:сегодня )?(?:день недели|праздник)(?: сегодня)?"
    r"|какие (?:у (?:меня|нас) )?(?:будильники|напоминания|таймеры|дела|планы)"
    r"(?: на (?:сегодня|завтра))?|нужен ли (?:(?:сегодня|завтра) )?зонт(?: сегодня| завтра)?"
    r"|как одеться(?: сегодня| завтра)?"
    r"|сколько (?:(?:сейчас|сегодня) )?градусов(?: на улице| дома| в \w+)?")

_RATE = rf"(?:{wordings._CASH}|биткоин\w*)"
_AIR = re.compile(r"(?P<one>температур|влажност)[аыуь] и (?:какая )?(?:влажность(?: воздуха)?"
                  r"|температура)(?P<there> .+)?")


def topic(words: str) -> str:
    """«Погоду на завтра» as a question, "" if that is none of them."""
    return next((found.expand(asks) for way, asks in TOPICS if (found := way.fullmatch(words))), "")


def also(asks: str, other: str) -> str:
    """«Погоду в Москве и Белграде», «курс евро и доллара», «новости спорта и политики»: that
    question of the other, too."""
    day = r"(?:на )?(?:сегодня|завтра|послезавтра)"
    if ASKED.match(other) or topic(other):
        return ""
    if "новости " in asks and topic(
            news := f"новости {re.sub('^(?:во?|об?|про) ', '', other)}"):
        return wordings.known(news)
    if asks.startswith("курс ") and " " not in other:
        return f"курс {other}"
    there = re.search(rf" (?:(?P<on>во?|на) \w+|дома|здесь|тут|{day})$", asks)
    if there and there["on"] and " " not in other and not re.fullmatch(day, other):
        other = f"{there['on']} {other}"
    return f"{asks[:there.start()] if there else asks} {other}" if re.fullmatch(
        rf"{day}|(?:во?|на) \w+", other) else ""


def _asked(words: str) -> str:
    """That one question as the home knows it, "" if it knows none that is so."""
    way = wordings.known(words)
    for each in (way, words):
        bare = _LEADS.sub("", each)
        if asks := topic(bare) or topic(each) or bare * bare.startswith("курс "):
            return words if ASKED.match(words) else asks
    return way if _WHOLE.fullmatch(way) or ASKED.match(way) and router.known(way) else ""


def questions(phrase: str) -> list[str]:
    """«Погода и новости», «скажи время, погоду и курс доллара»: each of them as a question,
    nothing if one is something else, or if they are one for the hub."""
    words, asked, named = _plain(phrase), list[str](), False
    if not _NAMED.search(words) and "курс " not in words:
        return []
    if air := _AIR.fullmatch(_LEADS.sub("", words)):
        return [f"какая {each}{air['there'] or ''}" for each in sorted(
            ("температура", "влажность"), key=lambda each: not each.startswith(air["one"]))]
    for piece in AND.split(words):
        part, found = "", list[str]()
        for each in _NEXT.split(piece):  # «Время погода» has no comma.
            part = f"{part} {each}".lstrip()
            if asks := _asked(part):  # «Курс доллара евро» has none, either.
                found += [f"курс {cash}" for cash in re.findall(_RATE, asks)] if re.fullmatch(
                    rf"курс(?: {_RATE}){{2,}}", asks) else [asks]
                part, named = "", True
        if part:
            bare = _LEADS.sub("", part)
            if ASKED.match(bare) or ASKED.match(part):
                found.append(part if ASKED.match(part) else bare)
            elif asked and (re.fullmatch(_RATE, part) if asked[-1].startswith("курс ")
                            else "новости " in asked[-1] and also(asked[-1], part)
                            or re.fullmatch(r"(?:в|на) (?!сегодня|завтра)\w+", part)):
                found, named = [also(asked[-1], part)], True
            if part != piece or not all(found) or not found:
                return []  # «… голова ноет к перемене погоды».
        asked += found
    if {"сколько времени", "какое сегодня число"} <= set(asked):
        asked = [_BOTH, *(each for each in asked if each not in {
            "сколько времени", "какое сегодня число"})]
    return asked if named and len(asked) > 1 else []


def parts(phrase: str, now: datetime | None = None) -> list[str]:
    """The requests in it, mostly two, nothing if it is one."""
    phrase, now = phrase.strip(" .!?"), now or datetime.now()
    if _STANDING.fullmatch(words := _plain(phrase)):
        return [f"какие у меня {each}" for each in re.findall(_STANDS, words)]
    if row := _ROW.fullmatch(phrase):
        there = f" {row['in']}" if row["in"] else ""
        return [
            _known(f"сделай {row[each]}{there}") for each in ("one", "two")] if row["one"] else [
            f"{row['do']} {each}{row['there']}" for each in re.findall(_NOUN, row["row"])]
    if (two := BESIDE.fullmatch(phrase)) and router._ROOM.search(two["there"]) and (
            not START.match(two["two"])):
        return [two["one"], f"{two['do']} {two['two']} {two['there']}"]
    return questions(phrase) or [
        one for each in _two(phrase, now) for one in parts(each, now) or [_known(each)]]


def _known(each: str) -> str:
    """One of them as the home knows it: the whole phrase was none of its own."""
    words = _plain(each)
    return each if wishes.ABOUT.fullmatch(words) or (
        means := wordings.known(words)) == words else means


def _timed(words: str, now: datetime) -> tuple[str, str]:
    """What is left without the time in them, and that as it was said, "" if there is none."""
    left, at, _ = _moment(words, now)
    if at is None:
        return words, ""
    rest, when = left.split(), list[str]()
    for word in words.split():
        if rest and word == rest[0]:
            rest.pop(0)
        else:
            when.append(word)
    return left, " ".join(when)


def _then(words: str, now: datetime) -> tuple[str, str] | None:
    """«Через час разбуди меня»: the order and the time before it, if it begins with one."""
    for order in re.finditer(r"(?<= )(?=\w)", words):
        when, rest = words[:order.start()].strip(), words[order.end():]
        if START.match(rest):
            left, at, _ = _moment(when, now)
            return (rest, when) if at and not left else None
    return None


def apart(words: str, now: datetime) -> bool:
    """Whether not all of these orders are for the same time: «выключи свет и в семь включи радио»
    is, «в семь выключи свет и включи радио» is not."""
    return _then(words, now) is None and any(
        START.match(rest := words[at.end():]) or _then(rest, now) for at in AND.finditer(words))


def _two(phrase: str, now: datetime) -> list[str]:
    """The first request and the rest, nothing if it is one."""
    if (lead := _then(_plain(phrase), now)) and not WAKES.match(lead[0]):
        return [f"{lead[1]} {each}" for each in parts(lead[0], now)]  # All of that at this time.
    if simple := _SIMPLE.match(phrase) or _INSTEAD.match(phrase):
        joints = [(simple["one"], simple["two"])]
    else:
        joints = [(phrase[:at.start()], phrase[at.end():]) for at in AND.finditer(phrase)]
    for first, second in joints:
        if re.match(r"\w+(?:ть|ти|чь)\b", second) and re.match(
                rf"(?:{_DO}|поставь|сделай)\b(?!.*(?:\w(?:ть|ти|чь)|спис\w+)\b)", _plain(first)):
            second = wishes._order(_plain(second))  # «Включи свет и поставить чайник».
        tells = TELLS.match(second)
        if (not ASKS.match(f"{first} ") and not ASKS.match(f"{_known(first)} ")
                and not wishes.ABOUT.fullmatch(_plain(first))
                or _OF_ONE.match(f"{first} ") and _OF_IT.match(second)
                or re.search(r"\bкроме\b", first) and not START.match(second)):
            continue
        said, more = _plain(first), _plain(second)
        verb, _, thing = said.partition(" ")
        if (its := _ITS.match(more)) and not re.search(r"\b(?:таймер|будильник)", said):
            if verb not in DO or simple:  # «Найди список и удали его» is one.
                continue
            second = more = f"{its[1]} {_moment(thing, now)[0]}{its[2]}"
        elif _LETTER.match(first) and tells or simple and PLAYS.match(said) and PLAYS.match(more):
            continue
        if then := _then(more, now):  # «… и через час разбуди меня», «… и через час выключи».
            left = _timed(said, now)[0].partition(" ")[2]
            return [first, f"{then[1]} {then[0]}{f' {left}' * (then[0] in DO)}"]
        if turned := re.fullmatch(rf"(?P<at>(?:во?|на) \w+) (?P<do>{_DO})"  # «… и в зале включи».
                                  rf"|(?P<does>{_DO}) (?P<there>(?:во?|на) \w+)", more):
            thing = re.sub(r" (?:во?|на) .*", "", said.partition(" ")[2])
            return [first, f"{turned['do'] or turned['does']} {thing} "
                           f"{turned['at'] or turned['there']}"]
        if tells or START.match(second) or wishes.ABOUT.fullmatch(more):
            if (WAKES.match(said) and more.partition(" ")[0] in WAITS and not OTHER.search(more)
                    and _moment(more, now)[1] is None and moments.duration(more) is None):
                at, every = moments.understood(said, now, alarm=True)[1:]
                if at is not None:  # «Разбуди в семь и включи свет»: not now.
                    return [first, f"{more} {_plain(moments.spoken(at, every, now))}"]
            bare = re.match(rf"({SETS})(?: его)?(?= (?:на|в|во|через) {_WHEN})", more)
            if bare and (kept := re.search(r"\b(?:таймер|будильник)", said)):
                second = f"{bare[1]} {kept[0]}{more[bare.end():]}"  # «… и поставь на девять».
            if (simple and (day := re.search(rf"\b{moments._BESIDE}\b", said))
                    and not re.search(moments._BESIDE, more)):
                second = re.sub(r"^\w+(?: меня| нас| будильник| таймер)?",
                                rf"\g<0> {day[0]}", second)  # «Завтра не буди в семь, разбуди в …».
            return [first, second]
        if (ends := ENDS.match(said)) and re.match(r"(?:все )?(?:таймер|будильник|напомин)", more):
            return [first, f"{verb} {'все ' * bool(ends['all'] and 'все ' not in more)}{more}"]
        thing, when = _timed(more, now)
        if verb in {*DO, "приглуши"} and " и " not in thing:  # «… свет и телевизор через час».
            first, more = f"{first} {when}".strip(), thing
            when = f" {when or _timed(said, now)[1]}".rstrip()
        if (verb in {*DO, "приглуши"} and not NOTHING.match(more)
                and THING.search(f"{said} {more}")
                and not re.search(r"(?<!гостин)(?:ую|юю|ые|ие)$", said)  # «Старые и новые песни».
                and (not OTHER.search(said) or (
                PLAYS.fullmatch(said) and router._THING.match(more) and not OTHER.search(more)))
                and len(more.split()) <= LONGEST
                and moments.duration(more) is None and _moment(more, now)[1] is None
                and re.match(r"\d", more) is None):
            if router._ROOM.fullmatch(more) and re.search(r" (?:во?|на) ", said):
                more = str(router._only(router._ROOM, router.ROOMS, more))  # «В спальне и детской».
            if re.match(r"(?:во?|на) ", more):  # «В спальне и на кухне» is one thing in two places.
                thing = re.sub(r" (?:во?|на) .*", "", _timed(said, now)[0])
                return [first, f"{thing} {more}{when}"]
            return [first, f"{verb} {more}{when}"]
        if re.match(rf"{SETS} .*\b{KEPT}", said) and re.match(KEPT, more):
            return [first, f"{verb} {more}"]
        if verb in DO and re.search(_NOUN, said) and re.match(rf"{KEPT} (?:на|в|через)\b", more):
            return [first, f"поставь {more}"]  # «Включи ночник и таймер на полчаса».
    said = _plain(phrase)
    verb, _, thing = said.partition(" ")
    if (verb in DO and re.search(r"\bна\b", said) and not re.search(r"\bчерез\b", said)
            and not OTHER.search(said) and (length := moments.duration(said)) is not None):
        seconds, first = length
        thing = re.sub(_HOW, "", first.partition(" ")[2])
        if thing and _moment(first, now)[1] is None:
            return [first, f"{DO[verb][1]} {thing} через {moments.length(seconds)}"]
    if (verb in DO and not _TO.search(said)
            and (not OTHER.search(said) or re.search(rf"\b(?:{_SOUNDS})", said))
            and (till := moments.behind("до", said))):  # «Включи свет до одиннадцати».
        clock, first = till
        if thing := re.sub(_HOW, "", first.partition(" ")[2]):
            return [first, f"{DO[verb][1]} {thing} в {clock}"]
    return []


class Later(reminders.Reminders):
    """What one station has to ask for. `tell` does it there: whether that was possible."""

    says, done, late = "{}", "asked for later", alarms.LATE_S

    def said(self, text: str) -> str | None:
        """The answer to a phrase, None if nothing in it is to wait."""
        words = _plain(text).split()
        if any(word.startswith("отложен") for word in words):
            if alarms.CANCEL.isdisjoint(words):
                return self.standing()
            return self.cancel(" ".join(word for word in words if not re.match(
                "отложен|команд|вс[её]", word) and word not in alarms.CANCEL), "все" in words)
        now = datetime.fromtimestamp(self.now())
        what, at, every = self.asked(" ".join(words), now)
        if at is None:
            return reminders.PASSED if moments.passed(" ".join(words), now) and self.asked(
                " ".join(word for word in words if word != "сегодня"), now)[1] else None
        if len(self.due) >= reminders.MOST:
            return "Отложенных команд уже слишком много."
        key = f"{at.isoformat()} {every or 'once'} {what}"
        if not self.change(set(), {key: at.timestamp()}):
            self.change({key})
            return "Не могу сохранить команду, она не отложена."
        waits = (at - now).total_seconds()
        when = (f"через {moments.length(round(waits))}" if "через" in words and waits < 86400
                else moments.spoken(at, every, now))
        return f"Хорошо, {self.promise(key)} {when}."

    def thing(self, text: str) -> str:
        """What a phrase wants to have switched later, nothing if nothing in it is to wait."""
        return self.asked(_plain(text), datetime.fromtimestamp(self.now()))[0].partition(" ")[2]

    @staticmethod
    def asked(phrase: str, now: datetime) -> tuple[str, datetime | None, str]:
        what, at, every = _moment(phrase, now)
        if (at is None or OTHER.search(phrase) or what.partition(" ")[0] not in DO
                or re.search(r"\b(?:когда|если|пока|до$)\b", what)  # Nobody here waits for that,
                or re.fullmatch(r"\w+ (?:его|ее|их|это)", what)  # or knows what it is.
                or what.endswith(" все") and not routines.ALL.fullmatch(what)):
            return "", None, ""
        return (what, at, every) if " " in what else ("", None, "")

    def promise(self, key: str) -> str:
        verb, _, thing = self.what(key).partition(" ")
        return f"{DO[verb][0]} {'всё' if thing == 'все' else thing}"

    def standing(self) -> str:
        now = datetime.fromtimestamp(self.now())
        kept = "; ".join(
            f"{moments.spoken(datetime.fromtimestamp(due), self.often(key), now)} "
            f"{self.promise(key)}"
            for key, due in sorted(self.due.items(), key=lambda item: item[1]))
        return f"{kept[0].upper()}{kept[1:]}." if kept else NONE

    def cancel(self, about: str, every: bool) -> str:
        if not (chosen := self.chosen(about)):
            return self.standing()
        if len(chosen) > 1 and not every:
            return f"{self.standing()} Какую отменить?"
        self.change(chosen)
        return "Отложенные команды отменены." if len(chosen) > 1 else "Отложенная команда отменена."


def _plain(text: str) -> str:
    words = alarms._words(text)
    return " ".join(words[words[:1] in (["вега"], ["vega"], ["пожалуйста"]):])


def _moment(phrase: str, now: datetime) -> tuple[str, datetime | None, str]:
    """«На двадцать пять градусов», «на кухне» and «упражнение перед сном» are no moments."""
    what, at, every = moments.understood(re.sub(r"\b(на|перед)\b", r"\1_", phrase), now)
    return what.replace("_", ""), at, every
