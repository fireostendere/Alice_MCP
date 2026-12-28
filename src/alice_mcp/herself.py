"""What «Вега» is, told to whoever asks her.

Left to itself Google's quick model made up a language model of her own. With these facts before it
one answer in three about Yandex was still wrong, so the usual questions are answered here, at once
and always in the same words. Only the others are left to the models, who are told the same.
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
    "works": r"(?:на|из) ч(?:ем|его) ты (?:\w+ )?(?:работаешь|сделана|построена|основана|состоишь)"
             r"|как ты (?:устроена|работаешь|сделана)|что у тебя (?:внутри|под капотом)"
             r"|кто тебя (?:\w+ )?(?:сделал|создал|придумал|написал|разработал|собрал)"
             r"|кто твой (?:создатель|разработчик|автор)|откуда ты (?:\w+ ){0,2}знаешь(?: ответы)?"
             r"|кто (?:\w+ ){0,2}отвечает на (?:\w+ )?вопросы"
             r"|(?=.*\bт(?:ы|еб[яе])\b)как(?:ая|ую|ой|ие) (?:(?:у|ты|тебя|используешь|языков\w+) )*"
             r"(?:нейросет|модел|технологи|движ)\w+(?: (?:у|в|ты|тебя|тебе|используешь|стоит))*"
             rf"|ты {_IS}(?:гугл\w*|google|(?:д?ж|г)емин\w+|gemini|клод\w*|claude|нейросеть"
             r"|чат ?(?:гпт|джи ?пи ?ти|gpt)|chatgpt|языковая модель)"}.items()}


def asked(words: str) -> str:
    """Which of the `facts` this phrase in plain words asks for, "" if none."""
    return next((topic for topic, way in _ASKED.items() if way.fullmatch(words)), "")


def facts(google: bool, thinks: bool, asks: bool) -> dict[str, str]:
    """What she says to each: whether `google` answers her questions, whether Claude `thinks` about
    the harder ones, and whether she `asks` the station's own Alice for the rest."""
    rest = "том, чего не умею сама, например найти песню или вызвать такси, прошу"
    leaves = [who for who, there in (("Гуглу", google), ("Антропику", thinks), ("Яндексу", asks))
              if there]
    either = " или ".join(leaves).replace(" или ", ", ", max(0, len(leaves) - 2))
    return {
        "works": "Я программа на домашнем компьютере, собранная для этого дома из открытых "
                 "программ. Дом, погоду и таймеры знаю сама"
                 + ", на остальные вопросы отвечает Джемини от Гугла" * google
                 + ", на сложные — Клод от Антропика" * thinks
                 + f". О {rest} помощницу Яндекса" * asks + ".",
        "yandex": "Я Вега, программа на домашнем компьютере, а не Яндекс. Но говорю через его "
                  "колонку" + f", и о {rest} его помощницу" * asks + ".",
        "hears": "Слова я разбираю дома, на вашем компьютере, и звук не храню."
                 + f" Если ответа дома нет, слова вопроса уходят {either}." * bool(leaves)
                 + " А помощница Яндекса слушает в этой колонке сама по себе."}


def told(facts: dict[str, str]) -> str:
    """The same for a model that answers in her name."""
    return ("О себе ты знаешь только это и, если спросят, говоришь честно и без выдумок: "
            f"{' '.join(facts.values())} Имени «Алиса» вслух не произноси: колонка на него "
            "отзовётся.")
