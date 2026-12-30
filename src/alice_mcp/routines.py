"""«Доброе утро», «спокойной ночи» and «я ухожу»: what somebody who says no more than that wants to
know, put together from what the home answers anyway (docs/SMART_HOME.md)."""

from __future__ import annotations

import re

_POLITE = r"(?:(?:а|ну|и|вега|всем|дорогая|милая) )*"
WAYS = {
    "morning": re.compile(
        rf"{_POLITE}(?:с )?(?:добр(?:ое|ым) (?:утро|утречко|утром)|утречко|доброго (?:утра|утречка)"
        r"|(?:я|мы) (?:уже )?(?:проснул\w+|встал\w?))(?: вега)?"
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
ON = re.compile(r"\bвключ[её]н", re.IGNORECASE)  # In what it answers if anything is.
MORE, SWITCH = "Рассказать новости?", "Выключить?"
_YES = re.compile(r"(?:(?:да|ага|угу|ну|и|давай|конечно|расскажи|рассказывай|выключи|выключай|можно"
                  r"|хочу|хотим|хорошо|пожалуйста|все|их|его|ее) ?)+")
_NO = re.compile(r"\b(?:не|нет|потом|позже|пусть)\b")


def meant(words: str) -> str | None:
    """Which of them these plain words are."""
    return next((which for which, way in WAYS.items() if way.fullmatch(words)), None)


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


def told(*parts: str) -> str:
    """All of them, one sentence after the other, without those that are empty."""
    return " ".join(part if part[-1] in ".!?" else f"{part}." for part in map(str.strip, parts)
                    if part)
