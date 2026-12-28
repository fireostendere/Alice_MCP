"""An order to the home that is carried out needs no words: a short sound says so.

Stock Alice has two of them, for on and for off («Выполнять команды умного дома без лишних слов»
in her settings). What tells more than that it is done, a regret above all, is still said.
"""

from __future__ import annotations

import re

ON, OFF = "on", "off"
_OFF = set("""выключи выключить отключи отключить выруби вырубить погаси погасить гаси потуши
    потушить туши закрой закрыть опусти опустить останови остановить приостанови приостановить
    прекрати закончи закончить заверши завершить домой базу зарядку""".split())
_ON = set("""включи включить вруби врубить зажги зажечь запусти запустить открой открыть начни
    начинай начать продолжи продолжай поставь поставить ставь установи установить выставь
    выставить сделай сделать прибавь прибавить убавь убавить увеличь увеличить уменьши уменьшить
    подними поднять приглуши переключи переключить измени изменить смени сменить поменяй поменять
    верни вернуть отправь отправить нагрей охлади убери уберись убирай пропылесось помой запри
    отопри заблокируй разблокируй активируй объяви""".split())
ORDERS = _ON | _OFF
# How Home Assistant says it,
_DONE = re.compile(
    r"(?:.+ )?(?:(?:в|вы|от)ключен|запущен|установлен|изменен|задан)[аоы]?(?: (?:в|на|зоны) .+)?"
    r"|включены .+|.+ (?:от|за)крыва[ею]тся|(?:от|за)крытие .+|положение задано.*"
    r"|(?:уборка|стрижка) начата|запущена уборка .+|убираю .+|возвращаюсь на .+|(?:.+ )?на паузе"
    r"|(?:выполн|переключ|возобновл|приостановл)ено|выполняю|(?:от|за)крываю|\w+ на \d+ процент\w*")
# and Alice, who has many ways and may name the thing, too.
_BARE = re.compile(
    r"(?:(?:ок|окей|есть|готово|хорошо|конечно|сделано|да|ага|угу|ладно|поняла|принято|легко"
    r"|пожалуйста|слушаюсь|договорились|так точно|без проблем|с (?:радостью|удовольствием)"
    r"|(?:одну )?(?:секунд|минут)\w+|сейчас|уже|все|и|будет|исполнено"
    r"|(?:(?:в|вы|от|пере)ключ|(?:от|за)кры|запус[кт]|(?:по|у|вы)?став|останов|остана|(?:с|по)?дел"
    r"|(?:из|с)мен|установ|устан|(?:при|у)бав|увелич|уменьш|выполн)\w*(?:ю|ла))(?: |$))+"
    r"(?:\w+ ?){0,4}")
_ONLY = {"выполнено", "готово"}  # Nobody answers a question like that.
_ASKS = {"забыл", "забыла", "забыли"}  # «Не забыл ли я выключить обогреватель».
DONE = "Готово"  # What Alice means who only makes such a sound herself.
_NOT = re.compile(r"\b(?:не|нет|но|ни\w+|ошибк\w*|позже|извини\w*|увы|жаль|нельзя)\b|\d")


def sign(request: str, answer: str) -> str:
    """Which sound tells as much as this answer to this request; none if it tells more."""
    words, said = set(_plain(request).split()), _plain(answer)
    if (words.isdisjoint(ORDERS) or words & _ASKS) and said not in _ONLY or "?" in answer or not (
            _DONE.fullmatch(said) or _BARE.fullmatch(said) and not _NOT.search(said)):
        return ""
    return ON if words.isdisjoint(_OFF) else OFF


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower().replace("ё", "е")))
