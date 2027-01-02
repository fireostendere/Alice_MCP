"""What she does by herself, set by voice: at a time again and again, with the sun, or when
something at home becomes so.

«По будням в семь включай свет и говори погоду», «за полчаса до заката включай ночник», «если в
спальне станет холодно, скажи» (docs/SMART_HOME.md). They belong to the whole home and lie in one
private file, each with the station where it was set: there it is done as if somebody said so then.
What is measured at home only the hub knows (vega_scenes.yaml).
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from os.path import commonprefix
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from alice_mcp import (
    agenda,
    alarms,
    later,
    moments,
    past,
    printer,
    router,
    station_commands,
    wordings,
)
from alice_mcp.encyclopedia import words as _plain

LOOK, MEASURE = "вега сценарии ", "вега датчик "
MOST, MOST_ACTS, MOST_WORDS = 50, 4, 40  # A recognizer may say one thing again and again.
# What could not be done for so long is not done any more.
LATE_S, AWAY_S, ONCE_S = 300.0, 60.0, 1800.0
LOOKS_S = 60.0  # So often the hub is asked about everything that is waited for.
RESTS_S = 10800.0  # So long nothing measured is told again.
TALKS_S = 60.0  # So long the next step waits for somebody who talks to her.
LATELY_S = 600.0  # So long «сегодня не надо» is about what she has just done or promised.
NONE, AS_WAS = "Сценариев пока нет.", "Хорошо, всё осталось как было."
CANNOT = ("За этим я следить не умею: только за температурой, влажностью и за тем, что дома "
          "включено.")
LOCK = "Замки и двери я сама не открываю."
BOTH = "Ждать и времени, и чего-то ещё сразу я не умею. Скажите, пожалуйста, что-то одно."
OTHER_SUN = "Заката и рассвета я жду только ближайшего. Скажите, пожалуйста, время."
TELL = "скажи"
_TELLING = {TELL, "расскажи", "прочитай", "загадай"}
_PASSING = {"позови", "передай"}  # To other rooms; to somebody by name only who speaks can.

# An order, how she says that she does it, or will, and the same verb as it is said of what comes
# again and of once.
_A = r"(?:й(?:те)?|ть|ешь)"
_I = r"(?:и(?:те)?|ить)"
_VERBS = {
    "включи": ("включаю", "включу", rf"(?:вклю|вру)[чб]а{_A}|(?:про)?игра{_A}",
               rf"включ{_I}|вруб{_I}|сыгра{_A}"),
    "выключи": ("выключаю", "выключу", rf"(?:вы|от)ключа{_A}|выруба{_A}",
                rf"(?:вы|от)ключ{_I}|выруб{_I}"),
    "погаси": ("гашу", "погашу", r"(?:гаси|туши)(?:те|ть|шь)?", rf"погас{_I}|потуш{_I}"),
    "открой": ("открываю", "открою", rf"открыва{_A}", "откр(?:ой(?:те)?|ыть)"),
    "закрой": ("закрываю", "закрою", rf"закрыва{_A}", "закр(?:ой(?:те)?|ыть)"),
    "запусти": ("запускаю", "запущу", rf"запуска{_A}", rf"запуст{_I}"),
    "останови": ("останавливаю", "остановлю", rf"останавлива{_A}", rf"останов{_I}"),
    "подними": ("поднимаю", "подниму", rf"поднима{_A}", "подн(?:ими(?:те)?|ять)"),
    "опусти": ("опускаю", "опущу", rf"опуска{_A}", rf"опуст{_I}"),
    "зажги": ("зажигаю", "зажгу", rf"зажига{_A}", "зажги(?:те)?|зажечь"),
    "поставь": ("ставлю", "поставлю", rf"став(?:ь(?:те)?|ить|ишь)|(?:у|вы)ставля{_A}"
                rf"|устанавлива{_A}", "(?:по|вы)став(?:ь(?:те)?|ить)|установи(?:те|ть)?"),
    "сделай": ("делаю", "сделаю", rf"дела{_A}", rf"сдела{_A}"),
    "приглуши": ("приглушаю", "приглушу", rf"приглуша{_A}", rf"приглуш{_I}"),
    "прибавь": ("прибавляю", "прибавлю", rf"прибавля{_A}", "прибав(?:ь|ить)"),
    "убавь": ("убавляю", "убавлю", rf"убавля{_A}", "убав(?:ь|ить)"),
    "переключи": ("переключаю", "переключу", rf"переключа{_A}", rf"переключ{_I}"),
    TELL: ("говорю", "скажу", rf"говори(?:т[еь]?|шь)?|(?:сообща|предупрежда|оповеща|уведомля"
           rf"|объявля|подсказыва){_A}|давай(?: мне| нам)? знать",
           rf"(?:под)?ска(?:жи(?:те)?|зать)|(?:сообщ|предупред|оповест|уведом|объяв){_I}"
           "|да(?:й|йте|ть)(?: мне| нам)? знать"),
    "расскажи": ("рассказываю", "расскажу", rf"рассказыва{_A}", "расска(?:жи(?:те)?|зать)"),
    "прочитай": ("читаю", "прочитаю", rf"чита{_A}", rf"прочита{_A}|прочти"),
    "загадай": ("загадываю", "загадаю", rf"загадыва{_A}", rf"загада{_A}"),
    "позови": ("зову", "позову", "зов(?:и(?:те)?|ешь)|звать", rf"позов{_I}|позвать"),
    "передай": ("передаю", "передам", rf"передава{_A}", "переда(?:й(?:те)?|ть)")}
_ANY_VERB = "|".join(f"{often}|{once}" for _, _, often, once in _VERBS.values())
_VERB = re.compile(rf"\b(?:{_ANY_VERB})(?!\w)")
_OFTEN = re.compile(rf"\b(?:{'|'.join(often for _, _, often, _ in _VERBS.values())})(?!\w)")
# «Пусть свет включается», «чтобы включался свет».
_SELF = "а(?:ется|ются|лся|лась|лось|лись)"
_ITSELF = [(order, re.compile(rf"\b(?:{way})(?!\w)")) for order, way in (
    ("включай", f"включ{_SELF}|(?:за)?игра(?:ет|л[аио]?)|гор(?:ит|ел[аио]?)"),
    ("выключай", f"(?:вы|от)ключ{_SELF}|гас(?:нет|нут|л[аио])?"), ("открывай", f"открыв{_SELF}"),
    ("закрывай", f"закрыв{_SELF}"), ("запускай", f"запуск{_SELF}"))]

_LEAD = re.compile(
    r"(?:(?:а|и|ну|так|вега|слушай|послушай|пожалуйста|давай|короче|значит|еще|теперь|можно"
    r"|(?:я )?(?:хочу|хотел[аи]?)(?: бы)?"
    r"|(?:ты )?(?:можешь|могла бы|сможешь|будешь)(?: ли)?(?: ты)?"
    r"|(?:мне |нам )?(?:нужно|надо)|сделай(?: так)?(?= чтобы)|чтобы|пусть|ты"
    r"|(?:(?:создай|создать|добавь|добавить|сделай|запиши|запомни|поставь|заведи) )?"
    r"(?:(?:нов\w+|мне|нам) )*(?:сценари[йи]|правило|автоматизаци\w)) )+")
_TAIL = re.compile(r"(?: (?:пожалуйста|вега|хорошо|ладно|автоматически|сама))+$")
_ALONE = re.compile(r"\b(?:автоматически|сам[аи]?|пожалуйста)\b ?")
_JOINT = re.compile(r" (?:(?:и|а) )?(?:(?:потом|затем|после этого) (?:еще )?|(?:еще|также|заодно) )"
                    r"| (?:и|плюс) | а (?=(?:в|на|за|через|по) )")
_TO = re.compile(r"^(?:(?:мне|нам|всем|вслух|пожалуйста|детям|ребенку|нас|меня|об этом|про это|это"
                 r"|что(?! (?:у (?:меня|нас)|(?:там )?на улице)\b)|чтобы|о том|про|обо?) ?)+(?!\w)")
# «Каждое утро делать зарядку» is nothing for her, and «что будет, если …» a question.
_SETS = re.compile(rf"{later.THING.pattern}|{later.OTHER.pattern}"
                   r"|\b(?:светл|темн|ярк|громк|(?:по)?(?:громче|тише)|тепл|холодн|уютн|режим)")
_WONDERS = re.compile(r"\b(?:что (?:будет|делать|если|лучше)|как\w*|почему|зачем|сколько|чем"
                      r"|куда|кто(?! (?:то|нибудь|либо))|где|когда|стоит ли|можно ли|или"
                      r"|котор\w+)\b")
_TELLS = re.compile(r"(?:анекдот|шутк|сказк|факт|стих|истори|загадк)")
# What is set elsewhere, or is nothing to be done again and again by itself.
_OTHERS = re.compile(r"\b(?:таймер|будильник|напомин|напомни|разбуди|беспокоить|сценари|печат"
                     r"|календар(?!е\b)|(?:закажи|купи|позвони)\b)")
_PLAYS = re.compile(rf"{later.OTHER.pattern}|\b(?:джаз|рок|колыбельн|плейлист|волн)")
# The delayed orders only switch things: what is once to be heard, or how loud, is a scene, too.
_ONCE = re.compile(
    r"(?:включи|поставь|запусти) (?:(?:мне|нам|какую нибудь|\w+(?:ую|юю|ое|ый|ий)) )*(?:музыку"
    r"|радио\b.*|джаз|рок|блюз|сказку|подкаст|колыбельную|шум|звуки .+|новости)"
    r"|сделай (?:(?:\w+ )?(?:по)?(?:громче|тише)(?: на \w+)?|громкость .+)")
_LOCKS = re.compile(r"^(?:открой|включи|выключи|подними|сделай) (?:.* )?(?:замок|замк|двер|ворот"
                    r"|калитк|домофон|гараж|засов|сейф|щеколд)")
# What heats by itself while nobody looks. An air conditioner goes on as it was last: maybe so.
_HEATS = re.compile(
    r"^(?!выключи|погаси|останови|закрой).*(?:обогрев|радиатор|конвектор|камин|утюг|чайник|плит|печ"
    r"|духов|бойлер|тепл\w+ пол|водонагрев|саун|бан[юя]|кофе|мультивар|тостер|фен\b|паяльник"
    r"|нагре|согре|отоплен|котел|гриль|микроволн|тепло\b|розетк|одеял|градус"
    r"|^\w+ (?:вообще )?все(?: приборы| устройства| везде)?$"
    r"|(?:кондиционер|кондей|сплит)(?!.*(?:охлажд|холод|осуш|сушк|вентил|проветр)))")

_WARNS = re.compile(r"\bнапомни(?= (?:мне |нам )?(?:если|когда|как только)\b|(?: мне| нам)?$)")
_SUN = re.compile(
    r"\b(?:(?:(?P<far>за|через) (?P<how>.+? ))?(?P<way>до|после|на|с|со|перед|в)(?: сам\w+)? "
    r"(?:(?P<set>закат\w{0,2}|захо(?:д|да|дом|де)(?: солнца)?|наступлени\w+ темноты|сумерк\w+"
    r"|темнот\w)|(?P<rise>рассвет\w?|восход\w?(?: солнца)?))"
    r"|(?:когда|как(?: только)?) (?:(?P<dark>(?:с|по)?темнеет|станет темно|(?:за|са)[йх]\w+ солнце"
    r"|солнце (?:зай|сяд|захо|сад)\w+)|(?:рассветет|рассветает|(?:взойд|встан|вста)\w+ солнце"
    r"|солнце (?:взойд|встан|вста|всхо)\w+|станет светло)))(?!\w)")
_IF = re.compile(r"\b(?:(?P<each>(?:каждый|всякий) раз|всегда) )?(?P<word>(?:только )?если"
                 r"|когда|как только|^как)(?: только)?\b ?")
_COURTESY = re.compile(
    r"(?:бы|можно|можешь|не (?:сложно|трудно|спишь|занята|против)|тебе|ты|он|она|они|оно|хочешь"
    r"|есть|что|получится|удобно|надо|нужно|честно|так|это|хочется|захочешь)\b")
_PLACE = re.compile(
    rf"(?:\b(?:во?|на) (?P<room>{router._ROOM.pattern})"
    r"|(?P<out>\b(?:на (?:улице|дворе)|за окном|снаружи))"
    r"|\b(?:дома|здесь|тут|(?:в|у нас в) (?:этой |нашей )?(?:комнате|квартире|доме)"
    r"|у (?:меня|нас))"
    r"|\b(?:в|на) (?P<other>(?:кладов|гардероб|подвал|гараж|веранд|террас|чердак|мансард|прачечн"
    r"|лестниц|мастерск|бан[еюи])\w*))(?!\w)")
# Every word of a condition has to be one of these, or a number.
_KNOWN = re.compile(
    r"(?:ста(?:нет|новится|ло)|буд(?:ет|ут)|окажется|опять|вдруг|снова|слишком|очень|совсем"
    r"|довольно|там|уже|до|чем|температур[аы]|влажность|воздух\w?|градус\w*|процент\w*"
    r"|(?:подн[яи]|повы[сш]|вырас|превы[сш]|дойд|достигн|опус|упад|сни[зж]|пада|опуска)\w*"
    r"|ниже|меньше|менее|выше|больше|более|(?:холод|прохлад|теп[ле]|жар|мороз|сух|сыр|влажн)\w*"
    r"|(?:по|с)?(?:теплеет|холодает)|похолода\w+|потепле\w+|замерз\w+|нагре\w+|прогре\w+|остын\w+"
    r"|минус|плюс|нуля|ноль|нулю|и|то|тогда)")
_BELOW = re.compile(r"\b(?:ниже|меньше|менее|холод|прохлад|похолод|опус|упад|сни[зж]|пада|сух|мороз"
                    r"|замерз|остын)")
_ABOVE = re.compile(r"\b(?:выше|больше|более|тепл|жар|потепл|подн|повы|вырас|превы|прогре|нагре"
                    r"|сыр|влажно\b|влажнее)")
_DAMP = re.compile(r"\b(?:влажн|сыр|сух|процент)")
_WARM = re.compile(r"температур|градус|холод|прохлад|тепл|жар|мороз|нул|ноль|замерз|нагре|остын")
# What these words mean inside and outside; she says the number when she promises.
_MEANS = (("мороз|замерз", 0, 0), ("прохлад", 20, 10), ("холод", 19, 0), ("тепл", 23, 15),
          ("жар", 27, 28))
DRY, DAMP = 30, 60
_TURNS = r"ключ(?:ится|атся|а[ею]т(?:ся)?|ат|ен[аоы]?|ил[аио]?(?:с[ья])?|ит)"
_WORKS = "(?: убираться| убирать| уборку| работать| работу)?"
_ON = (rf"(?:в{_TURNS}|заработа\w+|загор(?:ится|ятся)|горит|работает|запустит(?:ся)?"
       rf"|нач(?:нет|ал)\w*{_WORKS})")
_OFF = (rf"(?:не (?:работает|горит|включен[аоы]?)|(?:вы|от){_TURNS}|погас\w+|потух\w+"
        rf"|(?:за|до)к[оа]нч(?:ит|ил|ивает)(?:а|и)?{_WORKS}|доработа\w+|доубира\w+"
        r"|останов(?:ится|ился)|перестанет (?:работать|гореть)"
        r"|(?:вернется|встанет) на (?:базу|зарядку))")
_BY = re.compile(r"\b(?:кто (?:нибудь|то|либо)|вдруг|опять|снова|уже|мой|наш|то|тогда)\b ?")

_NAMES = r"(?:сценари\w*|автоматизаци\w*)"
_LIST = re.compile(
    rf"(?:(?:скажи|расскажи|покажи|перечисли|назови|напомни|прочитай|мне|про|обо?|все|всех"
    rf"|какие|какой|сколько|есть|ли|у|меня|тебя|нас|мои|моих|твои|наши|сейчас|там|стоят|стоит"
    rf"|работают|включены|настроен\w*|активн\w+|список|дома) )*{_NAMES}"
    r"(?: (?:есть|стоят|у|меня|нас|тебя|сейчас|работают|включены|ты|знаешь|дома|мои|настроены))*"
    r"(?: (?P<when>(?:на|по|про|со?|об?|для) .+))?")
_DOES = re.compile(
    r"(?:(?:а|и|ну|скажи|расскажи) )*что (?:(?:ты )?(?:сама )?(?:(?:делае|(?:вы)?включае"
    r"|рассказывае)шь|говоришь|(?:будешь|должна) (?:делать|(?:вы)?включать|говорить))"
    r"|у тебя (?:само )?(?:запланировано|стоит|настроено|включается)) ?(?P<when>.*)")
_WHICH = "|".join(word[:-2] for word in alarms.ORDER)
_ONE = rf"(?P<last>(?:последн|нов|{_WHICH})\w+ )?(?P<part>(?:утр|дневн|вечерн|ночн)\w+ )?"
_DROP = re.compile(
    rf"(?:удали|отмени|убери|сотри|выключи|отключи|сбрось|забудь)(?:те)? (?:мне |мой |мои |этот "
    rf"|пожалуйста )*(?P<all>все |всех )?(?:мои )?"
    rf"{_ONE}(?:{_NAMES}|правил\w*) ?(?P<about>.*)")
# «Во сколько ты включаешь радио», «когда включается свет на кухне».
_WHEN_DOES = re.compile(
    r"(?:во сколько|когда|в котором часу) (?:(?:ты|сама?|у (?:меня|нас|тебя)) )*(?P<what>"
    r"(?:(?:вы)?включа|говор|рассказыва|зажига|гаси|открыва|закрыва)\w*(?:шь|тся|ятся) .+)")
# «Включай радио не в восемь, а в девять».
_RATHER = re.compile(
    r"(?:давай )?(?P<what>.+?) (?:не (?P<old>(?:в|без) .+?) а (?P<new>(?:в|без) .+)"
    r"|(?:будет )?(?P<new_>(?:в|без) .+?) а не (?P<old_>(?:в|без) .+))")
# «Измени последний сценарий на восемь», «перенеси сценарий про радио на выходные», and with its
# own words «перенеси утреннее радио на девять».
_CHANGE = re.compile(
    r"(?:измени|замени|поменяй|перенеси|переставь|передвинь|сдвинь)(?:те)? (?:мой |время )*"
    rf"{_ONE}(?P<named>{_NAMES} )?(?P<about>.+)")
_NO_MORE = re.compile(
    r"(?:(?P<more>больше) )?(?:не (?:(?:надо|нужно) )?(?P<yet>больше )?"
    r"|(?P<stop>перестань|прекрати|хватит) )"
    r"(?P<times>(?:кажд\w+ \w+|по \w+ам?) )?"
    rf"(?P<verb>{_ANY_VERB})(?: (?P<too>больше))?(?P<what>.*)")
_PAUSE = "(?:пропусти|отмени|приостанови|останови|отключи|выключи)"
# «Мы уезжаем на неделю, не включай ничего».
_LEAVES = re.compile(r"^(?:мы|я|нас|меня) (?:уезжа|улета|уед|улет|не будет|в отпуск)\w*(?: и)? ")
_NOT_NOW = re.compile(rf"(?:(?:а|ну|давай|этого|это) )*не (?:надо|нужно)(?: этого)?"
                      rf"|(?P<all>ничего (?:сама )?не (?:надо|нужно|делай|(?P<verb>{_ANY_VERB}))"
                      rf"|не (?:надо|нужно|делай|(?P<verb_>{_ANY_VERB})) ничего"
                      rf"|(?:не (?:надо|нужно)|(?:давай )?без) {_NAMES}|{_PAUSE} (?:все )?{_NAMES})"
                      r"|(?:давай )?без этого|пропусти")
_ALL = re.compile(r"\b(?:все|оба|обе|всех)\b")
_SURE = re.compile(r"^(?!.*\b(?:нет|не)\b).*\b(?:да|ага|угу|точно|конечно|давай|можно|хорошо|удали"
                   r"|отмени|включай|включи|уверен\w?)\b")


class Scene(NamedTuple):
    """When: «2027-01-14T07:00:00 01234», «sunset-30 day», «each t,спальне,<,19»; and what."""

    when: str
    acts: list[str]


class Station(Protocol):
    station_id: str
    room: str
    night: tuple[int, int] | None


    @property
    def asleep(self) -> bool: ...

    @property
    def undisturbed(self) -> bool: ...

    @property
    def busy(self) -> bool: ...

    @property
    def away(self) -> bool: ...

    def known_here(self, said: str) -> object: ...

    def through(self, words: str, *, quiet: bool = False) -> str | None: ...

    def perform(self, words: str, aloud: bool) -> bool: ...

    def bring(self, text: str, asks: bool) -> str | None: ...

    def tidings(self, text: str, asks: bool = False) -> Any: ...

    def ask(self, text: str) -> tuple[str, bytes] | None: ...


# --- What somebody says ---


def _fronted(text: str) -> str:
    """«Свет на кухне включай» with the order first."""
    if _VERB.match(text) or not later.THING.match(text) or not (verb := _VERB.search(text)):
        return text
    return " ".join(f"{verb[0]} {text[:verb.start()]} {text[verb.end():]}".split())


def _ordered(verb: str) -> str:
    return next(order for order, (_, _, often, once) in _VERBS.items()
                if re.fullmatch(f"{often}|{once}", verb))


def _act(verb: str, rest: str) -> str | None:
    """One thing to do in words that she knows, None if nobody can do that by itself."""
    if re.search(r"(?:^| )(?:до|с|на|в|через|по|к|от|за)$", rest):
        return None  # «Играй до утра» is for now.
    if verb in _TELLING:
        topic = _TO.sub("", rest).strip()
        if not topic:
            return TELL if verb == TELL else None
        if asks := later.topic(topic):
            return asks
        if later.ASKED.match(topic):
            return topic
        if verb == TELL:
            return f"{TELL} {topic}"
        return f"расскажи {topic}" if _TELLS.search(topic) else None
    if verb in _PASSING:
        return f"{verb} {rest}" if re.match(r"(?:всем|всех|во?) \w", rest) else None
    rest = re.sub(r"^(?:мне|нам) ", "", rest)
    if not rest or _OTHERS.search(rest) or verb in {"сделай", "поставь"} and not _SETS.search(rest):
        return None
    return f"{verb} {rest}"


def _topics(rest: str) -> list[str]:
    """«Погоду, новости» as questions, and «доброе утро, погоду»: nobody hears commas."""
    rest = _TO.sub("", rest).strip()
    if not re.match(r"(?:добр\w+ (?:утро|день|вечер)|привет)\b", rest):
        return later.questions(rest)
    hello, *more = later._NEXT.split(rest, 1)
    asks = later.questions("".join(more)) or [later._asked("".join(more))]
    return [f"{TELL} {hello}", *asks] if all(asks) else []


def _loud(text: str) -> str:
    """«Убавь громкость» and «громкость три» as orders of one kind, any other text as it is."""
    order = wordings._loudness(text) or ""
    return f"сделай {order}" if order.startswith(("тише", "громче", "громкость")) else text


def _acts(text: str) -> list[str] | None:
    """«Включай свет и говори погоду, потом новости». None if not all of it is understood."""
    text = re.sub(rf"(?<!\w)({_ANY_VERB}) (?:и|еще|также) (?!{_VERB.pattern})", r"\1 ", text)
    acts, verb = list[str](), ""
    for piece in _JOINT.split(text):
        lasts = moments.duration(piece) if piece.startswith("через ") else None
        if lasts and _VERB.match(lasts[1]) and piece.endswith(lasts[1]):
            piece = f"{lasts[1]} {piece.removesuffix(lasts[1]).strip()}"  # «И через час выключи».
        begun = _VERB.match(piece)
        if begun is None:
            if not acts:
                return None
            if verb in _TELLING and (asks := later.topic(piece)):
                acts.append(asks)  # «Говори доброе утро и погоду».
                continue
            if acts[-1].startswith(f"{TELL} ") or not (
                    verb == TELL or later.THING.search(piece) or later.OTHER.search(piece)):
                acts[-1] += f" и {piece}"  # «Скажи, что пора есть и спать», «Король и Шут».
                continue
            if verb == TELL and not acts[-1].startswith(TELL) and (
                    also := later.also(acts[-1], piece)):
                acts.append(also)
                continue
            piece, begun = f"{verb} {piece}", None
        while piece:
            begun = _VERB.match(piece)
            assert begun
            verb, rest = _ordered(begun[0]), piece[begun.end():].strip()
            more = None if verb == TELL and not any(
                way.match(_TO.sub("", rest)) for way, _ in later.TOPICS) else _VERB.search(rest)
            piece, rest = (rest[more.start():], rest[:more.start()].strip()) if more else ("", rest)
            if verb in _TELLING and (topics := _topics(rest)):
                acts += topics
                continue
            if (act := _act(verb, rest)) is None:
                return None
            acts.append(_whose(act, acts[-1].partition(" ")[2] if acts and not _speaks(
                acts[-1]) else ""))
    return acts


def _whose(act: str, thing: str) -> str:
    """«Выключи его» by its name: nobody has said a word before when that is done."""
    thing = re.sub(r"ая\b", "ую", re.sub(r"(?<!а)а\b(?= в| на|$)", "у", thing))
    return re.sub(r"(?<=\w )(?:его|ее|их)\b", thing, act, count=1) if thing else act


_OF = moments._OF | {"шестьдесят": "шестидесяти", "семьдесят": "семидесяти",
                     "восемьдесят": "восьмидесяти", "девяносто": "девяноста", "ноль": "нуля"}
_FROM = {form: word for word, form in _OF.items()} | moments.OF | {
    "нулю": "ноль", "одного": "один", "одному": "один"}


def _number(words: str) -> tuple[int | None, str]:
    """The number in «минус десяти градусов», «двадцати пяти», and what is left."""
    plain = [_FROM.get(word, word) for word in words.split()]
    for size in (2, 1):
        for at in range(len(plain) - size + 1):
            each = " ".join(plain[at:at + size])
            number = (0 if each == "ноль" else int(each) if re.fullmatch(r"\d{1,2}", each)
                      else moments.NUMBERS.get(each) if each != "пару" else None)
            if number is None or number != int(number):
                continue
            left = " ".join(plain[:at] + plain[at + size:])
            below = "минус" in left or re.search("градус\\w* (?:мороза|ниже ноль)", left)
            return int(-number if below else number), re.sub(
                "минус|мороза|ниже ноль" if below else "плюс", "", left)
    return None, words


def _condition(said: str, sure: bool) -> str | None:
    """«t,спальне,<,19», «h,ванной,>,60», «s,детской,light,on», None if she cannot watch that.
    `sure` that somebody does not ask about the weather: «скажи, когда потеплеет»."""
    place = _PLACE.search(said)
    room = "" if place is None else "улице" if place["out"] else (
        place["room"] or place["other"] or "")
    left = " ".join((said if place is None else
                     f"{said[:place.start()]} {said[place.end():]}").split())
    number, rest = _number(left)
    words = rest.split()
    if words and all(_KNOWN.fullmatch(word) for word in words) or number is not None and not words:
        damp = _DAMP.search(left)
        if not (damp or _WARM.search(left) or number is not None and (
                place or re.search("минус|плюс", left) or _BELOW.search(rest)
                or _ABOVE.search(rest))):
            return None
        if number is None:
            if not (sure or place):
                return None
            number = (DRY if "сух" in left else DAMP) if damp else next((
                outside if room == "улице" else inside
                for way, inside, outside in _MEANS if re.search(way, left)), None)
        if number is None or not (5 <= number <= 95 if damp else -45 <= number <= 45):
            return None
        side = "<" if _BELOW.search(rest) else ">" if _ABOVE.search(rest) else "="
        return f"{'h' if damp else 't'},{room},{side},{number}"
    left = " ".join(_BY.sub("", left).split())
    for state, way in (("off", _OFF), ("on", _ON)):
        if found := re.search(rf"(?:^| ){way}(?= |$)", left):
            thing = f"{left[:found.start()]} {left[found.end():]}".strip()
            kind = next((kind for kind, known in past._KINDS if known.fullmatch(thing)), "")
            if not kind and past._NAMED.fullmatch(thing):
                kind = " ".join(map(agenda._begins, thing.split()))
            return f"s,{room},{kind},{state}" if kind else None
    return None


def asked(words: str, now: datetime) -> list[Scene] | str | None:
    """What these words want to have done by itself, or why that cannot be. None if they are about
    something else. Small letters, and «е» for «ё»."""
    words = _TAIL.sub("", words)
    if printer.awaited(words):
        return None
    lead = _LEAD.match(words)
    if lead or "пусть" in words.split():
        words = re.sub(r"\bпусть ", "", words[lead.end() if lead else 0:])
        for order, way in _ITSELF:  # «Свет в зале включается» is «включай свет в зале».
            if found := way.search(words):
                words = f"{order} {words[:found.start()]} {words[found.end():]}"
        words = re.sub(r"(\w+а)ла\b", r"\1й", words)  # «Чтобы ты выключала».
        words = re.sub(r"\bговорила\b", "говори", words)
    words = " ".join(_ALONE.sub("", words).split())
    if (warns := _WARNS.sub(TELL, words)) != words:  # Else that is for the reminders.
        warned = asked(warns, now)
        return warned if isinstance(warned, list) else None
    if _OTHERS.search(words) or len(words.split()) > MOST_WORDS:
        return None
    if (end := moments.ends(words)) and isinstance(ended := asked(end[0], now), list) and all(
            re.match(r"\S+T\S+ (?!once)", each.when) for each in ended):  # «… до пятницы».
        begin = [datetime.fromisoformat(each.when.split(" ")[0]) for each in ended]
        till = moments.to(end[1], max(begin), "", now)
        lasting = [each._replace(when=each.when.partition("<")[0] + till)
                   for each, at in zip(ended, begin, strict=True) if not moments.over(till, at)]
        return lasting or None
    if not _SUN.search(words) and (given := _IF.search(words)):
        return _on_condition(words, given, now)
    words = moments.steady(words)
    for joint in _JOINT.finditer(words):  # «Включай свет на закате и выключай в одиннадцать».
        first, then = _timely(words[:joint.start()], now), words[joint.end():]
        lasts = moments.duration(then) if then.startswith("через ") else None
        if first and lasts and "T" in first[0].when:  # «А через час выключай».
            at = datetime.fromisoformat(first[0].when.split(" ")[0]) + timedelta(seconds=lasts[0])
            then = f"{lasts[1]} в {moments.hours(at)}"
        same = joint[0] == " а " and not _bare(then, now)  # «… а по выходным в девять».
        asks = _WILL_TELL.match(then) and not moments.CLOCKED.search(then)  # «… погоду на завтра».
        if first and not asks and not re.fullmatch(f"(?:на )?{_ABOUT.pattern}", then) and (
                _SUN.search(then) or later._moment(then, now)[1]):
            every = first[0].when.split(" ")[1]
            thing = first[-1].acts[-1].partition(" ")[2]
            if verb := _VERB.fullmatch(_bare(then, now)):
                then = then.replace(verb[0], f"{verb[0]} {thing}")
            elif _VERB.match(_bare(then, now)):
                then = _whose(then, thing)
            elif same:
                then = f"{then} {_bare(words[:joint.start()], now)}"
            days = moments._by(every) if every.isdigit() else "каждый день" * (every != "once")
            second = _timely(then if re.search(r"\bпо |\bкажд", then) else f"{days} {then}", now,
                             once=every == "once")
            if second and not re.search(r"\b(?:утр|дн[яе]|вечер|ноч)", then):
                second = [_behind(first[0].when, each, same) for each in second]
            if second:
                if same:
                    first = [_but(each, second[0].when.split(" ")[1]) for each in first]
                return [*first, *second]
    scene = _timely(words, now)
    if not scene and _SUN.search(words) and (other := re.sub(
            rf"\b(?:после)?завтра ?|\bво? (?:{_WEEKDAY}) ?", "", words)) != words:
        return OTHER_SUN if _timely(other.strip(), now) else None
    return scene


_ABOUT = re.compile(r"\b(сегодня|завтра|послезавтра)\b")
_WEEKDAY = moments._any(moments.DAYS)
_WILL_TELL = re.compile(r"\b(?:скажи|говори|расскажи|рассказывай|сообщи|прочитай|объяви)\b")
_ON_A_DAY = rf"(?:по|кажд\w+) (?:{moments._any(moments.ON)}|{_WEEKDAY})"


def _moment(words: str, now: datetime) -> tuple[str, datetime | None, str]:
    """Of what comes again «завтра» is no day on which it does: «говори погоду на завтра»."""
    kept = _ABOUT.sub(r"\1_", words)
    if found := re.search(_ON_A_DAY, kept):  # «По пятницам говори, какая погода в субботу».
        kept = kept[:found.end()] + re.sub(rf"\b(во?) (?=(?:{_WEEKDAY})\b)", r"\1_ ",
                                           kept[found.end():])
    text, at, every = later._moment(kept, now)
    if every:
        return text.replace("_", ""), at, every
    if (tells := _WILL_TELL.search(words)) and moments.CLOCKED.search(head := words[
            :tells.start()]):  # «В девять скажи погоду на завтра»: this evening.
        asks = re.sub(rf"\b(во?) (?=(?:{_WEEKDAY})\b)", r"\1_ ",
                      _ABOUT.sub(r"\1_", words[tells.start():]))
        text, at, every = later._moment(f"{head}{asks}", now)
        return text.replace("_", ""), at, every
    return later._moment(words, now)


def _timely(words: str, now: datetime, once: bool = False) -> list[Scene] | None:
    """`once`: whatever it is may be done for once, as what was said before it is."""
    sun = _SUN.search(words)
    found = _with_sun(words, sun, now) if sun else _at_times(words.strip(), now, once)
    if found and any(not _speaks(act) and later._moment(act, now)[1]
                     for scene in found for act in scene.acts):
        return None  # Two times, and which is for what?
    return found


def _but(scene: Scene, days: str) -> Scene:
    """Not on these days."""
    at, every = scene.when.split(" ")
    if "T" in at:
        due, every = moments.without(datetime.fromisoformat(at), every, days)
        at = due.isoformat()
    return scene._replace(when=f"{at} {moments.spare(every, days)}")


def _behind(when: str, scene: Scene, near: bool = False) -> Scene:
    """«Включай на закате и выключай в одиннадцать»: in the evening, if that is the next one. Or
    the one that is `near`, before or behind: «по будням в семь, а в пятницу в шесть»."""
    at, _, every = scene.when.partition(" ")
    if at.startswith("sun"):
        return scene
    hour = (18 if "sunset" in when else 6 if "sunrise" in when
            else datetime.fromisoformat(when.split(" ")[0]).hour)
    due = datetime.fromisoformat(at)
    due = min((due, due.replace(hour=(due.hour + 12) % 24)), key=lambda each: min(
        (each.hour - hour) % 24, (hour - each.hour) % 24 if near else 24))
    if every == "once" and "T" in when:
        first = datetime.fromisoformat(when.split(" ")[0])
        due = datetime.combine(first, due.time())
        due += timedelta(days=due <= first)
    return scene._replace(when=f"{due.isoformat()} {every}")


def _bare(words: str, now: datetime) -> str:
    """Without the time."""
    sun = _SUN.search(words)
    return f"{words[:sun.start()]} {words[sun.end():]}".strip() if sun else (
        later._moment(words, now)[0])


def _on_condition(words: str, given: re.Match[str], now: datetime) -> list[Scene] | str | None:
    before, after = words[:given.start()].strip(), words[given.end():]
    if _COURTESY.match(after) or before.endswith(" что"):
        return None
    if before:
        text, said = before, after
    elif order := _VERB.search(after):
        text, said = after[order.start():], after[:order.start()].strip()
    else:
        return None
    if not said or not _VERB.match(text) or (acts := _acts(text)) is None:
        return None
    when = "когда" in given[0]
    each = given["each"] or "если" in given[0] or _OFTEN.match(text)
    told = before and acts == [TELL]
    if before and any(act.startswith(f"{TELL} ") and _WONDERS.search(act) for act in acts):
        return None
    if condition := _condition(said, not (when and told)):
        for act in acts:  # «Если мороз, скажи утром».
            left, at, _ = later._moment(act, now)
            if at and (left == TELL or not _speaks(act) and "через" not in act.split()):
                return BOTH
        if condition.startswith("s,"):  # «Если включится обогреватель, выключи его».
            thing = re.sub(rf"(?:^| )(?:{_OFF}|{_ON})(?= |$)", " ", _BY.sub("", said))
            acts = [_whose(act, " ".join(thing.split())) for act in acts]
        return [Scene(f"{'each' if each else 'once'} {condition}", acts)]
    short = acts == [TELL] and not when and len(said.split()) < 6
    if given[0].strip() == "как" or _WONDERS.search(said) or not short and any(
            map(_speaks, acts)) or before and any(map(_PLAYS.search, acts)):
        return None  # «Как включить свет?», «скажи, когда новый год», «включи песню если завтра».
    return LOCK if any(map(_LOCKS.search, acts)) else CANNOT


_DAILY = [(re.compile(rf"\b(?:{said})(?!\w)"), plain) for said, plain in (
    (r"(?:каждую ночь|по ночам)", "каждый день ночью"), ("каждый полдень", "каждый день в полдень"),
    (r"с понедельника по пятницу|по рабочим", "по будням"))]


def _daily(words: str) -> str:
    """Days in the words that moments.py knows."""
    for said, plain in _DAILY:
        words = said.sub(plain, words)
    return words


# «Говори детям, что пора спать» and «выключай свет в десять» are for the evening.
_LATE = re.compile(r"\b(?:спать|спокойной|отбой|ужин\w*)\b")
_DARK = re.compile(r"(?:выключ|погас|гаси|туши|потуш)\w* (?:\w+ )*?(?:свет|ламп|люстр|ночник)")
_OF_DAY = "|".join(agenda._OF_DAY)
_SINCE = re.compile(rf"\b(?:начиная )?со? (?:завтрашнего дня|(?P<day>{_OF_DAY}))\b"
                    rf"(?! (?:по|до) (?:{_WEEKDAY}|{_OF_DAY})) ?")


def _for_once(words: str, acts: list[str]) -> bool:
    """Whether only a scene does that at the one time which these words name. «Скажи погоду в семь»
    asks for the weather at seven, «в семь скажи погоду» does not."""
    speaks = [act for act in acts if _speaks(act)]
    return any(act in speaks or _ONCE.fullmatch(act) for act in acts) and not (speaks and (
        _VERB.match(words) or not moments.CLOCKED.search(words)
        or any(act.startswith(TELL) for act in speaks)))  # That is a reminder, or a message.


def _at_times(words: str, now: datetime, once: bool = False) -> list[Scene] | None:
    words = _daily(words)
    if _OFTEN.search(words):
        words = re.sub(r"\bчерез день\b", "каждые два дня", words)
    first = datetime.min
    if since := _SINCE.search(words):
        words = words[:since.start()] + words[since.end():]
        first = agenda._first(since["day"], "", now) if since["day"] else (
            now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    found = list[Scene]()
    for each in moments.apart(_ABOUT.sub(r"\1_", words)):
        each = each.replace("_", "")
        text, at, every = _moment(each, now)
        if at and not every and _OFTEN.search(text) and not re.search(
                r"\b(?:через|сегодня|завтра|послезавтра)\b|числа", each) and not any(
                day in each for day in moments.DAYS):  # «Включай свет в семь».
            text, at, every = later._moment(f"каждый день {each}", now)
        text = _fronted(text)
        if every and not _VERB.match(text) and moments.CLOCKED.search(each) and (
                later.topic(text) or later.ASKED.match(text) or later.questions(text)):
            text = f"{TELL} {text}"  # «Каждый день в семь погода и новости».
        if not every or not _VERB.match(text):
            text = _loud(text)
        if at is None or not _VERB.match(text) or (acts := _acts(text)) is None or any(
                act.startswith(f"{TELL} ") and _WONDERS.search(act) or (
                    act.split()[0] in _PASSING and act.split(" ", 1)[1] not in each)
                for act in acts):  # «Передай в спальню, что каждый день в семь ужин».
            return None
        if not every:
            acts = [*map(_loud, acts)]
            if since or not (once or _for_once(each, acts)) or (
                    len(acts) > 1 and later.apart(each, now)):
                return None  # «Выключи свет и в семь включи радио»: now, and at seven.
            every = "once"
        elif not (_OFTEN.search(text) or re.search(r"\bво?\b", each)) and any(
                _PLAYS.search(act) and not act.startswith("включи радио") for act in acts):
            return None  # «Включи песню каждый день я просыпаюсь».
        if re.fullmatch(r"\d+m", every) and not int(every[:-1]) % 60:
            at = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        if every.isdigit() or every == "day":
            if every == "01234" and at.hour == 18 and at.minute > 29 and (
                    early := moments.understood(each, now, alarm=True)[1]) and early.hour == 6:
                at = moments.following(early, every, now)  # «По будням без четверти семь».
            dark = at.hour > 8 and _DARK.match(text) or at.hour > 6 and _LATE.search(text)
            if dark and at.hour < 12 and not re.search(r"\bутр", each):
                at = moments.following(at + timedelta(hours=12, days=-7), every, now)
        if at < first:
            at = moments.following(at, every, first - timedelta(seconds=1))
        found.append(Scene(f"{at.isoformat()} {every}", acts))
    return found


def _with_sun(words: str, sun: re.Match[str], now: datetime) -> list[Scene] | None:
    minutes = 0
    if words[:sun.start()].endswith("как "):  # «Сделай свет как на закате».
        return None
    if sun["way"] in {"до", "после"} and sun["how"]:
        lasts = moments.duration(f"через {sun['how'].strip()}")
        if lasts is None or lasts[1].strip():
            return None
        minutes = round(lasts[0] / 60) * (-1 if sun["way"] == "до" else 1)
        if minutes > 720:
            return None
    elif sun["how"]:
        return None
    text = _daily(" ".join(f"{words[:sun.start()]} {words[sun.end():]}".split()))
    text = _ABOUT.sub(r"\1_", text)
    left, at, every = moments.understood(f"{text} в полдень", now)
    often = _OFTEN.search(left)
    left = left if every or often else " ".join(re.sub(r"\bсегодня_", "", left).split())
    left = _fronted(left.replace("_", ""))
    if re.search(r"[mdMhr]$", every) or not every and re.search(
            rf"\bво? (?:{_WEEKDAY})\b|\bчерез\b|числа", text) or (
            not _VERB.match(left)) or (acts := _acts(left)) is None or (
            not (every or often) and any(
                _PLAYS.search(act) or not later.THING.search(act) for act in acts)):
        return None  # «Включи песню на закате» is its name.
    which = "sunset" if sun["set"] or sun["dark"] else "sunrise"
    if every == "week" and at:
        every = str(at.weekday())
    every = every if every.isdigit() else "day" if every or often else "once"
    return [Scene(f"{which}{minutes:+d} {every}", acts)]


# --- What she says ---


def _speaks(act: str) -> bool:
    return act.split()[0] not in _VERBS or act.split()[0] in _TELLING | _PASSING


def _says(act: str, once: bool) -> str:
    verb, _, rest = act.partition(" ")
    if act == TELL:
        return "скажу" if once else "говорю"
    if verb == TELL:
        return f"{'скажу' if once else 'говорю'} «{rest}»"
    if verb in _VERBS:
        return f"{_VERBS[verb][once]} {rest}"
    named = {"какая погода": " погоду", "сколько времени": " время",
             "какое сегодня число": ", какое сегодня число",
             "что у меня сегодня": ", что стоит в календаре"}.get(act, "," * bool(
                 later.ASKED.match(act) and not act.startswith("курс ")) + f" {act}")
    return f"{'скажу' if once else 'говорю'}{named}"


def _all(acts: list[str], once: bool) -> str:
    """«Скажу погоду и курс доллара»: no verb twice."""
    said, last = list[str](), ""
    for each in (_says(act, once) for act in acts):
        verb, _, rest = each.partition(" ")
        said.append(rest if verb == last else each)
        last = verb
    return moments._listed(said)


def _of(number: int) -> str:
    """«Девятнадцати», «минус десяти», «нуля»."""
    words = [_OF.get(word, word) for word in moments._spell(abs(number)).split()]
    return " ".join(["минус"] * (number < 0) + [
        {"один": "одного", "одна": "одного", "две": "двух"}.get(word, word) for word in words])


def _in(room: str) -> str:
    return "" if not room else f"{'на' if room in {'кухне', 'балконе', 'улице'} else 'в'} {room}"


def _if(condition: str) -> str:
    """«В спальне станет ниже девятнадцати градусов»."""
    kind, room, what, *more = condition.split(",")
    if kind == "s":
        state, name = more[0], more[1]
        ends = {"vacuum": ("закончит уборку", "начнёт уборку")}.get(
            what, ("выключится", "включится"))[state == "on"]
        place = _in(room) if room and room not in name else ""
        return " ".join(filter(None, (name, place, ends)))
    unit = ("процентов процента" if kind == "h" else "градусов градуса").split()[
        re.search("(?<!1)1$", more[0]) is not None]
    side = "ниже" if what == "<" else "выше"
    return " ".join(filter(None, (_in(room), "влажность" if kind == "h" else "", "станет", side,
                                  _of(int(more[0])), unit)))


def _sun(when: str) -> str:
    """«За полчаса до заката»."""
    which, minutes = re.findall(r"(sunset|sunrise)([+-]\d+)", when)[0]
    name = "закат" if which == "sunset" else "рассвет"
    if not int(minutes):
        return f"на {name}е"
    far = moments.length(60 * abs(int(minutes))).replace("тридцать минут", "полчаса")
    return f"через {far} после {name}а" if int(minutes) > 0 else f"за {far} до {name}а"


def _measured(kind: str, value: float) -> str:
    """«Восемнадцать градусов», «два градуса мороза»."""
    number = round(value)
    forms = "градус градуса градусов" if kind == "t" else "процент процента процентов"
    return moments._counted(abs(number), forms, False) + " мороза" * (number < 0)


# --- What is kept ---


def _parted(key: str) -> tuple[str, list[str]]:
    """When and where, and what."""
    head, _, acts = key.rpartition("\t")
    return head, acts.split("|")


def _joined(head: str, acts: list[str]) -> str:
    return f"{head}\t{'|'.join(acts)}"


def _timed(key: str) -> bool:
    return not key.startswith(("once ", "each ", "skip "))


def _hour(key: str) -> bool:
    """Whether somebody has named the hour: then she is to speak, be it night or not."""
    return _timed(key) and not re.match(r"sun|\S+ \d+m(?![^\s<])", key)


class Scenes(alarms.Kept):
    """What this home has asked for: when, the station and what, with tabs between, and the time
    that it is due. For a condition that is 0 while it is waited for, else when it came true, below
    0 once it was over again. «skip <day> <key>» stays until the end of that day."""

    def __init__(self, path: Path, log: Callable[..., None],
                 now: Callable[[], float] = time.time) -> None:
        self.stations: dict[str, Station] = {}
        self.last = "", -math.inf  # What she did or promised last, and when.
        self.looked = -math.inf
        super().__init__(path, log, now, LATE_S)

    def miss(self) -> None:
        """What is to be done only once waits longer for the end of a game or a conversation."""
        now = self.now()
        if missed := {key for key, due in self.due.items()
                      if due <= now - (ONCE_S if " once\t" in key else self.late)
                      and (_timed(key) or key.startswith("skip "))}:
            self.over(missed)

    def over(self, keys: set[str]) -> bool:
        """The sun is asked for anew every minute: till then it is as late as the day before."""
        sunny = dict[str, float]()
        for key in keys:
            if (found := re.match(r"sun\w+[+-]\d+ (day|\d+)\t", key)) and key in self.due:
                at = datetime.fromtimestamp(self.due[key]) + timedelta(days=1)
                while at.timestamp() <= self.now() or not _on(found[1], at):
                    at += timedelta(days=1)
                sunny[key] = at.timestamp()
        return super().over(keys - {*sunny}) and (not sunny or self.change({*sunny}, sunny))

    @property
    def scenes(self) -> list[str]:
        return [key for key in self.due if not key.startswith("skip ")]

    def wish(self, words: str, here: Station) -> Callable[[], str] | None:
        """What these words want, None if they are about something else. Nothing is done yet."""
        now = datetime.fromtimestamp(self.now())
        if found := _LIST.fullmatch(words):
            return partial(self.standing, found["when"] or "")
        if (found := _DOES.fullmatch(words)) and (about := self._about(found)) is not None:
            return partial(self.standing, about)
        if (found := _WHEN_DOES.fullmatch(words)) and self.chosen(found["what"]):
            return partial(self.standing, found["what"])
        if re.match(_PAUSE, words) and (skips := self._skips(words, now)) is not None:
            return partial(self.skip, here, *skips)
        if found := _DROP.fullmatch(words):
            about, which = f"{found['part'] or ''}{found['about']}", found["last"]
            if which and which.startswith("нов"):
                return partial(self.undo, here)
            return partial(self.drop, here, _picked(which, self.scenes) if which else
                           [*self.chosen(about)] if about else self.scenes,
                           bool(found["all"]))
        if (rather := _RATHER.fullmatch(words)) and self.chosen(
                about := f"{rather['what']} {rather['old'] or rather['old_']}"):
            words = f"измени сценарий {about} на {rather['new'] or rather['new_']}"
        if found := _CHANGE.fullmatch(words):
            about, _, at = found["about"].rpartition(" на ")
            if found["named"] or (_hours(f"в {at}", now) or f"на {at}" in _ONTO) and (
                    self.chosen(f"{found['part'] or ''}{about}")):
                return partial(self.alter, here, found)
        if (skips := self._skips(words, now)) is not None:
            return partial(self.skip, here, *skips)
        if found := _NO_MORE.fullmatch(words):
            if found["more"] or found["too"] or found["yet"] or found["stop"] or re.search(
                    r"\bпо (?:утрам|вечерам|ночам|будням|выходным)|\bкажд", words):
                if unwanted := self._unwanted(found):
                    return partial(self.stop, here, unwanted)
            return None
        wanted = asked(words, now)
        if wanted is None:
            return None
        return (lambda: wanted) if isinstance(wanted, str) else partial(self.add, wanted, here)

    def _about(self, found: re.Match[str]) -> str | None:
        """Of «что ты делаешь по утрам» the time; None if somebody only chats."""
        when = re.sub(r"\b(?:сама|дома|каждый день|обычно|автоматически)\b", "",
                      re.sub("^на ", "в ", found["when"])).strip()
        left, at, _ = later._moment(when, datetime.fromtimestamp(self.now()))
        named = at and not left and not re.search("сегодня|завтра", when) or re.fullmatch(
            rf"по (?:утрам|вечерам|ночам)|кажд\w+ (?:утро|вечер|ночь)|{_SUN.pattern}", when)
        return when if named or not when and when != found["when"].strip() else None

    def _unwanted(self, found: re.Match[str]) -> dict[str, list[str]]:
        """What «не говори погоду», «не включай свет» is about."""
        if not re.search(r"\bпо \w+м\b|\bкажд", found.string) and (
                not found["what"].strip() or re.match("(?:про)?игра", found["verb"])):
            return {}  # «Хватит играть», «больше не говори» are about what is going on.
        tells = _ordered(found["verb"]) in _TELLING
        return _speaking(self.chosen(_meant(found)), tells)

    def _skips(self, words: str, now: datetime,
               ) -> tuple[str, dict[datetime, list[str]], dict[str, list[str]], bool] | None:
        """How the days are called on which something is not to be done for once, what comes on
        them, what of it that is, and whether all of it is meant."""
        if not self.scenes or (days := agenda._days(words, now)) is None:
            return None
        since, until, name, left = days
        part = re.search(r"\b(?:утром|днем|вечером|ночью)\b", left)
        left = left if part is None else " ".join(left.replace(part[0], "").split())
        said, name = (moments.PARTS[part[0]], f"{name} {part[0]}") if part else ("", name)
        comes = {day: [key for key in self.scenes if _timed(key)
                       and (due := self._comes(key, day, now)) and said in {"", _part(due)}]
                 for day in [since + timedelta(days=ahead)
                             for ahead in range((until - since).days)]}
        every = {key: key.split("\t")[2].split("|") for there in comes.values() for key in there}
        left = _LEAVES.sub("", left)
        found, sure = _NOT_NOW.fullmatch(left), False
        if found:
            sure = bool(found["all"])
            recent = self.last[0] if self.now() - self.last[1] < LATELY_S else ""
            if verb := found["verb"] or found["verb_"]:
                order = _ordered(verb)
                every = _speaking(every, True) if order in _TELLING else {
                    key: kept for key, acts in every.items()
                    if (kept := [act for act in acts if act.startswith(order)])}
            elif not sure and recent in every:
                every = {recent: every[recent]}
        elif without := re.fullmatch(
                rf"(?:(?:давай )?без|не (?:надо|нужно)|{_PAUSE} {_NAMES}) (?!(?:{_ANY_VERB})(?!\w))"
                r"(.+)", re.sub(r"^(.+) (не (?:надо|нужно))$", r"\2 \1", left)):
            meant = self.chosen(without[1])
            every = {key: meant[key] for key in every if key in meant}
        else:
            left = re.sub(r"^((?!больше)\w+(?: \w+){0,2}) не (\w+)", r"не \2 \1", left)
            found = _NO_MORE.fullmatch(left)
            if not found or found["more"] or found["stop"]:
                return None
            meant = self._unwanted(found)
            every = {key: meant[key] for key in every if key in meant}
        return (name, comes, every, sure) if every else None

    def _comes(self, key: str, day: datetime, now: datetime) -> datetime | None:
        """When it is due on that day, if it is."""
        due, every = datetime.fromtimestamp(self.due[key]), key.split("\t")[0].split(" ")[1]
        if due.date() < day.date() and every != "once":
            midnight = datetime.combine(day, datetime.min.time())
            due = (datetime.combine(day, due.time()) if key.startswith("sun")
                   else moments.following(due, every, midnight - timedelta(seconds=1)))
            if key.startswith("sun") and not _on(every, due):
                return None
        return due if due.date() == day.date() and not moments.over(every, due) else None

    # --- What she answers ---

    def told(self, key: str, only: str = "") -> str:
        """«По будням в семь утра включаю свет и говорю погоду», or `only` that act of it."""
        when, _, acts = key.split("\t")
        once = when.startswith("once ") or when.endswith(" once")
        does = _all((only or acts).split("|"), once or not _timed(key))
        if not _timed(key):
            return f"{does} {'один раз' if once else 'каждый раз'}, когда {_if(when[5:])}"
        at, every = when.split(" ")
        if at.startswith("sun"):
            days = "" if once else "каждый день " if every == "day" else f"{moments._by(every)} "
            return f"{days}{_sun(at)} {does}"
        now = datetime.fromtimestamp(self.now())
        comes = moments.spoken(datetime.fromtimestamp(self.due[key]), "" if once else every, now)
        return f"{comes.replace('кроме ночи', 'кроме ночи,')} {does}"

    def standing(self, about: str = "") -> str:
        now, keys = datetime.fromtimestamp(self.now()), self.scenes
        every = moments.understood(f"{about} в полдень", now)[2]
        days, left = [*map(now.__add__, map(timedelta, range(7)))], about
        if named := agenda._days(about, now):  # «На завтра», «в пятницу утром».
            since, until, _, left = named
            days = [since + timedelta(days=each) for each in range((until - since).days)]
        elif every.isdigit():  # «По выходным».
            days, left = [day for day in days if str(day.weekday()) in every], ""
        if left != about:
            keys = [key for key in keys if _timed(key) and any(
                self._comes(key, day, now) and f"skip {day:%Y-%m-%d} {key}" not in self.due
                for day in days)]
        if left.strip():
            keys = [key for key in keys if key in self.chosen(left)]
        if about and not keys:
            return "В это время сама ничего не делаю."
        return f"{_sentences(map(self.told, keys))}." if keys else NONE

    def chosen(self, about: str) -> dict[str, list[str]]:
        """Those that this is about, by their words, by their time or the part of the day, and
        which of their acts."""
        now = datetime.fromtimestamp(self.now())
        part = next((part for word, part in _DAYTIME if re.search(word, about)), "")
        hours = {(at.hour, at.minute) for at in _hours(about, now)} if re.search(
            r"\bв\b|\bбез\b", about) else set()
        what = later._moment(about, now)[0] if hours else about
        what = re.sub(r"\b(?:по|каждый|каждое|каждую)? ?(?:утр\w+|вечер(?!ин)\w*|ноч(?!ник)\w*"
                      r"|дневн\w+|днем|день)\b", "", what)
        named = [partial(_like, word) for word in _plain(what)
                 if len(word) > 2 and word not in _SMALL]
        there = dict[str, list[str]]()
        for key in self.scenes:
            due = datetime.fromtimestamp(self.due[key])
            when, _, acts = key.split("\t")
            if hours and not (_timed(key) and (due.hour, due.minute) in hours) or (
                    part and not hours and not (_timed(key) and _part(due) == part)) or not (
                    named or hours or part):
                continue
            also = "" if _timed(key) else _ALSO.get("".join(when[5:].split(",")[0:3:2]), "")
            meant = [act for act in (acts, *acts.split("|")) if all(any(map(
                like, _plain(f"{self.told(key, act)} {act} {also}"))) for like in named)]
            if meant:
                there[key] = [act for act in acts.split("|") if act in meant] or acts.split("|")
        return there

    def add(self, wanted: list[Scene], here: Station, instead: str = "") -> str:
        if len(self.scenes) + len(wanted) > MOST:
            return "Сценариев уже слишком много."
        new, more = dict[str, float](), ""
        for scene in wanted:
            if len(scene.acts) > MOST_ACTS:
                return "В одном сценарии может быть не больше четырёх дел."
            for act in scene.acts:
                if _LOCKS.search(act):
                    return LOCK
                if not self._can(act, here):
                    return f"Не знаю, как это сделать: {act}."
            when, due, note = self._begins(scene, here)
            if not when:
                return note
            if when.startswith("sun") and here.night and _in_night(due, here.night) and any(
                    loud := [_speaks(act) or bool(_PLAYS.search(act)) for act in scene.acts]):
                if all(loud):
                    ends = datetime.fromtimestamp(due).replace(hour=here.night[1], minute=0)
                    return f"Ночью, до {moments.of(ends)}, я сама не говорю и не играю."
                note += " Ночью только переключаю, говорить и играть не буду."
            new[f"{when}\t{here.station_id}\t{'|'.join(scene.acts)}"] = due
            more = note or more
        heats = [act for scene in wanted for act in scene.acts
                 if _HEATS.search(act) and not _speaks(act)]
        if heats:
            does = moments._listed([_says(act, True) for act in heats])
            reply = here.ask(f"{does[0].upper()}{does[1:]} без присмотра. Точно?")
            if reply is None:
                return ""
            if not _SURE.match(" ".join(_plain(reply[0]))):
                return "Хорошо, не буду."
        if not self.change({instead}, new):
            self.change({*new})
            return "Не могу сохранить сценарий."
        self.newest = {*new}
        self.last, self.looked = ([*new][-1], self.now()), -math.inf
        return f"Хорошо, {'; '.join(map(self.told, new))}.{more}"

    def _can(self, act: str, here: Station) -> bool:
        """Whether the home has such a thing."""
        verb, _, thing = act.partition(" ")
        if (verb not in later.DO or here.known_here(act) is not None
                or station_commands.understood(act) is not None):
            return True
        thing = re.sub(rf"{later._HOW}|\b(?:весь|все|всю|везде|всюду) ?", "", thing).strip()
        return not thing or here.through(f"{later.KNOWS} {thing}", quiet=True) != ""

    def _begins(self, scene: Scene, here: Station) -> tuple[str, float, str]:
        """When, and the first time, and what else she says; without it why that cannot be."""
        when, tells = scene.when, TELL in scene.acts
        if when.startswith("sun"):
            suns = _suns(here.through(LOOK, quiet=True) or "")
            if not suns:
                return "", 0, "Не знаю, когда сейчас закат и рассвет. Попробуйте позже."
            which, minutes = re.findall(r"(sunset|sunrise)([+-]\d+)", when)[0]
            every, at = when.split(" ")[1], datetime.fromtimestamp(
                suns[which] + 60 * int(minutes))
            while at.timestamp() <= self.now() or not _on(every, at):
                at += timedelta(days=1)
            if (at - timedelta(days=1)).timestamp() > self.now() and _on(
                    every, at - timedelta(days=1)):
                at -= timedelta(days=1)
            ahead = (at.date() - datetime.fromtimestamp(self.now()).date()).days
            day = ("Сегодня", "Завтра")[ahead] if ahead < 2 else "В первый раз"
            return when, at.timestamp(), f" {day} это в {moments.hours(at)}."
        if when[:5] not in {"once ", "each "}:
            at = datetime.fromisoformat(when.split(" ")[0])
            return when, at.timestamp(), ""
        often, condition = when[:5], when[5:]
        kind, room, what, value = condition.split(",")
        if not room and kind != "s":  # «Здесь» is where that station is.
            room = next((place.split()[1] for stem, place in router.ROOMS.items()
                         if here.room.startswith(stem)), "")
            if not room:
                return "", 0, "Скажите, в какой комнате."
        seen = here.through(f"{MEASURE}{kind}|{room}|{what}|{value}", quiet=True)
        if seen is None:
            return "", 0, "Сейчас не получается узнать, что там. Попробуйте позже."
        if seen.startswith("нет") or not seen:
            return "", 0, {"t": "Термометра", "h": "Датчика влажности"}.get(
                kind, "Такого прибора") + f" {_in(room)}".rstrip() + " я не вижу."
        if kind == "s":
            state, _, name = seen.partition(" ")
            name = name.replace(",", "")
            return f"{often}s,{room},{what},{value},{name}", float(state == value), ""
        now = float(seen) if re.fullmatch(r"-?\d+(?:\.\d+)?", seen) else None
        if what == "=":
            what = "<" if now is not None and now > int(value) else ">"
        holds = now is not None and (now < int(value) if what == "<" else now > int(value))
        note = "" if now is None else (
            f"Сейчас {'уже ' * holds}{_in(room)} {_measured(kind, now)}.")
        if holds and tells and often == "once ":
            return "", 0, note
        # What is to be switched then is so at once, if it is so already.
        return f"{often}{kind},{room},{what},{value}", float(holds and tells), f" {note}"

    def _which(self, here: Station, keys: list[str], question: str) -> list[str] | None:
        """Those of them that somebody means, None if nobody answers."""
        if (reply := here.ask(f"{_sentences(map(self.told, keys))}. {question}")) is None:
            return None
        said = " ".join(_plain(reply[0]))
        chosen = self.chosen(said)
        return keys if _ALL.search(said) else _picked(said, keys) or [
            key for key in keys if key in chosen]

    def drop(self, here: Station, keys: list[str], every: bool) -> str:
        if not keys:
            return f"Такого сценария нет. {self.standing()}" if self.scenes else NONE
        if len(keys) > 1:
            if every:
                reply = here.ask("Точно удалить все сценарии?" if keys == self.scenes else
                                 f"Точно удалить {moments._counted(len(keys), _MANY, False)}?")
                chosen = None if reply is None else keys if _SURE.match(
                    said := " ".join(_plain(reply[0]))) or _ALL.search(said) else []
            else:
                chosen = self._which(here, keys, "Какой удалить?")
            if chosen is None:
                return ""
            if not chosen:
                return AS_WAS
            keys = chosen
        was = self.told(keys[0])
        self.change({*keys, *(key for key in self.due if key.startswith("skip ") and key.endswith(
            (*keys,)))})
        return "Хорошо, удалила." if len(keys) > 1 else f"Хорошо, удалила сценарий: {was}."

    def stop(self, here: Station, unwanted: dict[str, list[str]]) -> str:
        """«Больше не говори погоду»: what else is done then goes on."""
        left = dict[str, float]()
        for key, acts in unwanted.items():
            head, all_ = _parted(key)
            if rest := [act for act in all_ if act not in acts]:
                left[_joined(head, rest)] = self.due[key]
        if not left:
            return self.drop(here, [*unwanted], True)
        self.change({*unwanted}, left)
        return f"Хорошо, больше не буду. Осталось: {'; '.join(map(self.told, left))}."

    def undo(self, here: Station) -> str:
        """What was asked for last, also if that was to leave something out."""
        keys = self.latest()
        skips = any(key.startswith("skip ") for key in keys)
        if len(keys) < 2 and not skips:
            return self.drop(here, [*keys], False)
        self.change(keys)
        return "Хорошо, всё будет как обычно." if skips else "Хорошо, удалила."

    def alter(self, here: Station, found: re.Match[str]) -> str:
        """Another time for one of them, or another one in its place."""
        now, about, which = datetime.fromtimestamp(self.now()), found["about"], found["last"]
        keys = self.scenes if not which else _picked(which, self.scenes) if (
            not which.startswith("нов")) else [key for key in self.scenes if key in self.latest()]
        if not keys:
            return self.drop(here, [], False)

        def wanted(key: str) -> list[Scene] | str | None:
            return asked(when.removeprefix("на "), now) or self._moved(key, when, now)

        for at in re.finditer(r"(?<!\S)(?:(?:на|во?|по|за|через|без|кажд\w+) |(?:сегодня|завтра"
                              r"|послезавтра)(?!\S))", about):
            named, when = f"{found['part'] or ''}{about[:at.start()]}".strip(), about[at.start():]
            there = [key for key in keys if key in self.chosen(named)] if named else keys
            if wanted((there or keys)[0]):
                break
        else:
            return "Не поняла, на какое время."
        if len(there) > 1:
            if (one := self._which(here, there, "Какой изменить?")) is None:
                return ""
            there = one
        new = wanted(there[0]) if there else ""
        return self.add(new, here, there[0]) if isinstance(new, list) else new or self.drop(
            here, [], False)

    def _moved(self, key: str, when: str, now: datetime) -> list[Scene] | None:
        """That scene «в восемь», «по выходным», «на закате», «завтра», «через два часа»."""
        if not _timed(key):
            return None
        due, (head, acts) = datetime.fromtimestamp(self.due[key]), _parted(key)
        old, often = head.split("\t")[0].split(" ")
        every, *end = often.split("<")  # «Каждый день до пятницы».
        once = every == "once"
        days, _, hour = moments.spoken(due, "" if once else every, now).rpartition(" в ")
        if old.startswith("sun"):
            days, hour = "" if once else "каждый день" if every == "day" else (
                moments._by(every)), _sun(old)
        else:
            hour = f"в {hour}"
        if shift := alarms._shift(when):  # «На час раньше».
            when = f"в {moments.hours(due + timedelta(seconds=shift[0]))}"
        when, until = moments.ending(when, now)
        when = re.sub(r"^на (?=(?:после)?завтра|сегодня|кажд)", "", _ONTO.get(when, when))
        named = _ITS_DAY.search(when)
        clock = f"в {re.sub('^(?:на|в) ', '', when)}"
        # «Нет, в восемь»: in the same half of the day.
        near = sorted(_hours(clock, now), key=lambda at: min(
            (at.hour - due.hour) % 24, (due.hour - at.hour) % 24))
        if near and not named and not later._moment(clock, now)[0]:
            when = f"в {moments.hours(near[0])}"
        elif not (_SUN.search(when) or moments.CLOCKED.search(when)):
            when = f"{when} {hour}"
        # Said at nine «нет, в восемь» is no longer today.
        for each in [when] if named else [f"{days} {when}"] + [when] * once:
            found = _timely(f"{each} {'включи' if once else 'включай'} свет", now, True)
            if found and len(found) == 1 and found[0].acts == ["включи свет"]:
                then, clocked = found[0].when, "T" in found[0].when
                return [Scene(then + moments.to(
                    until, datetime.fromisoformat(then.split(" ")[0]), "", now)
                    if until and clocked else "<".join([then, *end]), acts)]
        return None

    def skip(self, here: Station, name: str, comes: dict[datetime, list[str]],
             meant: dict[str, list[str]], sure: bool) -> str:
        if len(meant) > 1 and not sure:
            keys = self._which(here, [*meant], "Что пропустить?")
            if not keys:
                return "" if keys is None else AS_WAS
            meant = {key: meant[key] for key in keys}
        skips, some = dict[str, float](), False
        for key, acts in meant.items():
            head, all_ = _parted(key)
            some = some or len(acts) < len(all_)
            skips |= {f"skip {day:%Y-%m-%d} {_joined(head, acts)}":
                      (day + timedelta(days=1)).timestamp()
                      for day, there in comes.items() if key in there}
        if not self.change(set(), skips):
            return "Не могу это сохранить."
        self.newest = {*skips}
        if not some:
            return f"Хорошо, {name} пропущу."
        omits = moments._listed([*dict.fromkeys(
            f"не {_says(act, True)}" for acts in meant.values() for act in acts)])
        return f"Хорошо, {name} {omits}, остальное сделаю."

    # --- The clock ---

    def run(self, closing: threading.Event) -> None:
        while not closing.wait(1):
            try:
                self.step()
            except Exception as error:  # One that fails must not end all others.
                self.log("scenes failed", error=type(error).__name__)

    def step(self) -> None:
        self.miss()
        now, due = self.now(), dict[str, list[str]]()
        for key in self.scenes:
            if _timed(key) and self.due[key] <= now:
                due.setdefault(key.split("\t")[1], []).append(key)
        for station_id, keys in due.items():
            here = self.stations.get(station_id)
            if here is None or here.busy or here.away and now < self.due[keys[0]] + AWAY_S:
                continue
            today = f"{datetime.fromtimestamp(now):%Y-%m-%d}"
            todo = [left for key in keys if (left := self._left(key, today))]
            self.over({*keys})
            self.begin(here, todo)
        if now - self.looked >= LOOKS_S:
            self.look()

    def _left(self, key: str, today: str) -> str:
        """The scene with what is to be done of it today, "" if nothing is."""
        head, acts = _parted(key)
        skipped = {act for each in self.due if each.startswith(f"skip {today} {head}\t")
                   for act in _parted(each)[1]}
        left = [act for act in acts if act not in skipped]
        return _joined(head, left) if left else ""

    def begin(self, here: Station, keys: list[str], news: str = "") -> None:
        """In a thread: news take their time, and somebody else may be waiting for theirs."""
        if keys:
            self.last = keys[-1], self.now()
            threading.Thread(target=self.do, args=(here, keys, news), daemon=True,
                             name="scene").start()

    def do(self, here: Station, keys: list[str], news: str = "") -> None:
        for key in keys:
            failed = list[str]()
            for act in key.split("\t")[2].split("|"):
                late = time.monotonic() + TALKS_S  # Somebody may have cut off the last one.
                while here.busy and time.monotonic() < late:
                    time.sleep(0.1)
                try:
                    done = self._do(here, act, news, _hour(key))
                except Exception as error:
                    self.log("scene failed", error=type(error).__name__)
                    done = False
                if not done:
                    failed.append(_says(act, True))
            self.log("scene done", failed=len(failed))
            if failed and not here.asleep:
                here.bring(f"Не получилось: {moments._listed(failed)}.", False)

    def _do(self, here: Station, act: str, news: str, hour: bool) -> bool:
        says = act.removeprefix(TELL).strip() if act.startswith(TELL) else ""
        if act == TELL or says and news:  # Whoever is awake is to know.
            here.tidings(f"{says[0].upper()}{says[1:]}." if says else news)
            return True
        aloud = _speaks(act)
        if (here.undisturbed if hour else here.asleep) and (
                aloud or _PLAYS.search(act) and not act.startswith("выключи")):
            return True  # Nobody is to be woken by it.
        if says:
            return here.bring(f"{says[0].upper()}{says[1:]}.", False) is not None
        return here.perform(act, aloud)

    def look(self) -> None:
        """Everything that is waited for is asked of the hub at once, through any station."""
        waits = [key for key in self.scenes if key.startswith(("once ", "each "))]
        sunny = [key for key in self.scenes if key.startswith("sun")]
        if not (waits or sunny) or not self.stations:
            return
        self.looked = self.now()
        about = ";".join("|".join(key.split("\t")[0][5:].split(",")[:4]) for key in waits)
        seen = next((told for here in self.stations.values() if not (here.busy or here.away)
                     and (told := here.through(LOOK + about, quiet=True))), "")
        if suns := _suns(seen):
            had = self.due
            self.change(set(), {key: due for key in sunny if key in had and abs(
                (due := _nearest(key, suns, had[key])) - had[key]) >= 30})
        found = re.match(r"[днмх]+(?= |$)", seen)
        if found is None or len(found[0]) != len(waits):
            return
        now = self.now()
        for key, holds in zip(waits, found[0], strict=True):
            since = self.due.get(key)
            if since is None:
                continue
            if holds == "н" and since > 0:
                self.change(set(), {key: -since})
            rests = 0 if key[5] == "s" else RESTS_S
            if holds != "д" or since > 0 or now + since < rests:
                continue
            if key.startswith("once "):
                self.change({key})
            else:
                self.change(set(), {key: now})
            if here := self.stations.get(key.split("\t")[1]):
                self.begin(here, [key], self._news(key, here))

    def _news(self, key: str, here: Station) -> str:
        """«В спальне стало холодно, восемнадцать градусов»."""
        condition = key.split("\t")[0][5:]
        kind, room, what, value, *name = condition.split(",")
        if kind == "s":
            ends = {"vacuum": ("закончил уборку", "начал уборку")}.get(what, (
                f"{_past(name[0], False)}", f"{_past(name[0], True)}"))[value == "on"]
            place = _in(room) if room and room not in name[0] else ""
            return _sentences([" ".join(filter(None, (name[0], place, ends)))]) + "."
        seen = here.through(MEASURE + condition.replace(",", "|"), quiet=True) or ""
        now = float(seen) if re.fullmatch(r"-?\d+(?:\.\d+)?", seen) else None
        number, outside = int(value) if now is None else now, room == "улице"
        how = ("сухо" if what == "<" else "влажно") if kind == "h" else (
            "холодно" if number <= (5 if outside else 20) else "прохладно") if what == "<" else (
            "жарко" if number >= 26 else "тепло" if number >= 15 else "теплее")
        return _sentences([f"{_in(room) or 'здесь'} стало {how}"]) + (
            f", {_measured(kind, now)}." if now is not None else ".")


_ITS_DAY = re.compile(rf"{alarms.DAY.pattern}|\b(?:сегодня|через|ежедневно|кажд\w+|по \w+м)\b")
_ONTO = {"на закат": "на закате", "на рассвет": "на рассвете", "на восход": "на рассвете",
         "на выходные": "по выходным", "на будни": "по будням"}
_MANY = "сценарий сценария сценариев"
_SMALL = {"про", "для", "который", "которая", "которое", "где", "котором", "как", "чтобы", "когда",
          "если", "что", "мне", "нам", "тот", "этот"}
_DAYTIME = (("утр", "утра"), ("вечер(?!ин)", "вечера"), ("ноч(?!ник)", "ночи"),
            (r"дн[её]м|дневн", "дня"))
# In what other words somebody may speak of a condition.
_ALSO = {"t<": "температура холодно холоднее прохладно мороз", "t>": "температура жарко тепло",
         "h<": "сухо", "h>": "влажно сыро"}


def _meant(found: re.Match[str]) -> str:
    """Of «не говори мне погоду» what it is about, and of «не включай свет» the order, too."""
    what = re.sub(r"\b(?:мне|нам|когда|если|что)\b", "", found["what"])
    what += f" {found['times'] or ''}"
    return what if _ordered(found["verb"]) in _TELLING else f"{_ordered(found['verb'])}{what}"


def _speaking(every: dict[str, list[str]], tells: bool) -> dict[str, list[str]]:
    """Only what she says or plays then, or only what she switches."""
    return {key: kept for key, acts in every.items()
            if (kept := [act for act in acts if _speaks(act) == tells])}


def _hours(said: str, now: datetime) -> list[datetime]:
    """«В семь» may be in the morning and in the evening."""
    both = (later._moment(said, now.replace(hour=hour, minute=0))[1] for hour in (5, 17))
    return [at for at in both if at]


def _like(one: str, other: str) -> bool:
    """«Погодой» and «погоду», «включает» and «включаю»."""
    return len(commonprefix((one, other))) >= max(3, min(len(one), len(other)) - 2)


def _past(name: str, on: bool) -> str:
    """«Включился», «включилась», «включилось», by the first word of a name."""
    word = name.split()[0]
    end = ("ась" if re.search(r"(?:[ая]|(?<!тел)ь)$", word) else "ось" if re.search("[ое]$", word)
           else "ись" if re.search("[ыи]$", word) else "ся")
    return f"{'включил' if on else 'выключил'}{end}"


def _part(at: datetime | None) -> str:
    return "" if at is None else moments.hours(at).split()[-1]


def _in_night(due: float, night: tuple[int, int]) -> bool:
    return (datetime.fromtimestamp(due).hour - night[0]) % 24 < (night[1] - night[0]) % 24


def _on(every: str, at: datetime) -> bool:
    return not every.isdigit() or str(at.weekday()) in every


def _sentences(told: Any) -> str:
    return ". ".join(f"{each[0].upper()}{each[1:]}" for each in told)


def _picked(said: str, keys: list[str]) -> list[str]:
    """«Второй», «последний»."""
    if "последн" in said:
        return keys[-1:]
    return next(([keys[at]] for at, word in enumerate(alarms.ORDER[:len(keys)])
                 if word[:-2] in said), [])


def _suns(seen: str) -> dict[str, float]:
    """When the sun sets and rises next, of what the hub tells in minutes."""
    found = re.search(r"(?:^| )(\d{7,9}) (\d{7,9})$", seen)
    return {"sunset": 60.0 * int(found[1]), "sunrise": 60.0 * int(found[2])} if found else {}


def _nearest(key: str, suns: dict[str, float], due: float) -> float:
    """It is known for the next time only, which may be the one after that which is due."""
    which, minutes = re.findall(r"(sunset|sunrise)([+-]\d+)", key)[0]
    at = suns[which] + 60 * int(minutes)
    return at + 86400 * round((due - at) / 86400)
