"""Reminders that a station speaks when their time comes (docs/SMART_HOME.md).

«Напомни завтра в девять утра позвонить маме»: the words about the time may stand anywhere in the
phrase, and what is left of it is said then. Like alarms they are kept here, in a small file per
station, and need neither the hub nor the internet.
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from alice_mcp import alarms, countdown, moments, timers

RETRY_S = 30.0  # Before a reminder that the station could not speak is tried again.
TRIES = 3  # Of one that has sounded, but whose end the station did not confirm.
MOST = 100
WHEN, WHAT = "Когда напомнить?", "О чём напомнить?"
PASSED = alarms.PASSED
ITS_DAY = alarms.ITS_DAY  # «Отмени завтрашнее напоминание».
NONE = "На этой станции напоминаний нет."
MAKE = {"поставь", "создай", "добавь", "сделай", "установи", "запиши"}
ASKS = {"напомни", "напомните", "напоминай"}
POLITE = {"а", "ну", "и", "пожалуйста", "ты", "мне"}
ASKED = re.compile(r"\bнапомнишь\b|^(?:а )?(?:что|о чем) (?:\w+ ){1,4}напомнить\b")
ENOUGH = re.compile(
    r"(?:(?:больше )?не (?:надо )?напомина(?:й|йте|ть)|(?:хватит|перестань|прекрати) напоминать)"
    r"(?: больше)?(?: мне| нам)?(?: больше)?(?: (.+))?")
# «Напоминай в девять» is every day, but not if a day or a time from now is named, too.
ONCE = re.compile(
    rf"\b(?:через|сегодня|завтра|послезавтра|числа|недел\w+|{'|'.join(moments.MONTHS)}"
    rf"|{'|'.join(moments.DAYS)})\b")


# What she has just reminded of is meant by «напомни ещё раз через час», «отложи на десять минут».
AGAIN_S, SOON_S = 600.0, 600
PART = re.compile(r"\b(?:утр|дн[яе]|вечер|ноч)")
# «Напомни в девять, что пора спать», said at night, is for the evening after that.
LATE = re.compile(r"\b(?:(?<!нельзя )(?<!не )спать|спатки|баиньки|(?:по)?ужинать|(?<!на )ужин)$")
IT = re.compile(r"\b(?:об этом|про это|это|его|еще раз|еще|снова|опять)(?!\w) ?")
SOON = re.compile(r"\b(?:потом|(?:(?:чуть|немного|немножко) )?(?:по)?позже)(?!\w) ?")
VERB = re.compile(r"\w+(?:ть|ти|чь|ться|тись|чься)")
LAST = "последн"  # «Отмени последнее напоминание».
# «Второе», as they are told.
PLACE = re.compile(
    r"(?:(перв)|(втор)|(трет)|(четверт)|(пят))(?:ое|ого|ую|ье|ьего|ью)(?!\w) ?")
# «После семи», if no other time is named.
AFTER = re.compile(rf"\b(?:после ({moments._GEN}(?: {moments._GEN})*)|на ночь)(?!\w)")
# «Чтобы он позвонил маме»: what is to be done. But «чтобы стол был накрыт» has somebody else's.
AIM = re.compile(r"\b(?:чтобы|чтоб) (?:(?:он|она|они|я|мы|ты) ((?:\w+ )*?)"
                 r"|(не )?(?=\w+(?!\w)(?! (?:\w+ )?\w+л(?:а|и|ся|ась|ись)?(?!\w))))"
                 r"(\w+л(?:а|и|ся|ась|ись)?|(?:при|от|вы|у|за)?(?:нес|вез)|\w*(?:лег|мог|пек))(?!\w)")
AND = re.compile(r"(?<= и )\w{2,}л[аи]?(?= |$)")
# «Напомни всем …», «… в семь везде, что …»: every station says it. But not «полить цветы везде».
ALL = "всем"
_WHERE = r"(?:везде|всюду|во всех комнатах|на всех (?:колонках|станциях))"
FOR_ALL = re.compile(rf"^(?:нам )?(?:{ALL}(?: нам)?|{_WHERE}) "
                     rf"|^((?:(?!что\b)\w+ )+){_WHERE} (?=(?:что|про|об?)\b)")
# «Напомни детям, что пора спать» is told so, too.
THEM = re.compile(r"^((?:дет|ребят|гост|мальчик|девочк|родител)[ая]м|маме|папе|бабушке|дедушке"
                  r"|мужу|жене|сыну|дочери|дочке|брату|сестре|ребенку) что ")
_DONE = [(re.compile(did), to_do) for did, to_do in (
    (r"(?:шел|шл[аи])", "идти"), (r"(.*)(?:шел|шл[аи])", r"\1йти"),
    (r"(|по|съ|до|пере|за)ел[аи]?", r"\1есть"),
    (r"(|пере)сел[аи]?", r"\1сесть"), (r"(.*)вел[аи]?", r"\1вести"),
    (r"(.*)(?:лег)(?:л[аи])?", r"\1лечь"), (r"(.*[мп][ое])[гк](?:л[аи])?", r"\1чь"),
    (r"(.*(?:нес|вез))(?:л[аи])?", r"\1ти"), (r"(.*[аеиоуыя])л[аи]?", r"\1ть"))]


def to_do(did: str) -> str:
    """«Позвонил» is «позвонить», «собралась» «собраться»."""
    own = re.search(r"(?<=[лаи])(?:ся|сь)$", did)
    for done, infinitive in _DONE:
        if found := done.fullmatch(did[:own.start()] if own else did):
            return found.expand(infinitive) + "ся" * bool(own)
    return did


def _aims(phrase: str) -> str:
    """Without «чтобы он …»."""
    if not (aim := AIM.search(phrase)):
        return phrase
    return (f"{phrase[:aim.start()]}{aim[1] or aim[2] or ''}{to_do(aim[3])}"
            + AND.sub(lambda did: to_do(did[0]), phrase[aim.end():]))


def _after(said: str) -> str:
    return AFTER.sub(lambda told: "перед сном" if not told[1] else " ".join(
        ["в", *(moments.OF[word] for word in told[1].split())]), said)


SPELT = str.maketrans("ыяюё", "иауе")  # «Таблетки» and «витамины» are the same case.


def halves(phrase: str) -> list[str]:
    """«Завтра в девять позвонить маме и в десять папе»: two reminders, if either has words of its
    own and a time, both before them or both behind them. What the second lacks is as in the
    first."""
    words = moments._what(moments._straight(phrase)).split()

    def parted(half: list[str]) -> tuple[bool, dict[str, list[str]], list[str]]:
        """Whether it begins with its time, that by its kinds, and what else there is."""
        at, end, named = 0, len(half), dict[str, list[str]]()
        pieces = moments._pieces(half)
        before = bool(pieces) and pieces[0][1] == 0
        for kind, start, stop in pieces if before else reversed(pieces):
            if start != at if before else stop != end:
                return before, {}, []  # Another one in the midst of it.
            at, end = (stop, end) if before else (at, start)
            named[kind] = [*half[start:stop], *named.get(kind, [])]
        return before, named, half[at:end]

    for at, word in enumerate(words):
        if word == "что":
            break
        if word not in {"и", "а"}:
            continue
        (before, first, ours), (then, second, theirs) = map(parted, (words[:at], words[at + 1:]))
        if (before != then or not (ours and theirs and "clock" in first and "clock" in second)
                or "через" in second["clock"] and "через" not in first["clock"]
                or then and re.fullmatch(r"в (?:два|три|четыре) \w+[аяы]", " ".join(  # A number.
                    words[at + 1:at + 4]))):
            continue
        verb = next((each for each in ours if VERB.fullmatch(each)), None)
        if verb and not any(VERB.fullmatch(each) for each in theirs):
            one, other = (each[-1][-1].translate(SPELT) for each in (ours, theirs))
            if one != other:  # Not «позвонить маме и … папе».
                continue
            theirs = [verb, *theirs]
        if "day" not in second:
            second = {"part": [], **first, **second}
        return [" ".join(words[:at]), *halves(" ".join(
            [*second.get("day", []), *second.get("part", []), *second["clock"], *theirs]))]
    return [phrase]


class Reminders(alarms.Kept):
    """What one station has to remind of. `tell` says it there: whether it was said, None if it
    may have been, and so does `count`, which counts the last seconds before a time. `busy` tells
    whether somebody talks to the station right now."""

    says, done = "Напоминаю: {}.", "reminded"
    late = math.inf  # It is still said.

    def __init__(self, path: Path, tell: Callable[[str], bool | None], busy: Callable[[], bool],
                 log: Callable[..., None], closing: threading.Event,
                 now: Callable[[], float] = time.time,
                 count: Callable[[float], bool | None] | None = None,
                 who: Callable[[], str] = str,
                 addressed: Callable[[list[str]], tuple[str, list[str]]] = lambda said: ("", said),
                 tell_all: Callable[[str], bool | None] | None = None,
                 others: Callable[[], list[Reminders]] = list,
                 ) -> None:
        super().__init__(path, log, now, self.late)
        self.tell, self.busy, self.closing, self.count = tell, busy, closing, count
        # How it is told here what somebody wants to have told to all, and who else tells it.
        self.tell_all, self.others = tell_all or tell, others
        # The owner who talks to her, and whom such words begin with (owners.py).
        self.who, self.addressed = who, addressed
        self.last = "", -math.inf  # What she has reminded of and whom, and when.

    def said(self, text: str) -> str | None:
        """The answer to a phrase, None if it is not about reminders."""
        words = alarms._words(text)
        words = words[words[:1] in (["вега"], ["vega"]):]
        words = words[words[:2] == ["новое", "напоминание"]:]
        words = words[:-1] if words[-1:] == ["пожалуйста"] else words
        named = next((i for i, word in enumerate(words) if word.startswith("напоминани")), None)
        if "спасибо" in words:
            return None
        if enough := ENOUGH.fullmatch(" ".join(words)):
            return self.cancel(enough[1] or "", False)
        if (once_more := self.put_off(words)) is not None:
            return once_more
        now = datetime.fromtimestamp(self.now())
        if first := moments.told_first(" ".join(words), now):
            what, at, every = first
            return WHEN if at is None else PASSED if at <= now else self.once(what, at, every)
        if named is not None and words[0] in MAKE:
            words, named = ["напомни", *words[named + 1:]], None
        asked = next((i for i, word in enumerate(words) if word in ASKS), None)
        if asked is not None:  # «Завтра в девять напомни …»: only words about the time before it.
            before = [word for word in words[:asked] if word not in POLITE]
            whom, rest = self.addressed(words[asked + 1:])
            if (left := FOR_ALL.sub(r"\1", phrase := " ".join(rest))) != phrase:
                whom, rest = ALL, [left]
            if soon := moments.ahead(" ".join([*words[:asked + 1], *rest]), now):
                return PASSED if soon.due <= now else self.once(
                    soon.what, soon.due, soon.every, whom)
            if not before or not moments.understood(_after(" ".join(before)), datetime.now())[0]:
                return self.add(" ".join([*before, *rest]), words[asked] == "напоминай", whom)
        which = " ".join([
            *(word for word in words[:named] if word.startswith(LAST) or ITS_DAY.match(word)
              or PLACE.fullmatch(word)),
            *words[(named or 0) + 1:]])
        if named is not None and not alarms.MOVE.isdisjoint(words):
            its, which = alarms.of_day(which) or ("", which)
            return self.move(which, its=its)
        which = alarms.on_its_day(which)
        if named is not None and not alarms.CANCEL.isdisjoint(words):
            both = "оба" in words and len({self.text(key) for key in self.due}) == 2
            return self.cancel("" if which in {"все", "оба"} else which, both or "все" in words)
        if named is None and self.meant(" ".join(words)):
            about = alarms.on_its_day(" ".join(words[1:]))
            return self.move(about) if words[0] in alarms.MOVE else self.cancel(about, False)
        if named is None and not ASKED.search(" ".join(words)):
            return None
        if words[0] == "напоминание" and alarms.ASK.isdisjoint(words) and moments.understood(
                which, datetime.fromtimestamp(self.now()))[0]:
            return self.add(which)  # «Напоминание: завтра в десять позвонить маме».
        if within := moments.within(" ".join(words), datetime.fromtimestamp(self.now())):
            named_, since, until = within
            return self.told(since, until) or f"{named_.capitalize()} напоминаний нет."
        return self.standing()

    def add(self, phrase: str, again: bool = False, whom: str = "") -> str:
        now, whom = datetime.fromtimestamp(self.now()), whom or self.who()
        mine = f"\t{whom}" if whom else ""
        phrase = moments.around(_aims(phrase), now)
        if again:
            phrase = moments.weekly(re.sub(r"\bчерез день\b", "каждые два дня", phrase))

        def read(said: str) -> tuple[str, datetime | None, str]:
            if not re.search(r"\bне\b", said) and not moments.understood(said, now, alarm=True)[1]:
                said = _after(said)
            what, at, every = moments.understood(said, now)
            at = moments.awake(at, said, now) if at and not every else at
            if at and 6 < at.hour < 12 and LATE.search(what) and not (
                    PART.search(said) or moments.SURE.search(said)):
                at = (moments.following(at - timedelta(hours=12), every, now) if every else
                      at + timedelta(hours=12))
            what = re.sub(r" ?\b(?:и )?повторя(?:й|ть)\b", "", what) if every else what
            what = THEM.sub(r"\1 — ", re.sub(r"^(?:тоже|также)\b ?", "", what))
            return (moments.understood(f"каждый день {said}", now)
                    if again and at and not every and not ONCE.search(said) else
                    (what, at, every))

        due, told = dict[str, float](), []
        phrase = moments.steady(phrase)
        but = " а " in phrase
        left, end = moments.ends(phrase) or (phrase, None)
        if end and not (again or moments.understood(left, now)[2]):
            left = phrase  # «Напомни в среду сдать отчёт до пятницы» comes only once.
        for part in halves(left):
            part, also = moments.also(part, now)
            times, rows = [], [read(each) for each in moments.apart(part)]
            rows += [(rows[0][0], *read(each)[1:]) for each in moments.apart(also) if also]
            if len({what for what, _, _ in rows}) > 1:  # «Завтра в шесть: поезд в семь и в восемь.»
                rows = [read(part)]
            rows = moments.instead(rows) if but and len(rows) > 1 else rows
            if all(at and not every for _, at, every in rows):
                rows.sort(key=lambda row: row[1] or now)
            first = max((at for _, at, every in rows if at and every), default=now)
            for number, (what, at, every) in enumerate(rows):
                last = rows[number - 1][1] if number else None
                if (at and last and every == rows[number - 1][2] == "day"
                        and at.hour < 12 <= last.hour and not moments.SURE.search(part)):
                    at = moments.following(at - timedelta(hours=12), every, now)  # «В два и в 8».
                if at is None or not IT.sub("", what):
                    return WHAT if at else PASSED if moments.passed(part, now) else WHEN
                every = moments.to(end, first, every, now) if end and every else every
                if moments.over(every, at):
                    return PASSED
                times.append(moments.spoken(at, every, now))
                key = f"{at.isoformat()} {every or 'once'} {what}{mine}"
                day = at.replace(hour=0, minute=0, second=0, microsecond=0)
                for old in [*due] if but and not every else ():  # «… а завтра в десять».
                    due |= self.spared(old, day, day + timedelta(days=1), due[old]) or {}
                due[key] = at.timestamp()
            told.append(f"{moments.together(times, but)}: {self.text(key)}")
        return self._add(due, told, f"{ALL} " * (whom == ALL))

    def once(self, what: str, at: datetime, every: str = "", whom: str = "") -> str:
        """That at this time, which is understood already."""
        whom, now = whom or self.who(), datetime.fromtimestamp(self.now())
        key = f"{at.isoformat()} {every or 'once'} {what}" + (f"\t{whom}" if whom else "")
        return self._add({key: at.timestamp()},
                         [f"{moments.spoken(at, every, now)}: {self.text(key)}"],
                         f"{ALL} " * (whom == ALL))

    def _add(self, due: dict[str, float], told: list[str], whom: str = "") -> str:
        if len(self.due) + len(due) > MOST:
            return "Напоминаний уже слишком много."
        if self._change(set(), due):
            return f"Хорошо, напомню {whom}{'; '.join(told)}."
        self.change({*due})
        return "Не могу сохранить напоминание, оно не поставлено."

    def _change(self, drop: set[str], add: dict[str, float]) -> bool:
        """As `change`, and what is for everybody at the other stations, too."""
        theirs = {key for key in drop if key.endswith(f"\t{ALL}")}
        new = {key: due for key, due in add.items() if key.endswith(f"\t{ALL}")}
        for each in self.others() if theirs or new else ():
            each.change(theirs, new)
        return self.change(drop, add)

    def put_off(self, words: list[str]) -> str | None:
        """What she has just reminded of comes once more. None if this is about something else."""
        now, (what, when) = datetime.fromtimestamp(self.now()), self.last
        verbs = {*words} & (ASKS | alarms.MOVE)
        if not verbs or self.now() - when > AGAIN_S:
            return None
        phrase = IT.sub("", " ".join(word for word in words if word not in verbs | POLITE
                                     and not word.startswith("напоминани")))
        soon, phrase = SOON.search(phrase), SOON.sub("", phrase).strip()
        shift = alarms._shift(phrase)
        other, at, every = moments.understood(phrase, now)
        if shift or not phrase and (soon or verbs <= alarms.MOVE):
            seconds, other = shift or (SOON_S, "")
            at = now + timedelta(seconds=seconds)
        if at is None or other or every:
            return None
        key = f"{at.isoformat()} once {what}"
        self._change(set(), {key: at.timestamp()})
        return f"Хорошо, напомню {moments.spoken(at, '', now)}: {self.text(key)}."

    def counts(self, wanted: bool) -> bool:
        """Whether it is on disk that the last seconds of this year are to be counted, or not."""
        year = datetime(datetime.fromtimestamp(self.now()).year + 1, 1, 1)
        return self.change({key for key in self.due if self.what(key) == countdown.WHAT}, {
            f"{year.isoformat()} once {countdown.WHAT}": year.timestamp() - countdown.EARLY_S
        } if wanted else None)

    def standing(self) -> str:
        return self.told() or NONE

    def today(self) -> str:
        """What is still due before midnight."""
        now = datetime.fromtimestamp(self.now())
        return self.told(now, datetime.combine(now + timedelta(days=1), datetime.min.time()))

    def told(self, since: datetime | None = None, until: datetime = datetime.max,
             of: set[str] | None = None) -> str:
        """All of them, or those that are due in that time, or only these."""
        now, kept = datetime.fromtimestamp(self.now()), dict[str, list[str]]()
        for key, due in sorted(self.due.items(), key=lambda item: item[1]):
            if of is not None and key not in of:
                continue
            at, every = datetime.fromtimestamp(due), self.often(key)
            then = moments.following(at, every, since) if every and since and at < since else at
            if then < until and (since is None or then >= since) and not moments.over(every, then):
                kept.setdefault(self.text(key), []).append(moments.spoken(at, every, now))
        return "" if not kept else "Напомню " + "; ".join(
            f"{moments.together(times)}: {what}" for what, times in kept.items()) + "."

    @staticmethod
    def often(key: str) -> str:
        return key.split(" ", 2)[1].replace("once", "")

    @staticmethod
    def what(key: str) -> str:
        return key.split(" ", 2)[2].partition("\t")[0]

    def text(self, key: str) -> str:
        """What that is about, and whom, if that is not who talks to her."""
        whom = key.partition("\t")[2]
        return (f"{whom}, {self.what(key)}" if whom not in {"", ALL, self.who()} else
                self.what(key))

    def meant(self, words: str) -> bool:
        """Whether «перенеси звонок в банк на два» is about one of these by what it says."""
        verb, _, about = words.partition(" ")
        if verb not in {"отмени", *alarms.MOVE} or re.search(
                r"\b(?:напоминан|будильник|таймер|сценари|календар)", about):
            return False
        now, shift = datetime.fromtimestamp(self.now()), alarms._shift(
            about := alarms.on_its_day(moments.onto(about)))
        about = re.sub(r" ?\b(?:на|с|со)$", "", moments.understood(
            shift[1] if shift else moments.ending(about, now)[0], now)[0])
        return bool(moments.stems(about) and moments.those(about, {
            key: " ".join(alarms._words(self.what(key))) for key in self.due}))

    def chosen(self, about: str) -> set[str]:
        """Those that this is about, and of these whose they are who asks, if there are any."""
        found, who = self._chosen(about), self.who()
        return {key for key in found
                if about and who and key.partition("\t")[2] == who} or found

    def _chosen(self, about: str) -> set[str]:
        """By their words, or by their time or only the day of that."""
        if about.startswith(LAST):
            return self.latest()
        if (place := PLACE.match(about)) and place.lastindex:
            names = [*dict.fromkeys(map(self.text, sorted(self.due, key=self.due.__getitem__)))]
            return {key for key in self.due
                    if self.text(key) in names[place.lastindex - 1:place.lastindex]}
        about = moments.onto(
            re.sub(r"^(?:о|об|обо|про|(?:то )?(?:что|которое)|чтобы|для) ", "", about))
        # «Напоминание Маше» is one by what it is about, too.
        texts = {key: " ".join(alarms._words(key.partition(" ")[2])) for key in self.due}
        found, now = moments.those(about, texts), datetime.fromtimestamp(self.now())
        what, at, _ = moments.understood(about, now)
        if day := self._pause(about):  # «На выходных про таблетки».
            left = " ".join(about.replace(day[0], " ").split())
            what = moments.understood(left, now)[0] or left * (at is None)
        if found or at is None and day is None:
            return found
        there = moments.those(re.sub(r"^(?:о|об|обо|про|что|чтобы|для) ", "", what), texts)
        exact = {key for key in there if at and self.due[key] == at.timestamp()
                 and moments.understood(about, now, alarm=True)[1]}  # «На семь», and no day alone.
        return exact or {key for key in there if (
            self.spared(key, *day[1:]) is not None
            or day[1].timestamp() <= self.due[key] < day[2].timestamp()
            if day else at and datetime.fromtimestamp(self.due[key]).date() == at.date())}

    def move(self, phrase: str, begin: datetime | None = None, its: str = "") -> str:
        """To another time, by so much, or from a time to another one. An hour alone is one of its
        own day, a day alone keeps its hour. «Две недели» are counted from when it begins, or from
        that time. It may be named by `its` day."""
        now = datetime.fromtimestamp(self.now())
        phrase = moments.around(moments.onto(phrase), now)
        place = PLACE.match(phrase)  # «Второе» alone is a day of the month.
        phrase = phrase[place.end():] if place else phrase
        those = self.chosen(its)
        if its and not alarms.DAY.search(phrase) and any(map(self.often, those)):
            phrase = f"{its} {phrase}"  # Of what comes again only that one.
        shift = alarms._shift(phrase)
        since = None if shift else moments.behind("с", phrase)
        rest = (shift or since or ("", phrase))[1]
        rest, end = moments.ending(rest, now)
        what, at, every = moments.understood(rest, now)
        chosen = self.chosen(place[0] if place else re.sub(r" ?\b(?:на|с|со)$", "", what))
        chosen = chosen & those if its else chosen
        if since:
            hour, minute = moments.clock(since[0].split()) or (0, 0)
            round_ = 24 if since[0].split()[-1] in moments.HOUR else 12
            chosen = {key for key in chosen if (then := datetime.fromtimestamp(
                self.due[key])).minute == minute and (then.hour - hour) % round_ == 0}
        clock = moments.understood(rest, now, alarm=True)[1]
        if len(chosen) > 1 and LAST in phrase and (shift or at and clock is None):
            last = datetime.fromtimestamp(max(self.due[each] for each in chosen))
            self.each(chosen, lambda: self.move(phrase, last))  # «И так каждый день».
            return f"Хорошо, н{self.told(of=self.newest)[1:]}"
        if len(chosen) != 1:
            return f"{self.standing()} Какое перенести?" if chosen else self.standing()
        if at is None and not shift:
            return "На какое время перенести?"
        key = chosen.pop()
        every, due = every or self.often(key), datetime.fromtimestamp(self.due[key])
        if shift:
            at = due + timedelta(seconds=shift[0])
        elif at and clock is None and every[-1:] != "m":  # A day keeps its hour, «вечером» its day.
            days = moments.by_day(moments.understood(rest, now)[2])
            if str(due.weekday()) in days:  # «И так каждый день» begins with the one that stands.
                at = due
            else:
                part = PART.search(rest) or any(meal in rest for meal in moments.MEALS)
                at = datetime.combine(at if days or ONCE.search(rest) else due,
                                      at.time() if part else due.time())
        elif clock and not (alarms.DAY.search(rest) or re.search(r"\bсегодня\b|\bчерез\b", rest)):
            sure = clock.hour in {0, *range(13, 24)} or PART.search(rest)
            hours = {clock.hour} if sure else {clock.hour, (clock.hour + 12) % 24}
            if len(hours) > 1 and due.hour > 5:  # «Часов в пять» is not at night.
                hours -= {*range(6)}
            at = min((datetime.combine(due, clock.time()).replace(hour=hour) for hour in hours),
                     key=lambda each: abs(each - due))
        assert at
        often = self.often(key)
        if re.match(r"(?:day|\d+)(?:<|$)", often) and every == often and not shift and (
                day := moments.within(rest, now)):  # Only that one: «завтрашнее на десять».
            there = day[1:] if clock else (due, due + timedelta(seconds=1))
            if (left := self.spared(key, *there)) is not None:
                if at <= now:
                    return PASSED
                if at.timestamp() not in left.values():
                    left[f"{at.isoformat()} once {key.split(' ', 2)[2]}"] = at.timestamp()
                self._change({key}, left)
                return f"Хорошо, напомню {moments.spoken(at, '', now)}: {self.text(key)}."
        every = moments.to(end, begin or at, every, now) if end else every
        if at <= now and every:
            at = moments.following(at, every, now)
        if at <= now:
            return PASSED
        self._change({key}, {
            f"{at.isoformat()} {every or 'once'} {key.split(' ', 2)[2]}": at.timestamp()})
        return f"Хорошо, напомню {moments.spoken(at, every, now)}: {self.text(key)}."

    def cancel(self, about: str, every: bool) -> str:
        # «Про хлеб, я уже купил».
        chosen = self.chosen(about) or self.chosen(timers.ASIDE.sub("", about))
        if not chosen:
            return ("Такого напоминания нет. " if self.due else "") + self.standing()
        now, left, skips = datetime.fromtimestamp(self.now()), dict[str, float](), False
        if day := self._pause(about):  # What comes again is left out only then.
            if about.startswith(LAST) and not any(self.spared(key, *day[1:]) for key in chosen):
                same = {self.text(key) for key in chosen}  # «…, а по выходным в десять»: the other.
                chosen = {key for key in self.due if self.text(key) in same}
            for key in [*chosen]:
                if self.often(key) not in {"", "month", "year"}:
                    spared, skips = self.spared(key, *day[1:]), True
                    left |= spared or {}
                    chosen -= {key} if spared is None else set()
            if not chosen:
                return f"Такого напоминания нет. {self.standing()}"
        names = dict.fromkeys(self.text(key) for key in sorted(chosen, key=self.due.__getitem__))
        if len(names) > 1 and not (every or about.startswith(LAST)):
            return f"{self.standing()} Какое удалить?"
        self._change(chosen, left)
        if day and skips:
            only = day[2] - day[1] <= timedelta(days=1) and moments.spoken(
                day[2] - timedelta(hours=1), "", now).rpartition(" в ")[0]
            return f"Хорошо, {only or moments.then(day[0])} не напомню: {', '.join(names)}."
        return ("Все напоминания удалены." if every else
                f"Удалила напоминани{'я' if len(names) > 1 else 'е'}: {', '.join(names)}.")

    def _pause(self, about: str) -> tuple[str, datetime, datetime] | None:
        now = datetime.fromtimestamp(self.now())
        return moments.pause(about, now, datetime.fromtimestamp(min(
            self.due.values(), default=self.now())))

    def run(self) -> None:
        """The clock, in a thread of its own."""
        unsure: Counter[str] = Counter()
        while not self.closing.wait(0.5):
            self.miss()
            for key, due in sorted(self.due.items(), key=lambda item: item[1]):
                if due > self.now() or self.busy() or self.closing.is_set():
                    break
                what, whom = self.what(key), key.partition("\t")[2]
                says = self.says.format(what)
                if whom and whom != ALL:
                    says = f"{whom}, {says[0].lower()}{says[1:]}"
                count = self.count if what == countdown.WHAT else None
                gone = count and self.now() > due + countdown.EARLY_S + countdown.LATE_S
                if gone or moments.rests(self.often(key), datetime.fromtimestamp(self.now())):
                    self.over({key})  # It is too late for this one.
                    break
                try:  # Nobody wants to hear a part of the countdown twice.
                    said = (count(datetime.fromisoformat(key.split()[0]).timestamp()) is not False
                            if count else (self.tell_all if whom == ALL else self.tell)(says))
                except Exception as error:  # Whatever failed, it is tried again.
                    self.log(f"not {self.done}", error=type(error).__name__)
                    said = False
                unsure[key] += said is None
                if not said and unsure[key] < TRIES:
                    self.closing.wait(1 if count else RETRY_S)
                    break
                del unsure[key]
                self.log(self.done)
                if not count:
                    self.last = key.split(" ", 2)[2], self.now()
                if key in self.due:  # Not deleted meanwhile.
                    self.over({key})
