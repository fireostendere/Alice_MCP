"""«Доброе утро», «спокойной ночи» and «я ухожу»: what somebody who says no more than that wants to
know, put together from what the home answers anyway (docs/SMART_HOME.md)."""

from __future__ import annotations

import re

from alice_mcp import remarks

_POLITE = r"(?:(?:а|ну|и|вега|всем|дорогая|милая) )*"
WAYS = {
    "morning": re.compile(
        rf"{_POLITE}(?:с )?(?:добр(?:ое|ым) (?:утро|утречко|утром)|утречко|доброго (?:утра|утречка)"
        r"|(?:я|мы) (?:уже )?(?:проснул\w+|встал\w?))(?: вега)?"
        r"(?: (?:ну )?что (?:там |у (?:нас|меня) )?(?:на )?(?:сегодня|нового))?"
        r"|(?:включи |давай )?(?:утренн(?:ее шоу|юю сводку|ий выпуск)|сводку дня)"),
    "night": re.compile(
        rf"{_POLITE}(?:(?:спокойной|доброй) (?:ночи|ночки)|сладких снов|споки ноки"
        r"|(?:я|мы) (?:уже )?(?:ложусь|ложимся|пошел|пошла|пошли|иду|идем)? ?спать)(?: вега)?"),
    "leaving": re.compile(
        rf"{_POLITE}(?:я|мы) (?:уже )?(?:ухожу|уходим|ушел|ушла|ушли|пошел|пошла|пошли|поехал\w?"
        r"|уезжа\w+|выхожу|выходим)(?: (?:из дома|на работу|в магазин|гулять|по делам|отсюда))?"
        r"(?: вега)?|(?:пока )?(?:меня|нас) не будет дома"),
}
# What the hub is asked, in words that it knows (custom_sentences/ru/vega_state.yaml).
DATE, WEATHER, NEWS = "какое сегодня число", "какая сегодня погода", "какие новости"
LEFT = {"night": "что выключить перед сном", "leaving": "что выключить перед уходом"}
OFF = {"night": "выключи все перед сном", "leaving": "выключи все перед уходом"}
# «Спокойной ночи, выключи всё»: that room has to be dark as well, and «перед сном» leaves it out.
ALL_OFF = OFF | {"night": "выключи свет везде"}
ON = re.compile(r"\bвключ[её]н", re.IGNORECASE)  # In what it answers if anything is.
# «Выключи», but not «выключено» nor «выключил».
_SWITCH = (r"(?:выключ|отключ|выруб|погас|гаси|потуш|туши)"
           r"(?!\w*(?:ен[аоы]?|л[аои]?|ится|ился)\b)\w*")
ALL = re.compile(  # «Выключи всё».
    rf"(?:{_SWITCH} (?:везде )?(?:(?:весь )?свет (?:везде )?и )?(?:вообще )?вс[её](?: остальное)?"
    rf"|вс[её] {_SWITCH})(?: (?:и )?(?:везде|дома|пожалуйста))*")
MORE, SWITCH = "Рассказать новости?", "Выключить?"
_YES = re.compile(r"(?:(?:да|ага|угу|ну|и|давай|конечно|расскажи|рассказывай|выключи|выключай|можно"
                  r"|хочу|хотим|хорошо|пожалуйста|все|их|его|ее) ?)+")
_NO = re.compile(r"\b(?:не|нет|потом|позже|пусть)\b")


def meant(words: str) -> str | None:
    """Which of them these plain words are."""
    return next((which for which, way in WAYS.items() if way.fullmatch(words)), None)


def also(words: str) -> tuple[str, str] | None:
    """Which of them somebody says together with a request, and that request: «спокойной ночи,
    выключи свет». It is empty for «выключи всё, я ухожу»: see `ALL_OFF`."""
    for which, way in WAYS.items():
        greets = (re.fullmatch(rf"(?:{way.pattern}) (?:и )?(?P<asks>.+)", words)
                  or re.fullmatch(rf"(?P<asks>{_SWITCH} .*?)(?: и)? (?:{way.pattern})", words))
        if greets and ALL.fullmatch(greets["asks"]):
            return (which, "") if which in ALL_OFF else None
        if greets and remarks.stands(greets["asks"], ""):
            return which, greets["asks"]
    return None


def hello(which: str, hour: int) -> str:
    if which == "morning" and hour >= 12:
        return "Добрый день!" if hour < 18 else "Добрый вечер!"
    return {"morning": "Доброе утро!", "night": "Спокойной ночи.", "leaving": "Хорошего дня!"
            if 4 <= hour < 18 else "Хорошего вечера!"}[which]


def wanted(reply: str, wish: str) -> str:
    """What to do after a question, from the plain words of the reply: that `wish`, something else
    that somebody says instead, or nothing."""
    if _YES.fullmatch(reply):
        return wish
    if not reply or _NO.search(reply):
        return ""
    return re.sub("^(?:да |ну )*только ", "выключи ", reply)


def sentence(told: str) -> str:
    return told if not told or told[-1] in ".!?" else f"{told}."
