"""«Не беспокоить», which stock Alice only has in her app, by voice and for as long as one says.

«Не беспокой меня два часа», «тихий час в спальне до четырёх», «не беспокоить по будням с девяти до
шести»: until that is over the station there behaves as at night, and what is said for it in other
rooms waits (docs/SMART_HOME.md). What somebody has set there, such as an alarm, sounds as ever. All
of it is kept in one small private file per station.
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

from alice_mcp import alarms, letters, moments

MORNING = 9  # When it is over if nobody says how long it is to last,
RETRY_S = 30.0
# What is in the file, and until when that counts. After an OPEN end, and in the night, what has
# waited is told to the first who says something there; else as soon as it is over. NEWS is for
# anybody: once it was told in one room, the others keep it no longer.
TIMED, OPEN, SKIPS = "timed", "open", "skips"
PLAN = "plan "  # And when it begins: «завтра с десяти до двенадцати».
CUT = 1.0  # An OPEN end that is long over, and somebody has already cut off what had waited.
WAITING = MAIL, NEWS, MISSED = "mail ", "news ", "call "

_NAMED = "Режим «не беспокоить»"
_MODE = r"(?:(?:режим\w* )?не беспокоить|режим\w* (?:полной )?тишины|тихий режим)"
_NAP = re.compile(r"\b(?:режим )?тих(?:ий|ого) (?:(час)|режим)а?\b")
NAP = 7200  # Seconds. Else «тихий час» ends next morning, and by its name after an hour.
_IDLE = re.compile(r"\b(?:пожалуйста|сейчас|теперь|сегодня|ближайш\w+|следующ\w+|хотя бы|примерно"
                   r"|где то|просто|ну|давай)\b|(?<=не беспокой)те\b|\b(?:у|для) (?:нас|меня)$")
_ON = re.compile(
    r"(?:(?:включи|поставь|установи|активируй|запусти|сделай|объяви|устрой|начни|хочу|нужен"
    rf"|перейди в)(?:те)? (?:мне |нам )?)?{_MODE}"
    r"|(?:(?:меня|нас|прошу|просьба|просим|лучше|нужно|надо) )+не беспокоить"
    r"|(?:больше )?не беспокой(?: (?:меня|нас|никого))?"
    r"|(?:больше )?не (?:отвлекай|мешай|тревожь|трогай)(?:те)? (?:меня|нас|мне|нам)"
    r"|(?:больше )?не (?:надо|нужно) (?:меня|нас) беспокоить|меня ни для кого нет"
    r"|(?:больше )?не (?:передавай|принимай)(?: мне| нам)?(?: никак\w+)?"
    r" (?:сообщени|звонк|вызов)\w*")
# These mean something else if nobody says how long: «не мешай» is «хватит».
_ON_TIMED = re.compile(
    r"(?:больше )?не (?:отвлекай|мешай|тревожь|трогай|шуми)(?:те)?"
    r"|(?:больше )?не беспокой (?:меня|нас|\w{3,}[уюая])(?: и (?:меня|нас|\w{3,}[уюая]))?"
    r"|(?:помолчи|молчи|(?:ничего )?не (?:говори|болтай|разговаривай)(?: ничего)?)(?:те)?"
    r"|(?:(?:хочу|дай|сделай|включи|вруби|устрой|объяви) )?тишин\w")
# Why, which may come before it or behind: «у меня созвон», «ребёнок уснул».
_WHO = (r"(?:я|мы|он|она|они|мне|нам|у (?:меня|нас|него|нее)|ребенок|малыш|дети|сын|дочь|дочка|муж"
        r"|жена|мама|папа|все|гости|тут|здесь)")
_WHY = [re.compile(rf"^{_WHO} .*? (?=(?:режим|тихий|(?:включи|поставь|сделай|объяви|прошу|больше)"
                   r" (?:режим |тихий |не )|не (?:беспоко|отвлекай|мешай|тревожь|трогай|шуми)"
                   r"|мо(?:жно|жешь) |хватит |(?:вы|от)ключи ))"),
        re.compile(r"(?<!мешай)(?<!мешайте)"
                   rf" (?:(?:потому что|а то|ведь|так как|поскольку|пока) )?{_WHO} .*$")]
_CALL = re.compile(rf"(?:(?:{_WHO}|на работе|начинается|начался|будет|идет) )*(?:видео)?"
                   r"(?:созвон|совещание|звонок|урок|занятие|конференция|вебинар|собеседование)")
_OFF = re.compile(
    r"(?:выключи|отключи|отмени|сними|убери|останови|закончи|заверши|прекрати|удали)(?:те)?"
    rf" (?:(?:весь|все|этот|мой) )?(?:расписание )?{_MODE}"
    rf"|{_MODE} (?:(?:больше|уже) )*(?:выключи|отключи|отмени|убери|закончен|закончился|кончился"
    r"|окончен|не нужен|не нужно|не надо)"
    rf"|(?:больше )?не (?:надо|нужен|нужно|включай) (?:больше )?{_MODE}|хватит не беспокоить"
    r"|(?:(?:снова|опять) )?беспокой (?:меня|нас)")
MAY = re.compile(r"(?:(?:меня|нас|уже|снова|опять|там) )*(?:можно|можешь)"
                 r"(?: (?:меня|нас|уже|снова|опять))* беспокоить(?: (?:меня|нас))?")
# These only while she is to be quiet.
_FREE = re.compile(
    r"(?:(?:все|ну|ладно|а) )*(?:(?:можно|можешь) (?:(?:уже|снова|опять) )*(?:шуметь|говорить"
    r"|разговаривать)|хватит молчать|говори(?: уже)?|не молчи|(?:вы|от)ключи тишину)"
    r"|(?:(?:я|мы|уже|снова|опять|все) )*(?:освободил(?:ся|ась|ись)|свобод(?:ен|на|ны)"
    r"|проснул(?:ся|ась|ись)|закончил[аи]?|(?:созвон|встреча|урок|совещание) (?:уже )?"
    r"(?:за|о)?кончил(?:ся|ась|ось))")
_IS = r"(?:(?:включен|стоит|работает|действует|будет|еще|у нас|у тебя|там|просили|тебя|ли) )*"
_ASKS = re.compile(
    rf"(?:а )?(?:у нас |у тебя )?(?:включен|стоит|работает|действует) {_IS}{_MODE}"
    rf"|{_MODE} {_IS}(?:включен|стоит|работает|действует)(?: ли)?"
    r"|(?:до скольки|до (?:которого|какого) (?:часа|времени)|сколько|на сколько|надолго"
    rf"|когда (?:за)?кончи?(?:тся|вается)) {_IS}{_MODE}")
_LONGER = re.compile(rf"^(?:продли|увеличь)(?:те)? (?={_MODE})")
_ON_DAYS = rf"(?:{'|'.join(moments.ON)})"
_BUT = "|".join(name for name in moments.SPARED if name not in moments.ON)
_EACH = re.compile(r"\b(?:кажд\w+ (?:день|ночь|вечер|утро)|ежедневно|всегда|по ночам"
                   r"|(?:по|кажд\w+) (?:будн|рабоч)\w+(?: (?:дням|день))?"
                   r"|(?:по|кажд\w+) выходн\w+(?: дням)?"
                   rf"|по {_ON_DAYS}(?: (?:и )?(?:по )?{_ON_DAYS})*)"
                   rf"(?: кроме (?:{_BUT})(?: и (?:{_BUT}))?)?\b")
# «Завтра с десяти до двенадцати», «до семи утра завтра», «до пятницы», «два дня».
_DAY = re.compile(rf"\b(?:до |на )?(завтра|послезавтра|во? (?:{'|'.join(moments.DAYS)}))\b")
_TILL_DAY = re.compile(rf"\bдо ({_BUT})\b")
_SO_LONG = re.compile(rf"\b(?:на )?((?:{moments.COUNT}) дн(?:я|ей)|неделю|сутки)\b")
MOST = timedelta(days=7)
_LONG = re.compile(r"\b(?:до (?:завтра|утра|конца дня|отмены)|(?:на )?(?:всю ночь|весь (?:день"
                   r"|вечер))|на (?:ночь|сегодня)|пока (?:я |мы )?(?:не )?\w+(?: \w+)?)$")


class Peace(alarms.Kept):
    """Whether people near one station are to be left alone, and what waits until that is over.
    `tell` says it there: whether it was heard to its end, None if it was cut off. `busy` tells
    whether somebody talks to her, `night` whether it is night, and `told` hears which news of when
    somebody has heard now."""

    def __init__(self, path: Path, tell: Callable[[str], bool | None], busy: Callable[[], bool],
                 night: Callable[[], bool], log: Callable[..., None], closing: threading.Event,
                 now: Callable[[], float] = time.time,
                 home: Callable[[], Iterable[Peace]] = tuple,
                 told: Callable[[str, datetime], None] = lambda *_: None) -> None:
        super().__init__(path, log, now, math.inf)
        self.tell, self.busy, self.night, self.closing = tell, busy, night, closing
        self.home, self.told = home, told

    @property
    def until(self) -> float:
        """When it is over, 0 if people may be disturbed."""
        now, due = self.now(), self.due
        end = max(due.get(TIMED, 0), due.get(OPEN, 0), self._today(now) * (
            due.get(SKIPS, 0) <= now), *(due[key] for key, at in self._plans.items() if at <= now))
        return end if end > now else 0

    def _today(self, now: float) -> float:
        """The end of those hours of every day that it is now in."""
        at, ends = datetime.fromtimestamp(now), [0.0]
        for key in self.daily:
            _, begin, lasts, days = moments._hours(key)
            for ago in (0, 1):
                since = datetime(at.year, at.month, at.day) + timedelta(days=-ago, minutes=begin)
                if str((at - timedelta(days=ago)).weekday()) in days and (
                        since <= at < since + timedelta(minutes=lasts)):
                    ends.append((since + timedelta(minutes=lasts)).timestamp())
        return max(ends)

    @property
    def daily(self) -> list[str]:
        return [key for key in self.due if "@" in key and not key.startswith(WAITING)]

    @property
    def mail(self) -> list[str]:
        return [key for key in self.due if key.startswith(WAITING)]

    def keep(self, text: str, news: float = 0, missed: bool = False) -> bool:
        """This from another room waits, or the `news` of then. If they have only `missed` it, it
        waits for somebody who says something there. Whether it is on disk."""
        now = self.now()
        at = datetime.fromtimestamp(news or now).isoformat(timespec="seconds")
        key = f"{MISSED if missed else NEWS if news else MAIL}{at} {text}"
        if missed and not self.until:
            return self.change(set(), {key: now, OPEN: 0})
        # It is told at the end of that, also of some hours of every day.
        end = {} if self.due.get(OPEN, 0) > now else {TIMED: self.until}
        if self.change(self._over(OPEN), {key: now} | end):
            return True
        self.change({key})
        return False

    def forget_news(self, keys: set[str]) -> None:
        """Somebody has heard them in another room."""
        if gone := keys.intersection(self.mail):
            self.change(gone)

    def _over(self, *kinds: str) -> set[str]:
        """Those of them that lie behind: what is planned or has just begun stays."""
        return {kind for kind in kinds if self.due.get(kind, 0) <= self.now()}

    def wish(self, words: str) -> Callable[[], str] | None:
        """What these words want, and what she says to that; None if they are about something else.
        Small letters, and «е» for «ё»."""
        nap = (named := _NAP.search(words)) and named[1]
        words = " ".join(_IDLE.sub("", _NAP.sub("тихий режим", words)).split())
        words = re.sub(r"\bдо завтрашнего (?=утра|дня)", "до ", words)
        if _ASKS.fullmatch(words):
            return self.standing
        for said in (words, _WHY[0].sub("", words)):  # «Я проснулась, можно беспокоить».
            if _OFF.fullmatch(said):
                return partial(self.end, True)
            if MAY.fullmatch(said) or self.until and _FREE.fullmatch(said):
                return self.end
        if each := _EACH.search(words):
            left = " ".join(f"{words[:each.start()]} {words[each.end():]}".split())
            if _OFF.fullmatch(left):
                return self.forget
            since = moments.behind("с", left)
            till = moments.behind("до", since[1] if since else left)
            days = moments.understood(f"{each[0]} в девять", datetime.now())[2]
            if till and _ON.fullmatch(till[1]):
                return partial(
                    self.always, _span(since and since[0], till[0], "ноч" in each[0]),
                    days if days.isdigit() else "0123456")
            return None
        now = datetime.fromtimestamp(self.now())
        if (day := _DAY.search(words)) and (work := self._on(words, day, now)):
            return work
        if (named := _TILL_DAY.search(words)) and _asks(_without(words, named), True) and (
                at := moments.understood(
                    f"в {moments.DAYS[int(moments.SPARED[named[1]][0])]}", now)[1]):
            return partial(self.begin, at.timestamp(), f"до {_of(at, now)}")
        if (named := _SO_LONG.search(words)) and _asks(_without(words, named), True) and (
                at := moments.understood(f"через {named[1]}", now)[1]) and at - now <= MOST:
            return partial(self.begin, at.timestamp(), named[1])
        longer = _LONGER.sub("", words)
        more, words = longer != words or re.search(r"\bеще ?", words), longer
        since = moments.behind("с", words)
        if since and (till := moments.behind("до", since[1])) and _asks(till[1]):
            begins = moments.understood(f"в {since[0]}", now)[1]
            ends = begins and moments.understood(f"в {till[0]}", begins)[1]
            if not (begins and ends):
                return None
            said = f"с {moments.of(begins)} до {moments.of(ends)}"
            return partial(self.begin, ends.timestamp(), said, begins.timestamp())
        left = _LONG.sub("", words).strip()
        if left != words and _asks(left, True):
            return partial(self.begin, 0, "")
        if found := moments.until(words, now):
            end = 60.0 * round((now.timestamp() + found[0]) / 60)  # That was in whole seconds.
            said = f"до {moments.of(datetime.fromtimestamp(end))}"
        elif found := moments.duration(words.replace("еще ", "") if more else words):
            end = (self.until if more and self.until else now.timestamp()) + found[0]
            said = f"{'ещё ' * bool(more and self.until)}{moments.length(found[0])}"
        if found and found[0] >= 60 and (_asks(found[1], True) or (
                _CALL.fullmatch(found[1]) and "через" not in words)):
            return partial(self.begin, end, said)
        if not _asks(words):
            return None
        return partial(self.begin, now.timestamp() + NAP, moments.length(NAP)) if nap else (
            partial(self.begin, 0, ""))

    def _on(self, words: str, day: re.Match[str], now: datetime) -> Callable[[], str] | None:
        """«Завтра с десяти до двенадцати», «в субботу до одиннадцати», but «до семи утра завтра»
        from now on."""
        left = _without(words, day)
        since = moments.behind("с", left)
        till = moments.behind("до", since[1] if since else left)
        if not _asks(till[1] if till else left, True) or since and not till:
            return None
        at = moments.understood(f"{day[1]} в {till[0] if till else 'девять'}", now)[1]
        if at is None or not till and day[0].startswith("до "):
            return None
        if till and not since and words.index("до ") < day.start():
            return partial(self.begin, at.timestamp(), f"до {_of(at, now)}")
        begins = at.replace(hour=0, minute=0, second=0, microsecond=0)
        ends = at if till else begins + timedelta(days=1)
        if since and till:
            begins = moments.understood(f"{day[1]} в {since[0]}", now)[1] or begins
            ends = moments.understood(f"в {till[0]}", begins)[1] or at
        said = (f"{day[1]}" + f" с {moments.of(begins)}" * bool(since)
                + f" до {moments.of(ends)}" * bool(till))
        return partial(self.begin, ends.timestamp(), said, begins.timestamp())

    def begin(self, end: float, said: str, begins: float = 0) -> str:
        """Until then, or if that is 0 until it is ended, at the latest next morning. What is
        planned for another time stays as it is, and so does what holds now."""
        if not end:
            now = datetime.fromtimestamp(self.now())
            at = now.replace(hour=MORNING, minute=0, second=0, microsecond=0)
            at += timedelta(days=at <= now)
            said, end = f"до {moments.of(at)}", at.timestamp()
            kept = self.change({TIMED}, {OPEN: end})
        elif begins > self.now():
            plans = self._plans
            kept = self.change({key for key, till in self.due.items() if key.startswith(PLAN) and (
                key not in plans or plans[key] < end and till > begins)},  # Another time for it.
                {f"{PLAN}{begins:.0f}": end})
        else:
            kept = self.change({OPEN}, {TIMED: end})
        return f"Хорошо, не беспокою {said}." if kept else "Не получилось это сохранить."

    def always(self, span: str, days: str) -> str:
        self.change({*self.daily}, {f"1m{span}/{days}": 0})
        return f"Хорошо, не беспокою {self.hours}."

    @property
    def hours(self) -> str:
        """Those of every day, or of some days of the week."""
        said = []
        for key in self.daily:
            _, begin, lasts, days = moments._hours(key)
            since, till = (moments.of(datetime.min + timedelta(minutes=each))
                           for each in (begin, begin + lasts))
            by = "каждый день" if len(days) == 7 else moments._by(days)
            said.append(f"{by} с {since} до {till}")
        return ", ".join(said)

    def end(self, planned: bool = False) -> str:
        """What has waited is told a moment later. What is `planned` ends only if nothing else
        holds now, and if that is what somebody wants."""
        was, today = self.until, self._today(self.now())
        plans = {key for key, at in self._plans.items() if at <= self.now() or planned and not was}
        self.change({TIMED, OPEN, *plans}, {SKIPS: today} if today else None)
        return "Хорошо, снова на связи." if was or plans else self.standing()

    def forget(self) -> str:
        had = self.daily
        self.change({*had, SKIPS})
        return "Хорошо, расписание удалено." if had else "Такого расписания нет."

    def standing(self) -> str:
        now = datetime.fromtimestamp(self.now())
        if end := self.until:
            return f"{_NAMED} включён до {_of(datetime.fromtimestamp(end), now)}."
        if plans := sorted((begins, self.due[key]) for key, begins in self._plans.items()):
            at = datetime.fromtimestamp(plans[0][0])
            day = moments.spoken(at, "", now).rpartition(" в ")[0]
            return (f"{_NAMED} пока выключен, он будет {f'{day} ' * (day != 'сегодня')}с "
                    f"{moments.of(at)} до "
                    f"{moments.of(datetime.fromtimestamp(plans[0][1]))}.")
        return f"{_NAMED} сейчас выключен" + f", он бывает {self.hours}" * bool(self.daily) + "."

    @property
    def _plans(self) -> dict[str, float]:
        """When each of those begins that is not over."""
        return {key: float(key.removeprefix(PLAN)) for key, end in self.due.items()
                if key.startswith(PLAN) and end > self.now()}

    @property
    def waits(self) -> bool:
        """Whether something is to be told to whoever says something there first."""
        return OPEN in self.due and bool(self.mail) and not self.until

    def hand_out(self) -> None:
        """What has waited is kept until it has been heard to its end."""
        mail, now = self.mail, datetime.fromtimestamp(self.now())
        said = [] if all(key.startswith(MISSED) for key in mail) else [
            "Пока вас не беспокоили, пришл" + ("и сообщения." if mail[1:] else "о сообщение.")]
        for key in mail:
            _, at, text = key.split(" ", 2)
            said.append(text + letters._when(datetime.fromisoformat(at), now))
        cut = self.due.get(OPEN) == CUT
        heard = self.tell(" ".join(said))
        if heard or heard is None and cut:
            self.change({*mail} | self._over(TIMED, OPEN))
            news = {key for key in mail if key.startswith(NEWS)}
            for each in self.home():
                each.forget_news(news)
            for key in sorted(news):
                _, at, text = key.split(" ", 2)
                self.told(text, datetime.fromisoformat(at))
        elif heard is None:  # Whoever has cut it off is there, and will hear it behind an answer.
            if not self.until:
                self.change(self._over(TIMED), {OPEN: CUT})
        else:
            self.closing.wait(RETRY_S)

    def run(self) -> None:
        """The clock, in a thread of its own."""
        while not self.closing.wait(1):
            if not self.mail or self.until or OPEN in self.due or self.busy():
                continue
            if TIMED in self.due and self.night():  # Nobody is to be woken by it.
                self.change(self._over(TIMED), {OPEN: 0})
            else:
                try:
                    self.hand_out()
                except Exception as error:  # She has no voice there just now.
                    self.log("messages not told", error=type(error).__name__)
                    self.closing.wait(RETRY_S)


def _asks(words: str, timed: bool = False) -> bool:
    """Whether that is all they say, but for the reason."""
    return any(_ON.fullmatch(said) or timed and _ON_TIMED.fullmatch(said)
               for said in (words, *(why.sub("", words) for why in _WHY)))


def _without(words: str, found: re.Match[str]) -> str:
    return " ".join(f"{words[:found.start()]} {words[found.end():]}".split())


def _of(at: datetime, now: datetime) -> str:
    """«Девяти утра», «девяти утра пятницы» if that is not within a day."""
    return moments.of(at) + f" {[*moments.SPARED][at.weekday()]}" * (at - now > timedelta(days=1))


def _span(since: str | None, till: str, night: bool) -> str:
    """«С одиннадцати до восьми» is by day, but not every night. «До десяти» is since midnight."""
    if since is None:
        hour, minute = moments.clock(till.split()) or (0, 0)
        return f"@0-{60 * hour + minute}"
    if not night:
        return moments._span(since, till)
    begin, end = (60 * hour + minute for hour, minute in (
        moments.clock(each.split()) or (0, 0) for each in (since, till)))
    return f"@{begin + 720 * (360 <= begin < 720)}-{end}"
