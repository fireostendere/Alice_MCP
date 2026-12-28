"""What somebody may have meant who asked in words of their own.

The program and the hub know fixed phrases, and «в зале темновато» is none of them. A small Russian
model at home, taught with many ways to ask for each command (`scripts/router.py`), names the
command within some 2 ms, and how sure it is. What it is sure of is said here in the words that
they do know, with the room, the time or the length from the phrase. The rest is for somebody who
knows more (gemini.py), and so is whatever cannot be undone with a word.
"""

from __future__ import annotations

import importlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

from alice_mcp import moments, sums

SURE = 0.8  # Then 19 of 20 commands were right that it named for phrases it had never seen.
# In {braces} what the phrase must tell, too; a room may be left out. «What» no rule finds here.
COMMANDS = {
    "light_on": "включи свет {room}", "light_off": "выключи свет {room}",
    "brighter": "сделай свет ярче {room}", "dimmer": "сделай свет тусклее {room}",
    "night_on": "включи ночник", "vacuum_on": "включи пылесос",
    "vacuum_off": "останови пылесос", "vacuum_home": "верни пылесос на базу",
    "dry_on": "включи осушитель", "dry_off": "выключи осушитель",
    "heat_on": "включи обогреватель {room}", "heat_off": "выключи обогреватель {room}",
    "cool_on": "включи кондиционер {room}", "cool_off": "выключи кондиционер {room}",
    "pc_on": "включи компьютер", "pc_off": "выключи компьютер", "all_off": "выключи всё",
    "is_on": "включен ли {what}", "what_on": "что сейчас включено",
    "temp_in": "какая температура {room}", "hum_in": "какая влажность {room}",
    "time": "который час", "date": "какое сегодня число", "timer": "поставь таймер на {length}",
    "timer_left": "сколько осталось до таймера", "timer_off": "отмени таймер",
    "alarm": "поставь будильник {moment}", "alarm_off": "отмени будильник",
    "alarm_ask": "какие у меня будильники", "remind": "напомни {moment} {what}",
    "remind_ask": "какие у меня напоминания", "buy_add": "добавь {what} в список покупок",
    "buy_read": "что в списке покупок", "buy_done": "вычеркни {what} из списка покупок",
    "buy_clear": "очисти список покупок", "todo_add": "добавь задачу {what}",
    "todo_read": "какие у меня дела", "weather": "какая погода",
    "weather_day": "какая погода {day}", "weather_city": "какая погода в {what}",
    "rain": "будет ли дождь {day}", "clothes": "что надеть", "wind": "какой ветер",
    "temp_out": "какая температура на улице", "news": "новости", "news_about": "новости {what}",
    "rate": "курс {coin}", "convert": "сколько будет {money}", "louder": "громче",
    "quieter": "тише", "pause": "пауза", "resume": "продолжи", "radio": "включи радио {what}",
    "radio_other": "другое радио", "sleep": "выключи музыку через {length}"}
# And what is asked for only by those who know more.
MORE_COMMANDS = ("включи {what} {room}", "выключи {what} {room}", "включи подсветку",
                 "яркость {what} {number} процентов", "выключи подсветку", "открой шторы {room}",
                 "закрой шторы {room}", "установи {what} на {number} градусов",
                 "погода на неделю", "громкость {number}", "через {length} {command}")
NAMES = {"room": "в КОМНАТА", "length": "СКОЛЬКО ВРЕМЕНИ", "moment": "КОГДА", "day": "КОГДА",
         "coin": "ВАЛЮТА", "money": "СКОЛЬКО ДЕНЕГ в ДРУГОЙ ВАЛЮТЕ", "what": "ЧТО",
         "number": "ЧИСЛО", "command": "КОМАНДА"}
# Whoever is misunderstood here oversleeps, loses a list or warms an empty room.
GRAVE = {"heat_on", "pc_off", "timer_off", "alarm_off", "buy_clear"}
# Nothing for the home, and the last of them needs some thought.
QUESTIONS = {"facts", "create", "chat", "think"}
CLOCK = {"time", "timer_left", "alarm_ask"}
# More than one thing, a condition, a «не» or what has been: a single command would miss that.
MORE = re.compile(r"\b(?:и|а|но|или|потом|затем|когда|если|пока|кроме|только|не|нет|без"
                  r"|(?:поза)?вчера)\b")
NAMED = re.compile(r"\b(?:подсвет|ночник)")  # Lights of their own: «свет» is all the others.
ROOMS = {"спальн": "в спальне", "кухн": "на кухне", "зал": "в зале", "гостин": "в гостиной",
         "детск": "в детской", "кабинет": "в кабинете", "ванн": "в ванной",
         "коридор": "в коридоре", "прихож": "в прихожей", "туалет": "в туалете",
         "балкон": "на балконе"}
_ROOM = re.compile(rf"\b({'|'.join(ROOMS)})\w{{0,3}}\b")
DAYS = {"послезавтра": "послезавтра", "завтра": "завтра", "выходн": "на выходных",
        **{day[:-1]: ("во " if day == "вторник" else "в ") + day for day in moments.DAYS}}
_DAY = re.compile(rf"\b({'|'.join(DAYS)})\w{{0,3}}\b")
COINS = {"евр": "евро", "доллар": "доллара", "бакс": "доллара"}
_COIN = re.compile(rf"\b({'|'.join(COINS)})\w{{0,3}}\b")


class Router:
    """A folder with `router.onnx` and `router.json`: its pieces of words and its commands."""

    def __init__(self, folder: Path) -> None:
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"
        runtime, self.numpy = map(importlib.import_module, ("onnxruntime", "numpy"))
        options = runtime.SessionOptions()
        options.intra_op_num_threads = 2
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.net = runtime.InferenceSession(str(folder / "router.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        told = json.loads((folder / "router.json").read_text("utf-8"))
        self.pieces = {piece: number for number, piece in enumerate(told["pieces"])}
        self.names = told["names"]

    def meant(self, said: str) -> tuple[str, float]:
        """A key of COMMANDS, one of QUESTIONS, «alice» or «nobody», and how sure that is."""
        ids = self.numpy.array([cut(said, self.pieces)], "int64")
        odds = self.net.run(None, {"ids": ids})[0][0]
        best = int(odds.argmax())
        return self.names[best], float(odds[best])


def cut(said: str, pieces: dict[str, int]) -> list[int]:
    """These words as such a model reads them: of each the longest known piece, and so on."""
    found = [pieces["[CLS]"]]
    for word in _words(said):
        at, parts = 0, list[int]()
        while at < len(word):
            for end in range(len(word), at, -1):
                piece = ("##" if at else "") + word[at:end]
                if piece in pieces:
                    break
            else:
                parts = [pieces["[UNK]"]]
                break
            parts.append(pieces[piece])
            at = end
        found += parts
    return [*found, pieces["[SEP]"]]


# Not «выключи всё»: that was made of «спокойной ночи», with the printer still at work; and not
# today's date, which was made of a question about tomorrow's.
OFFERS = *(form for name, form in COMMANDS.items() if name not in {"all_off", "date"}
           ), *MORE_COMMANDS
_KNOWN = re.compile(re.sub(r"\{\w+\}", ".+", "|".join(OFFERS).replace(
    " {room}", "(?: .+)?").replace("{money}", rf".+ {sums._MONEY} в \w+").replace("ё", "е")))
_BLANK = re.compile(rf"\b(?:{'|'.join(re.findall(r'[А-Я]{2,}', ' '.join(NAMES.values())))})\b")


def offers() -> list[str]:
    """The commands as somebody can read them who is to choose one."""
    return [" ".join(form.format(**NAMES).split()) for form in OFFERS]


def known(command: str) -> str:
    """This command as the home hears it, nothing if it is none of them or lacks something."""
    said = " ".join(_words(command)).removesuffix(" в комнате")
    return said if _KNOWN.fullmatch(said) and "выключи все" not in said and (
        not _BLANK.search(command)) else ""


def phrase(name: str, said: str, now: datetime) -> str | None:
    """This command as the home knows it, None if this phrase may want more than that."""
    said = " ".join(_words(said))
    if name == "all_off":
        return said  # In the very words: it is Alice's, and may be meant for the lamps alone.
    form = COMMANDS.get(name)
    if form is None or name in GRAVE or MORE.search(said) or (
            name != "night_on" and NAMED.search(said)):
        return None
    lasts = moments.duration(said)
    _, at, every = moments.understood(said, now, alarm=name == "alarm")
    found = {"room": _only(_ROOM, ROOMS, said), "day": _only(_DAY, DAYS, said),
             "coin": _only(_COIN, COINS, said), "length": lasts and moments.length(lasts[0]),
             "moment": at and moments.spoken(at, every, now)}
    wanted = set(re.findall(r"\{(\w+)\}", form))
    # «Через час» is a moment, too, and «завтра в семь» a day; «час» may be asked for.
    same = {"length", "moment"} | ({"day"} if "moment" in wanted else set())
    if wanted & {"length", "moment", "day"} or name in CLOCK:
        found = {each: more for each, more in found.items() if each in wanted or each not in same}
    if any(more is not None for each, more in found.items() if each not in wanted) or any(
            not found.get(each) for each in wanted - {"room"}) or found["room"] == "":
        return None
    at_home = "дома" if name in {"temp_in", "hum_in"} else ""
    return " ".join(form.format(**{**found, "room": found["room"] or at_home}).split())


def _only(pattern: re.Pattern[str], names: dict[str, str], said: str) -> str | None:
    """Which of these it names; "" if there are several."""
    named = {names[each] for each in pattern.findall(said)}
    return named.pop() if len(named) == 1 else "" if named else None


def _words(said: str) -> list[str]:
    return re.findall(r"\w+", said.lower().replace("ё", "е"))
