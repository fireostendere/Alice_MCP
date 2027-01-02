"""What somebody may have meant who asked in words of their own.

The program and the hub know fixed phrases, and «в зале темновато» is none of them. A small Russian
model at home, taught with many ways to ask for each command (`scripts/router.py`), names the
command within some 2 ms, and how sure it is. What it is sure of is said here in the words that
they do know, with the room, the time, the colour or the length from the phrase. Nothing that was
said gets lost: a phrase that tells more than its command could is for somebody who knows more
(claude.py), and so is whatever cannot be undone with a word. But who names a thing that is not at
home means the nearest one that is: the hub has been asked for the words themselves before.
"""

from __future__ import annotations

import importlib
import json
import os
import re
from collections.abc import Collection, Mapping
from datetime import datetime
from pathlib import Path

from alice_mcp import moments, sums

SURE = 0.8  # Then 19 of 20 commands were right that it named for phrases it had never seen.
# In {braces} what the phrase must tell, too; room and colour may be left out. «What» no rule finds.
COMMANDS = {
    "light_on": "включи {colour} свет {room}", "light_off": "выключи свет {room}",
    "brighter": "сделай свет ярче {room}", "dimmer": "сделай свет тусклее {room}",
    "night_on": "включи ночник", "vacuum_on": "включи пылесос",
    "vacuum_off": "останови пылесос", "vacuum_home": "верни пылесос на базу",
    "dry_on": "включи осушитель", "dry_off": "выключи осушитель",
    "heat_on": "включи обогреватель {room}", "heat_off": "выключи обогреватель {room}",
    "cool_on": "включи кондиционер {room}", "cool_off": "выключи кондиционер {room}",
    "pc_on": "включи компьютер", "pc_off": "выключи компьютер", "all_off": "выключи всё",
    "is_on": "включен ли {what}", "what_on": "что сейчас включено {room}",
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
# «Жарко» wants it to cool, whatever it did when it was last on.
COOLS, _AIR = "включи кондиционер на охлаждение {room}", re.compile(r"\b(?:кондиц|конде|сплит)")
# What those may name who know more, by subject: one of the above, or in full. Not «выключи всё»:
# that was made of «спокойной ночи», with the printer still at work; and not today's date, which
# was made of a question about tomorrow's.
OFFERS = {subject: [COMMANDS.get(each, each) for each in re.split(r";\s+", forms)]
          for subject, forms in {
    "Свет": """light_on; включи свет на {number} процентов {room}; light_off;
        выключи свет везде кроме {but}; brighter; dimmer;
        сделай свет теплее {room}; сделай свет холоднее {room}; включи режим {mode} {room};
        night_on; включи подсветку; выключи подсветку""",
    "Приборы": f"""vacuum_on; vacuum_off; vacuum_home; слишком сухо; слишком сыро; dry_on; dry_off;
        осушитель на {{number}} процентов; heat_on; heat_off; cool_on; {COOLS};
        включи кондиционер на обогрев {{room}}; cool_off;
        установи {{what}} на {{number}} градусов {{room}}; сделай на {{number}} градуса теплее;
        сделай на {{number}} градуса холоднее; pc_on; pc_off; включи {{what}} {{room}};
        выключи {{what}} {{room}}; открой шторы {{room}}; закрой шторы {{room}}""",
    "Что в доме": """is_on; what_on; temp_in; hum_in; что было дома {day}; кто звонил в дверь;
        как там печать""",
    "Время": """time; который час в {city}; timer; поставь таймер на {length} на {what};
        timer_left; добавь к таймеру {length}; timer_off; alarm;
        поставь будильник {moment} под радио {what}; перенеси будильник на {moment};
        отложи будильник на {length}; alarm_off; alarm_ask; remind; remind_ask;
        через {length} {command}; в {hour} {command}; каждый день в {hour} {command};
        на закате {command}; если {happens} {command}; скажи когда {what} закончит""",
    "Списки и память": """buy_add; buy_read; buy_done; buy_clear; todo_add; todo_read;
        запомни что {what}; что у меня в календаре {day}; добавь в календарь {what} {moment}""",
    "Погода и новости": """weather; weather_day; weather_city; погода на неделю; rain;
        будет ли снег {day}; wind; temp_out; clothes; когда рассвет {day}; когда закат {day}; news;
        новости {topic}; rate; convert; где рядом {what}""",
    "Звук": """louder; quieter; громкость {number}; pause; resume; radio; radio_other;
        включи {kind} музыку {room}; включи звуки {sound}; включи сказку;
        включи другую сказку; включи подкаст;
        продолжи книгу; продолжи подкаст; выключи музыку {room}; sleep;
        перенеси музыку {source} в {where}; что сейчас играет; включи блютуз""",
    "Люди": """передай {whom} что {what}; передай {whom} чтобы {what}; спроси {at} {what};
        позови {who} {what}; позвони в {where}; есть ли сообщения; не беспокой меня {length};
        не беспокой меня до {moment}; можно беспокоить; повтори""",
    "Досуг": """рецепт {dish}; расскажи анекдот; загадай загадку; расскажи стих;
        давай поиграем в {game}; подбрось монетку; брось кубик"""}.items()}
NAMES = {"room": "[в КОМНАТА]", "at": "в КОМНАТА", "but": "КОМНАТЫ", "source": "[из КОМНАТЫ]",
         "where": "КОМНАТУ", "city": "ГОРОДЕ", "length": "СКОЛЬКО ВРЕМЕНИ", "moment": "КОГДА",
         "day": "КОГДА", "hour": "СКОЛЬКО ЧАСОВ", "coin": "ВАЛЮТА",
         "money": "СКОЛЬКО ДЕНЕГ в ДРУГОЙ ВАЛЮТЕ", "what": "ЧТО", "number": "ЧИСЛО",
         "happens": "СТАЛО ТАК (видны температура, влажность и что прибор включён или закончил)",
         "topic": "ЧЕГО (мира, технологий, войны, политики, города, сербии, россии, экономики, "
                  "науки, спорта)",
         "game": "ИГРУ (города, загадки, викторину, угадай число, правду или ложь, таблицу "
                 "умножения)",
         "command": "КОМАНДА", "colour": "[КАКОЙ]", "dish": "ЧЕГО", "whom": "КОМУ", "who": "КОГО",
         "mode": "КАКОЙ (рассвет, закат, вечерний, романтика, свеча, вечеринка, игра, чтение, "
                 "рождество, северное сияние, сказочные огни)",
         "kind": "КАКУЮ (весёлую, спокойную, танцевальную, грустную, детскую, джазовую)",
         "sound": "ЧЕГО (леса, моря, дождя, птиц, ручья, костра, ветра, грозы, вентилятора)"}
# Whoever is misunderstood here oversleeps, loses a list or warms an empty room.
GRAVE = {"heat_on", "pc_off", "timer_off", "alarm_off", "buy_clear"}
_WARMS = re.compile(r"(?:включи|вруби|запусти) \w+")  # Whatever may be meant with that.
# These things have settings of their own, which only the hub and Alice know: one of them the hub
# knows without a verb.
DEVICES = {f"{thing}_{way}" for thing in ("dry", "heat", "cool", "vacuum", "pc")
           for way in ("on", "off")}
# Nothing for the home, and the last of them needs some thought.
QUESTIONS = {"facts", "create", "chat", "think"}
CLOCK = {"time", "timer_left", "alarm_ask"}
# More than one thing, a condition, a «не» or what has been: a single command would miss that.
MORE = re.compile(r"\b(?:и|а|но|или|потом|затем|когда|если|пока|кроме|только|не|нет|без"
                  r"|(?:поза)?вчера|назад|зачем|почему|\w+ключил\w*)\b")
_LEADS = re.compile(r"^(?:(?:а|и|ну|так|вега) )+")
NAMED = re.compile(r"\b(?:подсвет|ночник)")  # Lights of their own: «свет» is all the others.
ROOMS = {"спальн": "в спальне", "кухн": "на кухне", "зал": "в зале", "гостин": "в гостиной",
         "детск": "в детской", "кабинет": "в кабинете", "ванн": "в ванной",
         "коридор": "в коридоре", "прихож": "в прихожей", "туалет": "в туалете",
         "балкон": "на балконе"}
_ROOM = re.compile(rf"\b(?!зал(?!(?:[аеу]|ом)?\b))({'|'.join(ROOMS)})\w{{0,3}}\b")  # Not «залей».
_IN_ROOM = re.compile(r"^((?:включи|выключи|сделай|открой|закрой|какая|включен|что) .+) (?:в|на) "
                      rf"{_ROOM.pattern}$")
DAYS = {"послезавтра": "послезавтра", "завтра": "завтра", "выходн": "на выходных",
        **{day[:-1]: ("во " if day == "вторник" else "в ") + day for day in moments.DAYS}}
_DAY = re.compile(rf"\b({'|'.join(DAYS)})\w{{0,3}}\b")
# All that a question about the weather at home may hold: in «погода златибор» a place is left.
_HERE = re.compile(
    rf"{_DAY.pattern}|\b(?:погод\w*|прогноз\w*|как(?:ая|ой|ую|ое|ие)?|что|чего|че|там|тут|здесь"
    r"|сейчас|теперь|нынче|сегодня\w*|будет|ждет|нас|нам|мне|меня|на|во?|у|за|со?|по|об?|про|ну|а|и"
    r"|же|ли|то|день|дня|днем|утр(?:о|ом|а)|вечер\w{0,2}|ноч[ьи]ю?|недел[яюие]|улице?|окном|дома"
    r"|город[еу]?|дворе|(?:под|рас)?скажи|покажи|узнай|глянь|посмотри|хочу|знать|можешь|вообще"
    r"|пожалуйста|такая|творит(?:ся|ься)|происходит|делается|подробн\w+|ближайш\w+|эт\w{1,2}|весь)\b")
COINS = {"евр": "евро", "доллар": "доллара", "бакс": "доллара"}
_COIN = re.compile(rf"\b({'|'.join(COINS)})\w{{0,3}}\b")
COLOURS = {re.sub("(ый|ой|ий)$", "", colour): colour for colour in (  # All that the hub knows.
    "красный коралловый оранжевый желтый салатовый зеленый изумрудный бирюзовый голубой синий "
    "лунный сиреневый фиолетовый пурпурный розовый малиновый лиловый белый теплый холодный "
    "дневной мягкий").split()}
_COLOUR = re.compile(rf"\b({'|'.join(COLOURS)})(?:[ыио]й|[ео]го|[ыиое]м|[ую]ю|[ая]я|ое"
                     r"|(?<=син)е[ей]|еньк\w+|[ое]ват\w+|(?<!тепл)(?<!холодн)о)\b")
_TOO = re.compile(r"\b(?:слишком|чересчур)\b")
# The model takes «слишком тихо» for «тише»: what somebody complains of is not to get worse. A wish
# has a verb, «сделай тихо».
_WORSE = {name: re.compile(r"^(?!.*\b(?:сдела|включ|вруб|выстав|пусть|дава|хоч|над[оа]|нужн|подуй"
                           rf"|може)).*\b(?:{words})(?:о|[ыио]й|[ао]я|[оы]е|ие)?\b")
          for name, words in {
              "quieter": "тих", "louder": "громк|шумн", "dimmer": "тускл|темн|мрачн",
              "brighter": "ярк|светл", "light_on": "ярк|светл", "heat_on": "жарк|душн",
              "cool_on": "холодн|прохладн|свеж|зябк"}.items()}
# It has never seen the like of these, and is sure of a command all the same.
_STRAYS = re.compile(
    r"^(?:я (?:уже |только что )?\w+(?:лся|лась|л|ла)$|(?:подо|обо|по)жди|сколько (?:можно|ждать)"
    r"|что (?:тут |там |у вас |у нас )?(?:случилось|произошло)$|(?:за|от)крой (?:холод|мороз)ильник"
    r"|(?:пере|про|от)мота|.*\bлунный (?:день|календарь)"
    r"|во сколько (?!.*(?:будильник|разбуд|встав|вста[тн]|подъем|просып))"
    r"|(?:робот )?пылесос (?:\w+ )?\w+(?:ый|ся|л|ит)$)")
# To the model that looks like «потише» and «погромче».
_NOT_LOUD = re.compile(r"\bпо(?:суш|влаж|медл|быстр)")
# «Клубный свет» is more than the light, but «верхний свет» is not.
_KIND = (rf"(?!{'|'.join(ROOMS)}|верхн|нижн|общ|основн|главн|больш|обычн|нормальн|[кт]ак|друг|сам"
         r"|включ|зажж)\w{3,}(?:[ыио]й|[ыи]м)\b")
_KIND_OF_LIGHT = re.compile(rf"\b{_KIND} свет|\bсвет\w* (?:\w+ )?{_KIND}")
# «Выключи свет дома» means all of it, but «дома темно» only this room.
_ALL = re.compile(r"\b(?:везде|(?:по)?всюду|весь дом|вс(?:его|ем|ю|ей) (?:дом|квартир)|весь свет"
                  r"|все (?:ламп|освещ|светильник|люстр))")
_HOME = re.compile(r"\b(?:дома|доме|квартире)\b")
_MANY = re.compile(rf"{_HOME.pattern}|\bвсе\b")
_LEVEL = re.compile(rf"\b(?:\d+\b|(?:{'|'.join(sums.NUMBERS)})\b|процент|градус|полн(?:ую|ой)\b"
                    r"|(?:макс|мин)им(?:ум|альн)|режим)")
_SETS = re.compile(rf"\b(?:(?:на|до) {_LEVEL.pattern}|процент|режим)")  # But «тут сорок градусов».
_DRIES = re.compile(rf"^\w+ (?=осушитель на (?:(?:{'|'.join(sums.NUMBERS)}) ?)+(?:процент\w*)?$)")
# What an order can be about, by the beginning of its name.
_THING = re.compile(r"\b(свет|ламп|люстр|торшер|телеви|теле[кф]|телик|экран|монитор|диспле|планшет"
                    r"|комп|принтер|чайник|духовк|плит|вытяжк|холодильник|стирал|посудомо|утюг|очист"
                    r"|пылесос|робот|кондиц|конде|сплит|осушит|увлажн|ионизат|обогрев|батаре|радиатор"
                    r"|вентил|штор|жалюз|окн|двер|ворот|зам[ко]к|музык|песн|трек|радио|видео|фильм|сериал"
                    r"|мульт|сказк|книг|бас[ыо]|таймер|будильник|новост|покупк|подарк|розетк|камер)")
_PLACE = re.compile(r"\b(во?|на|под|над|у|за|ко?|по|из|от|до|около|возле) (\w+)")
# No place of its own, or none at all: «в доме», «на семь», «в синий».
_NOWHERE = re.compile(rf"(?:{'|'.join(sums.NUMBERS)}|\d+"
                      r"|(?:вс[еюя]|дом|квартир|час|минут|секунд|пол)\w*)$")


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
        self.seen = told["seen"]  # With which commands it was taught each of `named`.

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


_FORMS = "|".join(form for forms in OFFERS.values() for form in forms
                  if "{command}" not in form).replace("ё", "е")
for blank, means in ((" {room}", "(?: (?:(?:в|на) .+|везде|дома))?"), (" {source}", "(?: из .+)?"),
                     ("{colour} ", "(?:.+ )?"), ("{money}", rf".+ {sums._MONEY} в \w+"),
                     ("{topic}", "(?:мира|технологий|войны|политики|(?:города|белграда|сербии)"
                                 "|россии|экономики|науки|спорта)"),
                     ("{game}", "(?:города|загадки|викторину|угадай число|правду или ложь"
                                "|таблицу умножения)"),
                     (r"градус\w+", "градус(?:а|ов)?"), ("процентов", "процент(?:а|ов)?"),
                     (r"\{\w+\}", ".+")):
    _FORMS = means.join(re.split(blank, _FORMS))
_KNOWN = re.compile(_FORMS)
_WAITS = re.compile(r"(?:если|через|кажд\w+|по|на|во?|сегодня|завтра|послезавтра) ")
_SUN = re.compile(r"\bна (?:закате|рассвете)\b")
_ASKS = re.compile(r"(?!скажи)(?:как|котор|сколько|когда|будет|что |новост|курс|есть|включен|где )")
_ONLY_ALL = re.compile(r"\bпылесос (?:на|в) (?!базу)")  # It goes everywhere.
_BLANK = re.compile(rf"\b(?:{'|'.join(re.findall(r'[А-Я]{2,}', ' '.join(NAMES.values())))})\b")


def offers() -> str:
    """The commands as somebody can read them who is to choose one."""
    return "\n".join(f"- {subject}: " + "; ".join(
        " ".join(form.format(**NAMES).split()) for form in forms)
        for subject, forms in OFFERS.items())


def known(command: str) -> str:
    """This command as the home hears it, nothing if it is none of them or lacks something."""
    said = re.sub(r" в(?: комнате| везде)?$", "", " ".join(_words(command)))
    said = re.sub(r"^включен[аоы]? (?!ли )", "включен ли ", said)
    said = re.sub(r"^(какие у меня \w+) .+", r"\1", said)  # All of them are told, whenever due.
    said = re.sub(r"(какая погода) на улице$", r"\1", said)
    said = _IN_ROOM.sub(lambda room: f"{room[1]} {ROOMS[room[2]]}", said)
    if _WAITS.match(said):  # What is to be done then is one of them, too.
        words, now = said.split(), datetime.now()
        for at in range(2, len(words)):
            when, does = " ".join(words[:at]), re.sub("^расс?кажи", "скажи", " ".join(words[at:]))
            tells = known(does.removeprefix("скажи "))
            left, due, _ = moments.understood(_SUN.sub("в полдень", when), now)
            if words[0] == "если" and at > 2 or due and not left:
                if tells and _ASKS.match(tells):
                    return f"{when} скажи {tells}"
                if does == tells or does == "скажи":
                    return f"{when} {does}"
        return ""
    return said if _KNOWN.fullmatch(said) and "выключи все" not in said and (
        not _BLANK.search(command) and not _ONLY_ALL.search(said)) else ""


def phrase(name: str, said: str, now: datetime,
           seen: Mapping[str, Collection[str]] | None = None) -> str | None:
    """This command as the home knows it, None if this phrase may want more than that. `seen` is
    what the model has learned with each of the things and places that somebody may name."""
    said = _LEADS.sub("", " ".join(_words(said)))
    if name == "all_off":
        return said  # In the very words: it is Alice's, and may be meant for the lamps alone.
    form = COOLS if name == "cool_on" and not _AIR.search(said) else COMMANDS.get(name)
    if form is None or MORE.search(said) or name != "night_on" and NAMED.search(said) or (
            name != "cool_on" and _STRAYS.search(said)) or (  # «Я вспотела»: that is an order.
            name in {"louder", "quieter"} and _NOT_LOUD.search(said)) or (
            name in _WORSE and _WORSE[name].search(said)) or (
            name.startswith("weather") and "погод" in said and _HERE.sub("", said).strip()):
        return None
    wanted = set(re.findall(r"\{(\w+)\}", form))
    if (_LEVEL.search(said) and not wanted & {"length", "moment", "money"}
            or seen is not None and any(name not in seen.get(each, ()) for each in named(said))
            or name in DEVICES and "room" not in wanted and _ROOM.search(said)):
        # There is no such thing at home, or the hub would have known it: the other one is meant.
        said = said.replace("увлажнител", "осушител")
        return (_DRIES.sub("", said) if name == "dry_on" else said) if name in DEVICES else None
    lasts = moments.duration(said)
    _, at, every = moments.understood(said, now, alarm=name == "alarm")
    found = {"room": _only(_ROOM, ROOMS, said), "day": _only(_DAY, DAYS, said),
             "coin": _only(_COIN, COINS, said), "length": lasts and moments.length(lasts[0]),
             "moment": at and moments.spoken(at, every, now)}
    if name == "light_on":
        found["colour"] = colour = _only(_COLOUR, COLOURS, said)
        if colour == "" or (_TOO.search(said) if colour else
                            "цвет" in said or _KIND_OF_LIGHT.search(said)):
            return None
    if found["room"] is None and name in {"light_on", "light_off"} and (
            _ALL.search(said) or name == "light_off" and _HOME.search(said)):
        found["room"] = "везде"
    # «Через час» is a moment, too, and «завтра в семь» a day; «час» may be asked for.
    same = {"length", "moment"} | ({"day"} if "moment" in wanted else set())
    if wanted & {"length", "moment", "day"} or name in CLOCK:
        found = {each: more for each, more in found.items() if each in wanted or each not in same}
    if any(more is not None for each, more in found.items() if each not in wanted) or any(
            not found.get(each) for each in wanted - {"room", "colour"}) or found["room"] == "":
        return None
    at_home = "дома" if name in {"temp_in", "hum_in"} else ""
    order = " ".join(form.format(**{**found, "room": found["room"] or at_home,
                                    "colour": found.get("colour") or ""}).split())
    plain = order == said or name == "heat_on" and _WARMS.fullmatch(said)
    return None if name in GRAVE and not plain else order


def named(said: str) -> set[str]:
    """The things and the places in it, but no room or time: a command has room for those."""
    return {*_THING.findall(said)} | {
        f"{by[0] if by in {'во', 'ко'} else by} {what[:4]}" for by, what in _PLACE.findall(said)
        if not any(each.match(what) for each in (_ROOM, _DAY, _COIN, _COLOUR, _NOWHERE))}


# «Не включай» must not become «включи».
_NOT = re.compile(r"\bне (?:надо |нужно )?(включ|выключ|откр|закр|постав|останов)")
# «Создать список» must not empty the one that is there.
_EMPTIES = re.compile(r"\b(?:по)?(?:чист|очист|удал|убер|убра|стер|сотр|сброс|вычерк|обнул|опусто)")


def garbles(said: str, orders: list[str], told: bool = False) -> bool:
    """Whether whoever has understood this as these commands has lost a detail, unless that is
    `told`, or made one up."""
    said, does = " ".join(_words(said)), " ".join(orders)
    kept, rooms, named = _NOT.search(said), {*_ROOM.findall(does)}, {*_ROOM.findall(said)}
    if any(each.startswith("очисти") for each in orders) and not _EMPTIES.search(said) or (
            not told and _SETS.search(said) and not _LEVEL.search(does)) or (
            rooms - named or named - rooms and not told) or kept is not None and (
            any(each.startswith(kept[1]) for each in orders)):
        return True
    timed = [each for each in orders if re.match(
        rf"напомни|поставь будильник|(?!если){_WAITS.pattern}", each)]
    if len(timed) == 1:  # «В девять вечера» has become «на девять ноль ноль».
        now, alarm = datetime.now(), "будильник" in timed[0]
        if moments.understood(timed[0], now, alarm=alarm)[1:] not in _times(said, now, alarm):
            return True
    asked, all_of_it = (bool(_ALL.search(each)) for each in (said, does))
    return "свет" in does and (all_of_it > bool(asked or _MANY.search(said)) or not told and (
        {*_COLOUR.findall(said)} > {*_COLOUR.findall(does)} and "ее" not in does  # «Теплее».
        or asked > all_of_it))


def _times(said: str, now: datetime, alarm: bool) -> list[tuple[datetime | None, str]]:
    """Each time that somebody names: «в семь придут гости, напомни в шесть …»."""
    left, at, every = moments.understood(said, now, alarm=alarm)
    found = [(at, every)]
    if at is not None:  # «Завтра встреча в десять, напомни в девять …»: that is tomorrow, too.
        day = moments.spoken(at, "", now).rpartition(" в ")[0]
        for other in (left, f"{day} {left}"):
            found.append(moments.understood(other, now, alarm=alarm)[1:])
    return found[:1] + [each for each in found[1:] if each[0] is not None]


def _only(pattern: re.Pattern[str], names: dict[str, str], said: str) -> str | None:
    """Which of these it names; "" if there are several."""
    named = {names[each] for each in pattern.findall(said)}
    return named.pop() if len(named) == 1 else "" if named else None


def _words(said: str) -> list[str]:
    return re.findall(r"\w+", said.lower().replace("ё", "е"))
