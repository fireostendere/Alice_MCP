#!/usr/bin/env python3
"""Makes the file that «Вега» answers «кто такой», «что такое» and «какая высота» from.

    uv run --with libzim --with . scripts/encyclopedia.py \
        wikipedia_ru_all_mini.zim encyclopedia.db pageviews-*.gz

The first file is an offline Wikipedia of https://download.kiwix.org/zim/wikipedia/: «mini» has the
introductions and the fact cards, all that is used here. The last ones are some hours of what is
read there, https://dumps.wikimedia.org/other/pageviews/: of two things with the same name the one
that people look up is meant, and what nobody looks up is left out. The text is licensed
CC BY-SA 4.0, and so is the file that is made of it.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import sqlite3
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import closing
from fractions import Fraction
from functools import partial
from html.parser import HTMLParser
from math import log10
from multiprocessing import Pool
from pathlib import Path

from alice_mcp import encyclopedia, moments, sums

VOID = {"br", "img", "input", "meta", "link", "hr", "wbr", "col", "source", "track", "area"}
SKIPPED = {"style", "script", "math", "figure", "audio", "video"}
HIDDEN = re.compile(r"hatnote|noexcerpt|noprint|reference|dablink|coordinates|geo-|phonos|navig"
                    r"|metadata|error|caption|infobox-image|thumb")
LONG, SHORT = 700, 90  # Characters: all that is told of a thing, and when one sentence is enough.
READ = 5  # How often an article must have been opened in the hours that were counted.
MONTH = "|".join(moments.MONTHS)
UNITS = "мм|см|м|км|кг|т|г|л. с.|км/ч|чел."
UNIT = {"кг": "килограммов", "т": "тонн", "г": "граммов"}  # After «на 10 в 24-й степени».


class Page(HTMLParser):
    """The first paragraphs of an article and the rows of its fact card."""

    def __init__(self) -> None:
        super().__init__()
        self.open: list[tuple[str, bool]] = []
        self.paragraphs: list[str] = []
        self.rows: list[tuple[str, str]] = []
        self.text: list[str] | None = None
        self.cells: list[str] = []
        self.hidden = self.tables = self.card = 0  # Which table is the fact card; -1 after it.
        self.head = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.handle_data("\n")
        if tag in VOID:
            return
        about = dict(attrs)
        kind, style = about.get("class") or "", (about.get("style") or "").replace(" ", "")
        hides = tag in SKIPPED or bool(HIDDEN.search(kind)) or "display:none" in style
        self.open.append((tag, hides))
        self.hidden += hides
        if tag == "sup":
            self.handle_data("^")
        elif tag == "li":
            self.handle_data("\n")
        elif tag == "table":
            self.tables += 1
            if "infobox" in kind and not self.card:
                self.card = self.tables
        elif self.hidden:
            return
        elif self.tables and self.tables == self.card:
            if tag == "tr":
                self.cells = []
            elif tag in {"td", "th"}:
                self.text = []
        elif tag == "p" and not self.tables:
            self.text = []

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID or all(tag != other for other, _ in self.open):
            return
        ended = ""
        while ended != tag:
            ended, hides = self.open.pop()
            if not self.hidden:
                self.ends(ended)
            self.hidden -= hides
            if ended == "table":
                self.card = -1 if self.card == self.tables else self.card
                self.tables -= 1

    def ends(self, tag: str) -> None:
        inside = self.tables and self.tables == self.card
        if tag == "tr" and inside:
            cells = [cell for cell in self.cells if cell]
            if len(cells) == 1:
                self.head = cells[0]
            elif len(cells) == 2:  # «• Всего» stands under «Территория».
                under = cells[0][0] in "•·"
                self.head = self.head if under else ""
                self.rows.append((f"{self.head} {cells[0]}".strip(), cells[1]))
            self.cells = []
        elif self.text is None or not (inside if tag in {"td", "th"} else
                                       tag == "p" and not self.tables):
            return
        else:
            text = "".join(self.text).replace("\u0301", "").replace("\u0300", "")
            text = re.sub(r"\^([23])(?!\d)", lambda power: "²³"[int(power[1]) - 2], text)
            text = re.sub(r"[^\S\n]+", " ", re.sub(r"\^(?:\[…\]|\s)", " ", text))
            text = re.sub(r" *\n[\n ]*", "\n", text).strip()
            self.text = None
            if tag != "p":
                self.cells.append(text)
            elif text:
                self.paragraphs.append(text)

    def handle_data(self, data: str) -> None:
        if self.text is not None and not self.hidden:
            self.text.append(data)


def plain(text: str) -> str:
    """Without what stands in brackets and what cannot be read aloud."""
    text = re.sub(r"[▲▼↗↘➚➘→~≈]|\u200b|\u200e|\u00ad", "", text)
    text = re.sub(r"\s*\((?:и\.\s?о\.|врио)\)", ", временно исполняет обязанности", text)
    while (shorter := re.sub(r"\s*(?:\([^()]*\)|\[[^][]*\])", "", text)) != text:
        text = shorter
    text = re.sub(r"\^(?!\w)", "", text)
    text = re.sub(r"\bдо н\. ?э\.", "до нашей эры", re.sub(r"\bн\. ?э\.", "нашей эры", text))
    text = re.sub(r"\b(\d+) ?г(?:г|од\w*)?\. ?(?=до нашей эры)", r"\1 году ", text)
    text = re.sub(r"(\d) ?[—–-] ?(?=\d)", r"\1—", text)
    text = re.sub(r"\bв (\d{3,4})—(\d{3,4}) (?:годах|гг\.)", r"с \1 по \2 год", text)
    return re.sub(r"\s+([,.;:])", r"\1", re.sub(r"\s+", " ", text)).strip(" ,;")


def sentences(text: str) -> Iterator[str]:
    """One after the other: «в 1961 г. Ю. Гагарин» goes on."""
    start = 0
    for end in re.finditer(r"[.!?…]+[»\"]?\s+(?=[«\"—–-]*[A-ZА-ЯЁ0-9])", text):
        if text.count("«", start, end.end()) > text.count("»", start, end.end()):
            continue  # «Последний богатырь. Корень зла»
        before = re.search(r"([\w-]+)$", text[start:end.start()])
        if text[end.start()] == "." and before and (len(before[1]) < 3 and not (
                before[1].isdigit()) or before[1] in {
                "тыс", "млн", "млрд", "англ", "лат", "греч", "нем", "род", "руб", "долл", "чел"}):
            continue
        yield text[start:end.end()].strip()
        start = end.end()
    if rest := text[start:].strip():
        yield rest


def told(paragraphs: Iterable[str]) -> tuple[str, int]:
    """The introduction, as much as anybody listens to, and how long its beginning is."""
    text, short = "", 0
    # What ends with a colon has a list after it, which is not told.
    whole = (" ".join([*sentences(plain(each))][:-1]) if each[-1] == ":" else each
             for each in paragraphs)
    for sentence in sentences(plain(" ".join(
            each for each in whole if each and each[-1] in ".!?…»)"))):
        if len(sentence) > LONG:  # A whole list; the part before a comma or a semicolon is enough.
            sentence = re.sub(r"[,;:—–-][^,;:—–-]*$", ".", sentence[:LONG // 2])
        if text and len(text) + len(sentence) > LONG:
            break
        text = f"{text} {sentence}".strip()
        if not short or len(text) <= 2 * SHORT and short < SHORT:
            short = len(text)
    return text, short


def dated(value: str) -> str:
    """«7 мая 1840 года» in «25 апреля (7 мая) 1840», the later of both calendars."""
    if both := re.search(rf"(\d+)(?: ({MONTH}))? ?[(\[](\d+)(?: ({MONTH}))?[)\]]"
                         rf"(?: ({MONTH}))? (\d{{3,4}})", value):
        return f"{both[3]} {both[4] or both[5] or both[2]} {both[6]} года"
    if day := re.search(rf"\b(\d+) ({MONTH}) (\d{{3,4}})\b(?! до)", value):
        return f"{day[1]} {day[2]} {day[3]} года"
    value = plain(value.split("\n")[0])
    if re.fullmatch(r"\d{3,4}", value):
        return f"{value} год"
    return value if re.match(r"(?:около )?(?:\d{3,4} год|[IVX]+ век)", value) else ""


def lasted(value: str) -> str:
    """«с 1 июля по 18 ноября 1916 года»."""
    day = rf"(?:\d+ )?(?:{MONTH})?(?: ?\d{{4}})?"
    span = re.fullmatch(rf"({day})(?: года?| г\.)?—({day})(?: года?| г\.)?",
                        re.sub(" ?— ?", "—", plain(value.split("\n")[0])))
    if not span or not re.search(r"\d{4}$", span[2]) or not span[1]:
        return dated(value)
    if span[1].isdecimal() and " " in span[2]:  # «25—26 марта 2018»
        span = re.fullmatch("(.*)—(.*)", f"{span[1]} {span[2].split()[1]}—{span[2]}") or span
    return f"с {span[1]} по {span[2]} год{'' if span[2].isdecimal() else 'а'}"


def number(value: str) -> Fraction:
    return Fraction(re.sub(r"\s", "", value).replace(",", ".").replace("−", "-"))


def sized(value: str) -> str:
    """The first number of a value and its unit, not finer than anybody remembers."""
    value = re.sub(r"^\$ ?(.*)", r"\1 $", plain(value.split("\n")[0]).split(";")[0])
    value = re.sub(r" ?[±/] ?\d[\d ]*(?:,\d+)?(?=\D)", "", value.replace("$", "долларов"))
    found = re.match(r"(?:ок\.|около|не менее|до|более|свыше|от)? ?([-−]?\d(?:[\d ]*\d)?(?:,\d+)?)"
                     r"(?:—\d[\d ]*(?:,\d+)?)?(?: ?⋅ ?10\^(\d+))? ?(.*)", value)
    if not found:
        return ""
    unit = re.sub(r",.*| (?:в|на|с|при|от|из|по) .*", "", found[3]).strip()
    unit = re.sub(r"^(\S+) \1$", r"\1", unit.replace("долл.", "долларов"))
    size, power = number(found[1]), int(found[2] or 0)
    if power > 12:
        return f"{sums.amount(round(size, 2))} на 10 в {power}-й степени {UNIT.get(unit, unit)}"
    size *= 10**power
    if scale := re.match(r"(тыс|млн|млрд)\.? ?", unit):
        size *= {"тыс": 10**3, "млн": 10**6, "млрд": 10**9}[scale[1]]
        unit = unit[scale.end():]
    unit = re.sub(r"^мин\.?$", "минут", re.sub(r"^чел\.?$", "человек", unit))
    if not unit or len(unit) > 30 or re.search(r"\d", unit):
        return ""
    unit = re.sub("/(см|м)³$", lambda per: " на кубический " + (
        "метр" if per[1] == "м" else "сантиметр"), unit)
    if unit == "мм" and size >= 1000:
        size, unit = size / 1000, "м"
    if unit == "м" and size >= 10**4:
        size, unit = size / 1000, "км"
    if abs(size) < 100:
        return f"{sums.amount(round(size, 2))} {unit}"
    if abs(size) < 10**5:
        return f"{round(size)} {unit}"
    step = 10**(int(log10(abs(size))) - 2)
    return f"примерно {round(size / step) * step} {unit}"


def warm(value: str) -> str:
    """Degrees of Celsius in «1812 K (1538,85 °C)»."""
    value = re.sub(r"(?<=\d) ?[—–-] ?(?=\d)", "—", value)
    for unit, less in (("°? ?[CС]", Fraction(0)), ("[KК]", Fraction("273.15"))):
        if found := re.search(rf"(?<![\d—,])([-−]?\d[\d ]*(?:,\d+)?) ?{unit}\b", value):
            size = number(found[1]) - less
            size = round(size, 1) if abs(size) < 50 else Fraction(round(size))
            return sums.amount(size, "градус|градуса|градусов")
    return ""


# What a fact is called on the fact cards, the best name first.
LABELS = encyclopedia.table("""
высота = антенна / шпиль|абсолютная высота|высота|высота над уровнем моря|высоты • наивысшая точка
    |высота • максимальная|высота центра
глубина = наибольшая глубина|глубина|средняя глубина
длина = длина|протяжённость|длина корпуса
ширина = ширина
площадь = площадь|территория • всего|территория|общая площадь|площадь поверхности
население = население|население • оценка|население • перепись|численность
столица = столица|столицы|адм. центр|административный центр
валюта = валюта|денежная единица
язык = официальный язык|официальные языки|язык|языки
президент = президент|федеральный президент|временный президент
премьер-министр = премьер-министр|глава правительства|федеральный канцлер
    |председатель правительства|председатель совета министров|премьер государственного совета
    |председатель кабинета министров|главный министр|наследный принц и премьер-министр
король = король|королева|монарх|император|князь|султан|эмир
мэр = мэр|глава администрации|глава
губернатор = губернатор
рождение = дата рождения|рождение|родился|родилась
родина = место рождения
смерть = дата смерти|смерть|умер|умерла
причина смерти = причина смерти
могила = место погребения|похоронен|похоронена
основание = строительство|дата основания|основан|основана|основано|год основания|дата образования
    |основание|дата учреждения|дата создания|построен|первое упоминание|дата независимости
    |введение|начало работы|дата запуска
дата = дата|даты|дата проведения
основатель = основатель|основатели|создатель|создатели|автор|авторы|разработчик|разработчики
производитель = производитель|изготовитель|разработчик|разработчики
владелец = владелец|владельцы|материнская компания
автор = автор|авторы|автор песни|авторы песни|создатель|создатели
композитор = композитор|композиторы
исполнитель = исполнитель|исполнители
режиссёр = режиссёр|режиссёры
актёры = в главных ролях|роли озвучивали
выход = год|дата выхода|премьерный показ|премьера|дата выпуска|даты выпуска|дата первой публикации
    |годы производства
длительность = длительность|продолжительность
рост = рост|заявленный рост
масса = масса|вес|снаряжённая масса|боевая масса|полная масса|заявленный вес
диаметр = диаметр|средний диаметр|экваториальный диаметр
радиус = средний радиус|радиус|экваториальный радиус
плавление = температура плавления|температура • плавления
кипение = температура кипения|температура • кипения
плотность = плотность|средняя плотность
скорость = максимальная скорость|скорость|скорость по шоссе
бюджет = бюджет
сборы = сборы
мощность = мощность|мощность двигателя
страна = страна|страны|государство
муж = супруг|супруги
жена = супруга|супруги
дети = дети
отец = отец
мать = мать
имя = имя при рождении|полное имя
тренер = главный тренер|тренер
телефонный код = телефонный код
""")
DATES = {"рождение", "смерть", "основание", "выход"}
SIZES = {"высота", "глубина", "длина", "ширина", "площадь", "население", "длительность", "рост",
         "масса", "диаметр", "радиус", "плотность", "скорость", "бюджет", "сборы", "мощность"}


def facts(rows: Iterable[tuple[str, str]]) -> dict[str, str]:
    """The rows of a fact card that anybody asks for, ready to be said."""
    card: dict[str, str] = {}
    for label, value in rows:
        label = re.sub(r"\s*\([^)]*\)", "", label.lower().replace("\n", " ")).strip(" •:")
        label = re.sub(r"\s+", " ", label)
        if unit := re.fullmatch(rf"(.+), ({UNITS})", label):
            label, value = unit[1], f"{plain(value)} {unit[2]}"
        card.setdefault(label, value)
    known = {}
    for fact, labels in LABELS.items():
        for label in labels:
            if label not in card or fact == "основатель" and "жанр" in card and (
                    label.startswith("автор")):  # Whoever has written «Телефон» did not invent it.
                continue
            value = card[label]
            if label == "строительство":  # It is as old as its last year.
                value = value.split("—")[-1]
            if fact in DATES:
                value = dated(value)
            elif fact == "дата":
                value = lasted(value)
            elif fact in {"плавление", "кипение"}:
                value = warm(value)
            elif fact in SIZES:  # «343,000 человек» has a comma of another country.
                value = sized(re.sub(r",(?=\d{3}\b)", "", value) if fact == "население" else value)
            else:
                each = value.split("\n")
                if fact in {"муж", "жена"}:  # Not whom somebody was married to.
                    each = [one for one in each if not re.search(r"[—–-] ?\d{4}|разв|до \d", one)]
                each = [re.sub(r"(\+\d+) (?=\d)", r"\1, ", part)  # «+7 495» is no 7495.
                        for line in each if (part := re.sub(r"^\d+[).] ?", "", plain(line)))
                        and not re.search(":$|^отсутству", part)]
                value = "" if fact == "имя" and re.search("[A-Za-z]", value) else ", ".join(
                    each[:5])
            if value and len(value) < 200:
                known[fact] = value
                break
    if "диаметр" not in known and (radius := re.fullmatch(r"([\d,]+) (\S+)",
                                                          known.get("радиус", ""))):
        known["диаметр"] = f"{sums.amount(2 * number(radius[1]))} {radius[2]}"
    return known


def names(title: str, *, own: bool) -> Iterator[tuple[str, float]]:
    """All that an article is called, and how little that says: a surname alone, or capitals like
    «ПИ», less than another name of it, and that less than its title."""
    whole = re.sub(r" \([^)]*\)$", "", title)
    if re.search(r"\b[A-ZА-ЯЁ]\.|\.$", whole):
        return
    doubt = 0 if own else .6 if whole.isupper() else .4 if whole != title else .3
    if person := re.fullmatch(r"([^,\d]+), ([^,\d]+)", whole):
        last, first = person[1], person[2].split()
        yield from ((name, doubt) for name in dict.fromkeys((
            f"{' '.join(first)} {last}", f"{last} {' '.join(first)}", f"{first[0]} {last}",
            f"{last} {first[0]}")))
        yield last, .4
    else:
        yield whole, doubt


Article = tuple[str, float, str, int, str, list[tuple[str, str, float]]]


def entry(title: str, others: Iterable[str], views: int, html: str) -> Article | None:
    """All that is kept of a page that is also called otherwise."""
    if "ts-disambig" in html or title.endswith("(значения)"):
        return None  # It lists what the name may mean.
    page = Page()
    page.feed(html[html.rfind("<", 0, html.find('id="mw-content-text"')):])
    text, short = told(page.paragraphs)
    if " " not in text or re.match(r"[^.:]{0,60} многозначн\w+ \w+(?: \w+)?[:.]", text):
        return None
    known = facts(page.rows)
    if place := re.search(r'name="geo.position" content="([-\d.]+;[-\d.]+)"', html):
        known["место"] = place[1]
    called: dict[str, float] = {}
    for other in (title, *others):
        for name, doubt in names(other, own=other == title):
            called[name] = min(doubt, called.get(name, 1))
    return (title, log10(views), text, short, json.dumps(known, ensure_ascii=False),
            [(word, name, doubt) for name, doubt in called.items()
             if (word := encyclopedia.key(name))])


def views(lists: Iterable[str]) -> Counter[str]:
    """How often each page was opened."""
    seen: Counter[str] = Counter()
    for path in lists:
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if line.startswith(("ru ", "ru.m ")):
                    _, page, times, _ = line.split(" ")
                    seen[page] += int(times)
    return seen


def chosen(source: str, seen: Counter[str]) -> list[tuple[int, int, list[str]]]:
    """The articles worth keeping: their number, how often they were read, their other titles."""
    from libzim.reader import Archive

    archive, times, others = Archive(source), Counter[str](), dict[str, list[str]]()
    for again in (False, True):  # Who asks for a redirect reads the article.
        for at in range(archive.all_entry_count):
            page = to = archive.get_entry_by_id(at)
            while to.is_redirect:
                to = to.get_redirect_entry()
            if not again and seen[page.path]:
                times[to.path] += seen[page.path]
            elif again and to is not page and times[to.path] >= READ:
                others.setdefault(to.path, []).append(page.title)
    return [(at, times[path], others.get(path, [])) for at, path in enumerate(
        archive.get_entry_by_id(at).path for at in range(archive.all_entry_count))
        if times[path] >= READ and not archive.get_entry_by_id(at).is_redirect
        and path != archive.main_entry.get_item().path]


def read(source: str, some: list[tuple[int, int, list[str]]]) -> list[Article]:
    from libzim.reader import Archive

    archive, found = Archive(source), list[Article]()
    for at, times, others in some:
        page = archive.get_entry_by_id(at)
        content = page.get_item()
        if content.mimetype.startswith("text/html") and (
                article := entry(page.title, others, times, bytes(content.content).decode())):
            found.append(article)
    return found


def write(articles: Iterable[Article], path: Path, month: int) -> int:
    """The file as encyclopedia.answer() reads it; the month when they were so, 202610."""
    path.unlink(missing_ok=True)
    number = 0
    with closing(sqlite3.connect(path)) as file, file:
        file.execute("CREATE TABLE pages (id INTEGER PRIMARY KEY, title TEXT, weight REAL,"
                     " text TEXT, short INTEGER, facts TEXT)")
        file.execute("CREATE TABLE names (key TEXT, name TEXT, doubt REAL, page INTEGER)")
        for number, (*row, called) in enumerate(articles, 1):
            file.execute("INSERT INTO pages VALUES (?, ?, ?, ?, ?, ?)", (number, *row))
            file.executemany("INSERT INTO names VALUES (?, ?, ?, ?)", (
                (*name, number) for name in called))
        file.execute("CREATE INDEX names_key ON names (key)")
        file.execute(f"PRAGMA user_version = {month}")
    return number


def main() -> None:
    from libzim.reader import Archive

    source, target, *lists = sys.argv[1:]
    year, month, *_ = Archive(source).get_metadata("Date").decode().split("-")
    pages = chosen(source, views(lists))
    with Pool(len(os.sched_getaffinity(0))) as pool:
        print(write((article for some in pool.imap(partial(read, source), (
            pages[at:at + 500] for at in range(0, len(pages), 500))) for article in some),
            Path(target), int(year + month)), "articles")


if __name__ == "__main__":
    main()
