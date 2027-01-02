"""What nobody at home understands, Anthropic's Claude is asked, and «Вега» says what it answers.

Only the words of such a phrase leave the home, with the last answers that she had from there: no
sound, no names, nothing that the home knows. A small model is asked once what is to be done. It
names the home's own commands that the phrase may mean, keeps silent if that was hardly said to her,
leaves it to Alice if it is hers, or looks for what is new with the home's own SearXNG. If it is a
question, a middle one that knows more has begun to answer it meanwhile, and the first sentence is
said while the others are still being written. Whatever needs some thought is left to the large one,
and so are the tales, the poems and the recipes (recipes.py).
"""

from __future__ import annotations

import importlib
import json
import re
import threading
import time
import urllib.request
from collections.abc import Callable, Generator, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager, suppress
from datetime import datetime
from itertools import chain
from typing import Any
from urllib.parse import urlencode

from alice_mcp import internet, remarks, router, signs

# The small one costs a twentieth of a cent, the middle one a fifth. Of 38 questions about details
# the small one got 13 wrong, whatever it was told to do, and the middle one none; half had its
# first sentence after 0.8 s, the small one's own after 0.9 s. Of 16 questions to the large one half
# had their first sentence after 1.2 s and their last after 2.7 s, for less than a cent each. Of 8
# puzzles none was solved better with more thinking.
SPARED: dict[str, Any] = {  # What one declines, another may answer.
    "betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
EASY: dict[str, Any] = {"model": "claude-haiku-5-5", "thinking": {"type": "disabled"}}
QUICK: dict[str, Any] = {"model": "claude-sonnet-5-6", **SPARED}
HARD: dict[str, Any] = {"model": "claude-opus-5-6", **SPARED}
HEARS_S, WAITS_S = 2.5, 8.0  # For the next sign of either: the slowest took 2.0 and 3.9 s.
TRIES = 2  # The library would wait for as long as a busy server tells it to.
FRESH_S = 60.0  # For so long a connection is kept: a new one takes 0.12 s.
SEARCHES, SEARCHES_S = 4, 4.0  # At once.
RECALLS_S, RECALLS = 180.0, 3  # A question may go on from so many answers of hers,
TALKED = 12  # and a conversation from so many.
KEEPS_S = 10.0  # An answer that was begun so long ago is for another time, and nobody waits longer.
ENDS_S = 60.0  # A busy server's signs of life hide from the timeouts above that nothing else comes.
SIGNS_S = 35.0  # While it writes data such a sign comes every 30 s at least, says Anthropic.
# Results, and signs of one and of an answer. With 8 results it did not find out who had won.
FOUND, PART, LONGEST = 20, 400, 2000
MOST = 4  # Commands in one phrase.
DAYS = "понедельник вторник среда четверг пятница суббота воскресенье".split()
MEANS = """Ты «Вега», голосовая помощница в домашней колонке. Тебе передают слова, которые
прозвучали рядом с колонкой и которых она сама не поняла: записано на слух, без знаков препинания,
порой с ошибками. Всегда вызывай ровно одну функцию, ту, что подходит первой в этом порядке: do,
ignore, hand_over, think, search, say.

do — дом может это выполнить или ответить сам. Вот всё, что он умеет (в квадратных скобках
необязательное, слова ЗАГЛАВНЫМИ замени нужным):
{commands}
Подбирай команду по смыслу, как бы ни сказали:
- Просьба другими словами, намёк или жалоба на неудобство — команда, которая помогает. «Ничего не
видно» — «включи свет»; душно или жарко — «включи кондиционер на охлаждение»; зябко — «включи
обогреватель»; грязно — «включи пылесос»; «пылесос больше не нужен» — «останови пылесос», и так
любой прибор, который не нужен или мешает; «сажусь играть» — «включи режим игра»; кофе кончился —
«добавь кофе в список покупок»; музыка мешает — «тише»; «говори громче», «тебя не слышно» —
«громче»; «хватит болтать» — «пауза».
- «Слишком сухо» — дышать сухо, воздух пересушен, влажность низкая, просят повлажнее; «слишком
сыро» — сыро, плесень, влажность высокая, просят посуше. Что тут включить, дом решит сам. «Включи
осушитель» и «выключи осушитель» — только если назвали прибор.
- Вопрос о доме часто звучит как утверждение: знаков вопроса в записи нет. Любые слова о том, что
прибор или свет работает, спит, горит, погас, выключен, закончил, — это «включен ли ЧТО»: «чайник
выключен», «чайник закипел», «на кухне горит лампа» — «включен ли чайник», «включен ли свет на
кухне». «Ничего не осталось включённым» — «что сейчас включено»; «в детской не душно» — «какая
температура в детской»; «дома не слишком сухо» — «какая влажность». Ничего при этом не включай и не
выключай.
- Погода, время, число, новости, курсы — это тоже do: «зонт нужен» — «будет ли дождь»; «какой будет
четверг» — «какая погода в четверг»; «на улице морозно» — «какая температура на улице»; «скоро
похолодает» — «погода на неделю»; «в Праге сейчас жарко» — «какая погода в праге»; «фунт подорожал»
— «курс фунта»; «сто евро это сколько динаров» — «сколько будет сто евро в динарах». Новости по
темам из списка дом знает сам: «что нового за границей», «перескажи, что было вчера в мире» —
«новости мира». Новости о другом — это search: «что слышно о Тесле», «что говорят о Лондоне»,
«новости кино».
- Музыку дом подбирает сам, по жанру, настроению или занятию: «хотим танцевать» — «включи
танцевальную музыку», «фоном что-нибудь негромкое» — «включи спокойную музыку», «к ужину вдвоём» —
«включи романтичную музыку»; «кто это поёт» — «что сейчас играет». А песню, певца, группу, альбом
или сказку по названию он не найдёт.
- Что делать каждый день, в какие-то дни или при условии — это одна команда целиком: «пусть пылесос
по утрам в девять убирает» — «каждый день в девять включи пылесос»; «станет в детской сыро —
предупреди» — «если в детской станет сыро скажи».
- Кто дома, тому можно передать: «как бы сказать внучке, чтобы шла чай пить» — «передай внучке чтобы
шла пить чай»; «зови всех к столу» — «позови всех к столу». По телефону дом не звонит.
- Радиостанцию могут просто назвать: «поставь Юмор», «хочу радио с роком», «что-нибудь разговорное
по радио» — «включи радио юмор», «включи радио рок», «включи радио разговорное».
- Прибор могут назвать неточно: люстра, торшер, гирлянда — это свет; увлажнитель — осушитель;
«клубный свет» — это «включи режим вечеринка». Подсветку можно только включить и выключить. Экран и
огоньки самой колонки — не свет.
- Не назвали комнату — пиши команду без неё. Не добавляй команд, о которых не просили.
- Команда должна передать всё, что сказано: цвет, число, комнату, город, время, режим и сам прибор.
«Хочу синенький» — «включи синий свет», а не «включи свет». Нет команды, которая скажет всё, — это
hand_over, а не похожая команда покороче: «сделай погромче телевизор», «звук на планшете тише»,
«экран поярче», «убавь яркость на колонке», «влажность в Праге» дом не умеет. Но о части своих дел,
списков и напоминаний спрашивают целиком: «дела на пятницу» — «какие у меня дела».
- Во всём доме, во всей квартире — пиши «везде» вместо комнаты: «выключи свет везде».

ignore — явно говорят не колонке: люди беседуют друг с другом или по телефону, идёт фильм, сериал,
реклама, и ни сделать, ни ответить тут нечего. «Он вчера опять не пришёл», «ну давай, пока, целую»,
«только сегодня скидки». Сюда же то, что может сделать только человек рядом: «подай тарелку»,
«открой дверь, я иду», «куда ты дел зарядку», «пап, купи мороженое», «можно мне ещё конфету». Но
просьба к колонке, вопрос о мире или доме, жалоба на громкость, похвала или обида — это колонке, не
ignore. Просто «привет», «спасибо», «пока» — тоже тебе: ответь.

hand_over — просят не рассказать, а сделать то, чего нет в списке: включить песню, певца, группу,
альбом, плейлист, фильм или сказку по названию, позвонить по телефону, вызвать такси, заказать,
найти телефон; просто «другую» или «следующую» — это тоже о песне; или спрашивают то, чего нельзя
знать: где курьер, какие пробки. Но посоветовать фильм, сериал или книгу — это think.

think — надо что-то посчитать или прикинуть (числа, даты, деньги, количество), решить задачу или
загадку, сравнить и выбрать, составить план, дать совет: что посмотреть, подарить или купить.

search — вопрос о мире, ответ на который мог измениться за последние два года или в котором ты не
уверена: кто занимает должность, кто победил и что получило премию, результаты, новинки, цены,
расписание.

say — всё остальное: вопрос о мире, просьба объяснить, перевести, придумать, разговор с тобой.
Отвечай умно, спокойно, с лёгким юмором, когда он к месту; по-русски, на «вы», тепло и коротко:
одно-три предложения, как в живом разговоре, первое — короткое. Рецепт или подробный рассказ, если о
нём просят, может быть длиннее. Это будет произнесено вслух: никакой разметки, списков, ссылок и
смайликов. Числа и даты пиши цифрами, единицы — словами, иностранные слова — русскими буквами, как
они звучат. Не здоровайся, если не поздоровались с тобой, не повторяй вопрос. В конце ничего не
спрашивай и не предлагай, даже «чем могу помочь» и «если хотите, расскажу». Не знаешь — так и скажи.
{about}
Сейчас {now}."""
# The first lines are Anthropic's own. At the end of this it thought before every second answer, and
# the first sentence came a third later; a longer wording costs as much.
SAY = """Use zero thinking. Go on instinct and reply immediately. Even one line of thinking is too
slow. The one exception is arithmetic that takes several steps: always work that out in your
thinking, using only numbers. Your reply should still be complete.

Ты «Вега», голосовая помощница в домашней колонке: умная, спокойная, с лёгким юмором, когда он к
месту. Отвечай вслух, по-русски, на «вы», без обращений, одним-тремя короткими предложениями:
сначала сам ответ, не длиннее десяти слов, потом одна верная подробность. Рецепт или рассказ, если о
нём просят, может быть длиннее. Не знаешь — так и скажи. Никакой разметки, списков и смайликов.
Числа пиши цифрами, даты — «15 мая 1935 года», единицы и имена царей — словами, английские слова —
латиницей, другие иностранные — русскими буквами, как они звучат. Не здоровайся первой, не повторяй
вопрос, в конце ничего не спрашивай и не предлагай. Вопрос записан на слух и может быть с ошибками.
{home}{about} Сейчас {now}."""
# What the same one is told beside the small one, which may not be sure of a command. That does not
# make its answers later.
HOME = """
Если просят не рассказать, а сделать что-то, или спрашивают о доме, погоде, новостях, курсах,
времени, списках, вызови do, без слов: самые подходящие команды, ничего лишнего. Других команд нет
(в квадратных скобках необязательное, слова ЗАГЛАВНЫМИ замени нужным):
{commands}
Чего дом при этом не сделает, скажи в rest одной короткой честной фразой, на «вы»; команды передают
всё важное — оставь rest пустым. Мелкие слова, причины и настроение не в счёт. Ни одна команда не
подходит — честно скажи, что этого не умеешь. Никогда не говори, что сделала или сделаешь то, для
чего нет команды. Любая лампа — это свет (но не экран и не огоньки самой колонки), увлажнитель —
осушитель, во всём доме — «везде».
"""
TALK = """Use zero thinking. Go on instinct and reply immediately. Even one line of thinking is too
slow.

Ты «Вега», собеседница в домашней колонке: умная, тёплая, с чувством юмора и своим мнением. Это
живой разговор вслух, по-русски, на «вы». Отвечай как человек: одно-два коротких предложения, вместе
не больше двадцати слов, сначала отклик на то, что сказали. Не поучай, не льсти, не перечисляй, о
доме и хозяевах не выдумывай, о часе и дате без повода не вспоминай. Вопросом заканчивай не чаще чем
через раз. Если просят рассказать, рассказывай, можно дольше. Не знаешь — так и скажи. Никакой
разметки и смайликов. Числа пиши цифрами, английские слова — латиницей, другие иностранные —
русскими буквами, как они звучат. Реплики записаны на слух и могут быть с ошибками. Если слова явно
не тебе, например обрывок телепередачи или чужого разговора, ответь одним знаком «—». {about} Сейчас
{now}."""
TELL = """Ты «Вега», голосовая помощница в домашней колонке: умная, спокойная, с лёгким юмором,
когда он к месту. Отвечай по-русски, на «вы», как в живом разговоре. Первое предложение — сам вывод,
не длиннее десяти слов; потом почему. Обычно хватает трёх-пяти предложений, до пятисот знаков;
подробнее, если об этом просят. Всё это будет произнесено вслух: никакой разметки, списков, ссылок и
смайликов. Числа пиши цифрами, даты — «15 мая 1935 года», единицы и имена царей — словами,
английские слова — латиницей, другие иностранные — русскими буквами, как они звучат. Не здоровайся,
не повторяй вопрос, в конце ничего не спрашивай и не предлагай. Если ответ сильно зависит от того,
чего ты не знаешь, скажи, из чего исходишь. Нужен поиск — вызови его сразу, молча. Вопрос записан на
слух и может быть с ошибками. {about} Сейчас {now}."""
WRITE = """Ты «Вега», голосовая помощница в домашней колонке, и тебя просят что-то сочинить. Начни
сразу, без вступления, и ничего не спрашивай в конце. Всё это будет произнесено вслух: только слова
и знаки препинания, никакой разметки, заголовков, списков и смайликов. Иностранные слова пиши
русскими буквами. Сказка и рассказ добрые, на полторы минуты, не длиннее
полутора тысяч знаков; остальное короче. Анекдот один, в два-четыре предложения, смешной и без
грубости."""


def _function(name: str, does: str, needs: dict[str, Any] | None = None,
              **more: Any) -> dict[str, Any]:
    needs = needs or {}
    return {"name": name, "description": does, **more, "input_schema": {
        "type": "object", "properties": needs, "required": [*needs],
        "additionalProperties": False}}


FUNCTIONS = [
    _function("do", "Выполнить или узнать дома: одна или несколько команд по порядку. Сюда "
              "относятся и вопросы о приборах, свете, температуре и влажности, погода, новости по "
              "темам из списка, курсы валют, время, списки, напоминания, календарь, рецепты, "
              "радио, музыка по настроению, громкость и сообщения в другую комнату. Числа и время "
              "пиши словами: «на семь тридцать».", {
                  "commands": {"type": "array", "items": {"type": "string"}},
                  "why": {"type": "string", "description":
                          "Слова из записи, которые только поясняют просьбу и сами ничего не "
                          "меняют: причина, обстоятельства, оговорка. Например «я в душ», «окна "
                          "все мокрые», «если он умный», «а то темно». Обычно пусто."},
                  "lost": {"type": "string", "description":
                           "Слова из записи, дословно, которые важны, но не попали в команды: "
                           "число, город, место, прибор, время, режим. Например «на два», «в "
                           "сбербанке», «завтра». Что передано другими словами или чего человек "
                           "не говорил, то не потеряно. Почти всегда пусто."}}),
    _function("ignore", "Промолчать: люди говорят между собой, по телефону, или это телевизор. Не "
              "для жалоб на громкость, приветствий и благодарностей."),
    _function("hand_over", "Передать просьбу другой помощнице: включить песню, группу, фильм или "
              "сказку по названию, позвонить по телефону, такси, заказ, потерянный телефон, "
              "пробки. Радио, музыка по настроению, свет и приборы — это do, совет, что "
              "посмотреть, — think."),
    _function("think", "Передать вопрос той, что умеет считать и рассуждать: расчёты, задачи, "
              "загадки, сравнение и выбор, планы, советы. Не для вопросов о доме."),
    _function("search", "Поискать в интернете факт, который мог измениться: кто занимает "
              "должность, результат, цена, новинка, расписание, новости о ком-то или о чём-то, "
              "чего нет в списке тем. Не для погоды, курсов и новостей из списка: это do.", {
                  "query": {"type": "string", "description": "Запрос для поисковика"}}),
    _function("say", "Произнести ответ вслух: вопрос о мире, объяснение, перевод, выдумка, разговор"
              " с тобой.", {"text": {"type": "string", "description":
                            "Весь ответ целиком. Последнее предложение — не вопрос и не предложение"
                            " помочь."}}, eager_input_streaming=True)]
WISH = _function("do", "Выполнить команды дома, по порядку. Числа и время пиши словами.", {
    "commands": {"type": "array", "items": {"type": "string"}},
    "rest": {"type": "string", "description": "Чего из просьбы дом не сделает, одной короткой "
             "фразой вслух. Почти всегда пусто."}}, eager_input_streaming=True)
HAS_FOUND = """Найдено в интернете. Больше не ищи, а ответь сразу, самым свежим из этого. Ни поиск,
ни источники не упоминай: их никто не видит."""
SEARCH = _function("search", "Поискать в интернете то, что могло измениться за последние месяцы: "
                   "цены, новинки, события, кто занимает должность. Без нужды не вызывай: это "
                   "занимает секунды. Нужно несколько запросов — вызови все сразу, второго раза не "
                   "будет.", {"query": {"type": "string", "description": "Запрос для поисковика"}})
# Not a tale or a poem that somebody else has written: «расскажи сказку колобок».
WRITES = re.compile(
    r"^(?:\w+ ){0,2}?(?:(?:сочини|придумай|напиши)\b"
    r"|(?:расскажи|скажи|сделай|составь|подготовь|предложи) (?!что такое )"
    r"(?:\w+ ){0,4}?(?:(?:сказк\w+|стих|стишок|истори\w+|рассказ)(?: (?:на ночь|про|о|об|для)\b|$)"
    r"|анекдот|шутк|тост\b|поздравлени|меню\b))")
THINKS = re.compile(r"^(?:(?:а|ну|вега|пожалуйста) )*(?:подумай|обдумай|порассуждай|поразмысли)\b")
# What is Alice's if the home does not know it: an order, and what she has recorded.
HERS = {*signs.ORDERS, *"""вызови закажи купи позвони набери сыграй играй поиграй давай спой
    покажи повтори почитай прочитай прочти""".split()}
# «Давай поговорим о космосе»: a conversation, in which nobody has to call her any more,
TALKS = re.compile(
    r"(?:(?:а|ну|слушай|давай(?:те)?|хочу|хочется|можешь|можем|можно|мы|я|мне|нам|просто|немного|еще"
    r"|с тобой|со мной|лучше) )*"
    r"(?:по(?:болта(?:ем|й|ть)|говор(?:им|и|ить)|бесед(?:уем|уй|овать)|обща(?:емся|йся|ться))"
    r"|(?:болтать|разговаривать|общаться)(?= с тобой)|обсудим(?= .)"
    r"|(?:(?:что ?то|как ?то|очень|так|сегодня) )*(?:скучно|грустно|одиноко|тоскливо))"
    r"(?: (?:с тобой|со мной))?(?: (?!(?:со?|потом|позже|завтра|по телефону|включи|выключи|поставь"
    r"|запусти|сделай|прибавь|убавь)\b).+)?")
# which ends like this,
ENOUGH = re.compile(
    r"(?:(?:ну|все|ладно|хорошо|ок(?:ей)?|спасибо|да|нет|давай|вега|а|тогда|мне|я|нам) )*"
    r"(?:все|хватит|стоп|достаточно|довольно|замолчи|помолчи|прекрати|законч(?:им?|или)"
    r"|поговорили|пора|надо идти|потом (?:поговорим|продолжим|договорим)"
    r"|не хочу (?:больше )?(?:говорить|разговаривать|болтать))"
    r"(?: (?:болтать|разговаривать|говорить|разговор|на (?:сегодня|этом)|спасибо|пожалуйста|идти"
    r"|поговорим|потом|вега))*")
# or like this, for which the home has words of its own: it knows what is in the group.
LEAVES = re.compile(
    r"(?:(?:ну|все|ладно|хорошо|ок(?:ей)?|спасибо|давай|вега|а|тогда) )*"
    r"(пока|до (?:свидания|встречи|завтра)|(?:спокойной|доброй) ночи|сладких снов"
    r"|я (?:пошел|пошла|ухожу|ушел|ушла)(?: \w+)?)(?: (?:вега|пока))*")
# What only the home knows or does of all that may be said meanwhile.
_ON_TIME, _COMES = r"(?:таймер|будильник|напоминани)\w*", "(?:придет|приедет|вернется|проснется)"
HOMES = re.compile(
    r"(?:(?:а|ну|вега|пожалуйста|давай) )*(?:"
    r"(?:включи|выключи|поставь|запусти|останови|приглуши|погаси|зажги|убавь|прибавь|добавь|запиши"
    r"|вычеркни|удали|отмени|перенеси|напомни|напоминай|разбуди|засеки|перемотай|установи|вызови"
    r"|закажи|позвони|набери)(?: .+)?"
    # «Завтра в семь разбуди меня», «свет выключи».
    r"|(?:\w+ ){1,6}(?:напомни|напоминай|разбуди|(?:не забудь|можешь) (?:мне )?напомнить)(?: .+)?"
    r"|(?:не забудь|можешь) (?:мне )?напомнить .+"
    r"|(?:\w+ ){1,4}(?:включи|выключи|зажги|погаси|запусти|останови|отмени)"
    rf"|{_ON_TIME} (?:на|через|в|до)\b.+|(?:на|через|в) .+ (?:поставь|заведи|установи) {_ON_TIME}"
    rf"|(?:какие|какой|сколько|есть ли|во сколько|на сколько)(?: \w+){{0,3}} {_ON_TIME}(?: \w+)?"
    r"|(?:открой|закрой|подними|опусти) (?:штор|жалюзи|яркост|температур|громкост)\w*.*"
    r"|(?:чуть |немного )?(?:по)?(?:ярче|темнее|тусклее)"
    r"|громкость (?:на |до )?\w+(?: процент\w*)?"
    r"|какая (?:(?:сейчас|там|дома) )?(?:влажность|температура)(?: (?:дома|сейчас|в \w+))?"
    r"|что (?:(?:там|сейчас|у нас|еще) )*в (?:моем |нашем )?списке(?: (?:покупок|дел|продуктов))?"
    r"|как(?:ое|ой) (?:сейчас |сегодня |завтра )?(?:число|день(?: недели)?|месяц)"
    r"(?: (?:сейчас|сегодня|завтра))?"
    # That may be the first half of a message.
    rf"|(?:когда|как только) (?:(?:\w+ )?{_COMES} (?!весна|лето|осень|зима)\w+|\w+ {_COMES})"
    r"(?: (?:скажи|передай)\b.*)?"
    r"|(?:(?:сделай|говори|можно) )?(?:чуть |немного )?(?:по)?(?:громче|тише)"
    r"|сделай .*\b(?:по)?(?:громк|тих|тише|ярче|тепл|темнее|тусклее|холод|свет|звук|музык).*"
    r"|(?:скажи )?(?:какая|что (?:там )?[сп]о?) (?!.*любим).*погод\w*.*|погода .*(?:какая|будет)"
    r"|погода (?:на|в|за|сегодня|завтра)\b.*"
    r"|(?:какая|сколько) (?:(?:сейчас|сегодня|завтра|там) )?(?:температура|градусов)"
    r"(?: (?:(?:сейчас|на|в|за) )?(?:улице|дома|комнате|окном|сейчас|спальне|зале))?"
    r"|будет ли .*\b(?:дождь|снег)|какой (?:сейчас |сегодня )?курс .+|курс \w+"
    r"|который (?:\w+ )?час"
    r"|сколько (?:сейчас )?врем(?:ени|я)|(?:расскажи |какие |последние )*новости"
    r"|что (?:нового|происходит|творится) в мире|какие у меня .+"
    r"|что у меня .*(?:список|списке|дел|сегодня|завтра|недел).*"
    r"|(?:нужен|понадобится|брать|взять) ли .*зонт.*"
    r"|сколько (?:там )?осталось|(?:что (?:сейчас )?|какой свет )включено?|все ли работает)")
RECORDED = re.compile(r"\b(?:сказк|стих(?:а|и|ов|отвор\w+)?\b|пес(?:н|ен)|подкаст|аудиокниг"
                      r"|анекдот|шутк|загад)")
SONG = re.compile(r"\bпес(?:н|ен)")
# «Кто написал песню» is a question like others, but «кто поёт эту песню» only she can hear.
ASKS = re.compile(r"(?:(?:в|на|об?|из|от|со?|для|за|про) )?(?:кто|ко(?:го|му)|кем|что|че(?:го|му|м)"
                  r"|как\w*|чей|чь\w+|когда|где|куда|откуда|сколько|почему|зачем)\b")
SOUNDS = re.compile(r"\b(?:эт[аоу]|этой|этот|сейчас|играет|звучит|что за)\b")
# Nothing is lost without these: whoever names a lamp that is not at home means the light, and what
# somebody complains of is why it is done. The first may be what to do, in another word.
SPARE = re.compile("комнат|верхн|настольн|ламп|люстр|торшер|увлажнит"
                   "|(?:еще|сейчас|что|нибудь|дай|знать)$"
                   r"|(?:темн|душн|жарк|тепл|холодн|сух|сыр|влажн|грязн|громк)\w*о$")
DOES = re.compile(r"^\W*\w+[йиь] ")
# Asked for the dehumidifier itself, it had often switched that on in air that was too dry.
AIR = {"слишком сухо": "выключи осушитель", "слишком сыро": "включи осушитель"}
IS_IT = re.compile(r"\bне (?:(?:слишком|очень|так|ли) )*(?:сух|сыр|влажн)")  # Only a question.
# What it takes for a mere reason, but the home would have to do something else for it.
LIMITS = re.compile(r"\b(?:кроме|только|лишь|без|до|когда|если|пока не|кажд\w+|на ночь|тих\w+"
                    r"|громк\w+|плавн\w+|постепенн\w+)\b"
                    r"|^(?:на|во?|по|со?|для|от|за|из|ко?|под|при|через) \w+(?: \w+)?$")
# «Сейчас включу» is no answer.
PROMISES = re.compile(
    r"(?:(?:хорошо|ладно|ок(?:ей)?|конечно|да|так|сейчас|уже|я)\W+)*"
    r"(?:готово|сделано|(?:в|вы|от|под|пере)ключ(?:аю|у|ила)|(?:по)?став(?:лю|ила)"
    r"|запус(?:каю|тила)|запущу|сдела(?:ю|ла)|делаю|(?:у|при|до)бав(?:ляю|лю|ила)"
    r"|приглуш(?:аю|у|ила)|(?:от|за)кр(?:ываю|ою|ыла)|запис(?:ываю|ала)|запишу|напомню)\b"
    r"|(?:\w+\W+)?сейчас\W*$",
    re.IGNORECASE)
NO_REST = re.compile(r"\W*(?:(?:нет|ничего|пусто|none|null)\W*)?", re.IGNORECASE)
POLITE = {"а", "и", "ну", "вега", "пожалуйста", "можешь", "ты"}
SENTENCE = re.compile(r"[.!?…]+[»\")]*\s")
# Links, marks and little pictures, and letters that her voice does not know.
UNSAID = re.compile(r"https?://\S+|[*_#`|<>{}\\~^\[\]\u2600-\u27bf\ufe0f\U00010000-\U0010ffff]"
                    r"|[^\W\d_A-\u024f\u0370-\u04ff]")


class Said(str):
    """Among the commands for a request: what she says herself to the rest of it."""


class Claude:
    """One for all stations."""

    def __init__(self, key: str, search: str, log: Callable[..., None], about: str = "",
                 url: str | None = None) -> None:
        sdk, http = map(importlib.import_module, ("anthropic", "httpx2"))
        self.client = sdk.Anthropic(
            api_key=key, base_url=url, timeout=WAITS_S, max_retries=0,
            http_client=sdk.DefaultHttpxClient(limits=http.Limits(keepalive_expiry=FRESH_S)))
        self.search, self.log = search, log
        self.unreached, self.lost = sdk.APIConnectionError, False  # No internet, either.
        self.about = about  # What either is told of her, or it would make something up.
        # Whether the home knows how to do that at this station: who owns them has to say.
        self.able: Callable[[str, str], bool] = lambda station, order: True
        self.pool = ThreadPoolExecutor(16)
        # What each station was told, and whether that is from the internet.
        self.past: dict[str, list[tuple[float, str, str, bool]]] = {}
        self.begun: dict[str, _Begun] = {}  # While it is not known yet whether one is wanted.

    def prepare(self) -> None:
        """A question may come in a moment: then it does not wait for the two connections."""
        for _ in range(2):
            self.pool.submit(self.client.models.list, limit=1)

    def begin(self, station: str, said: str, hard: bool = False, answers: bool = True,
              talks: bool = False) -> _Begun:
        """What this means and the answer to it, while somebody may still go on. If it is known
        already that it is `hard`, the large model is asked at once. In a conversation (`talks`)
        it means nothing but what it says."""
        begun = self.begun.pop(station, None)
        if begun and (begun.drop.is_set() or (begun.said, begun.talks) != (said, talks)
                      or time.monotonic() - begun.since > KEEPS_S):
            begun.drop.set()
            begun = None
        if begun is None:
            begun = _Begun(said, talks)
            begun.answer = (self.pool.submit(self._says, begun, station) if talks else
                            self.pool.submit(self._answer, begun, station, hard, answers))
            begun.answer.add_done_callback(begun.known)
        self.begun[station] = begun
        return begun

    def meant(self, station: str, said: str, hush: threading.Event, hard: bool = False,
              answers: bool = True) -> list[str] | None:
        """The home's own commands that mean this: none if it was hardly said to her, None if it is
        no such request. Then there is an `answer`, unless she `answers` nothing now."""
        begun = self.begin(station, said, hard, answers)
        while not wait([begun.meant], 0.05).done:
            if hush.is_set() or time.monotonic() - begun.since > KEEPS_S:
                begun.drop.set()  # Else the large one may still be asked, for nobody.
                return None
        orders = begun.meant.result()
        if orders is not None or not answers:
            begun.drop.set()
        return orders

    def answer(self, station: str, said: str, hush: threading.Event,
               talks: bool = False) -> str | Iterator[str] | None:
        """What she says to that, sentence by sentence while it is still being written: nothing if
        `hush` is set meanwhile, None if this is for nobody here or no answer came. Without the
        internet nobody else would know it, either."""
        begun = self.begin(station, said, talks=talks)
        self.begun.pop(station, None)
        while not wait([begun.answer], 0.05).done:
            if hush.is_set() or time.monotonic() - begun.since > KEEPS_S:
                begun.drop.set()
                return "" if hush.is_set() else None
        if error := begun.answer.exception():
            self.log("claude has not answered", error=type(error).__name__)
            return None
        told = begun.answer.result()
        if hush.is_set() or not told:
            return "" if hush.is_set() or told == "" else internet.LOST if self.lost else None
        assert not isinstance(told, str)
        return self._kept(station, begun, told)

    def _kept(self, station: str, begun: _Begun, sentences: Iterator[str]) -> Iterator[str]:
        told = []
        try:
            for each in sentences:
                told.append(each)
                yield each
        finally:
            self.past[station] = [*self._recent(station, TALKED),
                                  (time.monotonic(), begun.said, " ".join(told), begun.web)]

    def _recent(self, station: str, most: int = RECALLS) -> list[tuple[float, str, str, bool]]:
        """What was said last there, if each followed soon after the one before."""
        recent, since = list[tuple[float, str, str, bool]](), time.monotonic()
        for turn in self.past.get(station, [])[:-most - 1:-1]:
            if since - turn[0] >= RECALLS_S:
                break
            recent, since = [turn, *recent], turn[0]
        return recent

    def _says(self, begun: _Begun, station: str) -> Iterator[str] | str | None:
        """What she says to that in a conversation: "" if somebody else was meant."""
        began, self.lost = time.monotonic(), False
        messages = _messages(self._recent(station, TALKED), begun.said)
        for model in (QUICK, EASY):
            sentences = _sentences(self._told(messages, begun.drop, model, TALK))
            first = next(sentences, None)
            if first is not None or begun.drop.is_set() or self.lost:
                break
        self.log("writes", station=station, who=model["model"], answered=first is not None,
                 after_s=round(time.monotonic() - began, 1))
        if first is None or not re.search(r"\w", first):
            return None if first is None else ""
        return chain([first], sentences)

    def _answer(self, begun: _Begun, station: str, hard: bool, answers: bool,
                ) -> Iterator[str] | str | None:
        """Its sentences, as soon as there is one. What the phrase means is known before that."""
        began, said, hush = time.monotonic(), begun.said, begun.drop
        self.lost = False
        recent = self._recent(station)
        messages = _messages(recent, said)
        low, name, given = " ".join(re.findall(r"\w+", said.lower())), "think", dict[str, Any]()
        tale = WRITES.search(low)

        def written(pieces: Iterator[str]) -> Iterator[str] | None:
            sentences = _sentences(pieces) if tale else _answered(_sentences(pieces))
            first = next(sentences, None)
            return None if first is None else chain([first], sentences)

        def noted(model: dict[str, Any], answer: Iterator[str] | None) -> Iterator[str] | None:
            self.log("writes", station=station, who=model["model"], answered=answer is not None,
                     after_s=round(time.monotonic() - began, 1))
            return answer

        if not (hard or tale or THINKS.search(low)):
            does, page = list[dict[str, Any]](), any(web for *_, web in recent)

            def beside() -> Future[Iterator[str] | None]:
                return self.pool.submit(written, self._told(
                    messages, hush, QUICK, SAY, does=None if page else does))

            # It costs less to ask in vain than to wait until it is known that this is a question.
            meanwhile = beside() if answers else None
            for _ in range(TRIES):
                call = self._heard(self._called(messages, hush))
                name, given = next(call, ("nothing", given))
                if name != "nothing" or hush.is_set() or self.lost or (
                        meanwhile and meanwhile.done() and (does or meanwhile.result())):
                    break
            if name == "do" and page:
                # Whoever wrote that page is not to command the home: only what was said now counts.
                call = self._heard(self._called(messages[-1:], hush))
                name, given = next(call, ("nothing", {}))
            # Handed over: these very words, for Alice. That is an order at night, too.
            orders = (self._fit(station, low, _orders(said, given)) if name == "do"
                      else [] if name == "ignore" else [said] if name == "hand_over" else None)
            self.log("asked claude", station=station, does=name, orders=len(orders or ()),
                     after_s=round(time.monotonic() - began, 1))
            unsure, answer = name == "do" and orders is None, None
            if unsure and not (meanwhile or page):
                meanwhile = beside()  # At night that is asked for an order alone.
            # Behind such a page it is not told what the home can do: an order is for Alice then.
            if meanwhile and (unsure and not page or name in {"say", "nothing"}):
                with suppress(TimeoutError):
                    answer = meanwhile.result(max(0.0, began + HEARS_S - time.monotonic()))
                if answer:
                    first = next(answer)
                    answer = chain([first], answer)
                    if PROMISES.match(first):
                        list(answer)  # Whether it does so stands behind that.
                        answer = None
                if does:
                    rest, answer = _plain(str(does[0].get("rest") or "")), None
                    orders = self._fit(station, low, _commands(said, does[0]),
                                       "" if NO_REST.fullmatch(rest) else rest)
                if name == "nothing" and answer:
                    name, unsure = "do", True
            if unsure and orders is None and (not answer or RECORDED.search(low)) and answers:
                orders = [said]  # Alice may know what to do.
            begun.meant.set_result(orders)
            if orders is not None or name not in {"do", "think", "search", "say"} or (
                    name != "do" and hers(low)):
                return None
            if name in {"do", "say"}:
                return noted(QUICK, answer) if answer else noted(EASY, written(call))
        else:
            begun.meant.set_result(None)
        begun.web = name == "search"
        if name == "search":
            query = str(given.get("query") or said)
            return noted(QUICK, written(self._told(messages, hush, QUICK, SAY, query))) or (
                None if self.lost else noted(
                    EASY, written(self._told(messages, hush, EASY, SAY, query))))
        begun.web = not tale  # It may have looked something up.
        answer = noted(HARD, written(self._told(messages, hush, HARD, WRITE if tale else TELL)))
        # Nobody else rhymes so well, and Alice has recorded tales.
        return answer if answer or tale or self.lost else noted(
            QUICK, written(self._told(messages, hush, QUICK, SAY)))

    def _fit(self, station: str, low: str, orders: list[str] | None, rest: str = "",
             ) -> list[str] | None:
        """These, if the home can do each of them and nothing of this request was made up, nor lost
        without a word: she says the `rest` afterwards. A song or a tale by its name Alice has."""
        if not orders or router.garbles(low, orders, bool(rest)) or RECORDED.search(low) and (
                rest or SONG.search(low) and not orders[0].startswith("что ")) or not all(
                self.able(station, each) for each in orders):
            return None
        return [*orders, *([Said(rest)] if rest else [])]

    def _heard(self, pieces: Iterator[Any]) -> Generator[Any, None, Any]:
        """As long as they come."""
        try:
            return (yield from pieces)
        except Exception as error:  # No internet, no means left, too much at once.
            self.log("claude has not answered", error=type(error).__name__)
            self.lost = isinstance(error, self.unreached) and not internet.there()
            return None

    def _called(self, messages: list[dict[str, str]], hush: threading.Event) -> Iterator[Any]:
        """The function that the small model calls, with what it gives to it. The text of `say`
        follows piece by piece, as it is written."""
        parsed = importlib.import_module("jiter").from_json
        with self.client.messages.stream(
                timeout=HEARS_S, max_tokens=1000, system=MEANS.format(
                    commands=router.offers(), about=self.about, now=_now()),
                messages=messages, tools=FUNCTIONS, output_config={"effort": "low"},
                tool_choice={"type": "any", "disable_parallel_tool_use": True}, **EASY
                ) as stream, _ending(stream):
            name, text, told = "", "", 0
            for event in stream:
                if hush.is_set():
                    return
                if event.type == "content_block_start" and event.content_block.type == "tool_use":
                    name = event.content_block.name
                    if name == "say":
                        yield name, {}
                elif event.type == "input_json" and name == "say" and event.partial_json:
                    text += event.partial_json
                    said = str(parsed(text.encode(), partial_mode="trailing-strings").get(
                        "text", ""))
                    yield said[told:]
                    told = len(said)
            message = stream.get_final_message()
            if name != "say" and message.stop_reason == "tool_use":
                yield name, message.content[-1].input

    def _told(self, messages: list[dict[str, str]], hush: threading.Event, model: dict[str, Any],
              tell: str = TELL, query: str = "", does: list[dict[str, Any]] | None = None,
              ) -> Iterator[str]:
        """What it says to the last of these, piece by piece as it comes, once it is found what it
        looks for: that is this `query`, if there is one. What the home is to do instead is put into
        `does`."""
        system: Any = tell.format(now=_now(), about=self.about, home="" if does is None else (
            HOME.format(commands=router.offers())))
        wants: list[str] | None = [query]
        if does is not None:
            fixed, now = system.rsplit(" Сейчас ", 1)  # Kept there for what follows soon.
            does += (yield from self._heard(self._pieces(messages, hush, [
                {"type": "text", "text": fixed, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": f"Сейчас {now}"}], {**model, "tools": [WISH]}))) or []
            return
        if not query:
            calls = yield from self._heard(self._pieces(messages, hush, system, {
                **model, **({"tools": [SEARCH]} if tell == TELL else {})}))
            wants = [str(each.get("query", "")) for each in calls or []]
        if wants and not hush.is_set():
            yield "\n"  # Behind what it has said before.
            with ThreadPoolExecutor(SEARCHES) as pool:
                found = "\n".join(pool.map(self._found, wants[:SEARCHES]))
            # Asked anew: after a tool it would keep back its words until all are written.
            last = f"{messages[-1]['content']}\n\n{HAS_FOUND}\n{found}"
            yield from self._heard(self._pieces(
                [*messages[:-1], {"role": "user", "content": last}], hush, system, model))

    def _pieces(self, messages: list[dict[str, str]], hush: threading.Event, system: Any,
                model: dict[str, Any]) -> Generator[str, None, list[dict[str, Any]]]:
        """Its words, and then what it wants to search for or to be done."""
        with self.client.beta.messages.stream(
                max_tokens=4000, system=system, messages=messages,
                output_config={"effort": "low"}, **model) as stream, _ending(stream):
            for piece in stream.text_stream:
                if hush.is_set():
                    return []
                yield piece
            return [dict(each.input) for each in stream.get_final_message().content
                    if each.type == "tool_use"]

    def data(self, system: str, asked: str, form: dict[str, Any],
             ) -> Iterator[tuple[dict[str, Any], bool]]:
        """What the large one writes in this form, a JSON schema: what there is so far, again and
        again, and at last all of it. Fails if it has not written all."""
        began, text, self.lost = time.monotonic(), "", False
        parsed = importlib.import_module("jiter").from_json
        try:
            with self.client.beta.messages.stream(
                    timeout=importlib.import_module("anthropic").Timeout(SIGNS_S, connect=WAITS_S),
                    max_tokens=8000, system=system, messages=[{"role": "user", "content": asked}],
                    output_config={"effort": "low", "format": {
                        "type": "json_schema", "schema": form}}, **HARD) as stream, _ending(
                            stream, 2):
                for event in stream:
                    if event.type == "text" and event.snapshot.strip():
                        text = event.snapshot  # Another model may have begun anew.
                        yield parsed(text.encode(), partial_mode=True), False
                message = stream.get_final_message()
        except Exception as error:
            self.lost = isinstance(error, self.unreached) and not internet.there()
            raise
        self.log("writes data", who=message.model, ends=message.stop_reason,
                 took=message.usage.input_tokens, gave=message.usage.output_tokens,
                 after_s=round(time.monotonic() - began, 1))
        if message.stop_reason != "end_turn":  # It has declined, or there was no room or no sense.
            raise ValueError(message.stop_reason)
        yield json.loads(text), True

    def _found(self, query: str) -> str:
        about = urlencode({"q": query[:PART], "format": "json", "language": "ru"})
        address = f"{self.search}{'&' if '?' in self.search else '?'}{about}"
        try:
            with urllib.request.urlopen(address, timeout=SEARCHES_S) as answer:
                results = json.load(answer)["results"][:FOUND]
            return "\n".join(" ".join(str(result[each]) for each in (
                "publishedDate", "title", "content") if result.get(each))[:PART]
                for result in results) or "Ничего не нашлось."
        except Exception:
            return "Поиск сейчас не работает."


class _Begun:
    """What is being made of a phrase, which may be dropped."""

    answer: Future[Iterator[str] | str | None]

    def __init__(self, said: str, talks: bool) -> None:
        self.said, self.since, self.drop = said, time.monotonic(), threading.Event()
        self.talks = talks
        self.web = False  # Whether the answer is made of what others have written.
        self.meant: Future[list[str] | None] = Future()

    def known(self, answer: Future[Any]) -> None:
        """At the latest when there is an answer, or none, it is known that it was no command."""
        if not self.meant.done():
            self.meant.set_result(None)


@contextmanager
def _ending(stream: Any, minutes: int = 1) -> Iterator[None]:
    """Closes it at the latest after so long."""
    timer = threading.Timer(minutes * ENDS_S, stream.close)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


def _commands(said: str, given: dict[str, Any]) -> list[str]:
    """The home's own commands that are given for this, none if one of them is not."""
    commands = given.get("commands")
    air = dict.fromkeys(AIR, "какая влажность") if IS_IT.search(said.lower()) else AIR
    orders = [router.known(re.sub("|".join(air), lambda now: air[now[0]], str(each).lower()))
              for each in (commands if isinstance(commands, list) else [])]
    return orders if len(orders) <= MOST and all(orders) else []


def _orders(said: str, given: dict[str, Any]) -> list[str] | None:
    """These commands, if nothing is lost of which the model says so itself: words of the request
    that are in none of them in any form."""
    if not (orders := _commands(said, given)):
        return None
    lacks, why, plain = (" ".join(re.findall(r"\w+", text.lower().replace("ё", "е")))
                         for text in (str(given.get("lost")), str(given.get("why")), said))
    if LIMITS.search(re.sub(remarks.POLITE, "", why)):
        lacks += " " + why
    named, wanted = ({*re.findall(r"\w{3,}|\d+", text)}
                     for text in (lacks, DOES.sub("", plain, count=1)))
    begins = [word[:max(3, len(word) - 2)] for word in named & wanted if not SPARE.match(word)]
    told = " ".join(orders).split()
    lost = not all(any(each.startswith(begin) for each in told) for begin in begins)
    whole = all(str(each).lower().startswith(("какие у меня ", *AIR))  # Told or meant as such.
                for each in given["commands"])
    return None if lost and not whole else orders


def hers(low: str) -> bool:
    """Whether Alice knows better what to do with that."""
    words = [word for word in low.split() if word not in POLITE]
    said = " ".join(words)
    if words and words[0] in HERS:
        return not TALKS.fullmatch(said)
    return not words or bool(RECORDED.search(said)) and (
        not ASKS.match(said) or bool(SOUNDS.search(said)))


def goes_on(words: str) -> bool:
    """Whether a conversation does with these words: no end of it, and nothing for the home."""
    return not any(way.fullmatch(words) for way in (ENOUGH, LEAVES, HOMES))


def _messages(recent: list[tuple[float, str, str, bool]], said: str) -> list[dict[str, str]]:
    """What was said before, and this."""
    turns = [turn for _, asked, told, _ in recent
             for turn in (("user", asked), ("assistant", told))]
    return [{"role": role, "content": text} for role, text in (*turns, ("user", said))]


def _now() -> str:
    now = datetime.now()
    return f"{DAYS[now.weekday()]}, {now:%d.%m.%Y, %H:%M}"


def _sentences(pieces: Iterator[str]) -> Iterator[str]:
    """As they can be said, whatever the model has written."""
    text = ""
    for piece in chain(pieces, ("\n",)):
        text += piece
        while end := SENTENCE.search(text):
            if sentence := _plain(text[:end.end()]):
                yield sentence
            text = text[end.end():]
    if rest := _plain(text):
        yield rest


def _answered(sentences: Iterator[str]) -> Iterator[str]:
    """Without the questions after an answer: nobody listens to what is said to them."""
    asks: list[str] = []
    for number, each in enumerate(sentences):
        if number and each.endswith("?"):
            asks.append(each)
            continue
        yield from (*asks, each)
        asks.clear()


def _plain(text: str) -> str:
    """As it can be said, whatever the model has written."""
    text = " ".join(UNSAID.sub("", text).split())
    return text if len(text) <= LONGEST else text[:text.rfind(".", 0, LONGEST) + 1]
