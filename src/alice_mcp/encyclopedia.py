"""What «Вега» knows by heart: who and what is what, and the plain facts of the fact cards.

«Кто такой Гагарин», «что такое фотосинтез», «какая высота Эвереста», «сколько лет Пугачёвой».
The file is made by scripts/encyclopedia.py from an offline copy of the Russian Wikipedia. Only what
passes is asked of the internet, by today.py. Whatever is not here is somebody else's question.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from difflib import get_close_matches
from fractions import Fraction
from math import asin, cos, radians, sin, sqrt
from os.path import commonprefix
from pathlib import Path

from alice_mcp import moments, sums, today

_ENDING = re.compile(
    r"(?<=\w\w)(?:[ыия]ми|ами|[еио]го|[еио]му|и?ях|и?ям|и[ейюя]|ие[йм]|ии|[ыиоея]й|ая|[оеыи]е|яя|[ыиоея]м|ам"
    "|[ыиа]х|[уюое]ю|[ое]в|ь[юяеи]|[аяоеыиуюйь])$")
_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
_VOWEL = "аеиоуыэюя"


def _bare(word: str) -> str:
    """Without the vowel that other cases do not have: «лев» as in «льва», «боец» as in «бойца»."""
    return re.sub(rf"(?<=[{_VOWEL}])[ея]([^{_VOWEL}])$", r"й\1",
                  re.sub(rf"(?<=[^{_VOWEL}])[ое]([^{_VOWEL}])$", r"\1", re.sub("[ьъ]", "", word)))


def stem(word: str) -> str:
    """The same for every case of a word: «Орёл» and «орла», «Толстой» and «Толстому»."""
    while (rest := _ENDING.sub("", word)) != word:
        word = rest
    # «Церковь» and «церкви», «любовь» and «любви», «мать» and «матери».
    return _bare(re.sub("(церк|люб)в[ьи]?$|^(мат|доч)ер$", r"\1\2", word))


_NUMBERS = {stem(word): number for word, number in sums.NUMBERS.items()} | {
    stem(begins): number for begins, number in sums.NTH.items()}


def number(word: str) -> int | None:
    """«Семь», «седьмое», «девяностых»."""
    return _NUMBERS.get(stem(word))


def words(name: str) -> list[str]:
    return re.findall(r"\w+", name.lower().replace("ё", "е"))


def key(name: str) -> str:
    """The same for every case of a name, «Пётр I» and «Петру Первому», and however it is parted:
    «ТикТок» and «тик ток»."""
    parts: list[str] = []
    ten = 0
    for word in re.findall(r"\w+", name.replace("ё", "е").replace("Ё", "Е")):
        if re.fullmatch("[IVXLC]+", word):
            each = [_ROMAN[letter] for letter in word]
            number = sum(-one if one < max(each[at:]) else one for at, one in enumerate(each))
        else:
            word = stem(word.lower())
            number = int(word) if word.isdecimal() else _NUMBERS.get(word, -1)
        if ten and 0 < number < 10:
            parts[-1] = str(ten + number)  # «Двадцать первый».
        else:
            parts.append(str(number) if number >= 0 else word)
        ten = number if number in range(20, 100, 10) else 0
    return "".join(parts)


def table(text: str) -> dict[str, list[str]]:
    """«name = one|two» on each line; a line that begins with spaces goes on."""
    return {name: rest.split("|") for name, rest in (
        line.split(" = ") for line in re.sub(r"\n +", "", text.strip()).split("\n"))}


# A fact and how it is asked for. What it is called on the fact cards knows scripts/encyclopedia.py.
FACTS = table("""
высота = высота
глубина = глубина|максимальная глубина|наибольшая глубина|средняя глубина
длина = длина|протяженность
ширина = ширина
площадь = площадь|территория
население = население|численность населения|число жителей
столица = столица
валюта = валюта|денежная единица|национальная валюта
язык = язык|официальный язык|государственный язык
президент = президент
премьер-министр = премьер|премьер министр|глава правительства|канцлер
король = король|монарх|император|князь|эмир|султан
мэр = мэр|глава
губернатор = губернатор
рождение = дата рождения|день рождения|год рождения
родина = место рождения|родина
смерть = дата смерти|день смерти|год смерти
причина смерти = причина смерти
могила = могила|место погребения
основание = дата основания|год основания|дата создания|год создания|год постройки
дата = дата
основатель = основатель|создатель
производитель = производитель|изготовитель
владелец = владелец|хозяин
автор = автор
композитор = композитор|автор музыки
исполнитель = исполнитель
режиссёр = режиссер
актёры = актеры|главные роли|актеры в главных ролях
выход = дата выхода|год выхода|год выпуска|дата выпуска|год премьеры|дата премьеры
длительность = длительность|продолжительность
рост = рост
масса = масса|вес
диаметр = диаметр
радиус = радиус
плавление = температура плавления
кипение = температура кипения
плотность = плотность
скорость = скорость|максимальная скорость
бюджет = бюджет
сборы = сборы|кассовые сборы
мощность = мощность
страна = страна
муж = муж|супруг
жена = жена|супруга
дети = дети
отец = отец
мать = мать
имя = настоящее имя|полное имя
тренер = тренер|главный тренер
телефонный код = телефонный код|код
""")
AGE = "возраст"  # Is reckoned.
NOUNS = {key(noun): (noun, fact) for fact, asked in FACTS.items() for noun in asked} | {
    AGE: (AGE, AGE)}

_POLITE = r"(?:(?:а|ну|и|вега|скажи|подскажи|расскажи|ответь|узнай|напомни|мне|пожалуйста) )*"
ABOUT = re.compile(
    rf"{_POLITE}(?:(?P<who>кто)(?: это)? так(?:ой|ая|ое|ие)(?: это)?|что (?:это )?тако[ей](?: это)?"
    r"|что (?:значит|означает)(?: слово)?"
    r"|(?P<where>где) (?:находится|находятся|расположен\w*)) ")
STORY = re.compile(
    rf"{_POLITE}(?:(?:немного|кратко|коротко|подробно|что ?нибудь|все|что|ты|знаешь|известно"
    r"|можешь рассказать) )*(?:про|об?|обо) ")
# After these words comes one of NOUNS and then a name.
NOUN = re.compile(rf"{_POLITE}(?P<asks>(?:(?:какая|какой|какое|какие|какого|какова|каков|каково|кто"
                  r"|где|что|как зовут|как звали|назови|сейчас|был|была|в какой|город|это) )*)")
_WHEN = r"(?:когда|в каком году|какого числа|в каком веке)(?: был\w?)?"
VERBS = tuple((re.compile(rf"{_POLITE}(?:{pattern})"), fact) for pattern, fact in (
    (rf"{_WHEN} родил\w+ ", "рождение"), (r"где родил\w+ ", "родина"),
    (rf"{_WHEN} (?:умер\w*|погиб\w*|скончал\w+) ", "смерть"),
    (r"(?:от чего|отчего|почему|как) (?:умер\w*|погиб\w*|скончал\w+) ", "причина смерти"),
    (r"где похоронен\w* ", "могила"),
    (rf"{_WHEN} (?:основа\w+|постро\w+|появил\w+|созда\w+|образова\w+|возник\w*) ",
     "основание"),
    (r"кто (?:основал|создал|придумал|изобрел|разработал) ", "основатель"),
    (r"кто (?:делает|выпускает|производит) ", "производитель"), (r"кто владеет ", "владелец"),
    (r"кто (?:написал|сочинил) ", "автор"), (r"кто снял ", "режиссёр"),
    (r"кто (?:по[её]т|пел|спел|исполняет|исполнял|исполнил) ", "исполнитель"),
    (rf"{_WHEN} (?:был\w?|происходил\w?|произош\w+|состоял\w+|шл[аио]|начал\w+|закончил\w+"
     r"|кончил\w+) ", "дата"),
    (r"кто (?:играет|играл|играют|сыграл|снимал\w+|снял\w+) (?:главн\w+ рол\w+ )?во? ", "актёры"),
    (rf"(?:{_WHEN} (?:вышел|вышла|вышло|вышли|выпустили|сняли|снят\w?)|какого года) ", "выход"),
    (r"сколько (?:длится|идет|продолжается) ", "длительность"), (r"сколько весит ", "масса"),
    (r"сколько детей (?=у )", "дети"),
    (r"сколько (?:человек|людей|народу|жителей|населения)(?: живет| проживает)? (?=во? |на )",
     "население"),
    (r"на каком языке (?:говорят|разговаривают|общаются) (?:во?|на) ", "язык"),
    (r"какие деньги (?:во?|на) ", "валюта"),
    (r"в какой стране(?: находится| находятся| расположен\w*)? ", "страна"),
    (r"при какой температуре (?:плавится|плавятся) ", "плавление"),
    (r"при какой температуре (?:кипит|закипает) ", "кипение"),
    (r"сколько (?:сейчас |полных |было )*(?:лет|годиков) ", AGE)))
# «С 1 сентября 1939 по 2 сентября 1945 года»: whoever asks when it began wants one of them.
SPAN = re.compile(r"с (?:(\d+ [а-я]+) ?)?(\d{3,4})? ?по (?:(\d+ [а-я]+) )?(\d{3,4}) год\w?")
WAY = re.compile(
    rf"{_POLITE}(?:(?:какое|сколько|далеко ли|как далеко|километров|км|расстояние|будет) )+"
    "(?:от (?P<a>.+) до|между (?P<b>.+) и) (?P<to>.+)")
PLACE = {"место", "страна", "столица", "площадь"}
SHOWN = {"режиссёр", "актёры", "исполнитель"}  # A film or a song, no thing and nobody.
SOMEBODY = re.compile(r"персонаж|\b(?:геро(?:й|иня)|злодей|суперзлодей|бог|богиня)\b")
SURE = {  # Whatever has these is of one kind only: a film, a book, a song, a town, a country.
    "автор", "композитор", "исполнитель", "режиссёр", "актёры", "выход", "длительность", "бюджет",
    "сборы", "население", "столица", "валюта", "язык", "президент", "премьер-министр", "мэр",
    "губернатор", "телефонный код", "тренер", "место"}
# «Расскажи про себя», «кто такая Алиса»: that is no question about an article.
NOBODY = set("себя себе тебя тебе меня мне нас нам вас него нее них нем ней это этого этом что чем"
             " кого ком алиса вега".split())
# Somebody's own, or a room, unless more is said: «Вася» is no king of Sweden.
OURS = set("саша саше сашу маша маше машу даша даше паша паше вася васе петя пете коля коле толя"
           " миша мише гриша гоша женя жене дима диме вова вове володя витя вите митя костя косте"
           " катя кате катю оля оле олю юля юле юлю таня тане лена лене лену ира ире иру аня ане"
           " аню настя насте настю света свете люда люба надя наде вера вере галя гале соня соне"
           " ваня ване сережа сереже леша леше слава славе рома роме влад владу никита никите"
           " лиза лизе ксюша иван андрей сергей максим артем мама папа бабушка дедушка кухня"
           " спальня зал ванная гостиная детская кабинет".split())
# «Расскажи о новостях» asks for today's, «про мои дела» for somebody's own.
OWN = re.compile("(?:погод|новост|пробк|таймер|будильник|напоминани|покупк)[а-я]*"
                 "|(?:мо|тво|наш|ваш)(?:[йяеию]|его|ему|ей|их|им|ими|а|у)?(?: .*)?")
# «Фильма титаник», «города москвы»: the word helps to choose.
KINDS = set(map(key, (
    "город страна река озеро гора море остров планета фильм кино сериал мультфильм книга роман"
    " рассказ повесть сказка песня группа певец певица актер актриса писатель поэт композитор"
    " художник президент император царь король космонавт ученый футболист игра корабль животное"
    " птица рыба растение цветок дерево камень государство вулкан водопад пустыня океан звезда"
    " созвездие спутник компания фирма язык блюдо слово человек").split()))


# How a word of a name ends, and how it does in the other cases.
_CASES = {end: frozenset(others.split()) for ends, others in {
    "ый ой ий": "ого его ому ему ым им ом ем ые ие ых их ыми ими", "ое ее": "ого его ому ему ым им",
    "ая яя": "ой ей ую юю ою ею ые ие ых их ыми ими", "ые ие": "ых их ым им ыми ими",
    "ей": "ья ью ьем ье ьи ьев", "а": "ы и е у ой ою ей ею ам ами ах",
    "я": "и е ю ей й ь ям ями ях", "о": "а у ом е ам ами ах", "е": "я ю а у ем и й ей ям ями ях",
    "ы": "ов ев ей ам ами ах ых ым ыми", "и": "ов ев ей й ь ам ами ах ям ями ях",
    "ь": "я ю ем е и ью ей ям ями ях", "й": "я ю ем е и ев ям ями ях",
    "-": "а у ом ем е ы и ов ев ей ам ами ах ым"}.items() for end in ends.split()}


def _case(name: str, said: str) -> bool:
    """Whether that is this word in another case: «минтая» is «минтай», but not «минет»."""
    for size in (2, 1, 0):
        stem, end = name[:len(name) - size], name[len(name) - size:] or "-"
        if end not in _CASES or not size and stem[-1:] in f"{_VOWEL}ьй":
            continue
        soft, bare = said.replace("ь", ""), _bare(stem)  # «Льва» and «лев», «белок» and «белка».
        if (said.startswith(stem) and said[len(stem):] in _CASES[end]
                or end in "-ь" and soft.startswith(bare) and soft[len(bare):] in _CASES[end]
                or end in "аоыи" and _bare(said) == bare):
            return True
    return bool(re.fullmatch(r"[ivxlc]+|\d+", name))  # «Первого»: their keys are the same.


def _alike(said: list[str], name: list[str]) -> float:
    """How much a name is like what was said: 1 for the same words, .9 for other cases of them,
    at most half of that if one of them is no case of its word."""
    if len(said) != len(name):  # «Тик ток» is «ТикТок», but «на заре» rather not «Назаре».
        return .97 * _alike(["".join(said)], ["".join(name)])
    return min((1 if here == there else .9 if _case(there, here) else
                len(commonprefix([here, there])) / len(here + there))
               for here, there in zip(said, name, strict=True))


def _found(file: sqlite3.Connection, said: list[str], fact: str = "", asks: str = "",
           strictly: int = 3) -> tuple[str, sqlite3.Row] | None:
    """The article that is meant most likely, and by which of its names. It must know the `fact`,
    if there is one; `asks` tells whether it ought to be a person, «кто», or not, «что»; and
    another ending counts more, `strictly`, after a question that leaves the name as it is."""
    needs = {"рождение", "основание"} if fact == AGE else PLACE if fact == "где" else {fact}
    for hint in ("", key(said[0]) if len(said) > 1 else ""):
        if hint and hint not in KINDS:
            break
        rest = said[1:] if hint else said
        some: list[tuple[float, bool, sqlite3.Row]] = []
        for row in file.execute(
                "SELECT name, doubt, title, weight, text, short, facts FROM names"
                " JOIN pages ON page = id WHERE key = ?", (key(" ".join(rest)),)):
            known = json.loads(row["facts"]).keys()
            person, shown = "рождение" in known or bool(SOMEBODY.search(
                f"{row['title']} {row['text'][:150]}")), bool(known & SHOWN)
            some.append((  # Ten times more readers count one.
                row["weight"] - row["doubt"] + strictly * (_alike(rest, words(row["name"])) - 1)
                - ((2 if shown else 0 if person else .7) if asks == "кто" else
                   (1 if shown else 1.5 if person else 0) if asks == "что" else 0)
                + 2 * (bool(hint) and hint in map(key, words(
                    f"{row['title']} {row['name']} {row['text'][:150]}"))),
                not fact or bool(needs & known), row))
        best = max((one for one in some if one[1]), key=lambda one: one[0], default=None)
        # «Какая скорость гепарда» is not about the tank, even if only that one's is known, nor
        # «глава Китая» about Кито, which is read a hundred times less.
        less = 2 if fact in {"где", *SURE} else .3
        if best and best[0] > max(one[0] for one in some) - less:
            return best[2]["name"], best[2]
    return None


def _echo(said: list[str], name: str) -> str:
    """«эвереста» as it is written: «Эвереста»."""
    rest = said[-len(name.split()):]
    before = said[:len(said) - len(rest)]
    for word, right in zip(rest, re.findall(r"\w+", name), strict=False):
        same = len(commonprefix([word, right.lower().replace("ё", "е")]))
        before.append(right[:same] + word[same:] if same > 1 else word)
    return re.sub(r"\bПётр(?=\w)", "Петр", " ".join(before))


def _day(value: str) -> tuple[int, int, int] | None:
    if day := re.fullmatch(rf"(?:(\d+) ({'|'.join(moments.MONTHS)}) )?(\d{{3,4}}) года?", value):
        return int(day[3]), moments.MONTHS.index(day[2]) + 1 if day[2] else 0, int(day[1] or 0)
    return None


def _age(known: dict[str, str], now: datetime) -> str | None:
    """«77 лет»; of somebody dead how old they became."""
    since, died = _day(known.get("рождение") or known["основание"]), known.get("смерть", "")
    until = _day(died) if died else (now.year, now.month, now.day)
    if since is None or until is None:
        return None
    years = until[0] - since[0] - (until[1:] < since[1:])
    age = sums.amount(Fraction(years), "год|года|лет")
    return f"{age}, дата смерти — {died}" if died else age


def _way(file: sqlite3.Connection, start: list[str], end: list[str], between: bool) -> str | None:
    """How far it is from one place to another, over the round Earth."""
    both = [_found(file, name, "место") for name in (start, end)]
    if both[0] is None or both[1] is None:
        return None
    (north, east), (other, far) = (
        [radians(float(part)) for part in json.loads(place["facts"])["место"].split(";")]
        for _, place in (both[0], both[1]))
    way = 2 * 6371 * asin(sqrt(sin((other - north) / 2)**2 + cos(north) * cos(other)
                               * sin((far - east) / 2)**2))
    way = round(way, -1 if way >= 100 else 0)
    before, middle = ("Между", "и") if between else ("От", "до")
    return (f"{before} {_echo(start, both[0][0])} {middle} {_echo(end, both[1][0])} примерно"
            f" {sums.amount(Fraction(int(way)), 'километр|километра|километров')} по прямой")


def answer(path: Path, said: str, now: datetime, *, sure: bool = False) -> str | None:
    """What a phrase without punctuation asks for; None if it is not to be found there, or is only
    part of a wider article and somebody else knows more of it (`sure`)."""
    phrase = said.lower().replace("ё", "е").strip()
    if told := today.holidays(phrase, now):
        return told
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as file:
        file.row_factory = sqlite3.Row
        if (found := _answer(file, phrase, now, sure)) is None:
            return None
        told, fact = found
        return f"{told[0].upper()}{told[1:]}" if fact else told  # «iPhone» stays so.


def asked(phrase: str) -> tuple[str, str, str] | None:
    """How that asks, for which fact ("" for an article), and the name behind it."""
    if start := ABOUT.match(phrase) or STORY.match(phrase):
        return phrase[:start.end()], "", phrase[start.end():]
    for verb, fact in VERBS:
        if start := verb.match(phrase):
            return phrase[:start.end()], fact, phrase[start.end():]
    at = start.end() if (start := NOUN.match(phrase)) else 0
    name = phrase[at:].split()
    for size in (3, 2, 1):
        if known := NOUNS.get(key(" ".join(name[:size]))):
            return phrase[:at] + "".join(f"{word} " for word in name[:size]), known[1], " ".join(
                name[size:])
    return None


def _answer(file: sqlite3.Connection, phrase: str, now: datetime, sure: bool
            ) -> tuple[str, str] | None:
    """The words and the fact that they tell, "" for an article."""
    if way := WAY.fullmatch(phrase):
        told = _way(file, (way["a"] or way["b"]).split(), way["to"].split(), bool(way["b"]))
        return (told, "место") if told else None
    fact, noun, story, asks, instead = "", "", STORY.match(phrase), ABOUT.match(phrase), ""
    if asked := asks or story:
        name = phrase[asked.end():].split()
    elif verb := next((pair for pair in VERBS if pair[0].match(phrase)), None):
        fact, name = verb[1], verb[0].sub("", phrase, count=1).split()
        if fact == "население":
            instead = " ".join([fact, *name[1:]])
    else:
        start = NOUN.match(phrase)
        name = phrase[start.end() if start else 0:].split()
        for size in (3, 2, 1):
            if len(name) > size and (known := NOUNS.get(key(" ".join(name[:size])))):
                noun, fact = known
                if fact not in today.OFFICES and (start and start["asks"] or fact == "население"):
                    instead = " ".join(name)
                # «Какой высоты Эверест»: the name is in another case than the answer needs.
                if name[:size][-1] not in {noun, re.sub("а$", "у", noun)} and noun != " ".join(
                        name[:size]):
                    noun = ""
                name = name[size:]
                break
        else:
            return None
    at = name[0] if len(name) > 1 and name[0] in {"у", "в", "во", "на"} and fact else ""
    name = name[bool(at):]
    if not name or len(name) == 1 and (
            name[0] in NOBODY | OURS or fact and key(name[0]) in KINDS) or (
            story and not asks and OWN.fullmatch(" ".join(name))):
        return None
    found = _found(file, name, "где" if asks and asks["where"] else fact,
                   "кто" if asks and asks["who"] or fact == AGE else "что" if asks else "",
                   12 if asks else 3)
    if found is None:
        # «Какая скорость света» is no fact of light, but an article, which must tell a number.
        if not instead or (found := _found(file, instead.split(), "", "что")) is None or (
                number := re.search(r"\d", str(found[1]["text"])[:300])) is None:
            return None
        rest = re.search(r"[.!?](?= |$)", found[1]["text"][number.end():])
        return str(found[1]["text"][:number.end() + rest.end() if rest else None]), ""
    called, row = found
    # «А какое там население»: a name that stands as it is in the book fits into no answer.
    alone = name == words(called)
    if not fact:
        # «Синус» leads to all the trigonometric functions, and «максимум» to a radio station.
        text = str(row["text"] if story and not asks else row["text"][:row["short"]])
        there = words(f"{row['title']} {text}")
        return None if sure and not any(
            get_close_matches(word, there, 1, .75) for word in words(called)) else (text, "")
    facts, since = json.loads(row["facts"]), ""
    value = _age(facts, now) if fact == AGE else facts[fact]
    if value is None:
        return None
    if fact == "дата" and (span := SPAN.fullmatch(value)) and (
            edge := re.search(r" (?:(начал)|закончил|кончил)", phrase)):
        day, year = (span[1], span[2] or span[4]) if edge[1] else (span[3], span[4])
        value = f"{day} {year} года" if day else f"{year} год"
    if fact in today.OFFICES:  # Somebody else may be that by now.
        if who := today.holder(row["title"], fact):
            value = who
        else:
            year, month = divmod(file.execute("PRAGMA user_version").fetchone()[0], 100)
            since = (f"по данным {moments.MONTHS[month - 1]} {year} года "
                     f"{'' if noun and not alone else '— '}")
    if fact == "дети" and (value.isdecimal() or not noun):  # Their number, or their names.
        value, names = (value, "") if value.isdecimal() else (
            str(value.count(", ") + 1), f": {value}")
        value = sums.amount(Fraction(value), "ребёнок|ребёнка|детей") + names
    named = f"{at if at != 'у' else ''} {_echo(name, called)}".strip()  # «Столица Австралии».
    if noun and not alone:
        value = f"{noun} {named} — {value}"
    elif fact in {AGE, "население"} and not alone:
        value = f"{named} {value}"
    else:
        value = re.sub(r"^(\d{3,4}) год$", r"в \1 году", value)
    return since + value, fact
