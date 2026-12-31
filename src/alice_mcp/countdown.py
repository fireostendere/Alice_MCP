"""«Начни обратный отсчёт до Нового года»: the last seconds, said on time (docs/SMART_HOME.md)."""

from __future__ import annotations

import re

COUNT = ("Десять!", "Девять!", "Восемь!", "Семь!", "Шесть!", "Пять!", "Четыре!", "Три!", "Два!",
         "Один!")  # Each of them takes less than a second to say.
YEAR, NOW, OFF = "year", "now", "off"
WISH, GO = "С Новым годом! Пусть он будет добрым и счастливым!", "Пуск!"
WHAT = "обратный отсчёт до Нового года"  # As it is called among the reminders.
READY, READY_S = "Внимание!", 1.2  # While that is said, the numbers are made.
SOON_S = 0.3  # So long before the first of them every station has it.
EARLY_S = 20  # So long before, all this is made.
LATE_S = 60  # A station that was away for longer keeps silent: whoever is there may be asleep.
SET = "Хорошо, отсчитаю последние десять секунд этого года."
NONE, UNSAVED = "Хорошо, без отсчёта.", "Не могу этого запомнить."

_NEW = r"(?:до|к|на|перед) (?:нов\w+ год\w*|полуно\w+|бо[йя] курантов)"
_TEN = r"(?:(?:с|от) десяти(?: до (?:одного|единицы|нуля|ноля))?)"
_FOR = r"(?:(?:мне|нам|всем|с нами|вместе|вслух|пожалуйста) )*"
_BEGIN = (rf"(?:(?:сделай|начни|начинай|запусти|включи|устрой|проведи|дай|поставь|давай|веди)"
          rf" {_FOR})?(?:обратн\w+ (?:отс?чет|счет)|отсчет)")
_SAY = rf"(?:по|от|об?)?(?:считай|читай) {_FOR}"
_LAST = r"(?:(?:последни\w+ )?(?:десять )?(?:секунд\w* )?|врем\w+ )"
_ASKS = {
    OFF: rf"(?:отмени|убери|выключи|не надо|не нужен|не нужно|останови) (?:обратн\w+ )?отс?чет\w*"
         rf"(?: {_NEW})?",
    YEAR: rf"{_BEGIN} {_FOR}{_NEW}|{_SAY}{_LAST}{_NEW}"
          r"|поздравь (?:нас|меня|всех)(?: с новым годом)? (?:ровно )?в (?:полночь|двенадцать)"
          r"(?: ночи| часов)?",
    NOW: rf"{_BEGIN}(?: {_TEN})?|{_SAY}{_TEN}",
}
_EVERYWHERE = re.compile(r" (?:везде|во всех комнатах|на всех (?:колонках|станциях))$")


def asked(words: str) -> tuple[str, bool] | None:
    """What these plain words want of her, and whether in every room."""
    here = _EVERYWHERE.sub("", words)
    wish = next((way for way, said in _ASKS.items() if re.fullmatch(said, here)), None)
    return (wish, here != words) if wish else None
