"""What «Вега» works out by herself: sums, shares, powers, units, the calendar and the days until a
date.

«Сколько будет семью восемь», «двадцать процентов от трёх тысяч», «сколько сантиметров в пяти
дюймах», «сколько дней до Нового года», «год какого животного наступает». The words are the
recognizer's: no digits, no commas, any case. Whatever is not understood to its last word is
somebody else's question.
"""

from __future__ import annotations

import re
from calendar import isleap, monthrange
from datetime import datetime, timedelta
from fractions import Fraction
from math import factorial
from typing import NamedTuple
from zoneinfo import ZoneInfo

from alice_mcp import moments

LARGEST = 10**15  # Nobody can follow more by ear.


def _cases() -> dict[str, int]:
    """The numerals below a thousand in every case."""
    forms = {0: "ноль нуль ноля нуля", 1: "один одна одно одного одной одному одним одну одном",
             2: "два две двух двум двумя", 3: "три трех трем тремя",
             4: "четыре четырех четырем четырьмя", 8: "восемь восьми восемью восьмью",
             40: "сорок сорока", 90: "девяносто девяноста", 100: "сто ста",
             200: "двести двухсот двумстам двумястами двухстах",
             300: "триста трехсот тремстам тремястами трехстах",
             400: "четыреста четырехсот четыремстам четырьмястами четырехстах"}
    for number, word in moments.NAMES.items():
        if word.endswith("ь"):
            forms.setdefault(number, f"{word} {word[:-1]}и {word}ю")
    for number in range(5, 10):
        one, of, by = forms[number].split()[:3]
        forms[100 * number] = f"{one}сот {of}сот {of}стам {by}стами {of}стах"
        forms.setdefault(10 * number, f"{one}десят {of}десяти {by}десятью")
    return {word: number for number, words in forms.items() for word in words.split()}


NUMBERS = _cases()
SCALES = {"тысяч": 10**3, "миллион": 10**6, "миллиард": 10**9, "триллион": 10**12}
NTH = {stem: number for number, stem in enumerate(
    ("перв", "втор", "трет", "четверт", "пят", "шест", "седьм", "восьм", "девят", "десят",
     "одиннадцат", "двенадцат"), 1)} | {"двадцат": 20, "сот": 100, "тысячн": 1000}
_NTH = rf"({'|'.join(NTH)})(?:ая|ой|ую|ых|ые|ое|ого|ом|ья|ьей|ью|ьих|ьи)"
SHARES = {"половин[ауые]": 2, "трет[ьи]": 3, "четверт[ьи]": 4}

# «К двадцати пяти семнадцать»: the second number begins where the other case ends.
_THEN = rf"((?:{'|'.join([*moments.NAMES.values(), 'один', 'два', 'сто', 'двести', 'триста'])}"
_THEN += r"|четыреста|\w+сот|полтор[аы]|\d+)(?!\w).*)"
TIMES, DIVIDED = r"(?:(?:у|по|пере)множ\w+)(?: на)?", r"(?:(?:раз|по)?дел\w+)(?: на)?"
# An order comes before both of its numbers.
ORDERS = tuple((re.compile(pattern), so) for pattern, so in (
    (r"(?:сложи(?:ть)?|сумма) (.+) (?:и|с) (.+)", r"\1 плюс \2"),
    (r"(?:прибав|добав)\w+ (.+) к (.+)", r"\2 плюс \1"),
    (rf"(?:прибав|добав)\w+ к (.+?) {_THEN}", r"\1 плюс \2"),
    (r"к (.+) (?:прибав|добав)\w+ (.+)", r"\1 плюс \2"),
    (rf"(?:вычти|вычесть|отними|отнять) (?:из|от) (.+?) {_THEN}", r"\1 минус \2"),
    (r"(?:вычти|вычесть|отними|отнять) (.+) (?:из|от) (.+)", r"\2 минус \1"),
    (r"(?:из|от) (.+) (?:вычти|вычесть|отними|отнять) (.+)", r"\1 минус \2"),
    (r"разность (.+) и (.+)", r"\1 минус \2"),
    (r"(?:умножь|умножить|помножь|перемножь|произведение) (.+) (?:на|и) (.+)",
     r"\1 умножить на \2"),
    (r"(?:раздели|разделить|подели|поделить) (.+) на (.+)", r"\1 разделить на \2"),
    (r"(?:возведи|возвести) (.+?) (в .+)", r"\1 \2")))
BEFORE = re.compile(r"(?:(?:а|ну|и|вега|скажи|подскажи|пожалуйста|мне|быстро|узнай|ответь) )*")
ASKED = re.compile(
    r"(?:(?:сколько|чему|что) (?:это )?(?:будет|будут|получится|получается|выйдет|равн\w+|равен)"
    r"|сколько это|посчитай(?:те)?|сосчитай|вычисли|реши(?: пример)?)"
    r"(?: пожалуйста| мне| если)* ")
AFTER = re.compile(r"(?: (?:это|равно|равняется|будет|сколько|пожалуйста))+$")


class _Reader:
    """A phrase that is read word by word; `left` is what is still to be understood."""

    def __init__(self, phrase: str, *, asked: bool = False) -> None:
        self.left, self.asked = f"{phrase} ", asked
        self.worked = self.relative = False  # «Плюс двадцать процентов» is relative.
        self.last = ""

    def take(self, pattern: str) -> re.Match[str] | None:
        if found := re.match(rf"(?:{pattern}) ", self.left):
            self.left = self.left[found.end():]
        return found

    def whole(self) -> int | None:
        """«Сто двадцать пять тысяч», or digits."""
        if digits := self.take(r"\d{1,15}"):
            return int(digits[0])
        total, group, top, said = 0, 0, LARGEST, False
        while word := self.left.partition(" ")[0]:
            number = NUMBERS.get(word)
            scale = next((size for stem, size in SCALES.items()
                          if re.fullmatch(rf"{stem}(?:а|и|е|у|ы|ей|ов|ом|ам|ами|ах)?", word)), 0)
            if number is not None:
                # «Двадцать пять» is one number, «пять двадцать» and «десять пять» are two.
                if said and (not number or not total + group or group % 10**len(str(number))
                             or group % 100 == 10):
                    break
                group += number
            elif 0 < scale < top:
                total, group, top = total + (group or 1) * scale, 0, scale
            else:
                break
            said, self.last = True, word
            self.left = self.left[len(word) + 1:]
        return total + group if said else None

    def share(self) -> Fraction | None:
        """«Пять десятых», «три четверти»."""
        before = self.left
        if (count := self.whole()) is not None:
            if nth := self.take(_NTH):
                return Fraction(count, NTH[nth[1]])
            for word, parts in SHARES.items():
                if self.take(word):
                    return Fraction(count, parts)
        self.left = before
        return None

    def number(self) -> tuple[Fraction | None, bool]:
        """«Две целых пять десятых», «три с половиной миллиона», «две трети», and whether it is
        less than a whole one, as it is before «от»."""
        for word, parts in SHARES.items():
            if self.take(word):
                return Fraction(1, parts), True
        if self.take("полтор[аы]|полутора"):
            value = Fraction(3, 2)
        elif (part := self.share()) is not None:
            return part, True
        else:
            if (count := self.whole()) is None:
                return None, False
            value = Fraction(count)
            before = self.left
            if self.take(r"цел\w+(?: и)?|и"):
                if (part := self.share()) is None:
                    self.left = before
                    return value, False
                value += part
            elif self.take("запятая|точка"):
                zeros = 0
                while self.take("ноль"):
                    zeros += 1
                rest = self.whole()
                if rest is None:
                    return None, False
                value += Fraction(rest, 10**(zeros + len(str(rest))))
            elif half := self.take("с (половиной|третью|четвертью)"):
                value += Fraction(1, {"п": 2, "т": 3, "ч": 4}[half[1][0]])
        if value.denominator > 1:
            for stem, size in SCALES.items():
                if self.take(rf"{stem}\w{{0,3}}"):
                    value *= size
        return value, False

    def atom(self) -> Fraction | None:
        if self.take("минус"):
            return None if (value := self.atom()) is None else -value
        if times := self.take("дважды|трижды|четырежды"):
            self.worked = True
            value = self.power()
            return None if value is None else value * {"д": 2, "т": 3, "ч": 4}[times[0][0]]
        if root := self.take(r"(кубическ\w+ )?(?:квадратн\w+ )?кор(?:ень|ня)"
                             r"( кубический| третьей степени)?(?: квадратный)?(?: из)?(?: числа)?"):
            return self.done(_root(self.atom(), 3 if root[1] or root[2] else 2))
        if kind := self.take("(квадрат|куб|факториал)(?: числа)?"):
            if (value := self.atom()) is None:
                return None
            if kind[1] != "факториал":
                return self.done(value**(2 if kind[1] == "квадрат" else 3))
            whole = value.denominator == 1 and 0 <= value < 20
            return self.done(Fraction(factorial(int(value))) if whole else None)
        value, share = self.number()
        if value is not None and self.take(r"процент\w*"):
            value, share, self.relative = value / 100, True, True
        if value is not None and share and self.take("от|из"):
            self.relative = False
            base = self.power()
            return self.done(None if base is None else value * base)
        return value

    def done(self, value: Fraction | None) -> Fraction | None:
        self.worked = True
        return value

    def power(self) -> Fraction | None:
        value = self.atom()
        while value is not None:
            if self.take("в квадрате?"):
                size: int | None = 2
            elif self.take("в кубе?"):
                size = 3
            elif nth := self.take(rf"во? {_NTH} степен[ьи]"):
                size = NTH[nth[1]]
            elif self.take("в степен[ьи]"):
                size = self.whole()
            else:
                break
            fits = size is not None and size < 60 and abs(value) ** size < LARGEST
            value = self.done(value**size if fits and size is not None else None)
        return value

    def product(self) -> Fraction | None:
        value = self.power()
        while value is not None:
            if self.take(rf"{TIMES}|на" if self.asked else TIMES):
                factor = self.power()
            elif self.take(DIVIDED):
                factor = self.power()
                factor = None if factor is None else 1 / factor
            elif self.last.endswith("ью") and self.left.partition(" ")[0] in NUMBERS:
                factor = self.power()  # «Семью восемь».
            else:
                break
            value = self.done(None if factor is None else value * factor)
        return value

    def sum(self) -> Fraction | None:
        value = self.product()
        if self.relative:
            return None
        while value is not None and (sign := self.take(
                "(?:и )?(?:(плюс|прибавить|добавить|сложить с)|минус|отнять|вычесть)")):
            other = self.product()
            if other is None:
                return None
            other, self.relative = value * other if self.relative else other, False
            value = self.done(value + other if sign[1] else value - other)
        return value

    def whole_sum(self) -> Fraction | None:
        """All of it, if something is worked out in it."""
        value = self.sum()
        return value if self.worked and not self.left.strip() else None


def _root(value: Fraction | None, degree: int) -> Fraction | None:
    if value is None:
        return None
    if value < 0:
        if degree == 2:
            raise ValueError
        return -(_root(-value, degree) or Fraction(0))
    near = Fraction(round(float(value) ** (1 / degree), 9)).limit_denominator(10**9)
    return near


def amount(value: Fraction, forms: str = "") -> str:
    """«12,7 сантиметра», «примерно 33,33»."""
    size = abs(value)
    places = 0 if size >= 1000 else 1 if size >= 100 else 2
    while size and size * 10**places < 10 and places > 1:  # 0,012
        places += 1
    exact = (value * (1 if size >= 1000 else 100 if size >= 100 else 10**4)).denominator == 1
    if not exact and size >= 10**6:
        stem, scale = next(pair for pair in reversed(SCALES.items()) if pair[1] <= size)
        return " ".join([amount(value / scale, f"{stem}|{stem}а|{stem}ов"),
                         *forms.split("|")[2:3]])
    shown = f"{float(size):.{4 if exact else places}f}"
    shown = shown.rstrip("0").rstrip(".").replace(".", ",") if "." in shown else shown
    text = f"{'' if exact else 'примерно '}{'минус ' if value < 0 else ''}{shown}"
    if not forms:
        return text
    one, few, many, *part = forms.split("|")
    if "," in shown:
        return f"{text} {(part or [few])[0]}"
    last = int(shown) % 10 if int(shown) // 10 % 10 != 1 else 0
    return f"{text} {one if last == 1 else few if 1 < last < 5 else many}"


class _Unit(NamedTuple):
    cases: str  # How it is said in any case,
    kind: str  # what it measures,
    size: Fraction  # how much of that
    forms: str  # and what it is called after 1, 2, 5 and, if that is not the second, a half.


# The kind, the size, the forms and, if the first one does not tell, the cases.
_TABLE = """
length 0.001 миллиметр
length 0.01 сантиметр
length 0.1 дециметр
length 1000 километр
length 1 метр
length 0.0254 дюйм
length 0.3048 фут
length 0.9144 ярд
length 1852 морская миля|морские мили|морских миль|морской мили
length 1609.344 миля|мили|миль
length 1066.8 верста|версты|верст
length 9460730472580800 световой год|световых года|световых лет = свет\\w+ (?:год\\w*|лет)
mass 0.000001 миллиграмм
mass 0.001 грамм
mass 1 килограмм
mass 100 центнер
mass 1000 тонна|тонны|тонн
mass 0.45359237 фунт
mass 0.028349523125 унция|унции|унций
mass 16.3804964 пуд
mass 0.0002 карат
volume 0.001 миллилитр
volume 1 литр
volume 1000 кубический метр|кубических метра|кубических метров
volume 1000 кубометр
volume 0.001 кубический сантиметр|кубических сантиметра|кубических сантиметров
volume 0.005 чайная ложка|чайные ложки|чайных ложек|чайной ложки = чайн\\w+ лож\\w+
volume 0.015 столовая ложка|столовые ложки|столовых ложек|столовой ложки = столов\\w+ лож\\w+
volume 0.25 стакан
volume 3.785411784 галлон
volume 158.987294928 баррель|барреля|баррелей
area 1 квадратный метр|квадратных метра|квадратных метров
area 0.0001 квадратный сантиметр|квадратных сантиметра|квадратных сантиметров
area 1000000 квадратный километр|квадратных километра|квадратных километров
area 100 сотка|сотки|соток = сот(?:к\\w+|ок)
area 10000 гектар
area 4046.8564224 акр
time 0.001 миллисекунда|миллисекунды|миллисекунд
time 1 секунда|секунды|секунд
time 60 минута|минуты|минут
time 3600 час
time 86400 сутки|суток|суток
time 86400 день|дня|дней = день|дн\\w+
time 604800 неделя|недели|недель
time 31536000 год|года|лет = год\\w{0,3}|лет
time 3153600000 век
data 1 байт|байта|байт
data 1024 килобайт|килобайта|килобайт
data 1048576 мегабайт|мегабайта|мегабайт
data 1073741824 гигабайт|гигабайта|гигабайт
data 1099511627776 терабайт|терабайта|терабайт
speed 1/3.6 километр в час|километра в час|километров в час
speed 1 метр в секунду|метра в секунду|метров в секунду
speed 0.44704 миля в час|мили в час|миль в час
speed 1852/3600 узел|узла|узлов = уз(?:ел|л\\w+)
power 735.49875 лошадиная сила|лошадиные силы|лошадиных сил|лошадиной силы
power 1000 киловатт|киловатта|киловатт
power 1 ватт|ватта|ватт
"""


def _units() -> list[_Unit]:
    table = []
    for line in _TABLE.split("\n")[1:-1]:
        line, _, cases = line.partition(" = ")
        kind, size, forms = line.split(" ", 2)
        if "|" not in forms:
            forms = f"{forms}|{forms}а|{forms}ов"
        top, _, bottom = size.partition("/")
        words = forms.partition("|")[0].split()
        cases = cases or " ".join(
            word if word in {"в", "час", "секунду"} and len(words) > 2 else
            rf"{re.sub('(?:ый|ий|ая|ой|[аяйьыи])$', '', word)}\w{{0,3}}" for word in words)
        table.append(_Unit(cases, kind, Fraction(top) / Fraction(bottom or 1), forms))
    return sorted(table, key=lambda unit: -len(unit.forms.partition("|")[0].split()))


UNITS = _units()
# How many kelvins one degree is, and where each scale begins.
DEGREES = {"цельси": (Fraction(1), Fraction("273.15"), "по Цельсию"),
           "фаренгейт": (Fraction(5, 9), Fraction("459.67") * 5 / 9, "по Фаренгейту"),
           "кельвин": (Fraction(1), Fraction(0), "по Кельвину")}
_DEGREES = rf"(?:градус\w* )?(?:по )?({'|'.join(DEGREES)})\w*"


def _unit(reader: _Reader) -> _Unit | None:
    return next((unit for unit in UNITS if reader.take(unit.cases)), None)


def _converted(phrase: str) -> str | None:
    """«Сколько сантиметров в пяти дюймах», «сколько в дюйме сантиметров», «пять миль в
    километрах», «сто градусов по Фаренгейту это сколько по Цельсию»."""
    if re.fullmatch(r"(?:\w+ ){1,2}час(?:а|ов)? дня", phrase):
        return None  # A time.
    reader, into = _Reader(phrase), None
    if asks := reader.take("сколько"):
        into, start = _unit(reader), reader.left
        if not reader.take("во?"):
            return None
    else:
        reader.take("переведи|перевести")
        start = reader.left
    below = reader.take("минус")
    value, _ = reader.number()
    warm = reader.take(_DEGREES)
    of = None if warm else _unit(reader)
    told = start[:len(start) - len(reader.left)]
    if not asks:
        if value is None:
            return None
        told += "это "
        while reader.take("это|сколько|будет|во?"):
            pass
    value = Fraction(1) if value is None else -value if below else value
    if warm:
        if asks or (other := reader.take(_DEGREES)) is None or reader.left:
            return None
        (size, zero, _), (step, start_, name) = DEGREES[warm[1]], DEGREES[other[1]]
        forms = f"градус {name}|градуса {name}|градусов {name}"
        return told + amount((value * size + zero - start_) / step, forms)
    into = into or _unit(reader)
    if of is None or into is None or reader.left or below or of.kind != into.kind or of == into:
        return None
    return told + amount(value * of.size / into.size, into.forms)


OF_DAYS = ("понедельника", "вторника", "среды", "четверга", "пятницы", "субботы", "воскресенья")
DAY_NAMES = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
DAY = "день|дня|дней"


def easter(year: int) -> datetime:
    """The Orthodox one, by the rule for the Julian calendar, which is 13 days behind."""
    moon = (19 * (year % 19) + 15) % 30
    day = moon + (2 * (year % 4) + 4 * (year % 7) - moon + 34) % 7 + 114
    return datetime(year, day // 31, day % 31 + 1) + timedelta(days=13)


def sunday(year: int, month: int, which: int) -> datetime:
    """The first of a month is 0, the last -1."""
    days = [datetime(year, month, day + 1) for day in range(monthrange(year, month)[1])]
    return [day for day in days if day.weekday() == 6][which]


# The first day of a year there. shortcut: until 2037, then these questions go on to others.
EASTERN = {2026: (2, 17), 2027: (2, 6), 2028: (1, 26), 2029: (2, 13), 2030: (2, 3), 2031: (1, 23),
           2032: (2, 11), 2033: (1, 31), 2034: (2, 19), 2035: (2, 8), 2036: (1, 28), 2037: (2, 15)}
ANIMALS = ("крысы", "быка", "тигра", "кролика", "дракона", "змеи", "лошади", "козы", "обезьяны",
           "петуха", "собаки", "свиньи")
ELEMENTS = ("зелён деревянн", "красн огненн", "жёлт землян", "бел металлическ", "чёрн водян")
# Month and day, or so many days after Easter.
HOLIDAYS: tuple[tuple[re.Pattern[str], tuple[int, int] | int | dict[int, tuple[int, int]]], ...]
HOLIDAYS = tuple((re.compile(name), date) for name, date in (
    (r"стар\w+ нов\w+ год\w*", (1, 14)), (r"(?:нов\w+ год\w*|конца года)", (1, 1)),
    (r"(?:китайск|восточн|лунн)\w+ нов\w+ год\w*"
     r"|нов\w+ год\w* по (?:китайск|восточн|лунн)ому календарю", EASTERN),
    (r"католическ\w+ рождеств\w+", (12, 25)), (r"(?:православн\w+ )?рождеств\w+", (1, 7)),
    (r"крещен[иь][ея](?: господн[ея])?", (1, 19)), (r"татьянин\w* (?:ден\w+|дня)", (1, 25)),
    (r"(?:ден\w+|дня) (?:святого )?(?:валентина|всех влюбленных|влюбленных)", (2, 14)),
    (r"сретен[иь][ея](?: господн[ея])?", (2, 15)),
    (r"(?:ден\w+|дня) (?:защитника|защитников) отечества", (2, 23)),
    (r"(?:международн\w+ )?женск\w+ (?:ден\w+|дня)", (3, 8)),
    (r"(?:ден\w+|дня) (?:смеха|дурака)", (4, 1)), (r"благовещен[иь][ея]", (4, 7)),
    (r"(?:ден\w+|дня) космонавтики", (4, 12)), (r"(?:ден\w+|дня) победы", (5, 9)),
    (r"(?:ден\w+|дня) защиты детей", (6, 1)), (r"(?:ден\w+|дня) россии", (6, 12)),
    (r"видовдана?", (6, 28)), (r"ивана купал[ыа]|(?:ден\w+|дня) ивана купал[ыа]", (7, 7)),
    (r"медов\w+ спаса?", (8, 14)), (r"яблочн\w+ спаса?", (8, 19)),
    (r"орехов\w+ спаса?", (8, 29)), (r"(?:ден\w+|дня) знаний", (9, 1)),
    (r"(?:ден\w+|дня) матери", {year: (11, sunday(year, 11, -1).day) for year in EASTERN}),
    (r"(?:ден\w+|дня) отца", {year: (10, sunday(year, 10, 2).day) for year in EASTERN}),
    (r"(?:ден\w+|дня) учителя", (10, 5)), (r"покрова?", (10, 14)), (r"х[эе]лл?оуин\w*", (10, 31)),
    (r"(?:ден\w+|дня) народного единства", (11, 4)),
    (r"маслениц[аы]", -55), (r"(?:великого|великий) поста?", -48),
    (r"вербно\w+ воскресен[иь][ея]", -7), (r"(?:православн\w+ )?пасх[аи]", 0),
    (r"вознесен[иь][ея](?: господн[ея])?", 39), (r"троиц[аы]", 49),
    (r"весн[аы]", (3, 1)), (r"лет[оа]", (6, 1)), (r"осен[ьи]", (9, 1)), (r"зим[аы]", (12, 1))))


def _in(date: tuple[int, int] | int | dict[int, tuple[int, int]], year: int) -> datetime | None:
    if isinstance(date, int):
        return easter(year) + timedelta(days=date)
    day = date.get(year) if isinstance(date, dict) else date
    return None if day is None else datetime(year, *day)


def _date(name: str, now: datetime) -> datetime | None:
    """The next day that is called so; a feast may be today, but not the New Year."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for pattern, date in HOLIDAYS:
        if pattern.fullmatch(name):
            return next((at for year in (now.year, now.year + 1) if (at := _in(date, year)) and (
                at > today or at == today and date != (1, 1))), None)
    if name in OF_DAYS:
        return today + timedelta(days=(OF_DAYS.index(name) - now.weekday() - 1) % 7 + 1)
    ends = {"полуночи": 1, "конца дня": 1, "конца недели": 7 - now.weekday(),
            "конца месяца": monthrange(now.year, now.month)[1] - now.day + 1}
    if name in ends:
        return today + timedelta(days=ends[name])
    if name in moments.NTH:  # «Двадцать второе», of this month or the next.
        name += " числа"
    what, at, every = moments.understood(name, now)
    if what or every or at is None or at.date() == now.date() or (
            re.search(r"\b(?:утр|днем|вечер|ноч|час|минут)", name)) or (
            moments.clock(name.split()) is not None):
        return None
    return at.replace(hour=0, minute=0, second=0, microsecond=0)


def _days(phrase: str, now: datetime) -> str | None:
    """«Сколько дней до Нового года», «какой день недели будет тридцать первого декабря»."""
    if re.fullmatch(r"сколько (?:всего )?дней в (?:эт|текущ)\w+ месяце", phrase):
        phrase = f"сколько дней в {moments.MONTHS[now.month - 1][:-1]}е"
    if month := re.fullmatch(r"сколько (?:будет )?дней (?:будет )?в (\w+?)е", phrase):
        for number, name in enumerate(moments.MONTHS, 1):
            if name[:-1] == month[1]:
                return f"в {month[1]}е {amount(Fraction(monthrange(now.year, number)[1]), DAY)}"
        return None
    if re.fullmatch(r"через сколько(?: \w+)? полночь", phrase):
        phrase = "сколько времени осталось до полуночи"
    if comes := re.fullmatch(r"через сколько(?: времени| минут| часов)?(?: будет| наступит| уже)* "
                             r"(.+?)(?: час(?:ов|а)?)?(?: будет| наступит)?", phrase):
        what, then, every = moments.understood(f"в {comes[1]}", now)
        if then and not (what or every) and moments.clock(comes[1].split()):
            return f"через {moments.length(round((then - now).total_seconds()))}"
    if left := re.fullmatch(r"сколько (?:(?:мне|нам|еще) )*(?:осталось )?(?:(?:спать|ждать) )?"
                            r"(?:(дней|суток|недель|часов|минут|времени) )?"
                            r"(?:еще )?(?:осталось )?до (.+?)(?: осталось)?", phrase):
        if (at := _date(left[2], now)) is None:
            morning = " утра" * ("спать" in phrase and left[2] in moments.OF)  # «До семи».
            hour = moments.until(f"до {left[2]}{morning}", now)
            return f"до {left[2]} {moments.remains(hour[0])}" if hour and not (
                hour[1] or left[1] in {"дней", "суток", "недель"}) else None
        if at.date() == now.date():
            return "сегодня"
        # The new year comes in the night of the thirty-first: Alice counts the days until then.
        days = (at.date() - now.date()).days - bool(
            re.fullmatch(r"нов\w+ год\w*|полуночи|конца \w+", left[2]))
        weeks, more = divmod(days, 7) if left[1] == "недель" else (0, days)
        told = [amount(Fraction(weeks), "неделя|недели|недель")] * bool(weeks) + [
            amount(Fraction(more), DAY)] * bool(more)
        if left[1] in {"часов", "минут"} or not days:
            minutes = -((now - at) // timedelta(minutes=1))
            hours, minutes = (0, minutes) if left[1] == "минут" else divmod(minutes, 60)
            told = [amount(Fraction(hours), "час|часа|часов")] * bool(hours) + [
                amount(Fraction(minutes), "минута|минуты|минут")] * bool(minutes and hours < 2)
        ending = {"день": "ся", "час": "ся", "неделя": "ась", "минута": "ась"}.get(
            told[0].split()[-1], "ось")
        return f"до {left[2]} остал{ending} {' и '.join(told)}"
    if ahead := re.fullmatch(r"(?:(через сколько)(?: дней)?|когда|какого числа)(?: у нас| будет"
                             r"| наступ(?:ит|ает)| нач(?:нется|инается)| празднуют| отмечают)*"
                             r" (.+)", phrase):
        if re.match("через|во? |сегодня|завтра|послезавтра", ahead[2]) or (
                at := _date(ahead[2], now)) is None:
            return None
        if at.date() == now.date():
            return "сегодня"
        waits = f"через {amount(Fraction((at.date() - now.date()).days), DAY)}"
        name = moments.DAYS[at.weekday()]
        on = f"{'во' if name.startswith('вт') else 'в'} {name}"
        begins = "начинается " * bool(re.search("маслениц|пост", ahead[2]))
        on = f"{at.day} {moments.MONTHS[at.month - 1]}, {on}"
        if waits == "через 1 день" and not ahead[1]:
            return f"{begins}завтра, {on}"
        return waits if ahead[1] else f"{begins}{on}, {waits}"
    if which := re.fullmatch(r"(?:на )?как(?:ое|ой) (?:будет )?(?:число|день)(?: недели)?"
                             r"(?: будет| выпада\w+| выпадет| приходится)? (.+)", phrase):
        if re.fullmatch("(?:на )?(?:сегодня|завтра|послезавтра|недели|будет)", which[1]) or (
                at := _date(which[1], now)) is None:
            return None  # The hub knows these.
        return f"{at.day} {moments.MONTHS[at.month - 1]}, {DAY_NAMES[at.weekday()]}"
    return None


def _year(words: str, now: datetime) -> int | None:
    """«Две тысячи двадцать восьмой», «этот», «следующем»."""
    for name, ahead in ("эт|текущ|нынешн", 0), ("следующ|наступающ|будущ", 1), ("прошл", -1):
        if re.fullmatch(rf"(?:{name})\w+", words):
            return now.year + ahead
    rest, _, last = words.rpartition(" ")
    reader = _Reader(rest)
    since = reader.whole()
    nth = moments.NTH.get(re.sub("(?:[ыо]й|ом)$", "ого", re.sub("(?:ий|ьем)$", "ьего", last)))
    return None if since is None or since < 1000 or nth is None or reader.left else since + nth


_NOW = frozenset("сейчас этот этого идет".split())
_SOON = frozenset("наступает наступит наступающий наступающего следующий следующего следующим "
                  "новый нового начинается".split())
_WHOSE = frozenset("животное животного зверь зверя чей кого символ символом календарю".split())
_EASTERN = _NOW | _SOON | _WHOSE | frozenset(
    "какой какого какое кто год года это будет был у по китайскому восточному лунному".split())
_BELLS = frozenset("во сколько когда у нас здесь будет будут наступит наступает бьют пробьют бить "
                   "бой курантов куранты кремлевские кремлевских новый год в москве".split())


def _animal(year: int) -> str:
    """«Красной огненной козы»."""
    animal = ANIMALS[(year - 4) % 12]
    ending = "ого" if animal[-1] == "а" else "ой"
    return " ".join([*(f"{each}{ending}" for each in ELEMENTS[(year - 4) % 10 // 2].split()),
                     animal])


def _years(phrase: str, now: datetime) -> str | None:
    """«Год какого животного наступает», «високосный ли этот год», «во сколько бой курантов»."""
    if asked := re.fullmatch("сколько (?:будет )?дней (?:будет )?в (.+) году", phrase):
        if (year := _year(asked[1], now)) is None:
            return None
        return f"в {year} году {amount(Fraction(365 + isleap(year)), DAY)}"
    if re.fullmatch("когда (?:будет )?(?:(?:следующий|ближайший) )?високосный год", phrase):
        return f"следующий високосный год — {next(filter(isleap, range(now.year + 1, 9999)))}"
    if asked := re.fullmatch("(?=.*високосный)(?:високосный (?:ли )?)?(?:был |будет )?(.+?) год"
                             "(?: был| будет)?(?: високосный)?(?: или нет)?", phrase):
        if (year := _year(asked[1], now)) is None:
            return None
        return f"да, {year} год високосный" if isleap(year) else f"нет, {year} год не високосный"
    words = frozenset(phrase.split())
    if words <= _BELLS and (words & {"куранты", "курантов"} or {"новый", "год", "москве"} <= words):
        bells = datetime(now.year + 1, 1, 1, tzinfo=ZoneInfo("Europe/Moscow"))
        return f"в {moments.hours(bells.astimezone())}"
    if not words <= _EASTERN or words.isdisjoint({"год", "года"}) or not (
            words & _WHOSE or "какой" in words and words & _SOON - {"новый"}):
        return None
    begins = next((at for year in (now.year, now.year + 1)
                   if (at := _in(EASTERN, year)) and at > now), None)
    if begins is None:
        return None
    on, animal = f"{begins.day} {moments.MONTHS[begins.month - 1]}", _animal(begins.year)
    if words & _NOW or not words & _SOON and now.month < 10:
        return f"год {_animal(begins.year - 1)}, {on} начнётся год {animal}"
    return f"наступает год {animal}. По восточному календарю он начнётся {on} {begins.year} года"


def _shares(phrase: str) -> Fraction | None:
    """«Сколько процентов составляет пять от двадцати», in hundredths."""
    asks = r"(?:сколько|какой) (?:это )?процент\w*"
    for pattern, part, base in (
            (rf"{asks} (?:от|из) (.+) (?:составля\w+|будет|это) (.+)", 2, 1),
            (rf"{asks}(?: составля\w+| будет)? (.+) (?:от|из) (.+)", 1, 2),
            (rf"(.+?)(?: это)? {asks} (?:от|из) (.+)", 1, 2)):
        if found := re.fullmatch(pattern, phrase):
            readers = _Reader(found[part]), _Reader(found[base])
            of, all_ = (reader.sum() for reader in readers)
            if None not in (of, all_) and not any(reader.left.strip() for reader in readers):
                return None if of is None or all_ is None else of / all_ * 100
    return None


def answer(said: str, now: datetime) -> str | None:
    """What a phrase without punctuation comes to; None if that is no sum."""
    phrase = BEFORE.sub("", said.replace("ё", "е"), count=1).strip()
    if not phrase:
        return None
    try:
        if (told := _days(phrase, now) or _years(phrase, now)) is None:
            asked = ASKED.match(f"{phrase} ")
            rest = f"{phrase} "[asked.end():].strip() if asked else phrase
            told = _converted(phrase) or _converted(rest)
        if told is None and (percent := _shares(phrase)) is not None:
            told = amount(percent, "процент|процента|процентов")
        if told is None:
            rest = AFTER.sub("", rest)
            if re.search(r"\bпроцент\w* (?:от|из) .+ ", rest):  # «… от двухсот динаров».
                rest = re.sub(rf" (?:{_MONEY}|(?:кило)?грамм\w*|литр\w*)$", "", rest)
            for order, so in ORDERS:
                if order.fullmatch(rest):
                    rest = order.sub(so, rest)
                    break
            value = _Reader(rest, asked=asked is not None).whole_sum()
            if value is None or abs(value) >= LARGEST:
                return None
            told = amount(value)
    except ZeroDivisionError:
        return "На ноль делить нельзя"
    except ValueError:
        return "Из отрицательного числа корень не извлечь"
    return told[0].upper() + told[1:]


_MONEY = (r"(?:доллар|евро|рубл|динар|юан|фунт|франк|лир|иен|йен|дирхам|лари|драм|тенге|гривн"
          r"|гривен|форинт|рупи|злот|крон|донг|манат|денар|марк)\w{0,3}")


def money(said: str) -> str | None:
    """A question about an amount of money with the amount in digits: the hub knows the rates, and
    numbers only so. None if it is no such question."""
    said = said.replace("ё", "е")
    for word in re.finditer(r"\w+", said):
        reader = _Reader(said[word.start():])
        value, _ = reader.number()
        if value is None:
            continue
        rest = reader.left.strip()
        if not re.match(rf"(?:\w+ )?{_MONEY}\b", rest):
            return None
        before = said[:word.start()]
        if not (re.search(rf"\b(?:во? |сколько (?:это )?(?:будет )?)(?:\w+ )?{_MONEY}$", rest)
                or re.search(rf"\bсколько (?:\w+ )?{_MONEY} (?:в|за) $", before)
                or re.search(r"\b(?:сто[ия]т|почем) $", before)
                and re.fullmatch(rf"(?:\w+ )?{_MONEY}", rest)):
            return None
        return f"{before}{float(value):g} {rest}" if value < 10**6 else (
            f"{before}{int(value)} {rest}")
    return None
