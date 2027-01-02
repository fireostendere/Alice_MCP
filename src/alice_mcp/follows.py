"""«А завтра?», «и в спальне», «нет, на десять», «и хлеб», «а когда он умер?»: what goes on.

Whoever has just asked for something says of the next thing only what is new. Here that becomes a
whole request again, so that nobody who carries one out has to remember the last one. Whatever may
be a request of its own stays that.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
from collections.abc import Iterator
from datetime import datetime
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from alice_mcp import (
    agenda,
    alarms,
    encyclopedia,
    later,
    moments,
    music,
    past,
    places,
    radio,
    remarks,
    reminders,
    router,
    scenes,
    station_commands,
    sums,
    today,
    wishes,
    wordings,
)

_ANYWHERE = rf"(?:во?|на) \w*(?:{'|'.join(router.ROOMS)})\w{{0,3}}|на улице|дома"
_PART = r"утром|днем|вечером|ночью|на (?:утро|день|вечер|ночь)"
_DAY = (rf"(?:на )?(?:сегодня|завтра|послезавтра)|сейчас|{_PART}|{moments._ON}"
        rf"(?:{'|'.join(moments.DAYS)})|на (?:(?:эт|следующ|будущ)(?:ей|ой|у|ую) )?недел[юе]"
        rf"|(?:на|в) (?:(?:эти|следующи)[ех]? )?выходны[ех]"
        rf"|(?:на )?(?:{wishes._NTH}|новый год)")
# Mountains, islands and lands that somebody is «на», and not «в».
_ON_TOP = (r"на (?:златибор|копаоник|тар[ауе]\b|златар|дивчибар|авал|фрушк\w+ гор|стар\w+ планин"
           r"|дурмитор|яхорин|власин|кипр|крит|корфу|родос|мальт|майорк|ибиц|сицили|тенериф|мадейр"
           r"|санторин|бали\b|пхукет|самуи|шри ланк|мальдив|куб[ауе]\b|гоа\b|камчатк|сахалин|урал"
           r"|алта|кавказ|байкал|эльбрус|украин)\w*")
_CITY = (rf"(?:(?!(?:{_DAY}|во? (?:сколько|как\w+|котор\w+))(?!\w))во? [^ ]+"
         rf"(?: (?!(?:{_DAY}|на|во?|через)(?!\w))[^ ]+)?|{_ON_TOP})")
_AND = r"(?:(?:(?:а|и|ну)(?: (?:что|как))?|лучше|тогда|теперь|тоже|также|еще) )*"
_ALSO = r"(?: (?:тоже|также|пожалуйста|лучше))*"
_GOES_ON = re.compile(
    rf"(?P<no>(?:(?:нет|ой|не (?:там|здесь|тут|в \w+)) )+)?{_AND}(?P<it>.+?){_ALSO}")
_PIECE = re.compile(rf"(?:(?P<day>{_DAY})|(?P<room>{_ANYWHERE})|(?P<city>{_CITY}))(?: |$)")
_BY_DAY = re.compile(rf"{wishes._WEATHER.pattern}|\b(?:солн|праздник|рассвет|закат|восход|заход"
                     r"|стемне|темнеет|светает|напоминани|день недели|число)"
                     r"|^какой (?:\w+ )?день\b")
_BY_CITY = re.compile(
    r"\b(?:погод|дожд|снег|вет[ер]|температур|градус|который час|времени|восход|закат)")
# There «дождь» or «завтра» is something else.
_TOLD = re.compile(r"(?:вруби|запусти|сыграй|спой|рас|про|по)?(?:скажи|читай)|напомин|запомн|запиши"
                   r"|добавь")
# A message: «передай в спальню, что ужин готов».
_SENT = re.compile(rf"(?P<tells>передай|скажи|сообщи|объяви) (?:{_ANYWHERE}) (?P<what>.+)")
_BY_ROOM = re.compile(
    r"\b(?:температур|градус|влажн|жарк|холодн|прохладн|тепл|душн|сыр|сух|светл|темн|тускл|яр[кч]"
    r"|включен|выключен|горит|работает|(?:по)?громче|(?:по)?тише|громкост)")

# «Нет, на десять», «а лучше рок», «не на пять, а на семь»: that is wanted instead of the last one.
_RATHER = re.compile(
    r"(?:(?:а|и|ну|да|давай) )*"
    r"(?:(?:нет|ой|лучше|точнее|вернее|тогда|теперь|не (?:\w+ ){1,3}?а)"
    r"(?: (?:а|и|уже|давай))* )+(?P<it>.+?)(?: (?:пожалуйста|лучше))*")
# «И хлеб», «ещё один на семь»: that is wanted, too.
_MORE = re.compile(r"(?:(?:а|ну|да) )*(?:и|еще|также)"
                   r"(?: (?:и|еще|раз|один|одну|одно|также|туда|туда же))* (?P<it>.+?)"
                   r"(?: (?:пожалуйста|тоже|также))*")
# «А по выходным в девять» is another one, too: it has a day of its own.
_ITS_OWN = re.compile(r"а (?P<it>(?:по \w+|(?:на )?(?:завтра|послезавтра)|(?:во?|на) \w+"
                      r"(?: утром| вечером)?|через (?:\w+ ){0,2}\w+(?= \w+(?:ть|ти|чь)\b)) .+)")
_CHANGED = re.compile(r"перенеси последн|поставь .+ на последний будильник")
_STANDS = re.compile(r"Хорошо, напомню (?P<when>[^:]+): (?P<what>.+)\.|Разбужу (?P<at>[^.;]+)\.")
# «И так каждый день», «только по будням», «но не в субботу», «и по выходным тоже», «а завтра не
# надо».
_OFTEN = re.compile(
    r"(?P<lead>(?:(?:а|и|но|ну|нет|да|давай|так|лучше|пусть|только|повторяй|теперь) )*)"
    r"(?:(?:кроме|не) (?P<but>.+?)"
    r"|(?P<off>.+?) не (?:надо|нужно|буди|напоминай)(?: меня| нас)?"
    r"|(?P<all>кажд\w+ (?:день|утро|вечер)|ежедневно)|(?P<on>(?:по|во?) .+?))"
    r"(?P<too>(?: (?:так|тоже|также|пожалуйста))*)")
_ONLY = re.compile(r"^(?:(?:а|но|ну|нет|да|давай|лучше|пусть|только|всего|и так) )+")
# «Напомни за час до поезда».
_EARLY = re.compile(rf"\bза (?P<long>(?:(?:{moments.COUNT}) )?(?:час(?:а|ов)?|минут[уы]?|день"
                    r"|дн(?:я|ей)|недел[юиь])|полчаса|четверть часа)(?!\w)")
_OF_DAY = re.compile(rf"\b(?:{'|'.join([*moments.PARTS, *moments.MEALS])})\b")
_SET = re.compile(
    r"^.*?\b(?:разбуди(?: меня| нас)?|будильник|напомни|напоминай|напоминание)(?: на)?\b ")
_PEACE = re.compile(r"\bне (?:беспоко|мешай|отвлекай|тревожь|трогай|шуми|говори)|\b(?:по)?молчи\b"
                    r"|\bтихий (?:час|режим)|\b(?:режим )?тишин[уы]")
_UNDO = re.compile(
    r"(?:(?:а|ну|нет|ой|стой|погоди|подожди|ладно|все|уже|хотя|больше|я) )*"
    r"(?:отмен(?:и|а|ить)|убери|удали|сбрось|отбой|не надо|не нужно|верни|передумал[аи]?"
    r"|не ставь(?: (?:таймер|будильник|напоминание))?)"
    r"(?: (?:все|его|ее|их|это|пожалуйста))*(?: (?:обратно|назад|как было)|(?: то)? что(?: (?:ты"
    r"|только что|сейчас|сделала|поставила|включила|выключила|добавила|записала))+)?"
    r"(?: (?:я|мы|сам[аи]?|уже|потом)\b"  # «Не надо, я сама проснусь», and no order.
    r"(?: (?!(?:вкл|выкл|постав|сдела|скаж|напомн|разбуд|добав|запус|расскаж)\w*)\w+){0,3})?")
# What is to be done: «купить хлеб», «торт купить».
_TO_DO = re.compile(r"(?!пусть\b)(?:не )?(?:\w+(?:ть|ти|чь|ться|тись|чься)\b.*"
                    r"|(?:\w+ ){1,3}\w+(?:ть|ти|чь))"
                    r"|(?:про|обо?|насчет) .+")
# «Сделай на час раньше», «на полчаса позже».
_SHIFTS = re.compile(
    r"(?:(?:а|и|ну|нет|да|лучше|давай|сделай|поставь|перенеси|переставь|передвинь|сдвинь|измени"
    r"|переведи|можно|его|ее|это) )*(?P<it>на .+ (?:позже|раньше))"
    r"|(?:(?:нет|лучше|давай) )*отложи(?: (?:его|ее|это|еще))* (?P<off>на .+)"
    r"|(?:(?:а|и|ну|нет|лучше|давай|можно) )*(?:перенеси|переставь|передвинь|сдвинь|подвинь)"
    r"(?: (?:его|ее|это|еще))* (?P<by>на .+)")
# «Удали второе», «отмени про маму», «перенеси первое на десять»: of those that were told.
_NTH = re.compile(
    rf"{_AND}(?:(?P<off>удали|отмени|убери|сотри|сбрось)|(?:перенеси|переставь|передвинь|сдвинь"
    r"|измени))(?: (?:его|ее|их|это|то|тот|та|который|которое|что))*"
    rf"(?: (?:(?P<nth>{'|'.join(moments.ORDINALS)}){moments.ENDS}"
    r"|(?P<all>все|оба)|(?P<of>(?:про|насчет) .+?)|(?P<day>(?:после)?завтрашн\w+|сегодняшн\w+"
    rf"|(?:утрен|днев|вечер|ноч)н\w+|ближайш\w+|следующ\w+|(?:{'|'.join(alarms._DAYS)})\w+"
    r")))?(?: (?P<to>(?:на|в) .+))?")
_THESE = {"будильник": (r"\b(?:будильник|разбуд)", "будильники"),
          "таймер": (r"\b(?:таймер|засек|отсчит|осталось(?! до\b))", "таймеры"),
          "напоминание": (r"\b(?:напомин|напомн)", "напоминания")}
# «Под радио маяк», «с музыкой», «и включи джаз»: the alarm that was set just now.
_PLAYED = re.compile(
    rf"(?:(?:нет|ой) )?{_AND}(?:под (?!утро|вечер|ночь)(?P<a>.+)|с (?P<b>музыкой|радио.*)"
    r"|(?<=и )(?:включи|поставь|запусти) (?P<c>(?:радио|музык|джаз|рок\b|блюз|песн).*))")
# «В восемь», «вечером», «давай в субботу».
_BARE = re.compile(r"(?:(?:давай|пусть|можно|сделай) )*(?!(?:а|и|еще|также|ну|да|все)\b)(?P<it>.+)")
# «Нет, разбуди в восемь», «и напомни ещё раз в десять», «добавь ещё один на восемь».
_ANEW = (r"(?P<no>(?:(?:а|ну|ой|нет|лучше|отмени|это|его|ее) )*)"
         r"(?P<and>(?:(?:и|а|еще|раз|также) )*)"
         r"(?:разбуди|буди|напомни|напоминай|поставь|заведи|добавь|сделай)"
         r"(?: (?:меня|нас|мне|нам|его|{0}))*(?P<more>(?: (?:и|еще|раз|один|одну|одно|разок|{0}))*)"
         r" (?P<it>.+)")
_ONE_MORE = {"таймер": "поставь таймер", "будильник": "поставь будильник",
             "напоминание": "напомни"}
# While a timer runs: «добавь ещё пять минут», «на пять минут больше», «минус две», «давай
# двадцать».
_LONGER = re.compile(
    r"(?:(?:а|и|ну|нет|да|лучше|давай|сделай|можно) )*(?:"
    r"(?P<more>(?:добавь|прибавь|накинь|продли|увеличь|плюс)(?: (?:его|ему|еще|к нему|на))*"
    rf"|(?<!\bи )еще(?= (?:(?:{moments.COUNT}) )?(?:минут|секунд|час|полчас)))"
    r"|(?:убавь|отними|уменьши|сократи|минус)(?: (?:его|от него|еще|на))*"
    r"|на(?= .+ (?:по)?(?P<how>больше|дольше|меньше|короче)$)) (?P<it>.+?)"
    r"(?: (?:по)?(?:больше|дольше|меньше|короче))?")
_INSTEAD = re.compile(rf"(?:(?:а|ну|да) )*(?:давай|пусть|сделай)(?: (?:будет|лучше|на|его))* "
                      rf"(?=(?:{moments.COUNT}|час|полчаса)\b)")
_RESTART = re.compile(r"(?:(?:а|ну|и|давай|лучше|сбрось|поставь|запусти|начни|пусти|включи|его) )+"
                      r"(?:заново|сначала|еще раз|снова)|перезапусти(?: его)?")
_HOW_LONG = re.compile(r"(?:(?:а|ну|и|там|ему) )*(?:(?:сколько|что) "
                       r"(?:(?:еще|там|ему|времени) )*осталось"
                       r"(?: (?:еще|там|ему|до конца))*|долго (?:еще|ждать)(?: (?:еще|ждать))*"
                       r"|скоро(?: уже)?)")
# «А во сколько», right after that.
_AT_WHAT = re.compile(
    r"(?:(?:а|и|ну) )*(?:(?:во|на) (?:сколько|какое время)|когда|в какое время)"
    r"(?: (?:это|он|она|оно|ты|меня|мне|будет|стоит|(?:про|за)звенит|сработает|зазвонит"
    r"|напомнишь|разбудишь|поставила|поставлен[ао]?|поставил))*"
    r"|(?:(?:а|ты|уже|точно|правда) )*(?:поставила|записала|запомнила)(?: его| это)?")
# «Нет, хорошо», «нет, не так»: that corrects nothing.
_NO_OTHER = re.compile(r"(?:не|хорош|правильн|верн|нормальн|отличн|понятн|ясн|ладн|точн|конечн"
                       r"|потом|поздн|позже|рано|раньше|стой|стоп|подожди|погоди|извини|прости"
                       r"|ошиб)")
# «А сколько до него дней», after «Ближайший праздник — Рождество».
_NEXT_FEAST = re.compile(r"Ближайший праздник — (.+?), \d")
_HOW_SOON = re.compile(r"(?:(?:а|и|ну) )*(?:через сколько|сколько (?:(?:до|еще|осталось|ждать) ?)+)"
                       r"(?: ?(?:него|нее|этого|дней|праздника|будет|осталось|ждать))*")
_TELLS_WHEN = {"таймер": "сколько осталось", "будильник": "какие у меня будильники",
               "напоминание": "во сколько ты напомнишь"}
# «Переставь на девять».
_MOVES = re.compile(r"(?:(?:а|и|ну|нет|лучше) )*(?:перенеси|переставь|передвинь|сдвинь|отложи"
                    r"|измени|поменяй|переведи)(?: (?:его|ее|это))* (?P<it>(?:на|в) .+)")
_BACK = re.compile(rf"(?:(?:а|и|ну|нет|ой|лучше|стой|подожди|ладно|теперь|потом|все|пожалуйста) )*"
                   rf"(?P<verb>{'|'.join(later.DO)})"
                   r"(?: (?:обратно|назад|его|ее|их|уже|пожалуйста))*")
# «Выключи его через час», «и в семь утра включи», right after something was switched.
_IN_TIME = re.compile(
    rf"(?:(?:а|и|ну|но|да|потом|теперь|только) )*(?:(?P<a>(?!{'|'.join(later.DO)}).+?) )?"
    rf"(?P<verb>{'|'.join(later.DO)})(?: (?:его|ее|их|обратно|снова|опять))*(?: (?P<b>.+))?")
# «Нет, оставь», «пусть горит», after something was switched off.
_LEAVE = re.compile(
    r"(?:(?:нет|ой|стой|подожди|а|лучше|хотя|ладно) )*(?:оставь|не выключай"
    r"|пусть (?:горит|играет|работает|будет|останется))"
    r"(?: (?:его|ее|так|как (?:есть|было)|включенн\w+|гореть|играть|здесь|тут|пока))*")
# «Теперь выключи везде».
_IN_PLACE = re.compile(rf"{_AND}(?P<verb>{'|'.join(later.DO)}) (?P<where>{_ANYWHERE}|везде)")
# After a place near by: another one.
_NEXT = re.compile(r"(?:(?:а|и|ну|есть|какие|какая|какой|какое) )*еще"
                   r"(?: (?:есть|какие|какая|какой|какое|один|одна|одно|одну|рядом))*")
# «Ещё чуть-чуть» repeats what is done by steps, and «ещё раз» what comes out anew each time.
_AGAIN = re.compile(r"(?:(?:а|и|ну|давай|сделай) )*еще"
                    r"(?: (?:раз\w*|чуть|чуток|немного|немножко|пожалуйста|один|одн[уо]))*")
_STEPS = re.compile(r"громче|тише|ярче|темнее|тусклее|теплее|холоднее|\b(?:приглуши|прибавь|убавь"
                    r"|перемотай|монетк|кубик|случайн|число от)"
                    r"|^(?:дальше|назад|следующ|предыдущ)")
_LIGHTER = re.compile(rf"(?:нет )?{_AND}(?:(?:сделай|чуть|немного|его|ее|их) )*(?:по)?"
                      r"(?P<way>ярче|темнее|тусклее|теплее|холоднее)")
_COLOURED = re.compile(rf"(?:нет )?{_AND}(?:(?:сделай|верни|его|ее|их) )*(?P<it>{wordings._COLOUR}"
                       r"|(?P<white>(?:обычн|нормальн|дневн|тепл|холодн|мягк)\w{2})(?: белый)?)"
                       r"(?: свет| цвет)?")
# «На половину», «на максимум».
_BRIGHT = re.compile(rf"(?:нет )?{_AND}(?:(?:сделай|давай|поставь|его|ее|их) )*(?P<it>на (?:минимум"
                     r"|максимум|половину|полную|всю)|наполовину|в полную силу)")
# «А в коридоре на минимум».
_LIT = re.compile(
    rf"(?:(?:а|и|ну|только) )+(?P<room>{wordings._ROOM}) (?P<how>(?:на )?(?:минимум|максимум)"
    rf"|(?:совсем |очень )?(?:тускл|слаб)\w+|(?:по)?(?:ярче|темнее|тусклее)|{wordings._COLOUR})")
# «Другую», «не эту», «что нибудь повеселее», after something that was to be played or told.
_PLAYS = re.compile(r"(?:включи|поставь|запусти) (?:.+ )?(?:музык|песн|радио|джаз|рок\b|блюз|сказк"
                    r"|колыбельн)")
# «На полчаса», «до утра», «везде», «включи в спальне», «про Золушку», after what was to be played.
_SOUNDS = re.compile(r"(?:включи|поставь|запусти) (?:.+ )?(?:музык|песн|радио|джаз|рок\b|блюз|сказк"
                     r"|колыбельн|книг|подкаст|шум|звук|камин|костер|море|дождь|лес\b|гроз|прибой"
                     r"|(?:что|чего) нибудь"
                     r"|океан|птиц|ручей)")
_SO_LONG = re.compile(
    r"(?:(?:а|и|ну|но|нет|ой|лучше|только|давай|пусть|играй) )*(?P<it>(?:на|до) .+)")
_EVERYWHERE = re.compile(rf"(?:(?:а|и|ну|давай|включи|поставь|его|ее|это|пусть играет) )*"
                         rf"(?P<it>везде|{_ANYWHERE})(?: тоже)?")
_ABOUT_WHOM = re.compile(r"(?:(?:а|и|ну|нет|лучше|давай|включи|хочу) )*(?P<it>про .+)")
_NOISE = re.compile(r"(?:(?:а|ну|нет|ой|лучше|теперь|давай|включи) )*(?:(?:шум|звуки?) )?"
                    r"(?P<it>моря|леса|дождя|ветра|ручья|костра|грозы|прибоя|океана|реки|птиц"
                    r"|вентилятора)")
_TELLS = re.compile(r"(?:расскажи|загадай|прочитай) (?:\w+ )?"
                    r"(?:анекдот|шутк|загадк|стих|факт|скороговорк|сказк)")
_LIKES = r"(?:(?:а|ну|нет|да|ой|лучше|давай|включи|поставь|расскажи|сделай|хочу|можно|эт\w+) )*"
_OTHER_ONE = re.compile(
    rf"{_LIKES}(?:не (?:смешно|интересно|нравится|эт\w+)(?: |$))?{_LIKES}"
    r"(?:друг(?:ую|ое|ой)|еще (?:один|одну|одно))?")
_OTHERS = {"сказк": "включи другую сказку", "подкаст": "включи другой подкаст",
           "книг": "включи другую книгу"}
_MOOD = re.compile(rf"{_LIKES}(?:(?:что|чего) (?:нибудь|то) |музыку |немного |чуть )*"
                   r"(?P<how>по(?:весел|спокойн|груст|бодр|быстр|медленн|ритмичн|энергичн|нежн)\w*"
                   r"(?:ее|ей))(?: музыку)?")
_LAMP = r"(?:(?:ламп|люстр|гирлянд|подсветк)\w+|ночник|торшер|светильник|бра)"
_LIGHT = re.compile(rf"\b(?:свет|яркост|{_LAMP}\b)")
# What this station keeps for later, and how it is told that the last of that shall be otherwise.
_KEPT = [(re.compile(way), change, last) for way, change, last in (
    (r"(?:засеки|отсчитай|(?:.* )?таймер)\b", "измени", "последний таймер"),
    (r"(?:.* )?(?:разбуди|будильник)\b", "перенеси", "последний будильник"),
    (r"(?:.* )?(?:напомни|напоминай|напоминание)\b", "перенеси", "последнее напоминание"))]
_ASKED = re.compile(r"(?:как|скольк|когда|есть|что|покаж|отмен|удал|убер)")  # Nothing was set then.
# What another timer is for, before or behind how long it is.
_NO_LENGTH = rf"(?!(?:{moments.COUNT}|полтор|час|полчаса|минут|секунд))"
_FOR = rf"(?:на|для|под) {_NO_LENGTH}\w+(?: (?!на |в ){_NO_LENGTH}\w+)?"
_FOR_THAT = re.compile(rf"а (?P<it>{_FOR} .+)")
_LONG = re.compile(rf"(?:(?P<one>{_FOR}) )?(?P<long>.+?)(?: (?P<two>{_FOR}))?")
_DROP = "отмени последнюю отложенную команду"
_LIST = re.compile(r"\b(?:спис\w+ |из )(?P<a>покупок|дел)\b|\bв (?P<b>покупки|дела)\b"
                   r"|^какие .*\b(?P<c>дела|покупки)$")
_PUTS = r"(?:добавь|запиши|внеси|занеси|допиши)"
# What is asked and told of a list: «что там ещё», «хлеб там есть», «хлеб купила», «всё купили».
_WHAT_ELSE = re.compile(r"(?:(?:а|и|ну) )*(?:что|чего|сколько) (?:(?:там|еще|теперь|уже|всего|в нем"
                        r"|у нас|у меня|осталось|есть|получилось) ?)+")
_IS_THERE = re.compile(r"(?:(?:а|и) )*(?:(?:есть|записан\w*)(?: (?:ли|там|уже|в нем))* (?P<one>.+?)"
                       r"|(?P<two>.+?)(?: (?:там|уже|в нем))* (?:есть|записан\w*))(?: там)?")
# «А молоко у нас есть» is a question that nobody here can answer.
_NOT_NEEDED = re.compile(
    r"(?!(?:а|и) .*\bесть\b)(?:(?:а|и|но|ну|ой|нет|хотя|кстати) )*(?P<it>.+?) (?:(?:уже|пока) )*"
    r"(?:не (?:надо|нужно|нужен|нужна|нужны|покупай|бери)|(?:у нас|дома) есть|есть (?:у нас|дома))"
    r"(?: (?:уже|пока|больше|покупать))*")
_DID = {"покупок": r"(?:купил[аи]?|взял[аи]?|куплен[аоы]?)",
        "дел": r"(?:сделал[аи]?|сделан[аоы]?|готов[аоы]?)"}
_DONE = {name: re.compile(rf"(?:(?:а|и|я|мы|уже|ну) )*(?:{did}(?: уже)? (?P<one>.+?)"
                          rf"|(?P<two>.+?) (?:(?:я|мы|уже) )*{did})(?: уже)?")
         for name, did in _DID.items()}
_EMPTY = {name: re.compile(
    r"(?:удали|убери|сотри|вычеркни)(?: оттуда)? все(?: оттуда)?"
    rf"|(?:(?:я|мы|уже) )*(?:все (?:(?:я|мы|уже) )*{did}|{did}(?: уже)? все)")
          for name, did in _DID.items()}
# These are kept elsewhere, or are to be done and not to be written down: «убери квартиру».
_NO_THING = re.compile(rf"{_LIST.pattern}|\b(?:таймер|будильник|напоминани|спис|календар|встреч"
                       r"|событи|мероприяти|пункт|примечани|замет|звук|свет|ламп|квартир|комнат)")
# «На двадцать два», «на обогрев», «посильнее», after the air conditioner.
_AIR = re.compile(r"(?:включи|запусти|сделай|поставь) (?P<it>(?:\w+ )*?кондиционер(?!\w).*)")
_AIR_WAY = re.compile(
    r"(?:(?:а|и|ну|да|нет|лучше|давай|сделай|поставь|только|чуть|немного|пусть) )*"
    r"(?P<it>на (?:режим )?(?:обогрев|нагрев|охлаждение|осушение|тепло|холод|вентиляцию)"
    r"|(?:по)?(?:теплее|холоднее|прохладнее|сильнее|слабее|мощнее))")
# «Останови», «пусть едет на базу», after the vacuum has been sent out.
_CLEANS = re.compile(r"(?:включи|запусти|начни|продолжи|начинай) .*(?:пылесос|уборк)")
_CLEANS_WAY = re.compile(
    r"(?:(?:а|и|ну|все|нет|ладно|пусть|он) )*(?:(?P<halt>останови(?:сь|тся)?|приостанови|на паузу"
    r"|(?:стоп )?(?:подожди|погоди|постой|стой))"
    r"|(?:верни|отправь|едет|возвращается|вернется|возвращайся|поезжай|езжай)(?= .*(?:баз|домой"
    r"|заряд|мест))|(?=(?:на|к) (?:свою )?(?:баз|заряд)))(?: ?(?:его|ее|уборку|пылесос|обратно"
    r"|домой|на (?:свою )?(?:базу|зарядку|место)))*")
_CLEANS_ON = re.compile(
    r"(?:(?:а|и|ну|нет|теперь|все|ладно|пусть|можно|можешь) )*(?:продолж(?:ай|и|ает|ить)|поехали"
    r"|убирай(?:ся)?)(?: (?:дальше|уборку|убирать|его|снова))*")
# «Ещё», «что ещё», «дальше», after the first headlines.
_HEADLINES = re.compile(
    r"(?P<of>новости(?: .+?)??)(?P<brief> (?:коротко|кратко))?(?: с (?P<at>\d+))?")
_MORE_NEWS = re.compile(
    r"(?:(?:а|и|ну|давай|расскажи|читай|прочитай|скажи|есть|мне) )*(?:(?:что|какие) )?(?:еще|дальше"
    r"|следующ\w+|другие|остальные)(?: (?:какие|новости|что|есть|там|расскажи|нибудь|давай|нового"
    r"|интересного|пишут|случилось|происходит))*")
# «Не смешно», «про зиму», after a joke, a poem or a riddle.
_NOT_FUNNY = re.compile(
    r"(?:(?:а|ну|нет|фу|это|эта|этот|совсем|вообще|что то) )*(?:не (?:смешно|смешн\w+|интересно)"
    r"|(?:я )?(?:это|этот|эту|его|ее) (?:уже )?(?:знаю|слышал[аи]?)|(?:уже )?(?:было|была|был)"
    r"|старый|старая|бородатый)")
# «К динару», «а в рублях», after «курс доллара».
_INTO = re.compile(rf"(?:(?:а|и|ну|сколько|это) )*(?P<it>[кв] {wordings._CASH})")
# «Сто долларов», after «курс доллара».
_PAID = re.compile(rf"(?:(?:а|и|ну|если) )*(?P<it>{wordings._AMOUNT})(?: (?:это|сколько|будет))*")
# «А двести», «а пятьсот евро», «а евро», after «сто долларов это сколько».
_PRICED = re.compile(rf"(?P<ask>сколько (?:будет|сто[ия]т) )(?P<sum>{wordings._FIGURES})"
                     rf"(?P<cash>{wordings._CASH})(?P<into> в {wordings._CASH})?")
_REPRICED = re.compile(rf"(?:(?:а|и|ну|нет|если|сколько|будет|это) )*(?P<sum>{wordings._FIGURES})?"
                       rf"(?P<cash>{wordings._CASH})?")
# «А влажность», after «какая температура в спальне».
_INSIDE = re.compile(r"(?:какая (?:температура|влажность)|сколько градусов)(?P<there>(?: .+)?)")
_INSIDE_TOO = re.compile(rf"{_AND}(?:какая )?(?:там )?(?P<it>температура|влажность)(?: там)?"
                         r"(?: какая)?")
# One word in the place of another: «курс евро», «а доллара».
_SWAPS = [(re.compile(rf"(?P<ask>{ask}){gone}(?P<rest>{rest})"),
           re.compile(rf"{_AND}(?:нет )?(?:сделай )?(?P<it>{it})(?: свет| цвет)?{_ALSO}"))
          for ask, gone, rest, it in (
    ("курс ", "(?:(?! [кв] ).)+", "(?: [кв] .+)?", wordings._CASH),
    ("новости ?", ".*", "", rf"(?:что )?(?:(?:про|обо?|во?) )?(?:{'|'.join(wordings._TOPICS)})\w*"),
    ("включи ", wordings._COLOUR, " свет.*", wordings._COLOUR),
    ("(?:сколько|как далеко|какое расстояние) .*", "до .+", "", "до .+"),
    ("сколько (?:будет|стоит) .+ ", f"в {wordings._CASH}", "", f"в {wordings._CASH}"),
    (r"сколько (?!времени|будет)\w+ ", "во? .+", "", r"во? (?!скольк|как|котор|ч[те])\w+"),
    ("(?:во сколько|когда) (?:(?:сегодня|завтра|будет) )*", r"(?:закат|заход|восход|рассвет)\w*",
     ".*", "(?:закат|заход|восход|рассвет)"),
    (r"(?!напомни)\w+ (?:\w+ )*?", "(?:про|обо?) .+", "", r"(?:про|обо?) .+"),
    (r"(?:прочитай|почитай|расскажи|включи) (?:\w+ )?(?:стих\w*|стихотворени\w+|басн\w+|сказк\w+"
     r"|рассказ\w*) ", r"(?!про |обо? ).+", "", r"(?<=\bа )(?!про |обо? |еще ?)\w+(?: \w+)?"))]
_HEATED = re.compile(r"(?=.*\b(?:стола?|сопл[ао])\b).*(?:температур|гре|остыл|горяч)")
_OPPOSITE = {"ярче": "тусклее", "тусклее": "ярче", "темнее": "ярче", "теплее": "холоднее",
             "холоднее": "теплее", "громче": "тише", "тише": "громче"}
_STEP = re.compile(rf"(?:сделай свет (?P<way>{'|'.join(_OPPOSITE)})|приглуши свет"
                   rf"|(?P<by>громче|тише))(?P<rest>(?: на .+?)?(?: {_ANYWHERE}| везде)?)")
_THINGS = re.compile(r"\b(?:свет|ламп|люстр|ночник|гирлянд|подсветк|кондиционер|обогреват|осушит"
                     r"|увлажн|вентил|пылесос|уборк|принтер|компьютер|штор|телевизор)")
_NUMBER = re.compile(
    r"(?:(?:а|и|ну|нет|ой|лучше|теперь|тогда|давай|сделай|поставь|точнее|пусть|будет) )*"
    rf"(?P<on>(?:на|от|через) )?(?P<it>{moments.COUNT})(?: (?:процент|градус)\w*)?")
_WAITS = re.compile(rf"\b(?:через|во?|к) (?:{moments.COUNT}|час|полчаса)\b")  # That is a time.
_SUM = [(re.compile(rf"(?:(?:а|и|ну|теперь|потом|еще) )*(?:{way})(?: (?:это|все|еще|на|к этому"
                    r"|от этого))* (?P<it>.+)"), sign) for way, sign in (
    ("плюс|прибавь|прибавить|добавь", "плюс"), ("минус|отними|отнять|вычти", "минус"),
    ("умножь|умножить|помножь", "умножить на"),
    ("раздели|разделить|подели|поделить", "разделить на"))]


# «А когда он умер», «а какое там население»: whom or which place that means.
_HE = re.compile(r"(?<!и )\b(?:(?P<at>у|об?|обо|про|на|из) )?(?:он|она|оно|они|н?его|н?ее|н?их"
                 r"|н?ему|н?ей|н?им|нем|(?P<there>там|туда))\b")
_ASKS = re.compile(r"(?:(?:в|от|на|из|за|с|по) )?(?:кто|ко[гм]\w*|что|че[гм]\w*|чем|как\w*|когда"
                   r"|где|куда|откуда|сколько|почему|зачем|чей|чья)\b|расскажи\b")
_DETAILS = re.compile(r"(?:(?:расскажи|еще|мне|по|а) )*(?:(?:по)?подробн\w+|расскажи еще"
                      r"|еще расскажи)(?: (?:расскажи|пожалуйста|про это|об этом))*")
# What the home is asked for with one word, and what is said to somebody else.
_THEIRS = re.compile(rf"(?:{encyclopedia.OWN.pattern})(?!\w)|(?:музык|радио|песн|врем|дат[аы]|свет"
                     r"|громк|курс|анекдот|сказк|загадк|стих|игр|температур|влажност|ветер|дожд"
                     r"|снег|дела|спис|ламп)\w*|(?:если|теперь|еще|ладно|хорошо|понятно|ясно|да"
                     r"|нет|по\w+(?:ее|ей|же|ше)|ближе|дальше|раньше|позже)\b")
# «Что там нового в мире» is nobody's place either.
_THERE = re.compile(r"(?:что|как) там (?:нового|слышно|происходит|случилось|у|с|по|в|на)\b")
_PEOPLE = {"автор", "композитор", "исполнитель", "режиссёр", "основатель", "владелец", "тренер",
           "король", "муж", "жена", "отец", "мать"} | set(today.OFFICES)
_PLACES = {"столица", "родина", "страна"}
# Without her name: what goes on begins like that. «Не надо» people say to each other all day.
_LEADS = re.compile(r"(?:а|и|нет|ой|еще|лучше|только|теперь|тогда|плюс|минус|прибавь|отними|умножь"
                    r"|раздели|(?:вы|от)?ключи(?: (?:его|ее|их))? (?:через|во?)) .+|еще|отмен[аи]"
                    r"|(?:чуть |немного )?(?:по)?(?:ярче|темнее|тусклее|теплее|холоднее)"
                    r"|на (?:минимум|максимум|половину)|выключи|останови"
                    r"|что (?:там )?еще (?:нового|в новостях|в списке)|что там еще"
                    r"|на (?:\w+ ){1,3}(?:раньше|позже)|(?:на )?(?:пораньше|попозже)"
                    r"|(?:удали|отмени|вычеркни) (?:перв|втор|трет|последн)\w+"
                    r"|(?:перв|втор|трет|последн)\w+ (?:удали|отмени|вычеркни)")
# And so begins a whole request that people seldom have for each other.
_LEAD = re.compile(
    r"^(?:(?:а|и|ну|так|ладно|хорошо|окей|отлично|спасибо|теперь|тогда|еще|лучше|вега) )+")
_BEGINS = re.compile(
    r"(?:включи|выключи|поставь|запусти|останови|продолжи|приглуши|погаси|зажги|сделай|убавь|прибавь"
    r"|добавь|запиши|вычеркни|удали|очисти|отмени|перенеси|отложи|продли|напомни|напоминай|разбуди"
    r"|засеки|перемотай|следующ\w+ (?:песн|трек|станци)\w*|расскажи|прочитай|почитай|загадай"
    r"|сыграем|подбрось|брось|кинь|назови|выбери|переведи|курс|погода|новости|громкость|яркость"
    r"|температура|влажность|как(?:ая|ой|ие|ое|ую|ого)|который|сколько|когда|во сколько|до скольки"
    r"|будет|нуж(?:ен|ны|на) ли|как одеться|какие|что (?:такое|у меня|в списке|сейчас играет"
    r"|играет|идет|включено)|кто (?:так(?:ой|ая|ие)|написал|снял|поет|изобрел|открыл|президент)"
    r"|где (?:находится|ближайш\w+|родился|родилась)|столица|население)\b")
_USUAL = [f"а {each}" for each in (
    "доллара евро рубля динара юаня фунта франка йены лиры франции италии испании германии англии"
    " великобритании америки россии китая японии индии бразилии канады австралии мексики египта"
    " турции греции сербии черногории хорватии болгарии румынии венгрии австрии швейцарии польши"
    " чехии украины белоруссии казахстана грузии армении норвегии швеции финляндии дании"
    " португалии голландии бельгии кореи израиля завтра послезавтра утром днем вечером ночью"
    " ветер дождь снег влажность").split()] + [
    "а в зале", "а в спальне", "а в кабинете", "а на улице", "а на выходных", "а в москве"]
# «Анна златеборе», «авнише», «а вине»: after the weather or the time of some place.
_TOWNS = [f"а в {each}" for each in (
    "питере петербурге сочи казани екатеринбурге новосибирске краснодаре ростове самаре уфе"
    " калининграде минске киеве одессе тбилиси батуми ереване баку астане ташкенте белграде нише"
    " суботице крагуевце будве которе баре тивате подгорице риме вене праге берлине мюнхене"
    " париже лондоне мадриде барселоне милане венеции афинах салониках стамбуле анталье"
    " будапеште бухаресте софии варне варшаве риге хельсинки стокгольме осло амстердаме брюсселе"
    " женеве цюрихе лиссабоне дубае токио пекине бангкоке").split()] + [
    "а в новом саде", "а в нови саде", "а на златиборе", "а на копаонике", "а на таре"]
_OF_TOWN = re.compile(rf"(?=.*(?:погод|градус|температур|который час|времени)).*{_CITY}")
_WHOLE = {"кто он": "кто такой", "кто она": "кто такая", "где он": "где находится",
          "где она": "где находится", "где оно": "где находится"}
# «Нет, я сказала в спальне», «я имела в виду джаз», «то есть в половине седьмого».
_I_SAID = re.compile(r"^(?:(?:да|ой|нет|ну|не то) )*(?:то есть|в смысле|(?:я )?(?:же )?(?:говорю"
                     r"|говорил[аи]?|сказал[аи]?|просил[аи]?|хотел[аи]?(?: сказать)?"
                     r"|имел[аи]? в виду)) "
                     r"(?!что|чтоб|бы\b|\w+ть(?:ся)?\b)(?=\w)")
# «Первое удали», «хлеб вычеркни».
_VERB_LAST = re.compile(r"^(?P<lead>(?:(?:а|и|ну|нет) )*+)(?!удали|отмени|убери|вычеркни|сотри)"
                        r"(?P<it>.+) (?P<verb>удали|отмени|убери|вычеркни|сотри)$")
# «А ещё через сорок выключить духовку» are minutes if the last one was so.
_SOON = re.compile(rf"через (?P<many>(?:{moments.COUNT})(?: (?:{moments.COUNT}))?)(?P<rest> "
                   rf"(?!(?:{moments.COUNT}|час|минут|секунд|дн|ден|недел|месяц|полчаса|пол)).+)")
# «Через час напомни развесить бельё» is «напомни через час …».
_WHEN_FIRST = re.compile(r"(?P<when>.+?) (?P<order>(?:напомни|напоминай|разбуди)"
                         r"(?: (?:мне|нам|меня|нас))?)(?P<what>(?: .+)?)")
# «Нет, понедельник»: the recognizer has lost a word.
_ON_DAY = re.compile(
    r"^((?:(?:а|и|ну|нет|ой|лучше|давай|тогда) )*)(понедельник|вторник|среда|среду|четверг|пятница"
    r"|пятницу|суббота|субботу|воскресенье)(?=$| (?:в|к|утром|днем|вечером)\b)")


@lru_cache(4)  # While somebody speaks this is asked again and again.
def known(before: str, said: str, told: str = "", book: Path | None = None,
          now: datetime | None = None) -> str:
    """What this means after that phrase, to which she has answered so; "" if it is one of its
    own. The book is the encyclopedia."""
    before, said = (wishes._corrected(" ".join(wishes._words(each)), wishes._MISHEARD)
                    for each in (before, said))
    if not said:
        return ""  # «?» is all that the recognizer has written.
    said = _VERB_LAST.sub(r"\g<lead>\g<verb> \g<it>", _I_SAID.sub("нет ", said))
    said = _ON_DAY.sub(lambda day: f"{day[1]}{'во' if day[2][0:2] == 'вт' else 'в'} "
                       f"{re.sub('а$', 'у', day[2])}", said)
    for span in re.findall(r"\b(?:неделе|выходных)\b", before):  # «А на следующей».
        said = re.sub(rf"\b((?:на|в) (?:эт|следующ)(?:{'их' if span[0] == 'в' else 'ей|ой'}))$",
                      rf"\1 {span}", said)
    if re.match("а (?:в|на) ", said) and _BY_CITY.search(before):  # «А в вине», «а в субботице».
        said = _BY_SOUND.get(_town(_sounds(said)), said)
    now = now or datetime.now()
    if late := _WHEN_FIRST.fullmatch(before):
        other, at, _ = moments.understood(late["when"], now)
        if at and not other:
            before = f"{late['order']} {late['when']}{late['what']}"
    if _CHANGED.match(before) and (stands := _STANDS.fullmatch(told)):
        before = " ".join(wishes._words(  # What was changed last is known by what she has said.
            f"напомни {stands['when']} {stands['what']}" if stands["what"] else
            f"разбуди меня {stands['at']}"))
    if means := _by_herself(before, said, told, now):
        return means
    if (feast := _NEXT_FEAST.match(told)) and _HOW_SOON.fullmatch(said):
        return f"когда {feast[1].casefold()}"
    two = later.parts(before, now)
    if two and two[0].startswith("отмени последн"):  # What was wrong before that is forgotten.
        return known(two[1], said, told, book, now)
    if two and later.AND.search(before) and not (
            places.asked(before)):  # «Где аптека и когда она закроется» is one question.
        if _UNDO.fullmatch(said):
            undone = [known(each, said, now=now) for each in two]
            return " и ".join(undone) if all(undone) else ""
        if later.WAKES.match(two[0]):
            return ""  # «Разбуди меня в семь и включи свет», «нет, в восемь»: that is both.
        if asked := later.questions(before):  # «Погода и новости», «а завтра?».
            return next(filter(None, (
                known(wishes.plain(each), said, told, book, now) for each in reversed(asked))), "")
        before = known(*two, book=book, now=now) or two[1]  # «Кто такой Пушкин и когда он умер».
    for rule in (_calmed, _kept, agenda.another, past.another, _played, _another, _listed, _delayed,
                 _undone, _stepped, _reckoned, _swapped, _placed, _other):
        if means := rule(before, said, now):
            return means
    with contextlib.suppress(sqlite3.Error):
        if book and (means := _about(book, before, said, told, now)):
            return means
    return next(filter(None, (
        known(before, other, told, book, now) for other in _slips(said, before))), "")


def beside(before: str, said: str, told: str = "", book: Path | None = None,
           now: datetime | None = None) -> str:
    """«Нет, в десять, завтра же воскресенье»: what that means after the last phrase without what
    is only told behind it, "" if that may be more than a remark."""
    words = wishes._words(said)
    for size in range(2, len(words)):  # «Завтра же выходной, отмени».
        means = known(before, " ".join(words[size:]), told, book, now)
        if means and remarks.only(
                re.sub(r"^(?:(?:а|ой|ну|нет|да) )+", "", " ".join(words[:size])), means):
            return means
    if re.match(rf"(?:во?|ко?|у|с|до|после|{_DAY})\b", " ".join(words)):
        return ""  # «В десять у меня встреча» tells something of its own.
    for size in range(len(words) - 1, 0, -1):
        means = known(before, " ".join(words[:size]), told, book, now)
        if means and remarks.only(" ".join(words[size:]), means):
            return means
    return ""


def _sounds(said: str) -> str:
    return radio.key(said).replace(" ", "").replace("e", "i")


def _town(sounds: str) -> str:
    """Without the end, where the recognizer writes any vowel."""
    return re.sub("[aiou]$", "", re.sub(r"(.)\1+", r"\1", sounds))


_BY_SOUND = {_town(_sounds(each)): each for each in _TOWNS}


def _slips(said: str, before: str) -> Iterator[str]:
    """What was «а Китая» or «а доллара» if the recognizer writes «о Китае» or «adolara»."""
    if re.match("[аоиaoi]", said) and len(said.split()) < 4:
        heard = _sounds(re.sub("^[оo]", "а", said))
        ways = [(_sounds(each), heard, each) for each in _USUAL]
        if _OF_TOWN.match(before) or said != "а время" and wishes._WEATHER.search(before):
            ways += [(town, _town(heard), each) for town, each in _BY_SOUND.items()]
        sure, near, means = max((SequenceMatcher(None, each, mine).ratio(), each, means)
                                for each, mine, means in ways)
        if means != said and sure > (0.85 if len(near) > 5 else 0.9):
            yield means
    if re.fullmatch(r"о (?:(?:в|на) )?\w+", said):
        yield f"а{said[1:]}"


def alone(before: str, said: str, told: str = "", book: Path | None = None) -> str:
    """The same for what is said soon after her answer without her name: "" also if somebody else
    may be meant. Whoever carries it out must know all of it."""
    words = wishes._corrected(" ".join(wishes._words(said)), wishes._MISHEARD)
    words = words if _LEADS.fullmatch(words) else next(_slips(words, before), "")
    if not _LEADS.fullmatch(words) or len(words.split()) > 6 or _AT_WHAT.fullmatch(words):
        return ""
    means = known(before, words, told, book)
    if means.startswith(("отмени последнее", "удали")) and re.search(" и (?:напом|добавь)", means):
        return ""  # «Нет, папе», «нет, кефир».
    if means.startswith("очисти список") and not words.startswith("очисти"):
        return ""  # «Всё купили».
    for each in later.parts(means) or [means]:
        if each.partition(" ")[0] in later.DO and not (
                _THINGS.search(each) or music.asked(each)[0]):
            return ""  # «И пошли домой» after «включи свет».
    if (add := re.match(r"добавь (.+) в (?:список|дела)", means)) and len(re.sub(
            rf"\b(?:{moments.COUNT}|и)\b", "", add[1]).split()) > 2:
        return ""  # «И он тогда ушёл».
    if (more := _MORE.fullmatch(words)) and means.startswith("напом") and means.endswith(
            f" {more['it']}") and not _TO_DO.fullmatch(
                moments.understood(more["it"], datetime.now())[0]):
        return ""  # «И мама» after «напомни купить хлеб».
    last, asks = encyclopedia.asked(" ".join(wishes._words(before))), encyclopedia.asked(means)
    # «А мама»: of everybody there is an article.
    return "" if last and asks and not asks[1] and asks[2] != last[2] else means


def whole(said: str, before: str = "") -> str:
    """A request that is complete in itself, said then, as the home knows it; "" if it may well be
    meant for somebody else."""
    words = " ".join(wishes._words(said))
    means = wishes.plain(_LEAD.sub("", words))  # «А ветер».
    # «Что такое счастье» is one for her only after another question of that kind.
    return "" if " " not in words or not _BEGINS.match(means) or (
        encyclopedia.asked(means) and not encyclopedia.asked(before)) else means


# Whoever does no more than repeat what she asks about answers her: «напомни завтра утром».
_ALIKE = ("напом", "(?:раз)?буди|постав|завед", "отмен|удал|убер|убра|сотр|забуд",
          "перенес|передвин|сдвин", "запомн|запиш|добав", "перед|скаж")


def no_reply(before: str, said: str) -> bool:
    """Whether that is no answer to a question of hers about the request `before`, but another
    request: «Который час?» is none to «Когда напомнить?»."""
    words = " ".join(wishes._words(said))
    asked, does = (next((each for each in _ALIKE if re.match(each, one)), one[:5])
                   for one in (before, words))
    return bool(asked != does and not re.match(r"\w+(?:ть|ти|чь)(?:ся)?\b", words)
                and whole(said, "что такое счастье") and not known(before, said))


def repeats(before: str, said: str) -> str:
    """What a reply names that repeats the verb of the request she asks about: «первое» of «отмени
    первое». "" if it does not."""
    words = " ".join(wishes._words(said))
    verb = "|".join(each for each in _ALIKE if re.search(rf"\b(?:{each})", before))
    verb = rf"(?:{verb})\w*(?: (?:мне|нам|меня|нас|пожалуйста)(?!\w))*"
    left = re.sub(rf"^(?:(?:а|да|ну|ой|давай|тогда) )*{verb} | {verb}$", "", words)
    return left if left != words else ""


def _named(thing: str, most: int = 5) -> bool:
    """Whether that is only the name of something: no order, no question, no «и всё»."""
    return len(thing.split()) <= most and not (
        re.match(rf"(?!что ?(?:нибудь|то)\b){later.START.pattern}", thing)
        or later.NOTHING.match(thing) or re.search(r"\bбы\b|\w[еи]шь\b", thing) or re.match(
            r"(?:во?|на|со?|ко?|за|до|от|я|мы|ты|вы|он|она|они|это|так|тут|там|уже|хочу|надо|если"
            r"|потому|поэтому|все|раз)\b", thing) or re.search(
            rf" (?:(?:я|мы|эт[ауо]|он|она|они|ее|их)\b|{remarks.RELATIVES} \w)", thing))


def _length(said: str, before: str) -> int:
    """How long that is, 0 if it says something else. «На десять»: of what the last one was, but
    «на двадцать» are minutes, even after an hour."""
    if bare := re.fullmatch(rf"(?:(?:на|через) )?({moments.COUNT})", said):
        unit = re.search(r"\b(?:час|секунд)", before)
        many = unit and unit[0] == "час" and int(moments.NUMBERS.get(bare[1], bare[1])) > 12
        said = f"{bare[1]} {unit[0] if unit and not many else 'минут'}"
    length, rest = moments.duration(said) or (0, "")
    return length if rest.strip() in {"", "на"} else 0


def _calmed(before: str, said: str, now: datetime) -> str:
    """Another end, another room or the end of «не беспокой меня до шести»."""
    more = _GOES_ON.fullmatch(said)
    if not _PEACE.search(before) or not more:
        return ""
    room, time = re.search(rf" (?:{_ANYWHERE})(?!\w)", before), more["it"]
    there = room[0] if room else ""
    if _UNDO.fullmatch(said):
        return f"выключи режим не беспокоить{there}"
    if re.fullmatch(_ANYWHERE, time):
        return f"{_without(_ANYWHERE, before)} {time}"
    if re.fullmatch("до (?:скольки|какого (?:часа|времени))", time):
        return f"{time} режим не беспокоить{there}"
    found = moments.until(time, now) or moments.duration(time)
    return (f"не беспокоить{' еще' * bool(re.search(r'^(?:и |а |ну )*еще', said))} {time}{there}"
            if found and not found[1] else "")


def _by_herself(before: str, said: str, told: str, now: datetime) -> str:
    """After what she is to do by herself from now on, and after what there is of that."""
    if scenes._LIST.fullmatch(before) or scenes._DOES.fullmatch(before):
        drop = re.fullmatch(rf"{_AND}(?:удали|убери|отмени|сотри) (?:(?P<which>последн\w+|все|"
                            rf"(?:{scenes._WHICH})\w+)|(?P<about>(?:про|со?|на|во?|где) .+))", said)
        return "" if not drop else f"удали {drop['which']} сценарий" if drop["which"] else (
            f"удали сценарий {drop['about']}")
    if not re.match("Хорошо, (?!не )", told):
        return ""
    made = scenes.asked(re.sub("^замени новый сценарий на ", "", before), now)
    if not isinstance(made, list):
        made = []
    again = bool(made) or before.startswith("измени новый сценарий")
    if _UNDO.fullmatch(said):
        return "удали новый сценарий" if again or re.search(
            r" (?:пропущу|остальное сделаю)\.$", told) else ""
    begins, comes = made[0].when.split(" ") if len(made) == 1 and " " in made[0].when else ("", "")
    if made and (days := _rhythm(said, comes)):  # «А завтра не надо» is said of any of them.
        return "" if days.startswith("не ") else f"измени новый сценарий {days}"
    if again and (shift := _shift(said)):
        return f"измени новый сценарий {shift}"
    way, instead = _MOVES.fullmatch(said) or _RATHER.fullmatch(said), "замени новый сценарий на"
    if not way and made and (bare := _BARE.fullmatch(said)):  # «В восемь».
        rest, at, every = moments.understood(bare["it"], now)
        way = bare if (at or every) and not rest else None
    if way and again:
        when = re.sub(rf"^(?=(?:{moments.COUNT})\b)", "на ", way["it"])
        if when.startswith("через ") and "через" in before and (
                length := _length(when[6:], before)):
            when = f"через {moments.length(length)}"  # «Нет, через два» are hours if it was one.
        rest, at, every = moments.understood(re.sub("^на ", "в ", when), now)
        if (at or every) and not rest or scenes._SUN.fullmatch(when) or when in scenes._ONTO:
            return f"измени новый сценарий {when}"
        if isinstance(scenes.asked(when, now), list):
            return f"{instead} {when}"
    if not made:
        return ""
    if way and [len(each.acts) for each in made] == [1] and re.fullmatch(_ANYWHERE, way["it"]):
        return f"{instead} {_without(_ANYWHERE, before)} {way['it']}"
    if "T" in begins and moments.by_day(comes):  # «И в девять вечера»: «в семь» is in the morning.
        before = f"{later._timed(before, now)[0]} " + moments.spoken(
            datetime.fromisoformat(begins), comes.partition("<")[0], now).replace(",", "")
    both = scenes.asked(f"{before} {said}", now) if re.match("(?:и|а) ", said) else None
    if isinstance(both, list) and sum(len(each.acts) for each in both) > sum(
            len(each.acts) for each in made) and both[0].acts[:len(made[0].acts)] == made[0].acts:
        return f"{instead} {before} {said}"  # «И говори погоду», «и выключай в девять».
    return ""


def _shift(said: str) -> str:
    """«На час раньше», «отложи на час», «перенеси на полчаса»."""
    if not (way := _SHIFTS.fullmatch(said)):
        return ""
    later_by = _length(way["off"], "") if way["off"] else alarms._shift(way["by"] or "")
    return way["it"] or f"{way['off'] or way['by']} позже" * bool(later_by)


def _rhythm(said: str, every: str) -> str:
    """«По будням», if these are the days on which that is to come, «не завтра» for the only one
    on which it is not to, "" if this is about something else."""
    ours, end = moments.by_day(every), _ONLY.sub("", said)
    if ours and (ends := moments.ends(end)) and not ends[0]:
        return f"{moments.on_days(ours)} {end}"  # «Только неделю», «до воскресенья».
    if (way := _OFTEN.fullmatch(said)) is None:
        return ""
    lead = {*way["lead"].split()}
    off = way["but"] or way["off"]
    if ours and re.fullmatch("(?:на )?(?:сегодня|завтра|послезавтра)", off or ""):
        return f"не {off.split()[-1]}"
    named = moments.weekdays(off or way["on"] or "")
    if way["all"]:
        days = moments.by_day("day")
    elif not named:
        return ""
    elif off:  # «Кроме выходных» is said of what comes every day.
        whole = ours or way["but"] and moments.by_day("day") or ""
        days = "".join(day for day in whole if day not in named)
    elif ours and ("и" in lead or "тож" in way["too"]):
        days = "".join(sorted({*ours, *named}))
    elif "только" in lead and not ours and len(named) == 1:
        return str(way["on"])  # «Только в субботу» of what comes once.
    else:
        days = named if "только" in lead or way["on"].startswith("по ") and lead != {"а"} else ""
    return moments.on_days(days) if days else ""


def _of_these(before: str, said: str) -> str:
    """«Удали второе» after «какие у меня напоминания», or after several that were set."""
    kinds = [kind for kind, (way, _) in _THESE.items() if re.search(way, before)]
    if len(kinds) != 1 or not (way := _NTH.fullmatch(said)) or not (
            way["off"] or way["to"]) or not (
            way["nth"] or way["day"] and kinds != ["таймер"]
            or _ASKED.match(before) and "отмен" not in before and not way["day"]):
        return ""
    kind, verb = kinds[0], "отмени" if way["off"] else "перенеси"
    if way["all"]:
        named = ["все", _THESE[kind][1]]
    else:
        verb = "измени" if kind == "таймер" and not way["off"] else verb
        nth = way["day"] or way["nth"] and moments.ORDINALS[way["nth"]].split()[
            kind == "напоминание"]
        named = [nth, kind, way["of"]]
    return wordings._join(verb, *named, way["to"])


def _to_do(before: str, what: str, more: str) -> str:
    """«Купить хлеб», or «пить витамины» for «витамины» after «пить таблетки»."""
    tells = " что " in before  # «… что приедет Саша», «и что надо убраться».
    if tells and more.startswith("что "):
        return more
    if not more or later.START.match(more) or _NO_THING.search(more):
        return ""
    if _TO_DO.fullmatch(more):
        return more if _TO_DO.fullmatch(what) or tells else ""
    verb, _, thing = what.partition(" ")
    return f"{verb} {more}" if thing and reminders.VERB.fullmatch(verb) and _named(more, 3) else ""


def _ticks(before: str, said: str, last: str) -> str:
    """What is said of the timer that was set just now."""
    if _HOW_LONG.fullmatch(said):
        return "сколько осталось"
    if re.fullmatch(rf"{_AND}(?:отмени|удали|убери|сбрось|выключи) (?:оба|обе|все)", said):
        return "отмени все таймеры"
    if (off := re.fullmatch(rf"{_AND}(?:отмени|удали|убери|сбрось) (?:для |на |про )?(\w+)", said)
            ) and moments.those(off[1], {"": before.partition("таймер")[2]}):
        return f"отмени таймер на {off[1]}"
    length, rest = moments.duration(before) or (0, "")
    if length and _RESTART.fullmatch(said):
        return f"измени {last} на {moments.length(length)}"
    if length and (instead := _INSTEAD.match(said)) and (
            new := _length(said[instead.end():], before)):
        return f"измени {last} на {moments.length(new)}"
    if (longer := _LONGER.fullmatch(said)) and (by := _length(longer["it"], before)):
        more = longer["more"] or (longer["how"] or "")[:2] in {"бо", "до"}
        return (f"добавь к последнему таймеру {moments.length(by)}" if more else
                f"убавь {last} на {moments.length(by)}")
    return ""


def _kept(before: str, said: str, now: datetime) -> str:
    """After a timer, an alarm or a reminder that was set just now."""
    if these := _of_these(before, said):
        return these
    if _HOW_LONG.fullmatch(before):  # «Ещё минуту».
        return _ticks("таймер", said, "последний таймер")
    change, last = next((row[1:] for row in _KEPT if row[0].match(before)), ("", ""))
    if not last or _ASKED.match(before):
        return ""
    if _UNDO.fullmatch(said):
        return f"отмени {last}"
    kind = last.split()[1]
    if _AT_WHAT.fullmatch(said):
        return _TELLS_WHEN[kind]
    if re.fullmatch(rf"{_AND}(?:поставь |сделай |добавь )?еще (?:один|одно)(?: {kind})?", said):
        return _ONE_MORE[kind]  # She asks for when that is.
    if kind == "таймер" and (means := _ticks(before, said, last)):
        return means
    if anew := re.fullmatch(_ANEW.format(kind), said):
        if re.search("нет|ой|лучше|отмени", anew["no"]):
            said = f"нет {anew['it']}"
        elif anew["and"] or "еще" in anew["more"]:
            said = f"и еще {anew['it']}"
    what, first, often = moments.understood(
        _SET.sub("", before), now, alarm=kind == "будильник")
    if not often and "напоминай" in before.split() and (
            moments.ends(before) or not reminders.ONCE.search(before)):
        often = "day"
    if change == "перенеси":
        if days := _rhythm(said, often):
            return f"отмени {last} на {days[3:]}" if days.startswith("не ") else (
                f"{change} {last} {days}")
        if shift := _shift(said):
            return f"{change} {last} {shift}"
        if "будильник" in last and (plays := _PLAYED.fullmatch(said)):
            return f"поставь {plays['a'] or plays['b'] or plays['c']} на {last}"
    moves = _MOVES.fullmatch(said)
    rather = moves or _RATHER.fullmatch(said) or change == "перенеси" and _BARE.fullmatch(said)
    another = _FOR_THAT.fullmatch(said) if kind == "таймер" else _ITS_OWN.fullmatch(said)
    if not (way := rather or _MORE.fullmatch(said) or another):
        return ""
    if change == "измени":
        named = None if rather else _LONG.fullmatch(way["it"])
        if not (length := _length(named["long"] if named else way["it"], before)):
            return ""
        about = named and (named["one"] or named["two"])
        new = not rather or moments.duration(before) is None  # She has only asked for how long.
        return " ".join(filter(None, ("поставь таймер" if new else f"{change} {last}", about,
                                      "на", moments.length(length))))
    if way["it"].startswith("за ") and (early := _EARLY.search(before)):
        long, unit = re.sub(" до .+", "", way["it"][3:]), early["long"].split()[-1]  # «За два».
        if length := _length(long, unit) * (not re.match("д(?:ень|н)|недел", unit)):
            long = moments.length(length)
        elif long in moments.NUMBERS:
            long = moments._counted(int(moments.NUMBERS[long]), "неделю недели недель" if (
                unit[0] == "н") else "день дня дней", unit[0] == "н")
        again = f"{before[:early.start()]}за {long}{before[early.end():]}"
        soon = moments.ahead(again, now)
        due = soon.due if soon else moments.understood(_SET.sub("", again), now)[1]
        if not due or not _EARLY.fullmatch(f"за {long}"):
            return ""
        if not rather or due <= now:
            return again
        return (f"отмени {last} и {again}" if soon and soon.what.startswith(long) else
                f"{change} {last} на {moments.spoken(due, '', now).replace(',', '')}")
    when = re.sub(r" (?:тоже|также)\b", "", way["it"]).removeprefix("" if often else "только ")
    when = re.sub(rf"^(?=(?:{moments.COUNT})\b)", "в ", when)  # «Нет, в восемь» is heard so.
    if when.startswith("через ") and (length := _length(when[6:], before)):
        when = f"через {moments.length(length)}"  # «Нет, через два» are hours if it was one.
    elif (too := _SOON.fullmatch(when)) and (length := _length(too["many"], before)):
        when = f"через {moments.length(length)}{too['rest']}"
    own, ours = _ITS_OWN.fullmatch(said), moments.by_day(often)
    if own:  # «А на среду на восемь».
        when = re.sub(rf"^на (?=(?:{'|'.join(moments.DAYS)})\b)", "в ", when)
    when = moments.around(moments.onto(when), now) if rather else (
        moments.each(when) if own and ours else when)
    more, at, every = moments.understood(when, now)
    first_at = moments.spoken(first, often, now).replace(",", "") if first else ""
    if own and first and said.endswith((" тоже", " также")) and (
            moments.understood(when, now, alarm=True)[1] is None):  # «А завтра тоже».
        when = f"{when} в {first_at.rpartition(' в ')[2]}"
        more, at, every = moments.understood(when, now)
    if other := not rather and first and "напомин" in last and _to_do(
            before, what, more):
        # «И купить хлеб» is for the same time, «а послезавтра папе» for the same hour.
        what, when = other, later._timed(when, now)[1] if at else first_at
        if moments.understood(when, now, alarm=True)[1] is None:
            when = f"{when} в {first_at.rpartition(' в ')[2]}"
        more, at, every = moments.understood(when, now)
    if rather and first and not at and "напомин" in last and _RATHER.fullmatch(said) and (
            not _NO_OTHER.match(more)) and (other := _to_do(before, what, more)):  # «Нет, папе».
        again = "напоминай" if "напоминай" in before.split() else "напомни"
        return f"отмени {last} и {again} {first_at} {other}"
    if at is None or more:
        return ""
    if rather and first and at.date() == first.date() and (
            moments.understood(when, now, alarm=True)[1] is None) and not (
                "напомин" in last and _OF_DAY.search(when)):
        return before  # «Только завтра»: it is so already.
    if rather:
        return f"{change} {last} {when}" if first else f"{before} {when}"
    if own and not moments.understood(when, now, alarm=True)[1]:
        return ""  # «А в субботу»: at which hour?
    left = "".join(day for day in ours if day not in (moments.by_day(every) or str(at.weekday())))
    instead = own and left != ours and not other  # Not at the hour of the other days.
    if instead and not (every and left):
        return f"{change} {last} {when}"
    if first and not (every or alarms.DAY.search(when) or re.search(
            r"\b(?:сегодня|через)\b", when)) and often[-1:] not in {"m", "d", "M"} and (
                often or alarms.DAY.search(before)):  # «И в восемь» is as often, or on that day.
        when = f"{first_at.rpartition(' в ')[0]} {when}"
    lead = f"{change} {last} {moments.on_days(left)} и " if instead else ""
    if "напомин" in last:
        return f"{lead}{'напоминай' if 'напоминай' in before.split() else 'напомни'} {when} {what}"
    what = f" {what}" if what.startswith("под ") else ""  # «Под радио джаз».
    return (f"{lead}{'разбуди меня' if before.startswith('разбуди') else 'поставь будильник'} "
            f"{when}{what}")


def _listed(before: str, said: str, _now: datetime) -> str:
    """After something about a list: «и хлеб», «добавь туда сыр», «очисти его»."""
    if not (which := _LIST.search(before)):
        return ""
    name = "дел" if (which["a"] or which["b"] or which["c"]).startswith("дел") else "покупок"
    if re.fullmatch(rf"{_AND}очисти(?: (?:его|все|(?:весь )?список))?", said):
        return f"очисти список {name}"
    if _EMPTY[name].fullmatch(said):
        return f"очисти список {name}"
    if _WHAT_ELSE.fullmatch(said):
        return "какие у меня дела" if name == "дел" else "что в списке покупок"
    if _NO_THING.search(said) and not re.fullmatch(rf"и (?:\w+ )?{_LAMP}", said):
        return ""  # But a bulb can be bought.
    if (asks := _IS_THERE.fullmatch(said)) and (thing := asks["one"] or asks["two"]) and (
            re.fullmatch(wordings._GOODS, thing)
            or re.search(r"\b(?:там|в нем|записан\w*)\b", said) and _named(thing, 3)):
        return f"есть ли {thing} в списке {name}"
    if (done := _DONE[name].fullmatch(said)) and _named(thing := done["one"] or done["two"], 4):
        return f"вычеркни {thing} из списка {name}"
    if (gone := _NOT_NEEDED.fullmatch(said)) and _named(gone["it"], 3):
        return f"удали {gone['it']} из списка {name}"
    if put := re.match(rf"{_PUTS} ", before):
        thing = re.sub("^в | в$", "", " ".join(_LIST.sub("", before[put.end():]).split()))
        if _UNDO.fullmatch(said):
            return f"удали {thing} из списка {name}"
        if (new := _RATHER.fullmatch(said)) and _named(new["it"], 3) and (
                not _NO_OTHER.match(new["it"])):  # «Нет, кефир».
            return f"удали {thing} из списка {name} и добавь {new['it']} в список {name}"
    if gone := re.fullmatch(rf"{_AND}(?:удали|убери|вычеркни|сотри)(?: оттуда| еще)* (.+)", said):
        thing = _thing(gone[1])
        return f"удали {thing} из списка {name}" if _named(thing) else ""
    shown = before in {"что в списке покупок", "какие у меня дела"}
    more = re.fullmatch(rf"{_AND}{_PUTS}(?: (?:туда|еще|и|также))* (?P<it>.+)", said) or (
        (put or shown) and (_MORE.fullmatch(said)
                            or re.fullmatch("(?P<it>.+) (?:тоже|также)", said)))
    if not more or not _named(thing := _thing(more["it"])) or (
            station_commands.understood(said) or moments.duration(thing)
            or wordings.known(thing) != thing  # «Ещё анекдот».
            or shown and thing.startswith("что ")):
        return ""
    return f"добавь {thing} в список {name}"


def _thing(said: str) -> str:
    """«Кофе допиши он кончается» is «кофе»."""
    bought = remarks.without(f"купи {said}") or f"купи {said}"
    return re.sub(rf" {_PUTS}$", "", bought.removeprefix("купи "))


def _delayed(before: str, said: str, now: datetime) -> str:
    """After what is to be switched later, or only for a while, which is also a thing for later."""
    two = later.parts(before, now)
    then, at, _ = later.Later.asked(two[1] if two else before, now)
    if at is None:
        return _timed(before, said, now)
    what, when = two[0] if two else then, before.split()
    for word in what.split():
        when.remove(word)
    back, new = _BACK.fullmatch(said), _RATHER.fullmatch(said)
    length = _length(new["it"], before) if new else 0
    if two and not _THINGS.search(then):  # Music ends by itself, that is no thing for later.
        return f"выключи музыку через {moments.length(length)}" if length else _undone(
            what, said, now)
    if _UNDO.fullmatch(said) or two and back and then.startswith(back["verb"]):
        return f"{_DROP} и {then}" if two else _DROP
    if back:  # «Выключи свет через час», «а теперь включи».
        return _undone(what, said, now)
    if new:
        if length and (two or when[0] == "через"):
            return f"{_DROP} и {then} через {moments.length(length)}"
        time, old = new["it"], " ".join(when)
        rest, other, _ = moments.understood(time, now)
        if other and not (rest or two):
            if moments.understood(time, now, alarm=True)[1] is None:  # Only the day is another.
                time = f"{time} {_without(_DAY, old)}"
            elif not re.search(rf"\b(?:{_DAY})(?!\w)|через|(?:утра|дня|вечера|ночи)$", time):
                day = re.search(rf"\b(?:{_DAY})(?!\w)", old)
                part = re.search(r"(?:утра|дня|вечера|ночи)$", old)
                time = " ".join([*(day and [day[0]] or []), time, *(part and [part[0]] or [])])
            return f"{_DROP} и {then} {time}"
    for rule in (_placed, _other):
        if means := rule(what, said, now):
            *wrong, wanted = means.split(" и ")
            return f"{f'{_DROP} и ' * bool(wrong and not two)}{wanted} {' '.join(when)}"
    return ""


def _switched(before: str) -> tuple[str, str]:
    """What was done to what. «Сделай свет ярче», «включи синий свет»: that is on now."""
    verb, _, thing = before.partition(" ")
    if not _LIGHT.search(before) or _ASKED.match(before) or verb in later.DO and (
            later.DO[verb][1] == "включи" or re.fullmatch(
                rf"(?:свет|{_LAMP})(?: (?:{_ANYWHERE}|везде))?", thing)):
        return verb, thing
    lamp = re.search(rf"\b{_LAMP}\b", before)
    room = re.search(rf"(?<!\w)(?:{_ANYWHERE}|везде)(?!\w)", before)
    return "включи", f"{lamp[0] if lamp else 'свет'}{f' {room[0]}' if room else ''}"


def _timed(before: str, said: str, now: datetime) -> str:
    """«Выключи через час», «на час», right after something was switched or began to play."""
    verb, thing = _switched(before)
    what = thing if _THINGS.search(thing) else "музыку" * bool(_SOUNDS.match(before))
    if verb not in later.DO or not what:
        return ""
    if before.startswith(verb) and what == thing and (new := _RATHER.fullmatch(said)) and (
            later.Later.asked(f"{before} {new['it']}", now)[1]):  # «Нет, через час».
        return f"{later.DO[verb][1]} {thing} и {before} {new['it']}"
    if (way := _IN_TIME.fullmatch(said)) and bool(way["a"]) != bool(way["b"]):
        means = f"{way['verb']} {what} {way['a'] or way['b']}"
        if what == "музыку":
            return means * music.sleepy(means, now)
    elif what == thing and (lasts := _SO_LONG.fullmatch(said)):
        means = f"{before} {lasts['it']}"
    else:
        return ""
    two = later.parts(means, now)
    order, at, _ = later.Later.asked(two[1] if two else means, now)
    # «… через час, я засну» is more than that.
    return means if at and order.partition(" ")[2] in {what, before.partition(" ")[2]} else ""


def _undone(before: str, said: str, now: datetime) -> str:
    """«Выключи обратно», «верни», «не надо» after something was switched or changed."""
    if _UNDO.fullmatch(said):
        if (step := _STEP.fullmatch(before)) and (way := step["way"] or step["by"] or "темнее"):
            return f"{'сделай свет ' * (way != step['by'])}{_OPPOSITE[way]}{step['rest']}"
        if other := re.fullmatch(rf"включи (?:{wordings._COLOUR}) свет(?P<rest>.*)", before):
            return f"включи обычный свет{other['rest']}"
    verb, thing = _switched(before)
    thing = (moments.until(thing, now) or moments.duration(thing) or (0, thing))[1]  # «… на час».
    back, undo = _BACK.fullmatch(said), later.DO.get(verb, ("", ""))[1]
    if (there := _IN_PLACE.fullmatch(said)) and undo and _THINGS.search(thing):
        return f"{there['verb']} {_without(f'{_ANYWHERE}|везде', thing)} {there['where']}"
    if undo == "включи" and _LEAVE.fullmatch(said):
        return f"{undo} {thing}" if _THINGS.search(thing) else "продолжи"
    if not (thing and undo) or not (undo == back["verb"] if back else (
            before.startswith(verb) and _UNDO.fullmatch(said))):
        return ""
    if back or _THINGS.search(thing):
        return f"{undo} {thing}"
    return "" if verb not in {"включи", "запусти"} or "верни" in said else "выключи музыку"


def _played(before: str, said: str, now: datetime) -> str:
    """How long, where or what else, of what was to be played."""
    if not _SOUNDS.match(before):
        return ""
    if lasts := _SO_LONG.fullmatch(said):
        if (long := moments.duration(lasts["it"])) and long[1].strip() in {"", "на"}:
            return f"играй {moments.length(long[0])}"
        return f"играй {lasts['it']}" if (till := moments.until(lasts["it"], now)) and (
            not till[1].strip()) else ""
    if there := _EVERYWHERE.fullmatch(said):
        return f"{_without(f'{_ANYWHERE}|везде', before)} {there['it']}"
    if (whom := _ABOUT_WHOM.fullmatch(said)) and re.search("сказк|книг|подкаст", before):
        return f"{re.sub(' про .+', '', before)} {whom['it']}"
    if (noise := _NOISE.fullmatch(said)) and re.search(r"\b(?:шум|звук)", before):
        return f"включи шум {noise['it']}"
    return ""


def _another(before: str, said: str, _now: datetime) -> str:
    """Something else of what was to be played or told."""
    plays = _PLAYS.match(before)
    if plays and (mood := _MOOD.fullmatch(said)):
        return f"включи музыку {mood['how']}"
    if re.search(r"\b(?:друг|не эт|еще од)", said) and _OTHER_ONE.fullmatch(said):
        if _TELLS.match(before):
            return before
        other = next((way for kind, way in _OTHERS.items() if f" {kind}" in before), "")
        return other * bool(_SOUNDS.match(before)) or "включи другую песню" * bool(plays)
    if _TELLS.match(before):
        if _NOT_FUNNY.fullmatch(said):
            return before
        if whom := _ABOUT_WHOM.fullmatch(said):
            return f"{re.sub(' про .+', '', before)} {whom['it']}"
    if (read := _HEADLINES.fullmatch(before)) and _MORE_NEWS.fullmatch(said):
        return f"{read['of']} с {int(read['at'] or 1) + (3 if read['brief'] else 5)}"
    return ""


def _stepped(before: str, said: str, _now: datetime) -> str:
    if _NEXT.fullmatch(said) and places.asked(before):
        return f"{before}{places.MORE}"
    if _AGAIN.fullmatch(said):
        return before if _STEPS.search(before) else ""
    if before in {"останови пылесос", "верни пылесос на базу"} and _CLEANS_ON.fullmatch(said):
        return "включи пылесос"
    if _CLEANS.match(before) and (way := _CLEANS_WAY.fullmatch(said)):
        return "останови пылесос" if way["halt"] else "верни пылесос на базу"
    if (air := _AIR.fullmatch(before)) and (way := _AIR_WAY.fullmatch(said)):
        return f"сделай {re.sub(' на .+', '', air['it'])} {way['it']}"
    if not _LIGHT.search(before):
        return ""
    if lit := _LIT.fullmatch(said):
        return wishes.plain(f"сделай свет {lit['room']} {lit['how']}")
    room, lamp = re.search(rf" (?:{_ANYWHERE})(?!\w)", before), re.search(rf"\b{_LAMP}\b", before)
    there, what = room[0] if room else "", lamp[0] if lamp else "свет"
    if lighter := _LIGHTER.fullmatch(said):
        return f"сделай {what} {lighter['way']}{there}"
    if bright := _BRIGHT.fullmatch(said):
        return wishes.plain(f"сделай {what}{there} {bright['it']}")
    if colour := _COLOURED.fullmatch(said):
        white = f"включи {colour['white']} свет" if colour["white"] and not lamp else ""
        return wishes.plain(f"{white or f'сделай {what} ' + colour['it']}{there}")
    return ""


def _reckoned(before: str, said: str, now: datetime) -> str:
    """Another number in the last phrase, or what is done with the result."""
    for way, sign in _SUM:
        if then := way.fullmatch(said):
            told = (sums.answer(before, now) or "").lower()
            if result := re.fullmatch(r"((?:минус )?\d+)(?:,(\d+))?", told):  # «80,5».
                before = f"сколько будет {result[1]}" + (
                    f" целых {result[2]} {'десятых' if len(result[2]) == 1 else 'сотых'}"
                    if result[2] else "")
            elif not told.startswith("примерно ") or sign[-2:] == "на" and re.search(
                    "плюс|минус", before):
                return ""
            whole = f"{before} {sign} {then['it']}"  # Of «примерно 3,33» it goes on exactly.
            return whole if sums.answer(whole, now) else ""
    if not (new := _NUMBER.fullmatch(said)) or _WAITS.search(before):
        return ""
    number = rf"(?:{moments.COUNT})(?: (?:{moments.COUNT}))?(?!\w)"  # «На семь тридцать».
    old = re.search(rf"\b{new['on'] or ''}{number}", before)
    if new["on"] == "на " and old is None:  # «Яркость 50 процентов», «а теперь на 30».
        old = re.search(rf"\b(?P<on>){number}", before)
    if old is None and new["on"] in {None, "на "}:  # «Громкость на максимум», «нет, на пять».
        old = re.search(r"(?<=ость )(?P<on>на )(?:максим|миним|полн|половин)\w+", before)
    if old is None and new["on"] in {None, "на "} and (air := _AIR.fullmatch(before)):
        return f"сделай {air['it']} на {new['it']} градусов"
    if old is None or not new["on"] and re.search(r"\b(?:в|к|до)$", before[:old.start()].strip()):
        return ""
    on = "" if "on" in old.groupdict() else new["on"] or ""
    return f"{before[:old.start()]}{on}{new['it']}{before[old.end():]}"


# «А по-немецки», «а доброе утро», after «как будет по-английски спасибо».
_TONGUE = re.compile(r"(?P<asks>как(?=.* (?:по \w+[сц]ки|на \w+[сц]ком)\b)|переведи)\b.*?\b"
                     r"(?P<into>(?P<by>по|на) \w+[сц]к(?P<end>и|ий|ом))\b.*")
_INTO_ONE = re.compile(r"(?:как (?:будет )?)?(?:по|на) (?P<one>\w+[сц]к)(?:и|ий|ом)(?: язык\w*)?")
# «И скажи мыть руки», after «позови всех ужинать».
_TO_THEM = re.compile(r"(?:передай|сообщи|объяви|позови|зови|скажи(?=.* (?:что|чтобы?) ))"
                      rf" (?P<whom>всем|всех|(?!на улице|дома){_ANYWHERE}) .+")
_CALLED = re.compile(r"((?:по)?зови \w+) \w")
_TO_COME = re.compile(rf"{_AND}(?:(?:скажи|передай)(?: им| всем)* )?"
                      r"(?P<it>(?!мать\b|кровать\b|\w+ости\b)\w+(?:[аяеиоуы]ть|ти|чь)(?:ся)?\b.*)")
_WROTE = re.compile(rf"((?:напиши|передай|скажи|сообщи) (?!{_ANYWHERE}|всем\b)\w+"
                    r"(?: в телеграм\w*)?) (?:что|чтобы?) \w")
_TELL_THEM = re.compile(
    r"(?:(?:а|и|ну|да|еще) )*(?:(?:скажи|передай|сообщи|добавь)(?: (?:им|всем|туда|там|еще))*"
    r" (?P<a>(?:что|чтобы?|пусть) .+|(?:не )?(?!\w+ост[ьи]\b)\w+(?:ть|ти|чь)(?:ся)?\b.*)"
    r"|(?<=и )(?P<b>(?:что|чтобы?) .+))")


def _swapped(before: str, said: str, now: datetime) -> str:
    if (old := _TONGUE.fullmatch(before)) and (new := _GOES_ON.fullmatch(said)):
        if into := _INTO_ONE.fullmatch(new["it"]):
            return (f"{before[:old.start('into')]}{old['by']} {into['one']}{old['end']}"
                    f"{before[old.end('into'):]}")
        if said.startswith("а ") and len(new["it"].split()) < 5 and not whole(new["it"]):
            return f"{old['asks']} {'будет ' * (old['asks'] == 'как')}{old['into']} {new['it']}"
    sent, wrote = _TO_THEM.fullmatch(before), _WROTE.match(before)
    if (sent or wrote) and (more := _TELL_THEM.fullmatch(said)) and not (
            whole(text := more["a"] or more["b"]) or re.match(r"что (?:там|со?|по)\b", text)):
        return f"{wrote[1]} {text}" if wrote else (
            f"передай {sent['whom'].replace('всех', 'всем')} {text}" if sent else "")
    if (called := _CALLED.match(before)) and (more := _TO_COME.fullmatch(said)) and not whole(
            more["it"]):  # «Позови детей мыть руки», «и ужинать».
        return f"{called[1]} {more['it']}"
    if before.startswith("когда ") and (feast := _GOES_ON.fullmatch(said)) and sums.answer(
            means := f"когда {feast['it']}", now):  # «Когда рождество», «а старый новый год».
        return means
    if re.match("сколько будет ", before) and (new := _GOES_ON.fullmatch(said)) and sums.answer(
            means := f"сколько будет {new['it']}", now):  # «А шесть на девять».
        return means
    if re.match("курс (?!.* [кв] )", before) and (new := _INTO.fullmatch(said)):
        return f"{before} {new['it']}"
    if re.match(r"курсы?\b", before) and (new := _PAID.fullmatch(said)):
        return f"сколько стоят {new['it']}"
    if (old := re.fullmatch(rf"курс (?P<cash>{wordings._CASH})(?P<into> в .+)?", before)) and (
            new := _REPRICED.fullmatch(said)) and new["sum"]:  # «А двести».
        return f"сколько стоят {new['sum'].strip()} {old['cash']}{old['into'] or ''}"
    if (old := _PRICED.fullmatch(before)) and said and (new := _REPRICED.fullmatch(said)) and (
            new["sum"] or new["cash"]):
        return (f"{old['ask']}{(new['sum'] or old['sum']).strip()} {new['cash'] or old['cash']}"
                f"{old['into'] or ''}")
    if _HEATED.match(before) and (its := re.fullmatch(r"а (?:у )?(стол|сопл)[ао]?", said)):
        return f"какая температура {its[1]}а"  # «Какая температура сопла», «а стола».
    if (old := _INSIDE.fullmatch(before)) and (new := _INSIDE_TOO.fullmatch(said)):
        return f"какая {new['it']}{old['there']}"
    for asked, other in _SWAPS:
        if (old := asked.fullmatch(before)) and (new := other.fullmatch(said)) and (
                not _THEIRS.match(new["it"]) or old["ask"].startswith("новости")):
            return wordings.known(f"{old['ask'].strip()} {new['it']}{old['rest']}")
    return ""


def _placed(before: str, said: str, _now: datetime) -> str:
    """Another day, room or town, or two of these."""
    more = _GOES_ON.fullmatch(said)
    assert more
    verb, _, thing = before.partition(" ")
    asks = not later.DO.get(verb) and not _TOLD.match(before)
    found, rest = [], wordings.towards(more["it"])
    rest = re.sub("(?: сейчас)? (?:сколько|какая|какой)$", "", rest)
    while rest and (piece := _PIECE.match(rest)):
        found.append(piece)
        rest = rest[piece.end():]
    if rest or not found:
        return _weather(before, said) if asks else ""
    if (sent := _SENT.fullmatch(before)) and found[0]["room"] and len(found) == 1:
        return f"{sent['tells']} {found[0]['room']} {sent['what']}"
    if found[0]["room"]:
        if len(found) > 1 or not (verb in later.DO or _BY_ROOM.search(before)):
            return ""
        there = f"{_without(_ANYWHERE, before)} {found[0]['room']}"
        return (f"{later.DO[verb][1]} {thing} и {there}" if more["no"] and verb in later.DO
                else there)
    means = before
    for piece in found:
        if not asks or piece["room"] or not (
                _BY_DAY if piece["day"] else _BY_CITY).search(before):
            return ""
        if piece["day"]:  # «Завтра вечером», «а утром»: of the same day.
            means = _without(_PART if re.fullmatch(_PART, piece["day"]) else rf"{_DAY}|сейчас",
                             means)
        else:
            means = _without(_CITY, means)
        means = f"{means} {piece['day'] or piece['city']}"
    return wordings.known(wishes._dated(means))


def _weather(before: str, said: str) -> str:
    """«Какая погода в Москве завтра», «а ветер»: there, and of the same day."""
    asks = wishes.plain(re.sub(r"^(?:(?:а|и|ну) )+", "", said))
    asks = asks if re.search(rf"\b(?:{_DAY})(?!\w)", said) else _without(_DAY, asks)
    days = " ".join(day[0] for day in re.finditer(rf"\b(?:{_DAY})(?!\w)", before))
    town = re.search(rf"\b{_CITY}", _without(_DAY, before))
    if town and not re.search(rf"\b{_CITY}", asks) and moments.clock(town[0].split()[1:]) is None:
        days = f"{town[0]} {days}".strip()
    if not (days and re.match("(?:а|и|ну) ", said) and len(said.split()) < 7
            and wishes._WEATHER.search(before) and wishes._WEATHER.search(asks)) or (
            re.search(rf"\b(?:{_DAY})(?!\w)", asks)):
        return ""
    return f"{asks} {days}"


def _other(before: str, said: str, _now: datetime) -> str:
    """Another thing with the same verb, too or instead."""
    verb, _, thing = before.partition(" ")
    if verb in later.DO and (more := _MORE.fullmatch(said)) and _named(more["it"], 4) and (
            not moments.duration(more["it"])):
        return f"{verb} {more['it']}"
    if verb in {"включи", "поставь", "запусти"} and (
            new := _RATHER.fullmatch(said)) and _named(new["it"]) and not _LIGHTER.fullmatch(said):
        wanted = f"{verb} {new['it']}"
        return f"{later.DO[verb][1]} {thing} и {wanted}" if (
            verb in later.DO and _THINGS.search(thing)) else wanted
    return ""


def _without(what: str, said: str) -> str:
    return " ".join(re.sub(rf"\b(?:{what})(?!\w)", " ", said).split())


def _about(book: Path, before: str, said: str, told: str, now: datetime) -> str:
    """After a question about the world: with the name that this leaves out, or with another."""
    if (asked := encyclopedia.asked(before)) is None or not asked[2]:
        return ""
    head, fact, name = asked
    words = re.sub(r"^(?:(?:а|и|ну) )+", "", said)
    if _DETAILS.fullmatch(words) or not fact and _AGAIN.fullmatch(said):
        # Whoever has heard the whole article wants more than that.
        return f"расскажи подробн{'ее' if encyclopedia.STORY.match(before) else 'о'} про {name}"
    if _THERE.match(words):
        return ""
    if (he := _HE.search(words)) and _ASKS.match(words) and len(words.split()) < 7:
        # «Как там погода» means the weather here, but «а какая там погода» after a place that one.
        hub = he["there"] and re.search(rf"{wishes._WEATHER.pattern}|\b(?:улиц|врем)", words)
        if hub and (words == said or not (
                fact in _PLACES | {"население", "площадь"} or " наход" in head)):
            return ""
        if fact in (_PLACES if he["there"] else _PEOPLE):  # She has just said who that is.
            told = told.rpartition(" — ")[2].strip(" .")
            name = told if told[:1].isupper() and "," not in told and len(told.split()) < 6 else ""
        at = he["at"] or ("во" if re.match("[вф][^аеиоуыэюя]", name) else "в") * bool(he["there"])
        rest = f"{words[:he.start()]} {words[he.end():]}".strip()
        if " " not in rest:  # «А когда он» is not over yet.
            rest = _WHOLE.get(words, "")
        rest = " ".join(f"{rest} {at} {name}".lower().split()) if name and rest else ""
        return wishes.plain(rest) if hub else rest
    when = re.match(rf"(?:{encyclopedia._WHEN}|где|от чего|отчего|почему) ", head)
    if when and fact and re.fullmatch("где|когда|кто|кем|как|почему|зачем|от чего", words):
        return f"{words} {head[when.end():]}{name}"
    for whole in (words, f"{when[0]}{words}" if when else ""):  # «А площадь», «а когда умер»,
        other = encyclopedia.asked(f"{whole} ")  # «а умер».
        if other and not other[2] and (other[1] or whole.startswith("где")):
            return f"{whole} {name}"
    if words == said or _THEIRS.match(words) or re.match(_ANYWHERE, words) or not _named(
            re.sub("^(?:во?|на|у) ", "", words), 4):
        return ""
    # «Сколько весит слон», «а бегемот»: if that is not known here, whoever is asked gets it whole.
    return f"{head}{words}" if fact or encyclopedia.answer(book, f"{head}{words}", now) else ""
