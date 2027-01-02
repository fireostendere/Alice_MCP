"""What people at home ask her to remember: «запомни, что ключи от гаража в синей коробке»
(docs/SMART_HOME.md).

The notes belong to the whole home and lie in one private file. No word of them is logged or leaves
this program. «Где ключи» is answered from here only if a note tells where that very thing is.
"""

from __future__ import annotations

import contextlib
import difflib
import json
import re
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

from alice_mcp import alarms, moments, sums
from alice_mcp.encyclopedia import stem
from alice_mcp.owners import Ask

MOST = 100
NONE = "Вы пока ничего не просили запомнить."
_POLITE = r"(?:(?:а|и|ну|вега|vega|пожалуйста)\b\W*)*"
_ADD = re.compile(
    rf"\W*{_POLITE}(?:запомни(?:те)?|запиши(?:те)?(?=\W+(?:\w+\W+)?что\b(?! нуж[ен]))"
    r"|(?P<note>(?:запиши|сделай|создай|добавь|оставь)(?:те)? (?:мне |себе )?заметку|заметка))\b"
    r"\W*(?:(?:пожалуйста|вега|vega|вот|себе|для меня)\b\W*)*"
    r"(?P<that>что\b)?\W*(?P<what>.*?)\W*", re.IGNORECASE)
_REPLY = re.compile(r"\W*(?:(?:запомни|что)\b\W*)*(.*?)\W*", re.IGNORECASE)
_ASKED = r"(?:(?:а|и|ну|вега|vega|пожалуйста|скажи|расскажи|напомни|мне|нам|ты|не|помнишь) )*"
_KEPT = r"(?:(?:я|мы|ты|тебя) )*(?:помнишь|запомнила|просил[аи]?(?: тебя)? запомнить)"
_WHERE = re.compile(rf"{_ASKED}(?:где|куда) (.+)")
_WHAT = re.compile(rf"{_ASKED}что {_KEPT}(?: (?:про|обо?|о|насчет) (.+))?")
# «Какой код от домофона», «напомни пароль от вайфая».
_WHICH = re.compile(rf"{_ASKED}(?:как(?:ой|ая|ое|ие) )?(?:(?:у|от) (?:нас|меня) )?"
                    r"(?P<what>(?:код|парол|пин|номер|телефон|адрес)\w* .+)")
_FORGET = re.compile(rf"{_POLITE}забудь (?:пожалуйста )?(?:про|обо?|о|что|где) (.+)")
_FORGET_ALL = re.compile(rf"{_POLITE}забудь (?:пожалуйста )?все что {_KEPT}")
# «Какие у меня заметки», «прочитай заметку про гараж», «удали заметку про ключи».
_NOTE = re.compile(
    rf"{_POLITE}(?:(?P<gone>удали|сотри|убери|забудь|выброси)(?:те)? (?:пожалуйста )?)?"
    r"(?:(?:прочитай|прочти|покажи|открой|какие|какая|есть|ли|у (?:меня|нас|тебя)|мои|мою|все) )*"
    r"заметк(?:и|у)"
    r"(?: (?:есть|у (?:меня|нас|тебя)))*(?: (?:про|обо?|насчет) (?P<it>.+))?")
_YES = re.compile(r"(?:(?:ну|это|все|пожалуйста) )*(?:да|ага|угу|конечно|точно|давай|можно|забудь)"
                  r"(?: (?:да|конечно|точно|все|это|забудь|пожалуйста))*")
_NO = re.compile(r"(?:(?:ну|нет|ничего|пока|уже|спасибо|не надо|отмена|стоп|хватит)(?: |$))+")
# «Запомни, что я сказал» tells nothing by itself.
_SAYING = re.compile(r"(?:(?:я|мы|ты|тебе|вам|сейчас|только что) )*(?:ска[зж]|говор|обещ)\w+")
_LIES = re.compile(
    r"леж[иа]т|сто[ия]т|вис[ия]т|наход[ия]тся|хран[ия]тся|спрятан[аоы]?"
    r"|(?:положи|постави|остави|убра|спрята|повеси|припаркова)(?:л[аи]?)")
_CODE = re.compile(r"код|пароль|пин|пинкод|номер|телефон|адрес")
_DAYS = {"позавчера": -2, "вчера": -1, "сегодня": 0, "завтра": 1, "послезавтра": 2}
_ASKS = re.compile(r"где|куда|как\w*|кто|что|когда|сколько|чей|чья|почему|зачем")
_AT = frozenset("в во на под за над у около возле рядом между внутри перед напротив".split())
_THERE = frozenset("дома наверху внизу слева справа рядом".split())
# After these words of a note comes what the thing belongs to, but «коробка с игрушками» is both.
_OF = _AT | _THERE | frozenset("от до для из по к о об про при через без".split())
_ADJECTIVE = re.compile(r"\w+(?:[оеыи]й|[оеыи]м|[ыи]х|[ую]ю|[ео]го)")
_OWN = re.compile(r"я|мы|ты|мне|меня|мной|нам|нас|нами|тебя|тебе|(?:мо|тво|сво)(?:[йяеи]|ю|их|ей"
                  r"|ем|ими?|ему|его)|наш(?:[аеиу]|их|ей|ем|ими?|ему|его)?")
# What says nothing about the thing that is asked for.
_IDLE = _OF | frozenset(
    "а и ну же ли вот с со то это этот эта эти эту этого тут там здесь сейчас теперь вообще все он"
    " она оно они его ее их него нее них нем ней ним есть был была было были да нет только день дни"
    " дня дней время раз".split())


class Kept:
    """What one home has in a private file, the last one at the end."""

    def __init__(self, path: Path, log: Callable[..., None]) -> None:
        self.path, self.log = path, log
        self.lock = threading.Lock()
        self.kept: list[str] = []  # Replaced, never changed.
        try:
            self.kept = [str(note) for note in json.loads(path.read_text())]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            log("unreadable", file=path.name)
            with contextlib.suppress(OSError):  # The next note must not take its place.
                path.replace(path.with_suffix(".unreadable"))

    def change(self, drop: list[str], add: list[str]) -> bool:
        """Whether it is on disk; if not, nothing has changed."""
        with self.lock:
            kept = [note for note in self.kept if note not in drop] + add
            if not alarms.saved(self.path, kept):
                self.log("not saved", file=self.path.name)
                return False
            self.kept = kept
            return True


class Notes(Kept):
    """The notes of one home."""

    def wish(self, said: str) -> Callable[[Ask], str] | None:
        """What is to be done about a phrase, and said to that. None if it is about something
        else, or if no note answers it."""
        if new := _ADD.fullmatch(said):
            words = alarms._words(new["what"])
            plain = (not _SAYING.fullmatch(" ".join(words)) if new["that"] else
                     new["note"] or _states(words))
            return partial(self.add, new["what"]) if plain or not words else None
        phrase = " ".join(alarms._words(said))
        if _FORGET_ALL.fullmatch(phrase):
            return self.clear
        if named := _NOTE.fullmatch(phrase):
            notes = self.about(named["it"]) if named["it"] else list(reversed(self.kept))
            if not notes:
                return lambda _: "Такой заметки нет." if named["it"] and self.kept else NONE
            if not named["gone"]:
                return lambda _: _told(notes)
            return self.clear if not named["it"] and "заметки" in phrase else partial(
                self.forget, notes, bool(named["it"]) and len(notes) == 1 and {
                    *map(stem, _telling(named["it"]))} <= {*map(stem, alarms._words(notes[0]))})
        if (about := _FORGET.fullmatch(phrase)) and (found := self.about(about[1])):
            thing = {*map(stem, _telling(found[0])[:1])} | _placed(found[0])[0]
            sure = len(found) == 1 and stem(_telling(about[1])[0]) in thing
            return partial(self.forget, found, sure)
        if about := _WHAT.fullmatch(phrase):
            found = self.about(about[1]) if about[1] else list(reversed(self.kept))
            return (lambda _: _told(found)) if found or not about[1] else None
        if about := _WHERE.fullmatch(phrase):
            return (lambda _: _told(found)) if (found := self.where(about[1])) else None
        if about := _WHICH.fullmatch(phrase):
            return (lambda _: _told(found)) if (found := self.about(about["what"])) else None
        return None

    def asked(self, what: str) -> list[str]:
        """What is asked for, as the notes have it: the recognizer may write «дриэль» once."""
        known = {stem(word) for note in self.kept for word in alarms._words(note)}
        return [next(iter(difflib.get_close_matches(
            each, [other for other in known if other[:1] == each[:1]], 1, 0.75)), each)
                for each in map(stem, _telling(what))]

    def about(self, what: str) -> list[str]:
        """The notes that have all of these words, the last one first."""
        asked = set(self.asked(what))
        return [note for note in reversed(self.kept)
                if asked and asked <= set(map(stem, alarms._words(note)))]

    def where(self, what: str) -> list[str]:
        """Those that tell where this is. Of two about the same thing the older one is out of
        date."""
        places: dict[frozenset[str], str] = {}
        for note in self.about(what):
            thing, whole = _placed(note)
            if self.asked(what)[0] in thing:
                places.setdefault(whole, note)
        return list(places.values())

    def add(self, what: str, ask: Ask) -> str:
        if " " not in what:
            if (reply := ask("Что запомнить?")) is None:
                return ""
            what = str(_REPLY.sub(r"\1", reply[0], count=1))
            if " " not in what or _NO.fullmatch(" ".join(alarms._words(what))):
                return "Ничего не запомнила."
        if len(self.kept) >= MOST:
            return "Я помню уже слишком много. Скажите, что из этого забыть."
        what = _dated(what)
        return ("Запомнила." if self.change([what], [what])
                else "Не получилось сохранить, я этого не запомнила.")

    def forget(self, found: list[str], sure: bool, ask: Ask) -> str:
        """At once if there is no doubt, else what is confirmed or named."""
        if not sure:
            if (reply := ask(f"{_told(found)} Забыть {'всё ' * (len(found) > 1)}это?")) is None:
                return ""
            if _YES.fullmatch(" ".join(alarms._words(reply[0]))):
                return self.gone(found, "Забыла.")
            found = [note for note in self.about(reply[0]) if note in found]
        return self.gone(found, f"Забыла: {'; '.join(found)}.") if found else "Хорошо, всё помню."

    def clear(self, ask: Ask) -> str:
        if not self.kept:
            return NONE
        if (reply := ask("Точно забыть всё, что вы просили запомнить?")) is None:
            return ""
        if not _YES.fullmatch(" ".join(alarms._words(reply[0]))):
            return "Хорошо, всё помню."
        return self.gone(self.kept, "Всё забыла.")

    def gone(self, notes: list[str], told: str) -> str:
        return told if self.change(notes, []) else "Не получилось сохранить, я это ещё помню."


def _dated(note: str) -> str:
    """With the date instead of «завтра», which will be another day soon."""
    def date(day: re.Match[str]) -> str:
        at = datetime.now() + timedelta(days=_DAYS[day[1].lower()], hours=-4)  # As in moments.py.
        return f"{moments._NTH[at.day - 1]} {moments.MONTHS[at.month - 1]}"

    return re.sub(rf"\b(?:на )?({'|'.join(_DAYS)})\b", date, note, flags=re.IGNORECASE)


def _states(words: list[str]) -> bool:
    """Whether these are plainly a note without «что», too: «запомни, ключи лежат в ящике»,
    «запомни код от двери сорок пять»; but not «запомни этот день», «запомни, где стоит машина»."""
    if not (thing := _telling(" ".join(words))) or _ASKS.fullmatch(words[0]):
        return False
    return any(map(_LIES.fullmatch, words)) or _CODE.fullmatch(thing[0]) is not None and any(
        word in sums.NUMBERS or word.isdecimal() for word in words)


def _telling(what: str) -> list[str]:
    """The words that name a thing."""
    return [word for word in alarms._words(what) if word not in _IDLE and not any(
        idle.fullmatch(word) for idle in (_LIES, _OWN, _ASKS))]


def _placed(note: str) -> tuple[set[str], frozenset[str]]:
    """What a note tells the place of, and all that it calls that. Nothing if it tells no place:
    «стоматолог в среду в три»."""
    words = moments.understood(" ".join(alarms._words(note)), datetime.now())[0].split()
    at = next((i for i, word in enumerate(words) if word in _AT | _THERE), None)
    if at == 0:  # «В синей коробке (лежат) ключи»; but «у мамы машина» tells no place.
        lies = next((i for i, word in enumerate(words) if _LIES.fullmatch(word)), 0)
        end = lies or next(
            (i for i, word in enumerate(words[1:], 1) if not _ADJECTIVE.fullmatch(word)), 0)
        tells, words = lies or words[0] != "у", words[end + 1:]
        at = next((i for i, word in enumerate(words) if word in _AT | _THERE),
                  len(words) if tells else None)
    if at is None:
        return set(), frozenset()
    of = next((i for i, word in enumerate(words) if word in _OF), at)
    return ({stem(word) for word in _telling(" ".join(words[:min(of, at)]))},
            frozenset(stem(word) for word in _telling(" ".join(words[:at]))))


def _told(notes: list[str]) -> str:
    """As they were said; but «я положил паспорт в сейф» is not what she has done."""
    if not notes:
        return NONE
    told = " ".join(f"{note[0].upper()}{note[1:]}." for note in notes)
    if any(any(map(_OWN.fullmatch, words)) or re.fullmatch(r"\w+л[аи]?", words[0])
           for words in map(alarms._words, notes)):
        return f"Вы просили запомнить: {notes[0][0]}{told[1:]}"
    return told
