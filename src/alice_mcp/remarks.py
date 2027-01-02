"""What somebody tells around a request: «поставь пять минут, я в душ», «у нас гости в семь,
напомни в шесть поставить утку». Nobody at home knows the whole of that, but what it asks for.

A remark tells nothing that the home would do otherwise for: no room, day or number that the rest
does not hold, no condition, no second order, and no mood if music is asked for. Whatever may be
one of these leaves the phrase whole, for somebody who understands more.
"""

from __future__ import annotations

import re

from alice_mcp import moments, router, signs

_ORDER = "|".join(sorted({each for each in signs.ORDERS if not re.search("ть$|домой|у$", each)}
                         | set("""включай выключай выключайте напомни разбуди засеки запиши добавь
    допиши внеси вычеркни удали убери сотри отмени покажи расскажи скажи прочитай прочти почитай
    найди дай загадай узнай посмотри проверь поищи купи закажи вызови позвони спой сыграй придумай
    переведи посчитай назови объясни перестань замолчи помолчи вырубай давай брось кинь подбрось
    выбери передай спроси повтори посуши подсуши увлажни согрей остуди""".split())))
_ASKS = (r"(?P<which>как\w*|что(?! то\b)|чего|кто|где|куда|когда|сколько|во сколько|зачем|почему"
         r"|чей|котор\w+)|(?:есть|будет|нужен|нужна|идет) ли|(?:дождь|снег)(?= .*\bбудет\b)"
         r"|на улице")
_WHO = (r"(?:я|мы|он|она|оно|они|мне|нам|ему|ей|им|меня|нас|у (?:меня|нас|него|нее|них)"
        r"|ко? (?:мне|нам))\b")
_WHOM = r"(?:мне|нам|ему|ей|им|меня|нас)\b"
_VERB = r"\w{2,}(?:[юу]|[еи]м|[еиюуая]т|[еиюуая]тся)\b"
# «Дети спят», but not the song «Мама Мария».
RELATIVES = (r"(?:дет(?:и|ки)|ребенок|малыш\w?|муж|жена|мама|папа|бабушка|дедушка|сын\w?"
             r"|доч(?:ь|ка)|брат|сестра|гости|соседи?|кот|кошка|собака)")
_KIN = (RELATIVES + r" (?=(?:(?:уже|еще|сейчас|тут|там|очень) )*"
        r"(?:\w+ )?\w{2,}(?:[еи]т|[ую]т|[ая]т)(?:ся)?\b)")
# «Ложусь спать», «скучаю по морю»: not any word that ends so, «музыку включи» does.
_DOES = (r"(?:(?:по|у|вы|за)?(?:йду|хожу|йдем|ходим)|иду|идем|(?:у)?(?:езжаю|езжаем|еду|едем)|бегу"
         r"|побежал\w?|ложусь|ложимся|лягу|сажусь|садимся|сяду|скучаю|боюсь|боимся|устал\w?|замерз\w*|хочу|хотим"
         r"|проголодал\w+|опаздываю|опаздываем|собираюсь|собираемся|засыпаю|просыпаюсь|проснул\w+"
         r"|работаю|работаем|завтракаю|обедаю|ужинаю|завтракаем|обедаем|ужинаем|встаю|встаем) "
         r"(?!чтобы?\b)\w")
# An order of one word.
_ALONE = r"(?:замолчи|помолчи|перестань|хватит|стоп|(?:по)?(?:тише|громче))"
POLITE = (r"если (?:можно|можешь|умеешь|знаешь|получится|не против|(?:тебе )?не (?:трудно|сложно)"
          r"|(?:(?:он[аои]?|ее|его|их|так\w+|тут|там|у (?:нас|вас|тебя)|вообще) ){0,4}"
          r"(?:умн\w+|лов[ия]т|работа[ею]т|подключен\w?|прода[ею]т\w*|есть))\b")
_FEELS = r"(?:темно|холодно|жарко|душно|сыро|грязно|скучно|шумно|зябко|прохладно|сухо|влажно)"
_PLAYS = re.compile(r"\b(?:музы|пес(?:н|ен)|радио|трек|мелоди|сказк|подкаст|книг|звук|колыбел"
                    r"|плейлист|фильм|мульт|кино|стих)")
_QUIET = re.compile(r"(?:(?:вы|от)ключи|останови|приглуши|убавь"
                    r"|(?:(?:сделай|включи|поставь) )?(?:(?:музыку|радио|звук) )?(?:по)?"
                    r"(?:тише|громче))\b")
# What is told for a reason, whatever is asked for,
_REASON = (rf"а то (?!же\b|есть\b)|(?:потому что|поскольку|так как|ведь|раз (?={_WHO}|уж))\b"
           rf"|пока (?={_WHO}|{_VERB})(?!.*\bне\b)|{POLITE}|(?!т\w+ |эт\w+ |так\w* )\w+ же$")
# and what may also tell which music is meant, or what for.
_TELLS = (rf"чтобы? (?={_WHO}|не |было )|(?!(?:мне|нам|у \w+) (?:во?|на|с|из|для|про) ){_WHO}"
          rf"|(?:там|тут|здесь) (?=(?:\w+ )?{_FEELS})|{_KIN}"
          r"|(?:(?:ничего|почти|совсем) не|плохо|еле|едва) (?:слышно|видно)\b")
_BEHIND = re.compile(rf" (?=(?:{_REASON}|{_TELLS}))")
_TIME = rf"{moments.COUNT}|час(?!ы)\w*|минут\w*|секунд\w*|полчаса"
_CLOCK = rf"(?:{_TIME}|половин\w*|{'|'.join(moments.OF)})"
_BEFORE = re.compile(
    rf"(?P<told>(?:(?:что|как) то |кажется |сейчас |очень |там |тут |здесь |уже )*"
    rf"(?:{_WHO}|{_FEELS}|{_KIN}|{_DOES}|\w+ (?:хочу|хочется)\b|{_REASON}|чтобы? (?={_WHO}|не )"
    rf"|(?:во?|к|после) {_CLOCK} (?!(?:{_CLOCK}|утр\w+|дн\w+|вечер\w*|ноч\w+|{_ORDER})\b)\w{{3,}})"
    r".*?) "
    rf"(?P<rest>(?:{_ORDER}) .+|{_ALONE})")
_LEADS = re.compile(r"(?:(?:ой|ну|слушай|так|все|блин|ох|ах|эх|вот|короче|кстати|смотри|а) )+")
_MOOD = re.compile(r"\b(?:сон|сна|спать|спи|спл|усн|усып|засып|засн|груст|весел|споко|тих|громк"
                   r"|быстр|медлен|танц|романт|нрав|люб|настроен|вечерин|праздн|слуша|слыша)")
# On a day, at a time or so often, there, on a condition; or what somebody else has said.
_DAY = (rf"завтра|послезавтра|вчера|утр\w*|днем|вечер\w*|ноч\w*|пол(?:день|ночь)|недел\w*"
        rf"|месяц\w*|год\w*|выходн\w*|{'|'.join((*moments.DAYS, *moments.MONTHS))}")
_DETAIL = re.compile(
    rf"\b(?:{_DAY}|{_TIME}|(?:{'|'.join(router.ROOMS)})\w{{0,2}}(?:е|ой|ей)|комнат\w*|везде|дома"
    r"|кроме|только|лишь|если|когда|без|до|нельзя|"
    r"(?:с|по|рас)?(?:каз|проси|говор(?!ю\b|им\b)|спроси|вел)\w+|кричит|думал\w*|называется|зовут|имени)\b")
_AT = re.compile(rf"(?:{_TIME})$")
# «… в семь, в девять у меня поезд»: the last one of two times.
_LATER = re.compile(
    rf" (?:в|во|к|с|до|после) {_CLOCK}(?: (?:{_CLOCK}|утра|дня|вечера|ночи))*$")
# A place that is told may be where: «я в гараже, включи свет», «летим в Стамбул, какая погода».
_OUT = (r"(?:работ|школ|магазин|аптек|гост|улиц|прогул|учеб|встреч|отпуск|кино|театр|сад|бассейн"
        r"|спорт|трениров|рын|банк|почт|больниц|врач|обед|ужин|завтрак|урок|лекци|постел|кроват"
        r"|темнот|меня|него|себя|эт)")
_PLACE = rf"(?:в|во|из) (?!{_OUT}|{_TIME})\w{{3,}}"
_WHERE = [(re.compile(things), re.compile(rf"{router._ROOM.pattern}{more}")) for things, more in (
    (r"\b(?:свет|ламп|люстр|торшер|ночник|подсвет)", rf"|\b{_PLACE}"),
    (r"\b(?:погод|дожд|снег|ветер|температ|холодно|тепло|жарко|врем(?:я|ени)|который час)",
     rf"|\b{_PLACE}"),
    (rf"{router._THING.pattern}(?<!таймер)(?<!будильник)(?<!покупк)(?<!новост)", ""))]
_MODE = re.compile(r"обогр|охла[жд]|нагре|согре|тепл|холод|прохлад|мерз|зябк|осуш|вентил|режим")
_ABOUT = re.compile(r"\b(?:про|об?) \w{3,}")
_TOLD = re.compile(r"\b(?:новост|факт|анекдот|шутк|загад|стих|истори|сказк)")
# «Мне надо выпить таблетку, напомни в девять» tells of what.
_MUST = (rf"(?:(?:{_WHOM} )?(?:надо|нужно|пора|необходимо)"
         r"|(?:я )?(?:забы\w+|долж\w+|хо(?:чу|тел\w?)))"
         r" (?P<what>\w+(?:ть|ти|чь)(?:ся)?\b.*?)")
_BARE = (rf"(?P<asks>напомни(?: мне| нам| об этом)?(?: (?:{_DAY}|{_TIME}|в|во|на|за|через|к|утра"
         r"|дня|позже|потом|пожалуйста))*)")
_TO_DO = [re.compile(way) for way in (rf"{_MUST} {_BARE}", rf"{_BARE} {_MUST}", _BARE)]
_OPEN = re.compile(r"\b(?:не|ни|и|а|но|или|что|чтобы?|бы|как|где|когда|если|пока|во?|на|со?|для|ко?"
                   r"|об?|про|по|за|от|до|из|у|под|над|мо[йяеи]|наш\w?|сам\w+|очень|ли|хоть|чем"
                   rf"|котор\w+|{_WHO})$")
_WAKES = re.compile(r"\b(?:разбуд|будильник|таймер|напомин|напомни)")
_THAT = re.compile(r"\b(?:его|ее|их|эт\w+|туда|оттуда|такой|такую|такое)\b")
_EMPTY = re.compile(rf"(?:{_WHO}|сейчас|теперь|сегодня|вообще|уже|еще|там|тут|здесь|же|и|опять"
                    r"|снова|просто|пожалуйста|очень|а|то|потому|что|так|как|ведь|раз|пока|чтобы?)"
                    r"(?: |$)")


# «Ой нет, не надо» in place of what she has asked for.
_WELL = (r"\W*(?:(?:а|ай|ой|ну|да|все|уже|ладно|хорошо|спасибо|извини|прости|лучше|тогда|вообще|я)"
         r"\b\W*)*")
_NOTHING = (r"(?:нет|никому|никак\w*|ничего|не (?:надо|нужно|хочу|важно|передавай|пиши|говори)"
            r"|неважно|отмена|отбой|забудь|стоп|хватит|передумал\w?)\b")
_CANCELS = r"отмени\b(?=\W*(?:(?:это|вс[её]|пожалуйста)\b\W*)*$)"
_DECLINES = re.compile(rf"{_WELL}(?:{_NOTHING}|{_CANCELS})", re.IGNORECASE)
_NO_TEXT = re.compile(rf"(?!\W*нет\W*$){_WELL}(?:(?:{_NOTHING}|{_CANCELS})\W*(?:(?:это|уже"
                      r"|больше|спасибо|пожалуйста|я|вс[её])\b\W*)*)+", re.IGNORECASE)
# No answer to «Когда?» yet, and nothing to remind of.
UNSURE = re.compile(
    r"(?:(?:я|ну|а|э+м*|хм+|ой|еще|пока|да|вот|надо|дай|сейчас|скажу|подожди|погоди|секунд\w*"
    r"|минут\w*|момент|не (?:знаю|помню|решила?|уверена?|важно)|без разницы|все равно|потом"
    r"|(?:по)?позже|когда нибудь|как нибудь|подумаю|подумать)(?: |$))+")
_PASS_ON = re.compile(r"^\W*(?:(?:ну|а|да)\b\W*)?"
                      r"(?:передай|скажи|сообщи|напиши|отправь|ответь)(?:те)?\b\W*"
                      r"(?:(?:ему|ей|им|там|туда|пожалуйста)\b\W*)*(?:(?:о том\W+)?что\b\W*)?"
                      r"|^\W*что\b\W*", re.IGNORECASE)


def declines(said: str) -> bool:
    """Whether that is no answer to a question of hers, but the end of it. «Отмени первое» is an
    answer to «Какое удалить?»."""
    return _DECLINES.match(said) is not None


# What an answer to that names: «то, что в восемь», «первое».
_WHICH_ONE = re.compile(r"Как(ой|ое|ую) (?:удалить|отменить|перенести|изменить|(из них))\?")
_NTH = re.compile(rf"(?<!на )\b({'|'.join(moments.ORDINALS)}){moments.ENDS}$")


def replied(asks: str, said: str) -> str:
    """The words of a reply to this question as somebody means them in the end: «через час, а лучше
    через два» or, if she asks which one, «первое, ой, второе»."""
    words = re.sub(r"^(?:(?:ну|э+м*|а|так|значит) )+(?=\w)", "", " ".join(
        re.findall(r"\w+", said.lower().replace("ё", "е"))))
    if re.search("Когда|время", asks) and len(times := moments._OOPS.split(words)) > 1:
        words = " нет ".join(map(moments.replied, times))  # «Всем, нет, в половине восьмого».
    words = moments.rather(words)
    if "Как" in asks:
        words = re.sub(r"^(?:.+ (?:ой|нет|точнее|вернее|лучше)|не .+ а) (?=\w)", "", words)
    if which := _WHICH_ONE.search(asks):
        words = re.sub(r"^(?:(?:то|тот|та|ту) )?(?:что|котор\w+) (?=\w)", "", words)
        if not which[2]:  # Timers have a length and no hour.
            words = re.sub(rf"^(?=(?:{moments.COUNT})$)", "в ", re.sub("^всем$", "семь", words))
        words = _NTH.sub(lambda one: moments.ORDINALS[one[1]].split()[
            ("ой", "ое", "ую").index(which[1])], words)
    return words


def dictated(said: str) -> str:
    """The text that she has asked for, without «передай, что»; "" if there is none after all. But
    «нет» alone is one, and so is «не надо готовить ужин»."""
    return "" if _NO_TEXT.fullmatch(said) else re.sub(
        "^[Чч]тобы? ", "чтобы ", _PASS_ON.sub("", said, count=1).strip(" .,!"))


def without(words: str) -> str:
    """This request in plain words without what is told beside it, "" if there is none of that."""
    said = _LEADS.sub("", words, count=1) if _LEADS.match(words) else words
    if does := _TO_DO[0].fullmatch(said) or _TO_DO[1].fullmatch(said):
        return f"{does['asks']} {does['what']}"
    asks = _front(said)
    for at in _BEHIND.finditer(asks):
        rest, told = asks[:at.start()], asks[at.end():]
        if last := _LATER.search(rest):
            if re.search(rf"\b(?:{_TIME})\b", rest[:last.start()]):
                rest, told = rest[:last.start()], f"{last[0][1:]} {told}"
            elif not _WAKES.search(rest):
                continue  # «Сделай потише, в десять у меня созвон», or at ten?
        if stands(rest, told) and _spare(told, rest):
            asks = rest
            break
    return asks if asks != said and stands(asks, "") else ""


def _front(said: str) -> str:
    """Without what is told before it."""
    found = _BEFORE.fullmatch(said)
    if not found or _OPEN.search(found["told"]):
        return said
    told, rest = found["told"], found["rest"]
    return rest if _spare(told, rest, before=True) else said


def stands(rest: str, told: str) -> bool:
    """Whether that is a request by itself. «Какой день» of «какой день мне выбрать» is none."""
    if re.fullmatch(_ALONE, rest):
        return True
    if _TO_DO[2].fullmatch(rest):
        return False  # «Напомни в девять»: of what?
    asks, more = re.match(rf"(?:{_ASKS})\b", rest), len(re.findall(r"\w{3,}", rest))
    whom = re.match(_WHOM, told) and re.search(rf"(?:\b(?:{_ORDER})|ть|ти)$", rest)
    return bool(asks or re.match(rf"(?:{_ORDER})\b", rest)) and not (
        whom or _OPEN.search(rest) or _THAT.search(rest)) and more > (
            1 + bool(asks and asks["which"] and re.match(f"{_WHO}|{_KIN}", told)))


# «Нет, на пять, этого хватит», «завтра же воскресенье», «пирог ещё сырой».
_SHORT = re.compile(rf"(?:{_REASON}|{_TELLS}|(?:эт[аоу]|этого|этому|уже|хватит|мешает|надоел\w*)\b"
                    rf"|\w+ (?:же|уже|еще|слишком|очень)\b|{RELATIVES} \w+(?:л|л[аи])(?:с[яь])?\b)")
_QUESTION = re.compile(rf"(?<!потому )\b(?:{_ASKS.replace('?P<which>', '?:')}|можно|чем)\b")
_IS_DAY = re.compile(r"(?:(?:(?:после)?завтра|сегодня|же|ведь|уже) )*(?:понедельник|вторник|среда"
                     r"|четверг|пятница|суббота|воскресенье|выходной|праздник|каникулы)(?: же)?")


def only(told: str, means: str) -> bool:
    """Whether that, behind a few words that mean this, is no more than a remark."""
    return bool(_IS_DAY.fullmatch(told) or _SHORT.match(told) and not _QUESTION.search(told) and (
        "друг" in means and re.match(r"эт[ауо]\b", told) or _spare(told, means)))


def _spare(told: str, rest: str, *, before: bool = False) -> bool:
    """Whether the home would do the same without hearing of it."""
    if re.fullmatch(POLITE, told):
        return True
    if _PLAYS.search(rest) and not _QUIET.match(rest) and (
            _MOOD.search(told) or not before and not re.match(_REASON, told)):
        return False
    if (_TOLD.search(rest) and _ABOUT.search(told)
            or "кондиц" in rest and _MODE.search(told)
            or any(things.search(rest) and place.search(told) and not place.search(rest)
                   for things, place in _WHERE)):
        return False
    more = {each[0] for each in _DETAIL.finditer(told)} - {*rest.split(), "везде" * (
        told.startswith("а то "))}  # «А то крошки везде».
    if any(_AT.match(each) for each in more) and re.search(rf"\b(?:{_TIME})\b", rest):
        more = {each for each in more if not _AT.match(each)}  # Each has a time of its own.
    return not more and not re.search(rf"\b(?:{_ORDER})\b", told) and bool(
        _EMPTY.sub("", told + " ").strip())
