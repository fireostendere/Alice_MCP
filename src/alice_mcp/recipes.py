"""«Рецепт борща»: Claude writes it down once, and «Вега» leads through it step by step
(docs/SMART_HOME.md).

Only the words of the dish leave the home, or those of what there is to cook of. A recipe comes back
as data, lies in one private file from then on and is the same the next time, without the internet,
too. The one that is open belongs to the home: it waits while other things are asked for, outlives a
restart and goes on in another room. `Satellite.play` leads an exchange about it, as it does a game.
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, wait
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from alice_mcp import alarms, claude, internet, moments, music, station_commands
from alice_mcp.encyclopedia import stem

MOST = 50  # Recipes, the newest ones.
RECENT_S = 300.0  # So long after a step «дальше» is no word for the music that sounded with it,
OPEN_S = 3 * 3600.0  # and so long it means the recipe where no music plays.
TOLD_S = 600.0  # For so long «повтори» is about whatever she has said last.
HEAD_S, WHOLE_S = 25.0, 45.0  # Nobody waits longer for its beginning and for its steps.
TIMED_S = range(60, 24 * 3600 + 1)  # For such a while she offers a timer.

WRITING = "Сейчас запишу рецепт."
MORE = "Секунду, дописываю."
LATE = "Рецепт ещё пишется. Спросите через минуту."
FAILED = "Не получилось записать рецепт. Попросите ещё раз."
FINE = "Хорошо."
OVER = "Это был последний шаг. Приятного аппетита!"
CLOSED = "Сейчас ни один рецепт не открыт. Скажите, что готовим."
# A model is told all of this, too, but that is not to hang on a model alone.
HEATED = "Внутри мясо должно прогреться до 75 градусов: сок прозрачный, мякоть не розовая."

WRITE = """Ты пишешь рецепт для голосовой помощницы на кухне. Его читают вслух по одному шагу
человеку, у которого заняты руки и нет перед глазами экрана. Пиши по-русски, просто и точно, на
«вы». Числа цифрами, единицы словами: «2 столовые ложки», «180 градусов»; дроби и число 1 словами:
«полстакана», «полторы ложки», «одну морковь». Никакой разметки, скобок, сокращений и ссылок.

title — название блюда в именительном падеже: «Борщ», «Плов с курицей».
why — только если просят придумать блюдо из продуктов: одно короткое предложение, почему именно оно.
Иначе пусто.
portions — на сколько порций. Не сказано — сколько для этого блюда обычно.
minutes — сколько минут пройдёт от начала до подачи вместе с ожиданием.
products — всё, что понадобится, вместе с солью, водой и маслом, в порядке, в каком берут. name —
одно слово, при нужде с прилагательным перед ним, в именительном падеже, с маленькой буквы: «мука»,
«сливочное масло», «куриное филе». amount — точное количество: «300 граммов», «2 штуки»; «по вкусу»
только о соли и специях.
steps — по порядку, обычно от 5 до 14. text — одно дело в одном-двух коротких предложениях, до 150
знаков: его запоминают на слух. Сколько чего класть, говори в том шаге, где это кладут. Духовку вели
разогреть заранее, долгое ставь раньше, а пока оно готовится, вели делать остальное. Не нумеруй шаги
и не пиши «следующий шаг». seconds — сколько секунд надо ждать в этом шаге, если надо: варить,
печь, настаивать; столько же скажи и в text. Если можно от и до, бери меньшее и скажи, как
проверить готовность. Ждать не надо — 0. timer — что в это время готовится, одно-два слова в
винительном падеже: «бульон», «рис», «пирог». Иначе пусто.

Готовить по рецепту должно быть безопасно. Говори об этом в том самом шаге, где это важно, и не
откладывай на конец:
- Птица, фарш и свинина готовы при 75 градусах внутри, когда сок прозрачный, а мякоть не розовая;
рыба — когда она легко расслаивается.
- Остаётся яйцо сырым или жидким — скажи, что такое не дают детям, беременным и пожилым.
- Лесные грибы сначала отваривают не меньше 20 минут и воду сливают. Сухую фасоль замачивают и
кипятят не меньше 10 минут.
- Мясо и рыба маринуются в холодильнике. Маринад от сырого мяса не подают, не прокипятив.
- Заготовки: верные соль, сахар, уксус и время стерилизации. Грибы, мясо, рыбу и овощи без уксуса
дома в банках не закрывают: дай вместо этого рецепт для холодильника и скажи, сколько это хранится.

Если сказано, из чего готовить, бери только это и то, что есть на любой кухне: соль, перец, сахар,
воду, растительное масло. Больше не добавляй ничего, даже лука, муки и яиц: их может не быть. Не
хватает на привычное блюдо — выбери попроще. Не всё названное обязано пойти в дело.

Слова записаны на слух и могут быть с ошибками. Если это совсем не еда или есть это опасно, оставь
products и steps пустыми, а в why одним предложением скажи почему."""


def _object(**fields: Any) -> dict[str, Any]:
    return {"type": "object", "properties": fields, "required": [*fields],
            "additionalProperties": False}


_TEXT, _NUMBER = {"type": "string"}, {"type": "integer"}
# They are written in this order: with the first step all is there that is said at first.
FORM = _object(
    title=_TEXT, why=_TEXT, portions=_NUMBER, minutes=_NUMBER,
    products={"type": "array", "items": _object(name=_TEXT, amount=_TEXT)},
    steps={"type": "array", "items": _object(text=_TEXT, seconds=_NUMBER, timer=_TEXT)})

_IDLE = (r"(?:(?:а|и|ну|так|все|вега|vega|пожалуйста|хорошо|ладно|ок|окей|отлично|спасибо|да|теперь"
         r"|тогда|давай|давайте|скажи|подскажи|напомни) )*")
_ALSO = r"(?: (?:пожалуйста|вега|уже|там|теперь|спасибо))*"
# What is asked for, and what one wants to do.
_WANTS = (r"(?:(?:а|и|ну|так|вега|пожалуйста|скажи|подскажи|расскажи|объясни|покажи|напомни|найди"
          r"|найти|нибудь"
          r"|дай|научи|помоги|помогите|давай|давайте|хочу|хотим|хочется|хотел|хотела|хотели|бы|надо"
          r"|нужно|можешь|можно|будем|буду|начнем|начинаем|ты|я|мы|мне|нам|меня|нас|сегодня|вместе"
          r"|с тобой|знаешь|нужен|нужны|дать|включи|открой|прочитай|поищи|запиши|есть|какой|у тебя"
          r"|самый|простой|хороший|вкусный|быстрый|правильно|придумай|посоветуй|предложи) )")
_HOW = r"как(?: (?:правильно|лучше|вкусно|быстро|просто|мне|нам|можно|надо|нужно))*"
_COOK = (r"(?:(?:при)?готов(?:ить|им|лю|ят|ится|ятся)|(?:с|от)?вар(?:ить|им|ю|ят|ится|ятся)"
         r"|(?:ис|за)?печь|(?:ис|за)?печем|(?:за|вы)?пека(?:ть|ем|ют)|пекут(?:ся)?|печется"
         r"|(?:по|об|за)?жар(?:ить|им|ю|ят|ится|ятся)|(?:по)?туш(?:ить|им|ат|ится|атся)"
         r"|(?:за|по)?сол(?:ить|им|ят|ятся)|(?:за)?маринов(?:ать)|(?:за)?марину(?:ем|ют|ется|ются)"
         r"|(?:за)?квас(?:ить|им|ят)|(?:за)?копт(?:ить|им|ят))")
_MAKE = r"(?:(?:с)?делать|сделаем|сделаю|делают(?:ся)?|делается|(?:за)?месить|(?:с)?лепить|слепим)"
_NEEDED = r"(?:нужн[оаы]|нужен|надо|понадоб[ия]тся|потребу[ею]тся)"
_MEAL = r"(?: (?:сегодня )?на (?:завтрак|обед|ужин|полдник|десерт|перекус|праздник))?"
# «Как сделать» is asked of anything: only with these it is a recipe.
_FOOD = re.compile(
    r"\b(?:салат|суп|борщ|щ(?:и|ей)\b|ух[аиу]\b|тест[оа]\b|пицц|сырник|блин|олад|панкейк|вафл|кекс|торт"
    r"|пирог|пирож|печень|тирамису|чизкейк|десерт|крем\b(?! для)|соус|майонез|кетчуп|котлет"
    r"|фрикадел|тефтел|пельмен|вареник|хинкал|мант[ыо]|плов|рис(?:а|ом)?\b|каш[аеиу]|омлет|яичниц"
    r"|пюре|картош|картоф|макарон|паст[аеуы]\b|лазань|ризотт|карбонар|рагу|гуляш|шашлык|стейк|мяс"
    r"|кур(?:иц|ин|оч)|рыб|лосос|семг|фарш|творог|йогурт|компот|кисел|морс\b|лимонад|квас"
    r"|глинтвейн|смузи|коктейл|какао|варень|джем\b|повидл|закуск|бутерброд|сэндвич|бургер|шаурм"
    r"|хумус|гуакамоле|оливье|винегрет|цезар|холод(?:ец|ца|ник)|заливн|окрошк|ролл|суши\b|хлеб"
    r"|булоч|багет|лепеш|хачапур|чебурек|сыр(?:а|ом)?\b|запеканк|манник|шарлотк|желе\b|мусс"
    r"|морожен|конфет|зефир|мармелад|гренк|драник|сациви|лобио|долм|голубц|фалафел|кимчи|рамен"
    r"|рататуй|жюльен|безе\b|меренг|глазур|бисквит|эклер|круассан|пунш|сбитень|ча[йя]\b|кофе\b|латте"
    r"|капучино|сироп|маринад|икр|карри|бефстроганов|бульон|наггетс|чипс|попкорн|тост|кефир|молок"
    r"|яиц|яйц|овощ|кабач|баклаж|тыкв|капуст|морков|свекл|яблок|банан|ягод|греч|чечевиц|фасол"
    r"|горох|гриб|говядин|свинин|индейк|утк|креветк|кальмар|тунц|тунец|сметан|сливк|мук[аиу]\b"
    r"|помидор|огур|рассольник|солянк|харчо|свекольник|паэль|сарм|аджик|лагман|самс[аыу]\b|беляш"
    r"|кулич|пряник|пончик|паштет|рулет|буженин)")
# What is cooked or prescribed, too, but never eaten, and what says nothing about a dish.
_NOT = re.compile(
    r"\b(?:стал[ьи]|металл|забор|решетк|чугун|труб[аыу]?\b|мыл[ао]|свеч|кле[йя]|подар|доклад|речь"
    r"|презентац|урок|экзамен|комнат|машин|сюрприз|документ|почв|грядк|майнкрафт|игр[аеуы]|врач"
    r"|лекарств|антибиотик|таблет|аптек|работа|устроен|очк|счаст|успех|любви|молодост|долголет|красот"
    r"|рук(?!ол)|лиц[аоу]?\b|завтра|утром|вечером|через)"
    r"|^(?:(?:что|чего|больше|не|сначала|заново|на котором)\b.*"
    r"|(?:завтрак|обед|ужин)\w{0,2}\b(?! (?:из|с) ).*"
    r"|(?:е[дс]\w+|поесть|покушать|блюд\w+|рецепт\w*|вкусно\w*)(?: на \w+)?)$")
_NO_NOTE = r"(?!(?:\w+ )*напомни )"  # «Напомни сварить яйца».
_DISHES = [(re.compile(way), always) for way, always in (
    (rf"{_WANTS}*рецепт\w*(?: (?:приготовления|блюда|у|для))? (.+)", True),
    (rf"{_WANTS}*{_HOW} {_COOK} (.+)", True),
    (rf"{_NO_NOTE}{_WANTS}+{_COOK} (.+)", True),
    (r"(?:вега )?(?:приготовим|сварим|испечем|пожарим|запечем|потушим) (.+)", True),
    (r"(?:(?:вега|давай) )*приготовь(?:те)? (?:со мной|с нами)(?: вместе)? (.+)", True),
    (rf"{_WANTS}*{_HOW} {_MAKE} (.+)", False),
    (rf"{_NO_NOTE}{_WANTS}+{_MAKE} (.+)", False),
    (rf"{_WANTS}*что {_WANTS}*{_NEEDED} для (?:приготовления )?(.+)", False))]
_WHAT = (r"(?:что|чего|какое блюдо)(?: (?:бы|мне|нам|можно|вкусного|простого|быстрого|такого"
         r"|нибудь|лучше))*")
_HAVE = (r"(?:у (?:меня|нас) )?(?:(?:тут|дома|только) )*(?:есть|остал(?:ся|ась|ось|ись))"
         r"(?: только)?")
_OF_IT = r"(?: из (?:этого|них|него|нее))?"
_MADE_OF = [(re.compile(way), always) for verb, always in ((_COOK, True), (_MAKE, False))
            for way in (
    rf"{_WANTS}*{_WHAT} {verb}{_MEAL}(?: \w+ого)? из (.+?){_MEAL}",
    rf"{_WANTS}*{_WHAT} {verb}{_MEAL} если {_HAVE} (.+?){_MEAL}",
    rf"(?:(?:а|ну|вега) )*{_HAVE} (.+?) (?:а )?{_WHAT}{_OF_IT} {verb}{_OF_IT}{_MEAL}",
    rf"(?:(?:а|ну|вега) )*из (.+?) {_WHAT} {verb}{_MEAL}",
    rf"{_WANTS}+{verb}{_MEAL} (?:что|чего) (?:нибудь|то)(?: \w+ое)?{_MEAL} из (.+?){_MEAL}")]
# «Рецепт», «рецепт нас»: what dish it is about was not said, or not heard.
_BARE = re.compile(rf"{_WANTS}*рецепт\w*(?: \w{{1,3}})*{_ALSO}|{_WANTS}+"
                   rf"(?:{_COOK} )?(?:что (?:нибудь|то) )?(?:вкусн\w+ )?{_COOK}"
                   r"(?: что (?:нибудь|то))?(?: вкусн\w+)?")
_PEOPLE = {word: count for count, word in enumerate(
    "одного двоих троих четверых пятерых шестерых семерых восьмерых девятерых десятерых".split(),
    1)}
_FOR = re.compile(
    rf" ?\b(?:на|для) (?:(?P<people>{'|'.join(_PEOPLE)})(?: человек\w*)?"
    rf"|(?P<number>{moments.COUNT}) (?:человек\w*|персон\w*|порци\w+|гост\w+|едок\w*))(?!\w)")

_PRODUCTS = r"(?:продукт|ингредиент)\w*"
_RECIPE = r"(?:рецепт\w*|готовк\w+)"
_STEP = r"(?:шаг\w*|пункт\w*)"
_PUTS = r"(?:добавь|запиши|внеси|занеси|допиши|докупи|закинь)"
_LIST = r"(?: (?:в|на) (?:список(?: покупок)?|покупки))?"
_LACK = r"(?:нет|нету|не хватает)"
_SAY = (r"(?:еще раз|последнее|повтори(?:те)?|не (?:расслыша|услыша|поня)л[аи]?"
        r"|что ты (?:сейчас )?сказала)")
# Somebody has done what she has said.
_DID = (r"(?:(?:с|до)дела|закончи|(?:по|на)реза|(?:по)?чисти|(?:по|на|за)ли|(?:пере)?меша|положи"
        r"|добави|постави|посоли|засыпа)л[аи]?")
(NEXT, BACK, AGAIN, BEGIN, ANEW, TIMER, WHERE, LEFT, NEEDS, AMOUNT, BUYS, LACKS, GOES_ON,
 ENDS) = range(14)
# What may be said about the open recipe, and whether that is said of music and other things, too:
# then it is about the recipe only while nothing else has sounded since.
_ORDERS = [(order, shared, re.compile(f"{_IDLE}(?:{way}){_ALSO}")) for order, shared, way in (
    (NEXT, True, rf"(?:(?:что|там|я|мы|все|это|поехали|пошли|идем|едем|читай) )*(?:дальше|готово"
                 rf"|следующ(?:ий|ее)|продолжа(?:й|ем)|{_DID})"
                 r"(?: (?:что|там|дальше|делать|делаем|потом|следующий))*"
                 r"|что (?:теперь|(?:там )?потом|делать(?: (?:дальше|теперь|потом))?)"
                 r"|(?:теперь|потом) что"),
    (NEXT, False, rf"(?:(?:какой|переходи к|перейди к|на|что) )?следующ\w+ {_STEP}"
                  rf"|(?:дальше|следующее|что дальше) по {_RECIPE}"),
    (BACK, True, r"(?:верни |вернись |вернемся )?назад|предыдущ(?:ий|ее)"
                 r"|что было (?:до этого|раньше|перед этим)"),
    (BACK, False, rf"(?:(?:вернись|вернемся|перейди|на|к|какой был|что было) )*"
                  rf"(?:предыдущ|прошл)\w+ {_STEP}"
                  rf"|(?:(?:вернись|вернемся|на|один) )*{_STEP} назад"),
    (AGAIN, True, rf"(?:(?:я|{_SAY}) )*{_SAY}"),
    (AGAIN, False, rf"(?:повтори|прочитай|прочти) (?:(?:последний|этот|текущий|еще раз) )*{_STEP}"
                   r"(?: еще раз)?|повтори что (?:надо |нужно )?делать"),
    (BEGIN, True, r"начина(?:ем|й)(?: готовить)?|начнем|начали|поехали|приступ(?:им|аем)"),
    (ANEW, True, r"(?:(?:начни|начнем|начинай|начинаем) )?(?:с ?начала|заново)"),
    (ANEW, False, rf"(?:(?:вернись|вернемся|перейди|к|на) )*перв\w+ {_STEP}"
                  rf"|(?:(?:начни|начнем|начинай) )?{_RECIPE} (?:сначала|заново)"
                  rf"|(?:начни|начнем|начинай) {_RECIPE}"),
    (TIMER, True, r"(?:поставь|ставь|заведи|включи|засеки) (?:таймер|время)|(?:по)?ставь"),
    (WHERE, True, r"(?:где|на чем) мы (?:остановились|сейчас)"),
    (WHERE, False, rf"(?:на )?как(?:ой|ом)(?: (?:сейчас|это|у нас|мы))* {_STEP}"
                   r"(?: (?:сейчас|у нас|мы))?"),
    (LEFT, False, rf"сколько (?:(?:там|еще|всего|у нас|осталось) )*{_STEP}"
                  r"(?: (?:осталось|еще|всего|впереди))*"),
    (NEEDS, True, rf"что(?: (?:мне|нам|еще|там))* {_NEEDED}(?: (?:мне|нам|купить|из продуктов))*"),
    (NEEDS, False, rf"(?:какие|что за|сколько)(?: (?:там|мне|нам|еще|{_NEEDED}))* {_PRODUCTS}"
                   rf"(?: (?:{_NEEDED}|там|мне|нам|в рецепте|для рецепта))*|что входит в рецепт"
                   r"|(?:(?:назови|перечисли|повтори|прочитай|расскажи|скажи|список|все|еще раз) )*"
                   rf"{_PRODUCTS}(?: (?:для|из) рецепта)?|список покупок для рецепта"
                   rf"|что(?: (?:мне|нам))? {_NEEDED}(?: купить)? (?:для|по) рецепт[ау]"),
    (BUYS, True, rf"{_PUTS} (?:это все|все это|все){_LIST}|{_PUTS} что {_NEEDED} купить"),
    (BUYS, False, rf"{_PUTS}{_LIST} (?:все )?{_PRODUCTS}(?: (?:из|для|по) рецепт[ау])?{_LIST}"),
    (LACKS, False, rf"(?:у (?:меня|нас) )?(?:(?:чего )?{_LACK}(?: то)? {_PUTS}{_LIST} (.+?)"
                   rf"|{_LACK} (.+?) {_PUTS}(?: (?:их|его|ее|это|все))?){_LIST}"
                   rf"|{_PUTS}{_LIST} (?:недостающее|чего {_LACK}) (.+?){_LIST}"),
    (GOES_ON, False, r"(?:продолж(?:и|ай|аем|им)|верн(?:ись|емся) к|что там с|открой) (?:наш\w* )?"
                     rf"(?:{_RECIPE}|готовить)(?: (?:на котором|где) (?:мы )?остановил\w+)?"
                     r"|готовим дальше"),
    # Of «закрой» the recognizer makes «закой» and «такой».
    (ENDS, False, r"(?:стоп|хватит|закрой|[зт]акой|закончи|выключи|останови|убери|отмени|заверши"
                  rf"|забудь|прекрати) (?:этот )?{_RECIPE}|готовить (?:хватит|закончили)"
                  r"|(?:я |мы )?(?:хватит|закончил[аи]?|перестань|больше не буд\w+) готовить"
                  rf"|{_RECIPE} (?:больше )?не (?:нужен|нужно|надо)"
                  r"|(?:(?:я|мы|все) )*приготовил[аи]?(?: все)?|(?:блюдо|еда) готов[оа]"))]
_AMOUNT = re.compile(rf"{_IDLE}(?:сколько (.+)|(\w+(?: \w+)?) сколько(?: {_NEEDED})?)")
# What is said beside the thing that is to be measured, and what only a cook says.
_PUT = frozenset("класть положить добавить добавлять лить налить сыпать насыпать рецепте".split())
_BESIDE = _PUT | frozenset(
    "там нужно нужна нужны надо всего еще туда в по рецепту же уже мне нам брать взять пожалуйста"
    " грамм граммов ложек ложки стаканов штук миллилитров литров килограммов щепоток".split())
# Replies to what she asks.
_YES = re.compile(rf"{_IDLE}(?:да|ага|угу|давай|конечно|можно|хорошо|ладно|поставь|ставь|нужен"
                  rf"|нужно|ок|окей)(?: (?:да|таймер|конечно|поставь|ставь|его|мне))*{_ALSO}")
_NO = re.compile(
    rf"{_IDLE}(?:(?:нет|неа|не (?:надо|нужно|нужен|сейчас|ставь|хочу|буду)|пока|потом|позже|стоп"
    r"|хватит|отмена|сам[аи]?|спасибо|таймер|готовить|поставлю|начну)(?: |$))+")
_NAMES = re.compile(rf"{_IDLE}(?:(?:сначала|лучше) )*(?:назови|назвать|называй|перечисли|прочитай"
                    rf"|какие|скажи)(?: (?:{_PRODUCTS}|их|все|мне|сначала))*{_ALSO}")
_BEGINS = re.compile(
    rf"{_IDLE}(?:(?:нет|не надо|не нужно|сразу|да|лучше|сам[аи]?|знаю|называть) )*"
    r"(?:начина(?:ем|й|йте)|начн(?:ем|и)|начать|начали|поехали|приступ(?:им|аем|ай)|готовим"
    rf"|готовить|к (?:первому )?(?:делу|шагу)|готов[аы]?){_ALSO}")
_REFUSED = re.compile(r"^(?:(?:нет|не надо|не нужно|спасибо) )+")
# What the model may take although nobody has named it.
_STAPLES = re.compile(r"(?:\w+ )?(?:соль|сахар|вода|кипяток)|(?:(?:черный|молотый) )*перец"
                      r"|(?:(?:растительное|подсолнечное) )?масло")
_WATER = re.compile(r"\b(?:вод[аы]|кипят)")
# Meat that makes ill if it is not done, and how one is told that it is.
_RAW = re.compile(r"^(?!.*(?:бульон|яйц|яиц|копчен|консерв))"
                  r".*\b(?:кури|цыпл|индей|индюш|ут(?:к|ин)|гус[ьяеи]|перепел|свин|фарш)")
_DONE = re.compile(r"\b7\d градус|\bсок\w*\b[^.]{0,40}прозрачн|прозрачн\w+ сок|не розов")
_HEAT = re.compile(r"\b(?:с|от|до|по|под|об|за|вы)?(?:вар[иья]|жар|туш|пек|печ|кип|том[ия])")


class Station(Protocol):
    station_id: str
    hush: threading.Event
    uttered: tuple[str, float]
    chatting: bool  # With Claude.
    nameless: threading.Thread | None
    music: music.Music | None

    @property
    def late(self) -> bool: ...
    def kept(self, said: str) -> str | None: ...
    def through(self, words: str, *, quiet: bool = False) -> str | None: ...


class Dish(NamedTuple):
    """What somebody wants to cook, as it was said: a dish, or what there is to make one `of`."""
    words: str
    of: bool = False
    portions: int = 0  # None were named.

    @property
    def key(self) -> str:
        """The same in every case and order of the words."""
        return "из " * self.of + _key(self.words)


@dataclass(frozen=True)
class Recipe:
    key: str  # Of the words that it was asked for with.
    title: str
    why: str
    portions: int
    minutes: int
    products: list[list[str]]  # Name and amount.
    steps: list[tuple[str, int, str]]  # Text, seconds to wait, what a timer is for.


@dataclass(frozen=True)
class Place:
    """Where somebody is in the open recipe."""
    key: str
    portions: int
    step: int = -1  # It has not begun yet.
    said: float = 0.0  # When, where and whether music sounded there.
    station: str = ""
    sounded: bool = False


class _Draft:
    """A recipe that is being written."""

    def __init__(self, dish: Dish) -> None:
        self.dish = dish
        self.head: Future[Recipe] = Future()  # All but its steps.
        self.whole: Future[Recipe] = Future()


Told = tuple[str, str]  # What she says, and what she asks with that, if anything.


def _words(text: str) -> str:
    return " ".join(alarms._words(text))


def _key(words: str) -> str:
    return " ".join(sorted({stem(word) for word in alarms._words(words) if word != "и"}))


def asked(words: str) -> Dish | None:
    """What somebody wants to cook who says this, None if it is about something else."""
    people, portions = _FOR.search(words), 0
    if people:
        words = " ".join((words[:people.start()] + words[people.end():]).split())
        count = people["number"]
        portions = _PEOPLE.get(people["people"] or "") or round(
            float(moments.NUMBERS.get(count, count)))
    words = re.sub(r"(?: (?:пожалуйста|вместе|со мной|с тобой|вега|дома|сегодня))+$", "", words)
    for ways, of in (_MADE_OF, True), (_DISHES, False):
        for way, always in ways:
            if (found := way.fullmatch(words)) is None:
                continue
            what = found[1]
            if (len(what.split()) < 12 and not _NOT.search(what) and (_FOOD.search(what) or always
                    and re.search(r"\w{4}", what))):  # «Рецепт нас» is not worth writing down.
                return Dish(what, of, portions)
    return None


def _order(words: str) -> tuple[int, bool, str]:
    """What these words want of an open recipe, whether others know them, too, and the things that
    they name. Below zero for nothing."""
    for order, shared, way in _ORDERS:
        if found := way.fullmatch(words):
            return order, shared, next(filter(None, found.groups()), "")
    if found := _AMOUNT.fullmatch(words):
        return AMOUNT, False, " ".join(
            word for word in (found[1] or found[2]).split() if word not in _BESIDE)
    return -1, False, ""


def _same(one: str, other: str) -> bool:
    """«Картошки» and «картофель», «курицы» and «куриное»."""
    one, other = (word.replace("яиц", "яйц") for word in (one, other))
    size = 4 if one.startswith("кури") else 5
    return stem(one) == stem(other) or len(one) >= size <= len(other) and one[:size] == other[:size]


def _meant(thing: str, products: list[list[str]]) -> list[list[str]]:
    """The products that all of these words fit."""
    return [each for each in products if thing and all(
        any(_same(word, name) for name in alarms._words(each[0])) for word in thing.split())]


def _read(key: str, data: dict[str, Any], whole: bool) -> Recipe:
    """That as a recipe. Fails if it is none: a schema knows nothing of what makes sense."""
    def clean(text: object, most: int, end: str = "") -> str:
        text = claude._plain(str(text)).rstrip(".").strip()
        if len(text) > most:
            raise ValueError("too long")
        return text + end * (text[-1:].isalnum())

    products = [[clean(each["name"], 60), clean(each["amount"], 60)] for each in data["products"]]
    steps = [(clean(each["text"], 500, "."), int(each["seconds"]), _for(clean(each["timer"], 60)))
             for each in data["steps"]] if whole else []
    recipe = Recipe(key, clean(data["title"], 80), clean(data["why"], 300, "."),
                    int(data["portions"]), int(data["minutes"]), products, steps)
    if not products and not steps and recipe.why:
        return recipe  # That is nothing to eat, and she says so.
    if not (recipe.title and 0 < recipe.portions < 100 and 0 < recipe.minutes <= 30 * 1440
            and 0 < len(products) <= 40 and all(map(all, products))) or whole and not (
                0 < len(steps) <= 40 and all(text for text, *_ in steps)):
        raise ValueError("no recipe")
    return _heated(recipe) if whole else recipe


def _for(what: str) -> str:
    """What a timer is for, if it can be said with it."""
    return what.lower() if re.fullmatch(r"[а-яёА-ЯЁ-]+(?: [а-яёА-ЯЁ-]+){0,2}", what) else ""


def _heated(recipe: Recipe) -> Recipe:
    """With how hot such meat has to be, where it cooks longest, if the model has not said so."""
    if not any(_RAW.search(_words(name)) for name, _ in recipe.products) or any(
            _DONE.search(text.lower()) for text, *_ in recipe.steps):
        return recipe
    at = max(range(len(recipe.steps)), key=lambda each: (
        bool(_HEAT.search(recipe.steps[each][0].lower())), recipe.steps[each][1], each))
    text, seconds, what = recipe.steps[at]
    return replace(recipe, steps=[*recipe.steps[:at], (f"{text} {HEATED}", seconds, what),
                                  *recipe.steps[at + 1:]])


def overview(recipe: Recipe, dish: Dish | None = None) -> str:
    """What one wants to know before one begins. Of what there is at home: also what it takes that
    nobody has named."""
    more = [name for name, _ in recipe.products if not _STAPLES.fullmatch(_words(name)) and not any(
        _same(word, each) for word in alarms._words(dish.words) for each in alarms._words(name))
            ] if dish and dish.of else []
    portions = moments._counted(recipe.portions, "порцию порции порций", True)
    return " ".join(filter(None, (
        recipe.why if dish and dish.of else "", f"{recipe.title}, на {portions}.",
        f"Займёт {moments.length(recipe.minutes * 60)}, понадобится {_counted(recipe.products)}.",
        f"Кроме названного нужно: {', '.join(more)}." if more else "", "Назвать или начинаем?")))


def _counted(products: Sequence[object]) -> str:
    return moments._counted(len(products), "продукт продукта продуктов", False)


def listed(recipe: Recipe) -> str:
    return " ".join(f"{name[:1].upper()}{name[1:]}: {amount}." for name, amount in recipe.products)


class Recipes:
    """Those of one home."""

    def __init__(self, path: Path, writer: claude.Claude | None, log: Callable[..., None],
                 now: Callable[[], float] = time.time) -> None:
        self.path, self.writer, self.log, self.now = path, writer, log, now
        self.lock = threading.RLock()
        self.kept: list[Recipe] = []
        self.places: dict[str, Place] = {}  # By the station where somebody cooks.
        self.drafts: list[_Draft] = []
        try:
            data = json.loads(path.read_text())
            self.kept = [Recipe(**{**each, "steps": [(str(text), int(seconds), str(what)) for
                                                     text, seconds, what in each["steps"]]})
                         for each in data["recipes"]]
            self.places = {each["station"]: Place(**each) for each in data["open"]}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError):
            log("unreadable", file=path.name)
            with contextlib.suppress(OSError):  # The next recipe must not take its place.
                path.replace(path.with_suffix(".unreadable"))

    def wish(self, words: str, station: Station) -> Cooking | None:
        """What is to be done about these, None if they are about something else. To look at it does
        nothing yet."""
        if dish := asked(words):
            if self.found(dish) is None and self.drafted(dish) is None and (
                    self.writer is None or station.late
                    or threading.current_thread() is station.nameless):  # Nobody else hears of it.
                return None
            return Cooking(self, station, lambda cooking: cooking.opens(dish))
        recipe = self.recipe(station)
        if _BARE.fullmatch(_FOR.sub("", words)):
            if recipe is not None:
                return Cooking(self, station, lambda cooking: cooking.does(GOES_ON))
            return None if self.writer is None or station.late or (
                threading.current_thread() is station.nameless) else Cooking(
                    self, station, lambda _: ("Какого блюда?", "dish"))
        order, shared, things = meant(words, recipe)
        if order < 0 or recipe is None and order != GOES_ON:
            return None
        if order not in {GOES_ON, ENDS} and not self.mine(order, shared, words, station):
            return None
        return Cooking(self, station, lambda cooking: cooking.does(order, things))

    def mine(self, order: int, shared: bool, words: str, station: Station) -> bool:
        """Whether that is about the recipe: «дальше» goes on with what has sounded last."""
        place, recipe = self.place(station), self.recipe(station)
        if place is None or recipe is None or self.now() - place.said > OPEN_S:
            return False
        if not shared:
            return True
        ago = self.now() - place.said
        if station.station_id != place.station or station.chatting:
            return False
        if order == TIMER and not (ago < RECENT_S and place.step >= 0
                                   and recipe.steps[place.step][1] in TIMED_S):
            return False
        if order == AGAIN:
            told, when = station.uttered
            return (time.monotonic() - when > TOLD_S
                    or told.endswith((FINE, step_of(recipe, place.step)[0])))
        if station.music is not None and station.music.playing:
            return ago < RECENT_S and place.sounded
        # A pause ends with «продолжай», too, and a book goes on with «читай дальше».
        return ago < RECENT_S or not re.search("продолж|читай", words)

    def place(self, station: Station) -> Place | None:
        """Where somebody is who speaks there, or has gone there from another room."""
        places = self.places
        here = places.get(station.station_id)
        return here if here and self.now() - here.said < OPEN_S else max(
            places.values(), key=lambda each: each.said, default=None)

    def recipe(self, station: Station) -> Recipe | None:
        """The open one. Who reads the microphone asks that, too, and waits for no lock: one that
        has just been written is in both lists for a moment, and never in neither."""
        begun = [draft.head.result() for draft in self.drafts if _done(draft.head)]
        place = self.place(station)
        return next((each for each in reversed([*begun, *self.kept]) if place and (
            each.key, each.portions) == (place.key, place.portions)), None)

    def found(self, dish: Dish) -> Recipe | None:
        """One of that name for so many, if it was written before."""
        names = {dish.key} if dish.of else {dish.key, *(
            each.key for each in self.kept if _key(each.title) == dish.key)}
        return next((each for each in reversed(self.kept) if each.key in names
                     and dish.portions in {0, each.portions}), None)

    def drafted(self, dish: Dish) -> _Draft | None:
        return next((draft for draft in self.drafts
                     if (draft.dish.key, draft.dish.portions) == (dish.key, dish.portions)), None)

    def goes(self, was: Place | None, place: Place | None = None) -> None:
        """Who `was` there is at this `place` from now on, or nobody cooks that any more."""
        with self.lock:
            self.places = {at: each for at, each in self.places.items() if was is None or (
                each.key, each.portions) != (was.key, was.portions)} | (
                    {place.station: place} if place else {})
            self.save()

    def save(self) -> None:
        if not alarms.saved(self.path, {
                "recipes": [asdict(each) for each in self.kept],
                "open": [asdict(each) for each in self.places.values()]}):
            self.log("not saved", file=self.path.name)

    def write(self, dish: Dish) -> _Draft:
        """Begins with it, or goes on with what was begun before."""
        with self.lock:
            if (draft := self.drafted(dish)) is None:
                draft = _Draft(dish)
                self.drafts = [*self.drafts, draft]
                assert self.writer is not None
                self.writer.pool.submit(self._write, self.writer, draft)
            return draft

    def _write(self, writer: claude.Claude, draft: _Draft) -> None:
        dish, began, head_s = draft.dish, time.monotonic(), 0.0
        asks = f"{'Придумай блюдо из того, что есть' if dish.of else 'Блюдо'}: {dish.words}."
        if dish.portions:
            asks += f" Порций: {dish.portions}."
        error: Exception = ValueError("not written")
        for _ in range(claude.TRIES):
            try:
                for data, over in writer.data(WRITE, asks, FORM):
                    if over:
                        recipe = _read(dish.key, data, True)
                    elif data.get("products") and "steps" in data and not draft.head.done():
                        head_s = round(time.monotonic() - began, 1)
                        draft.head.set_result(_read(dish.key, data, False))
            except Exception as failure:  # No internet, no means left, or no sense in it.
                error = failure
                if draft.head.done() or writer.lost:
                    break  # Another one would not fit to what she has said of this one.
                continue
            self.log("recipe", portions=recipe.portions, products=len(recipe.products),
                     steps=len(recipe.steps), head_s=head_s,
                     after_s=round(time.monotonic() - began, 1))
            with self.lock:
                if recipe.steps:
                    self.kept = [*self.kept, recipe][-MOST:]
                    self.save()
                self._ended(draft)
            if not draft.head.done():
                draft.head.set_result(recipe)
            draft.whole.set_result(recipe)
            return
        self.log("no recipe", error=type(error).__name__, lost=writer.lost)
        with self.lock:
            self._ended(draft)
        for future in (draft.head, draft.whole):
            if not future.done():
                future.set_exception(error)

    def _ended(self, draft: _Draft) -> None:
        self.drafts = [each for each in self.drafts if each is not draft]

    def known(self) -> str:
        """What she can tell without the internet."""
        if not self.kept:
            return f"{internet.LOST} Нового рецепта сейчас не записать."
        names = [*dict.fromkeys(f"{each.title[:1].lower()}{each.title[1:]}"
                                for each in reversed(self.kept))][:5]
        return f"Без интернета я знаю только рецепты, которые уже рассказывала: " \
               f"{moments._listed(names)}."


def step_of(recipe: Recipe, at: int) -> Told:
    """That step of it, or what it is as a whole."""
    if at < 0:
        return overview(recipe), "names"
    text, seconds, _ = recipe.steps[at]
    last = "Последний шаг. " * (at == len(recipe.steps) - 1 > 0)
    timed = seconds in TIMED_S
    return f"{last}{text}{' Поставить таймер?' * timed}", "timer" * timed


def meant(words: str, recipe: Recipe | None) -> tuple[int, bool, str]:
    """As `_order`, but what is no product of the open recipe is asked of somebody else."""
    order, shared, things = _order(words)
    products = recipe.products if recipe else []
    if (order == AMOUNT and _PUT.isdisjoint(words.split())  # «Сколько времени».
            and not _meant(things, products)
            # «Нет, добавь громкости».
            or order == LACKS and not re.search("чего|недостающее|спис|покуп", words)
            and not any(_meant(each, products) for each in _each(things, products))):
        return -1, False, ""
    return order, shared, things


def _each(things: str, products: list[list[str]]) -> list[str]:
    """«Сливочное масло укроп и чеснок»: the recognizer writes no commas."""
    return [each for part in things.split(" и ")
            for each in ([part] if _meant(part, products) else part.split())]


def _done(future: Future[Recipe]) -> bool:
    return future.done() and future.exception() is None


class Cooking:
    """One exchange about a recipe: what she says, and what she makes of the reply."""

    play = None  # It is no joke.

    def __init__(self, book: Recipes, station: Station,
                 first: Callable[[Cooking], tuple[str | Iterator[str], str]]) -> None:
        self.book, self.station, self.first = book, station, first
        self.begun, self.asks = False, ""

    def turn(self, said: str = "") -> tuple[str | Iterator[str], bool] | None:
        """What she says to this reply, and whether she listens then. None if it was no reply but
        something for the home."""
        words = _words(said)
        if self.begun and not words:
            return "", False  # The recipe waits.
        told = self.replied(words) if self.begun else self.first(self)
        self.begun = True
        if told is None:
            return None
        text, self.asks = told
        return text, bool(self.asks)

    def replied(self, words: str) -> tuple[str | Iterator[str], str] | None:
        asks, recipe = self.asks, self.book.recipe(self.station)
        if asks == "dish" and not _NO.fullmatch(words) and (
                dish := asked(words) or _FOOD.search(words) and asked(f"рецепт {words}")
                or " " not in words and not station_commands.understood(words)
                and asked(f"рецепт {words}")):
            return self.opens(dish)
        if asks != "timer" and recipe and _BEGINS.fullmatch(words):
            return self.step(0)
        if asks == "names" and (_YES.fullmatch(words) or _NAMES.fullmatch(words)):
            return self.does(NEEDS)
        if asks and _YES.fullmatch(words):
            return self.does(TIMER) if asks == "timer" else self.step(0)
        order, _, things = meant(_REFUSED.sub("", words), recipe)  # «Нет, дальше».
        if order >= 0 and recipe:
            return self.does(order, things)
        if _NO.fullmatch(words):
            return "Хорошо, рецепт подождёт." if asks in {"names", "begin"} else FINE, ""
        return None

    def opens(self, dish: Dish) -> tuple[str | Iterator[str], str]:
        if (recipe := self.book.found(dish)) is not None:
            self.goes(recipe, -1)
            return overview(recipe, dish), "names"

        def told(recipe: Recipe) -> Told:
            if not recipe.products:
                return recipe.why, ""
            self.goes(recipe, -1)
            return overview(recipe, dish), "names"

        return self.written(self.book.write(dish).head, WRITING, HEAD_S, told), "names"

    def written(self, recipe: Future[Recipe], first: str, seconds: float,
                then: Callable[[Recipe], Told]) -> Iterator[str]:
        """Says that it is being written, and goes on as soon as so much of it is there."""
        hush, late = self.station.hush, time.monotonic() + seconds
        if not recipe.done():
            yield first
        while not wait([recipe], 0.1).done:
            if hush.is_set():
                return
            if time.monotonic() > late:
                self.asks = ""
                yield LATE
                return
        if recipe.exception() is None:
            text, self.asks = then(recipe.result())
            yield text
            return
        self.asks = ""
        lost = self.book.writer is not None and self.book.writer.lost
        yield self.book.known() if lost else FAILED

    def goes(self, recipe: Recipe, step: int) -> None:
        sounds = self.station.music
        place = Place(recipe.key, recipe.portions, step, self.book.now(),
                      self.station.station_id, sounds is not None and sounds.playing)
        self.book.goes(place, place)

    def step(self, at: int) -> tuple[str | Iterator[str], str]:
        recipe = self.book.recipe(self.station)
        if recipe is None:
            return FAILED, ""
        if not recipe.steps and (draft := next((
                each for each in self.book.drafts if each.dish.key == recipe.key), None)):
            return self.written(draft.whole, MORE, WHOLE_S,
                                lambda _: self._step(at)), "timer"
        return self._step(at)

    def _step(self, at: int) -> Told:
        recipe = self.book.recipe(self.station)
        if recipe is None or not recipe.steps:
            return FAILED, ""
        if at >= len(recipe.steps):
            self.book.goes(self.book.place(self.station))
            return OVER, ""
        self.goes(recipe, at)
        return step_of(recipe, at)

    def does(self, order: int, things: str = "") -> tuple[str | Iterator[str], str]:
        recipe, place = self.book.recipe(self.station), self.book.place(self.station)
        if recipe is None or place is None:
            return CLOSED, ""
        at, steps, products = place.step, len(recipe.steps), recipe.products
        if order == ENDS:
            self.book.goes(place)
            return "Хорошо, рецепт закрыт.", ""
        if order == NEEDS:
            return (listed(recipe), "") if at >= 0 else (f"{listed(recipe)} Начинаем?", "begin")
        if order == AMOUNT:
            amounts = ", ".join(": ".join(each) for each in _meant(things, products))
            return f"{amounts.capitalize() or 'Такого продукта в рецепте нет'}.", ""
        if order == BUYS:
            return self.buys([name for name, _ in products
                              if not _WATER.search(_words(name))]), ""
        if order == LACKS:
            return self.buys([*dict.fromkeys((_meant(each, products) or [[each]])[0][0]
                                             for each in _each(things, products))]), ""
        if order == NEXT or at < 0 and order in {BEGIN, ANEW}:
            return self.step(at + 1)
        if order == ANEW or order == BACK and at > 0:
            return self.step(0 if order == ANEW else at - 1)
        self.goes(recipe, at)
        if order == TIMER and at >= 0:
            _, seconds, what = recipe.steps[at]
            return self.station.kept(f"поставь таймер {f'на {what} ' * bool(what)}"
                                     f"на {moments.length(seconds)}") or "Не получилось.", ""
        text, asks = step_of(recipe, at)
        if at < 0 or order in {AGAIN, BEGIN, TIMER}:
            return text, asks
        if order == BACK:
            return f"Это первый шаг. {text}", asks
        if order == LEFT:
            left = steps - 1 - at
            return (f"Остал{'ся' if left % 10 == 1 and left != 11 else 'ось'} "
                    f"{moments._counted(left, 'шаг шага шагов', False)}." if left
                    else "Это последний шаг."), ""
        title = f"{recipe.title}, шаг" if order == GOES_ON else "Шаг"
        return f"{title} {at + 1} из {steps}. {text}", asks

    def buys(self, things: list[str]) -> str:
        """The shopping list is Home Assistant's. Between «и» and «и» it takes each as one thing."""
        told = self.station.through(f"добавь {' и '.join(things)} в список покупок", quiet=True)
        if not told:
            return "Список покупок сейчас недоступен."
        return told if len(things) < 4 or not told.startswith("Добавила") else (
            f"Добавила в список покупок {_counted(things)}.")
