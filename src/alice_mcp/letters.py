"""What is left for an owner whom «Вега» knows by voice: «передай Маше, что я буду в семь»
(docs/SMART_HOME.md).

It is said in the other rooms at once. If nobody answers there, she says it as soon as Маша has
talked to any station. Until then it lies in one private file, and no word of it is logged.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

from alice_mcp import alarms, moments, notes, owners

NONE = "Сообщений нет."
_POLITE = r"(?:(?:а|и|ну|вега|vega|пожалуйста)\b\W*)*"
_LATER = "потом|попозже|позже"
_COMES, _SHE_COMES = (
    rf"(?:когда|как(?: только)?)\b{who}[^,]*?\b"
    r"(?:прид[её]т|приедет|верн[её]тся|просн[её]тся|встанет|появится|заговорит|(?:услышишь"
    r"|увидишь)(?: е[её]| его)?)(?: домой| с работы| из школы)?" for who in ("", r"\W+она?\b"))
# Of whom such a clause is about these say nothing.
_COMING = {*"""потом попозже позже когда как только придет приедет вернется проснется встанет
    появится заговорит услышишь увидишь ее его она он домой с работы из школы""".split()}
# With the names of the owners instead of WHOM, as in «Маше» or «Маше и Ивану».
_LEAVE = (rf"\W*{_POLITE}(?:(?P<first>(?:{_LATER}|{_COMES})[^,]*?)\W+(?:то )?)?"
          rf"(?:передай|скажи|сообщи|оставь|запиши)(?:те)?\b\W*{_POLITE}(?:сообщение\W+)?"
          r"(?:для (?P<whose>\w+)|(?P<whom>WHOM)|(?P<them>ей|ему))\b\W*(?:сообщение\b\W*)?"
          rf"(?:(?P<later>{_LATER}|{_SHE_COMES}"
          rf"|{_COMES}(?=\s*(?:,|$|(?:что|чтобы|пусть)\b)))\b\W*)?"
          r"(?:(?P<that>что|чтобы)\b\W*)?(?P<words>.*?)\W*")
_GREET = (rf"\W*{_POLITE}(?:передай|скажи)(?:те)?\b\W*{_POLITE}(?P<words>[^,]+?)\W+"
          r"(?P<whom>WHOM)\W*")
_READ = re.compile(
    rf"{_POLITE}(?:(?:скажи|посмотри|проверь) )?(?:"
    r"(?:нет|есть|какие|что за|прочитай|прочти|расскажи|повтори)(?: ли)?"
    r"(?: (?:для меня|мне|мои|у меня|новые))* сообщени[яей]+(?: для меня| мне)?"
    r"|(?:новые )?сообщения(?: для меня| мне)?(?: есть| были| пришли)(?: для меня)?"
    r"|(?:что|кто)(?: нибудь)? (?:мне|для меня) (?:(?:что )?просил[аи]? передать"
    r"|(?:что нибудь )?(?:переда|остав)\w+)"
    r"|мне (?:кто|что|никто|ничего)(?: нибудь)?(?: что нибудь| ничего)?(?: не)?"
    r" (?:переда|остав)\w+)")
_DROP = re.compile(
    rf"{_POLITE}(?:(?:отмени|удали|сотри|убери)(?: (?:последнее|мо[её]|это))* сообщение(?: для)?"
    r"|не (?:надо )?передава(?:й|ть))(?: (?P<whom>\w+))?(?: (?:ничего|это|сообщение))?")
# What people say who have heard it, but not if they are not meant.
HEARD = re.compile(r"(?!.*\b(?:нет|не|ушл[аи]|уш[её]л|спит|спят)\b).*\b(?:спасибо|хорошо|ладно"
                   r"|понял[аи]?|ясно|слышу|сейчас|ок|окей|ага|угу|да|ид[уе]м?|бегу|приду"
                   r"|прид[её]м|буду|скоро)\b.*", re.IGNORECASE)


class Wish(NamedTuple):
    do: str  # leave, read or drop
    whom: str = ""  # Or «Маша и Иван».
    words: str = ""
    later: bool = False  # Not at once: whom it is for is not at home.


class Letters(notes.Kept):
    """What is left in one home: for whom, by whom (empty if nobody knows), when, and the words."""

    def __init__(self, path: Path, people: owners.Owners, log: Callable[..., None]) -> None:
        super().__init__(path, log)
        self.people = people

    def wish(self, said: str) -> Wish | None:
        """None if a phrase is about something else. Only an owner gets messages."""
        if not self.people.voices:
            return None
        phrase = " ".join(alarms._words(said))
        if _READ.fullmatch(phrase):
            return Wish("read")
        if found := _DROP.fullmatch(phrase):
            who = self.people.addressed([found["whom"]])[0] or self.people.called(
                found["whom"]) if found["whom"] else ""
            return Wish("drop", who) if who or not found["whom"] else None
        names = {" ".join(alarms._words(owners.to(name))): name for name in self.people.voices}
        one = rf"(?:{'|'.join(name.replace('е', '[её]') for name in names)})\b"
        all_ = rf"{one}(?:(?:\W+{one})*\W+и\W+{one})?"
        for pattern in (_LEAVE, _GREET):
            if found := re.fullmatch(pattern.replace("WHOM", all_), said, re.IGNORECASE):
                break
        else:
            return None
        parts = {part: words or "" for part, words in found.groupdict().items()}
        comes = parts.get("first") or parts.get("later", "")
        if parts["whom"]:
            whom = [names[" ".join(alarms._words(each))]
                    for each in re.findall(one, parts["whom"], re.IGNORECASE)]
        else:  # «Когда придёт Маша, скажи ей …».
            whom = [*filter(None, map(self.people.called, (parts["whose"] or comes).split()))][:1]
        if not whom:
            return None
        words_ = "" if parts["words"].lower() == "сообщение" else parts["words"]
        so = "чтобы " if parts.get("that", "").lower() == "чтобы" and words_ else ""
        later = bool(comes) and all(word in _COMING or self.people.called(word) in whom
                                    for word in alarms._words(comes))
        # «Когда придёт курьер»: that is for her to know.
        return Wish("leave", " и ".join(whom), (so + words_ + f" {comes}" * (
            bool(comes) and not later)).strip(), later)

    def of(self, whom: str) -> list[str]:
        return [letter for letter in self.kept if letter.partition("\t")[0] == whom]

    @property
    def last(self) -> list[str]:
        """What was left last, for one or for several."""
        return [letter for letter in self.kept
                if letter.partition("\t")[2] == self.kept[-1].partition("\t")[2]]


def to(whom: str) -> str:
    return " и ".join(map(owners.to, whom.split(" и ")))


def letter(whom: str, sender: str, at: datetime, words: str) -> str:
    return "\t".join([whom, sender, at.isoformat(timespec="seconds"), words])


def told(letters: list[str], now: datetime) -> str:
    """What was left for one of them, as she says it."""
    said, whom = [], ""
    for each in letters:
        whom, sender, at, words = each.split("\t", 3)
        if words.startswith("чтобы "):
            text = f"{f'{sender} просит' if sender else 'вас просят'}, {words}."
        else:
            text = f"{f'{sender} просит' if sender else 'вам просили'} передать: {words}."
        said.append(text + _when(datetime.fromisoformat(at), now))
    return " ".join([f"{whom}, {said[0]}", *(f"{text[0].upper()}{text[1:]}" for text in said[1:])])


def _when(at: datetime, now: datetime) -> str:
    """Nothing if that was just now."""
    if now - at < timedelta(minutes=10):
        return ""
    days = (now.date() - at.date()).days
    day = ("" if not days else "вчера " if days == 1 else
           f"{moments._NTH[at.day - 1]} {moments.MONTHS[at.month - 1]} ")
    return f" Сказано {day}в {moments.hours(at)}."
