"""Years, Roman numerals and abbreviations as a voice is to say them.

A voice reads «с 1995 года» well, but takes «с 1995 по 2000» for a number of things, «решение XX
съезда» for «двадцатый съезда» and «ВС РФ» for Sunday, and «2,5 часа» is «две целых пять десятых».
What is easily read wrongly is written in words before it is spoken. All of it was tried with
GigaEdge: it said a sentence, and a recognizer wrote down what it had heard. What it reads correctly
by itself is left alone.
"""

from __future__ import annotations

import re
from collections.abc import Callable

_NTH = ("", "перв", "втор", "трет", "четвёрт", "пят", "шест", "седьм", "восьм", "девят", "десят",
        "одиннадцат", "двенадцат", "тринадцат", "четырнадцат", "пятнадцат", "шестнадцат",
        "семнадцат", "восемнадцат", "девятнадцат")
# Each as it stands before another word, and the stem of it as the last one.
_TENS = ("", "", "двадцать двадцат", "тридцать тридцат", "сорок сороков", "пятьдесят пятидесят",
         "шестьдесят шестидесят", "семьдесят семидесят", "восемьдесят восьмидесят",
         "девяносто девяност")
_HUNDREDS = ("", "сто сот", "двести двухсот", "триста трёхсот", "четыреста четырёхсот",
             "пятьсот пятисот", "шестьсот шестисот", "семьсот семисот", "восемьсот восьмисот",
             "девятьсот девятисот")
_THOUSANDS = ("", "тысяча тысячн", "две_тысячи двухтысячн")
_THIRD = {"ый": "ий", "ого": "ьего", "ому": "ьему", "ом": "ьем", "ым": "ьим", "ая": "ья",
          "ой": "ьей", "ую": "ью", "ое": "ье", "ые": "ьи", "ых": "ьих"}


def nth(number: int, end: str) -> str:
    """«Тысяча девятьсот девяносто третьего» for 1993 and «ого»: only the last word is declined."""
    rest, ones = divmod(number % 100, 10) if number % 100 >= 20 else (0, number % 100)
    parts = [part.split() for part in (_THOUSANDS[number // 1000], _HUNDREDS[number // 100 % 10],
                                       _TENS[rest], f"- {_NTH[ones]}" if ones else "") if part]
    stem = parts[-1][1]
    if stem == "трет":
        end = _THIRD[end]
    elif end == "ый" and stem in ("втор", "шест", "седьм", "восьм", "сороков"):
        end = "ой"
    return " ".join([*(part[0] for part in parts[:-1]), stem + end]).replace("_", " ")


_YEAR = r"(?<![\d.,])(?:(?:1\d|20)\d\d|[1-9]\d\d)(?!\d|[.,]\d|-[а-я])"
_LATE = r"(?<![\d.,])(?:1\d|20)\d\d(?!\d|[.,]\d|-[а-я])"
_MODERN = _LATE.replace(r"1\d", "1[7-9]")  # Below that it is often a number of things.
_ROMAN = r"(?<![\w.])(?=[IVX])X{0,3}(?:IX|IV|V?I{0,3})(?![\w'’])"
_AND = r"(?: ?[—–-] ?|, | (?:и|или) )"
_DAY = "(?:[1-9]|[12][0-9]|3[01])"
_IS_OVER = r"(?=[.,;:)»]|$| (?:и|в|на|как) | — (?!\d))"
_YEARS = {"ах": "ом", "ами": "ым", "ам": "ому", "ов": "ого", "ы": "ый"}
_MONTH = (r"(?:(?:январ|феврал|апрел|июн|июл|сентябр|октябр|ноябр|декабр)(?:[ьяею]|ем)"
          r"|(?:март|август)(?:[аеу]|ом)?|ма(?:[йяею]|ем))")
_OF_MONTH = (r"(?:(?:январ|феврал|апрел|ма|июн|июл|сентябр|октябр|ноябр|декабр)я"
             r"|(?:март|август)а)\b")
# After these «часа» is «часов», and after «5 с половиной» it is, too.
_OF = (r"\b(?:[Оо]коло|[Дд]о|[Оо]т|[Бб]олее|[Мм]енее|[Бб]ольше|[Мм]еньше|[Сс]выше|[Пп]орядка"
       r"|[Пп]осле)")
_THINGS = dict(each.split() for each in """часа часов, минуты минут, секунды секунд, недели недель,
    месяца месяцев, года лет, века веков, раза раз, литра литров, грамма граммов, тонны тонн,
    килограмма килограммов, миллиметра миллиметров, сантиметра сантиметров, метра метров,
    километра километров, градуса градусов, процента процентов, балла баллов, рубля рублей,
    доллара долларов, динара динаров, тысячи тысяч, миллиона миллионов, миллиарда миллиардов,
    ложки ложек, стакана стаканов""".split(","))
_ONE = {many: one for one, many in _THINGS.items()} | {"%": "процента"}
# What comes after a Roman numeral tells its case.
_HE = (r"(?:век|созыв|съезд|класс|ранг|квартал|том|тип|округ|дивизион|легион|\w*фестивал|чемпионат"
       r"|этап|конгресс|саммит|пленум|курс|сезон|турнир|форум|интернационал|рейх|корпус|разряд"
       r"|раунд|тур|пал(?:ец|ьц))")
_SHE = (r"(?:степен|групп|династи|част|сери|категори|половин|сесси|глав|стать|конференци|величин"
        r"|республик|пятилетк|книг|войн|фаз|стади|ступен|олимпиад)")
_IT, _KNEE = r"(?:\w*лети|поколени|отделени|полугоди)", "(?:мест|колен)"
_CASES = tuple((re.compile(pattern), end) for pattern, end in (
    (_HE + "ь?", "ый"), (_HE + "(?:[ая]|ов|ев|ей)", "ого"), (_HE + "(?:[ую]|[ая]м)", "ому"),
    (_HE + "(?:[ое]м|[ая]ми)", "ым"), (_HE + "(?:е|[ая]х)", "ом"), (_HE + "[ыи]", "ый"),
    (_SHE + "[ьая]", "ая"), (_SHE + "[ую]", "ую"),
    (_SHE + "(?:[иыей]|ью|[ое]й|[ая](?:х|м|ми))", "ой"),
    (f"{_IT}е|{_KNEE}о", "ое"), (f"{_IT}[яй]|{_KNEE}а?", "ого"), (f"{_IT}ю|{_KNEE}у", "ому"),
    (f"{_IT}ем|{_KNEE}ом", "ым"), (f"{_IT}(?:и|ях)|{_KNEE}е", "ом")))
_GAMES = re.compile(r"(?:летн|зимн|олимпийск|паралимпийск|миров|всемирн)\w+")
_LIKE = re.compile(r"[а-яё]{3,}(?:(ый|ий)|(ого|его)|(ому|ему)|(ым|им)|(ом|ем)|(ая|яя)|(ую|юю)"
                   r"|(ое|ее)|(ые|ие)|(ых|их)|(ой|ей))")
_LIKES = ("ый", "ого", "ому", "ым", "ом", "ая", "ую", "ое", "ые", "ых", "ой")
_POWERS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789", "⁻")


def _value(roman: str) -> int:
    each = [{"I": 1, "V": 5, "X": 10}[letter] for letter in roman]
    return sum(-one if one < after else one
               for one, after in zip(each, [*each[1:], 0], strict=True))


def _each(numbers: str, end: str) -> str:
    """Every one of these years or Roman numerals in the same case."""
    said = re.sub(_YEAR, lambda year: nth(int(year[0]), end), numbers)
    said = re.sub(_ROMAN, lambda roman: nth(_value(roman[0]), end), said)
    return re.sub(r" ?[—–-] ?", " — ", said)


def _years(found: re.Match[str]) -> str:
    noun = found["noun"] or ("годах" if found["at"] else "годов")
    return f"{found['at'] or ''}{_each(found['years'], _YEARS[noun[3:]])} {noun}"


def _from(found: re.Match[str]) -> str:
    since, until = int(found["year"]), found["until"]
    if found["ends"] is not None:
        if found["to"] == "до" and (since < 1700 or since % 100 == int(until) % 100 == 0):
            return found[0]  # «С 1200 до 1350» is hardly about years.
        until = nth(int(until), "ый" if found["to"] == "по" else "ого")
    return f"{found['since']} {nth(since, 'ого')} {found['to']} {until}"


def _mines(found: re.Match[str]) -> str:
    return re.sub(r"(\b(?:за|через|спустя|на|до|после) )?(\d+) мин\b", lambda each:
                  each[0] if each[1] else f"{each[2]} ми\u0301н", found[0])


def _romans(found: re.Match[str]) -> str:
    word = found["word"].lower()
    end = next((end for pattern, end in _CASES if pattern.fullmatch(word)), "")
    # «Пётр I Великий» is right already, and in «при Петре I русская армия» it is not the army's.
    if not end and (not found["name"] or _GAMES.match(word)) and (like := _LIKE.fullmatch(word)):
        end = _LIKES[(like.lastindex or 1) - 1]
    if not end:
        return found[0]
    said = f"{found['name'] or ''}{_each(found['numerals'], end)} {found['word']}"
    begins = re.search(r"(?:^|[.!?…]\s+)[«\"(]*$", found.string[:found.start()])
    return said[0].upper() + said[1:] if begins else said


def _counted(one: str, few: str, many: str, part: str) -> Callable[[re.Match[str]], str]:
    """«1 чайная ложка», «2 чайные ложки», «5 чайных ложек», «0,5 чайной ложки»."""
    def said(found: re.Match[str]) -> str:
        number = found[1]
        if not number.isdigit():
            return f"{number} {part}"
        tens, last = divmod(int(number) % 100, 10)
        return f"{number} {many if tens == 1 or not 0 < last < 5 else one if last == 1 else few}"

    return said


def _half(found: re.Match[str]) -> str:
    """«2,5 часа» is «2 с половиной часа», «5,5 часа» is «5 с половиной часов»."""
    whole, one = int(found["whole"]), _ONE.get(found["noun"], found["noun"])
    few = not found["of"] and 1 < whole % 10 < 5 and whole % 100 not in (12, 13, 14)
    return f"{found['of'] or ''}{whole} с половиной {one if few else _THINGS[one]}"


def _halves(found: re.Match[str]) -> str:
    """«1,5–2 часа», «1,5–2 минуты», «около 1,5–2 часов», «2,5–3 часа»."""
    said = f"{found['whole']} с половиной"
    if found["whole"] == "1":
        said = "полутора" if found["of"] else "полторы" if found["she"] else "полтора"
    return f"{found['of'] or ''}{said} — "


_NUMBER = r"(\d+(?:[.,/]\d+)?) ?"
_RULES: tuple[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]], ...] = tuple(
    (re.compile(pattern), said) for pattern, said in (
        (r"(?<=[^\W\d_])\n(?=\S)", ",\n"),  # A line of a poem ends with a breath.
        # «Обнаружила 26 мин в Красном море».
        (r"(?<![^.!?])[^.!?]*\b(?i:обнаруж|обезвре|разминир|подорв|подрыв|сап[её]р)[^.!?]*",
         _mines),
        # «Сезон 2025/26», «зимой 1941/42 года».
        (r"\b(\d\d)(\d\d)/(\d\d) года?\b", r"\1\2 — \1\3 годов"),
        (r"\b((?:1\d|20)\d\d)/(\d\d)(?!\d)", r"\1 — \2"),
        # «В 1804—1814 и 1815 годах», «чемпион мира 2010 и 2026 годов», «862—879 гг.».
        (rf"(?P<at>\b[Вв]о? )?(?P<years>{_YEAR}(?:{_AND}(?:в )?{_YEAR})+)"
         r" (?:(?P<noun>год(?:ах|ами|ам|ов|ы))\b|гг(?:\.(?=\s+[а-яё(]|[,;:)]))?)", _years),
        # «С 1995 по 2000», «с 1959 до 2008 года», «с 2023», «до 1917».
        (rf"\b(?P<since>[Сс]о?|[Оо]т) (?P<year>{_LATE}) (?P<to>по|до) (?P<until>{_LATE})"
         rf"(?:(?= год| г\.)|(?P<ends>{_IS_OVER}))", _from),
        (rf"\b([Сс]о?|(?:[Дд]о|[Пп]осле|[Рр]анее|[Пп]озднее)(?= {_MODERN})) (?!\d\d00)({_LATE})"
         rf"{_IS_OVER}", lambda found: f"{found[1]} {nth(int(found[2]), 'ого')}"),
        # «С октября 2023», «умер 11 сентября 2001», «осенью 1812 он …».
        (rf"\b({_MONTH}|[Вв]есной|[Лл]етом|[Оо]сенью|[Зз]имой) (?!\d\d00 )({_LATE})"
         r"(?! ?(?:год|гг?\b|[—–]))",
         lambda found: f"{found[1]} {nth(int(found[2]), 'ого')}"),
        (rf"\b([Вв]) ({_YEAR})(?= до н\.)", lambda found: f"{found[1]} {nth(int(found[2]), 'ом')}"),
        # «Сегодня четверг, 31 декабря», but «в четверг, 31 декабря, …».
        (r"(?i:((?:^|[.!?:—] |\b(?:сегодня|завтра|послезавтра|вчера|позавчера|будет|был[ао]?|это) )"
         rf"(?:понедельник|вторник|среда|четверг|пятница|суббота|воскресенье), )({_DAY})"
         rf"(?= {_OF_MONTH}))", lambda found: f"{found[1]}{nth(int(found[2]), 'ое')}"),
        # «Полнолуние будет 3 января», but «завтра будет 3 января».
        (rf"(?<!егодня )(?<!автра )(?<!чера )\b([Бб]удет|[Бб]ыл[аои]?) ({_DAY})(?= {_OF_MONTH})",
         lambda found: f"{found[1]} {nth(int(found[2]), 'ого')}"),
        (rf"(?P<of>{_OF} )?(?<![\d.,])(?!0,)(?P<whole>\d+),5 ?[–—-] ?"
         r"(?=\d+(?:,5)?(?![\d,])(?: (?P<she>минут|секунд|недел|тонн|тысяч|лож))?)", _halves),
        (r"\b([Оо]т|[Сс]) 1,5(?= до\b)", r"\1 полутора"),
        (rf"(?P<of>{_OF} )?(?<!\b[Сс] )(?<![\d.,])(?!0,)(?P<whole>\d*[02-9]|\d*11),5 ?"
         rf"(?P<noun>{'|'.join([*_THINGS, *_ONE])})(?!\w)", _half),
        # «В 1230—1240-х годах», «в конце 1970 — начале 1980-х».
        (r"\b(\d{1,3}0) ?[—–-] ?(\d{1,3}0-(х|е))\b", r"\1-\3 — \2"),
        (r"\b(\d{1,3}0)( — (?:начал|конц|середин)\w* )(\d{1,3}0-(х|е))\b", r"\1-\4\2\3"),
        # «В конце XIX — начале XX века», «с XII по XV век», «XX съезда», «II мировая война».
        (rf"(\b[Вв]о? )?{_ROMAN}(?=(?: —| и| или| до)(?: в)? (?:начал|конц|середин|перв|втор)\w*"
         rf"(?: \w+)? {_ROMAN} в)", lambda found: found[0] + (" веке" if found[1] else " века")),
        (rf"(\b[Вв]о? )?({_ROMAN}(?:{_AND}{_ROMAN})*) тыс\.(?= до )",
         lambda found: f"{found[1] or ''}{found[2]} тысячелети{'и' if found[1] else 'я'}"),
        (rf"\b([Сс]о?|[Оо]т) ({_ROMAN}) (по|до) ({_ROMAN})",
         lambda found: f"{found[1]} {nth(_value(found[2]), 'ого')} {found[3]} "
                       f"{nth(_value(found[4]), 'ый' if found[3] == 'по' else 'ого')}"),
        (r"(?P<name>\b(?:[А-ЯЁ][а-яё-]+|[A-Za-z]+|(?:списк|таблиц|раздел|глав|том|част|стать|тип)\w*)"
         rf" )?(?P<numerals>(?<![/-]){_ROMAN}(?:{_AND}{_ROMAN})*) (?P<word>[А-ЯЁа-яё]+)", _romans),
        (rf"(?<=[A-Za-z] )(?![IX](?!\w))({_ROMAN})", lambda found: str(_value(found[1]))),
        # «Чемпионат мира 2030—24-й чемпионат».
        (r"(?<=\d)—(?=\d+-[йяе]\b)", " — "),
        (r"(?<=\d) ?[·×⋅] ?(?=10⁻?[⁰¹²³⁴⁵⁶⁷⁸⁹])", " на "),
        (r"\b10(⁻?)([⁰¹²³⁴⁵⁶⁷⁸⁹]+)",
         lambda found: f"10 в {'минус ' * bool(found[1])}{found[2].translate(_POWERS)}-й степени"),
        # There «г.» would be grams.
        (rf"(?P<of>{_OF} )?(?P<year>\d+) ?г\. ?(?=до н\. ?э\.)",
         lambda found: f"{found['of'] or ''}{found['year']} год{'а' if found['of'] else 'у'} "),
        (_NUMBER + r"км/с(?:ек)?\b", r"\1 км в секунду"),
        (_NUMBER + r"л\. ?с\.", _counted("лошадиная сила", "лошадиные силы", "лошадиных сил",
                                         "лошадиной силы")),
        (_NUMBER + r"ч\. ?л\.", _counted("чайная ложка", "чайные ложки", "чайных ложек",
                                         "чайной ложки")),
        (_NUMBER + r"ст\. ?л\.", _counted("столовая ложка", "столовые ложки", "столовых ложек",
                                          "столовой ложки")),
        (_NUMBER + r"п\. ?п\.", _counted("процентный пункт", "процентных пункта",
                                         "процентных пунктов", "процентного пункта")),
        (r"(?<=\d )(?:по )?мск\b", "по Москве"),
        # «Школа № 1 города Омска», «122-мм орудие».
        (r"№ ?(\d+)(?= [а-яё]{3})", r"номер \1,"), (r"(?<=\d)-(?=[мск]м\b)", " "),
        # «Правильно: тОрты». An accent, as in «то́рты», it knows.
        (r"\b(?=\w{4})([а-яё]+)([АЕИОУЫЭЮЯ])(?=[а-яё]*\b)",
         lambda found: f"{found[1]}{found[2].lower()}\u0301"),
        # Read as words otherwise.
        (r"\bОРВИ\b", "о-эр-вэ-и"), (r"\bЭКГ\b", "э-ка-гэ"), (r"\bАССР\b", "а-эс-эс-эр"),
        (r"\bЧЕ\b", "чэ-е"), (r"\bСПб\b", "эс-пэ-бэ")))
_DAYS = re.compile(r"\b(?:ПН|ВТ|СР|ЧТ|ПТ|СБ(?: и |, ?| ?[—–-] ?)ВС)\b")


def spoken(text: str) -> str:
    """This text as a voice is to get it."""
    for pattern, said in _RULES:
        text = pattern.sub(said, text)
    if not _DAYS.search(text):  # Else they are Saturday and Sunday.
        text = re.sub(r"\bВС\b", "вэ-эс", re.sub(r"\bСБ\b", "эс-бэ", text))
    return text
