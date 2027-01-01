"""Requests to the home for later, and two of them in one phrase, as stock Alice takes them.

«Выключи свет через пятнадцать минут», «открой шторы завтра в восемь утра»: kept here like a
reminder, and asked for at that time as if somebody had said it then. «Включи ночник на полчаса»
is two requests, and so is «запусти пылесос и включи музыку» (`parts`).
"""

from __future__ import annotations

import re
from datetime import datetime

from alice_mcp import alarms, moments, reminders, router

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
    rf"(?:{_DO}|{SETS}|выруби|сделай|выставь|засеки|напомни|разбуди|запиши|удали|убери|отмени|сбрось"
    r"|расскажи|скажи|покажи|найди|прочитай|почитай|спой|продолжи|переключи|перемотай|прибавь|убавь"
    r"|увеличь|уменьши|позвони|начни|сыграй|переведи|как(?:ая|ой|ое|ие|ого)|сколько|кто|что|где"
    r"|когда|(?:в|вы)ключай|(?:от|за)крывай|запускай|потуши|вруби|приглуши|оставь|закажи|вызови"
    r"|(?:по)?(?:громче|тише)|запомни|забудь|повтори"
    r"|(?:больше )?не (?:беспоко|отвлекай|мешай|тревожь)\w*|тихий час)\b", re.IGNORECASE)
# What somebody is to be told may have an « и » of its own.
TELLS = re.compile(r"(?:(?:напиши(?! со? )|ответь(?= )|передай)(?:те)?"
                   r"|скажи(?= (?:во? |на )?\w+ что\b))\b", re.IGNORECASE)
_DISH = re.compile(r"рецепт |как (?:(?:мне|нам|правильно|вкусно) )*(?:при|с|за|ис|по)?"
                   r"(?:готовить|варить|печь|жарить|тушить) ", re.IGNORECASE)
_OF_IT = re.compile(r"(?:как|сколько|кто|что|где|когда)\b", re.IGNORECASE)
ASKS = re.compile(rf"(?:погода|новости|курс) |{_DISH.pattern}|{START.pattern}", re.IGNORECASE)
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


def parts(phrase: str, now: datetime | None = None) -> list[str]:
    """The two requests in it, nothing if it is one."""
    phrase, now = phrase.strip(" .!?"), now or datetime.now()
    for joint in AND.finditer(phrase):
        first, second = phrase[:joint.start()], phrase[joint.end():]
        tells = TELLS.match(second)
        if (not ASKS.match(f"{first} ") or AND.search(second) and not tells
                or _DISH.match(f"{first} ") and _OF_IT.match(second)):
            continue
        said, more = _plain(first), _plain(second)
        verb = said.split()[0]
        if tells or START.match(second):
            if (WAKES.match(said) and more.partition(" ")[0] in WAITS and not OTHER.search(more)
                    and _moment(more, now)[1] is None and moments.duration(more) is None):
                at, every = moments.understood(said, now, alarm=True)[1:]
                if at is not None:  # «Разбуди в семь и включи свет»: not now.
                    return [first, f"{more} {_plain(moments.spoken(at, every, now))}"]
            bare = re.match(rf"({SETS})(?: его)?(?= (?:на|в|во|через) {_WHEN})", more)
            if bare and (kept := re.search(r"\b(?:таймер|будильник)", said)):
                second = f"{bare[1]} {kept[0]}{more[bare.end():]}"  # «… и поставь на девять».
            return [first, second]
        if (ends := ENDS.match(said)) and re.match(r"(?:все )?(?:таймер|будильник|напомин)", more):
            return [first, f"{verb} {'все ' * bool(ends['all'] and 'все ' not in more)}{more}"]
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
                return [first, f"{re.sub(' (?:во?|на) .*', '', said)} {more}"]
            return [first, f"{verb} {more}"]
        if re.match(rf"{SETS} .*\b{KEPT}", said) and re.match(KEPT, more):
            return [first, f"{verb} {more}"]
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
                or re.search(r"\b(?:когда|если|пока|до$)\b", what)):  # Nobody here waits for that.
            return "", None, ""
        return (what, at, every) if " " in what else ("", None, "")

    def promise(self, key: str) -> str:
        verb, _, thing = self.what(key).partition(" ")
        return f"{DO[verb][0]} {thing}"

    def standing(self) -> str:
        now = datetime.fromtimestamp(self.now())
        kept = "; ".join(
            f"{moments.spoken(datetime.fromtimestamp(due), self.often(key), now)} "
            f"{self.promise(key)}"
            for key, due in sorted(self.due.items(), key=lambda item: item[1]))
        return f"{kept[0].upper()}{kept[1:]}." if kept else NONE

    def cancel(self, about: str, every: bool) -> str:
        chosen = self.latest() if about.startswith(reminders.LAST) else moments.those(
            about, {key: self.what(key) for key in self.due})
        if not chosen:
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
