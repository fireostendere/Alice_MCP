"""What «Вега» is, told to whoever asks her.

Left to themselves models make up a language model of her own. With these facts before it one still
got every third answer about Yandex wrong, so the usual questions are answered here, at once and
always in the same words. Only the others are left to Claude (claude.py), who is told the same.
"""

from __future__ import annotations

import re

# What may stand between «ты» and a name: with anything else it is about something else.
_IS = (r"(?:(?:что|это|от|из|не|все|еще|до|сих|пор|сейчас|вообще|сама|тоже|случайно|через|на|с|у|к"
       r"|часть|голосом|словами|используешь|пользуешься|работаешь|говоришь|отвечаешь|спрашиваешь"
       r"|связана|подключена|зависишь|отличаешься|принадлежишь|лучше|хуже|умнее) )*")
_US = r"(?:нас|меня|все|что|мы|я|говорим|говорю|наши|мои|наш|мой|голоса?|слова|разговор\w*|записи)"
_ASKED = {topic: re.compile(rf"(?:(?:а|и|ну|так|вега|скажи|слушай|значит|правда|что|разве) )*"
                            rf"(?:{words})(?: (?:вообще|сейчас|или нет|на самом деле))?")
          for topic, words in {
    # Not «ты Алиса»: the hub has a short answer to that.
    "yandex": rf"(?:(?:чем|как|почему|зачем) )?ты {_IS}(?:яндекс\w*|алис(?!а\b)\w+)"
              r"|тебя (?:сделал|создал) яндекс|яндекс тебя (?:сделал|создал)",
    "hears": rf"(?:(?:зачем|почему) )?ты (?:\w+ ){{0,3}}(?:подслушиваешь|записываешь)(?: {_US})*"
             rf"|ты (?:\w+ )?слушаешь (?:\w+ )?разговоры|кто (?:еще )?(?:{_US} )+слышит"
             rf"|кто (?:еще )?слышит(?: {_US})+"
             r"|(?:куда|кому) (?:\w+ ){1,3}(?:мои|наши) (?:слова|разговоры|записи)",
    "made": r"кто тебя (?:\w+ )?(?:сделал|создал|придумал|написал|разработал|собрал)"
            r"|кто твой (?:создатель|разработчик|автор)",
    "works": r"(?:на|из) ч(?:ем|его) ты (?:\w+ )?(?:работаешь|сделана|построена|основана|состоишь)"
             r"|как ты (?:устроена|работаешь|сделана)|что у тебя (?:внутри|под капотом)"
             r"|откуда ты (?:\w+ ){0,2}знаешь(?: ответы)?"
             r"|кто (?:\w+ ){0,2}отвечает на (?:\w+ )?вопросы"
             r"|(?=.*\bт(?:ы|еб[яе])\b)как(?:ая|ую|ой|ие) (?:(?:у|ты|тебя|используешь|языков\w+) )*"
             r"(?:нейросет|модел|технологи|движ)\w+(?: (?:у|в|ты|тебя|тебе|используешь|стоит))*"
             rf"|ты {_IS}(?:гугл\w*|google|(?:д?ж|г)емин\w+|gemini|клод\w*|claude|нейросеть"
             r"|чат ?(?:гпт|джи ?пи ?ти|gpt)|chatgpt|языковая модель)"}.items()}


def asked(words: str) -> str:
    """Which of the `facts` this phrase in plain words asks for, "" if none."""
    return next((topic for topic, way in _ASKED.items() if way.fullmatch(words)), "")


def facts(claude: bool, asks: bool) -> dict[str, str]:
    """What she says to each, in some ten seconds: whether `claude` answers her questions, and
    whether she `asks` the station's own Alice."""
    either = " или ".join(["Антропику"] * claude + ["Яндексу"] * asks)
    return {
        "made": "Меня собрали для этого дома из открытых программ"
                + ". Сейчас на вопросы отвечает Клод" * claude + ".",
        "works": "Я программа на домашнем компьютере. Дом, погоду и таймеры знаю сама"
                 + ", на вопросы отвечает Клод" * claude + "."
                 + " Остальное прошу у Яндекса." * asks,
        "yandex": "Я Вега, программа на домашнем компьютере, а не Яндекс. Но колонка его"
                  + ", и песню по названию или такси я прошу у его помощницы" * asks + ".",
        "hears": "Слова я разбираю дома и звук не храню."
                 + f" Если ответа дома нет, слова уходят {either}." * bool(either)
                 + " Когда мы просто болтаем, Антропику уходит всё, что сказано." * claude
                 + " А помощница Яндекса слушает в колонке сама по себе."}


def told(facts: dict[str, str]) -> str:
    """The same for a model that answers in her name."""
    return ("О себе ты знаешь только это и, если спросят, говоришь честно и без выдумок: "
            f"{' '.join(facts.values())} Имени «Алиса» вслух не произноси: колонка на него "
            "отзовётся.")
