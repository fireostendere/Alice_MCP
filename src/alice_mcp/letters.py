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
_LATER = (r"(?:потом|попозже|позже|(?:когда|как(?: только)?)\b[^,]*?\b"
          r"(?:прид[её]т|приедет|верн[её]тся|просн[её]тся|встанет|появится|заговорит|(?:услышишь"
          r"|увидишь)(?: е[её]| его)?)(?: домой| с работы| из школы)?)")
# With the names of the owners instead of WHOM, as in «Маше».
_LEAVE = (rf"\W*{_POLITE}(?:(?P<first>{_LATER}[^,]*?)\W+(?:то )?)?"
          rf"(?:передай|скажи|сообщи|оставь|запиши)(?:те)?\b\W*{_POLITE}(?:сообщение\W+)?"
          r"(?:для (?P<whose>\w+)|(?P<whom>WHOM)|(?P<them>ей|ему))\b\W*(?:сообщение\b\W*)?"
          rf"(?:(?P<later>{_LATER})\b\W*)?(?:(?P<that>что|чтобы)\b\W*)?(?P<words>.*?)\W*")
_GREET = (rf"\W*{_POLITE}(?:передай|скажи)(?:те)?\b\W*{_POLITE}(?P<words>[^,]+?)\W+"
          r"(?P<whom>WHOM)\W*")
_READ = re.compile(
    rf"{_POLITE}(?:(?:скажи|посмотри|проверь) )?(?:"
    r"(?:нет|есть|какие|что за|прочитай|прочти|расскажи|повтори)(?: ли)?"
    r"(?: (?:для меня|мне|мои|у меня|новые))* сообщени[яей]+(?: для меня| мне)?"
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
    whom: str = ""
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
            whom = self.people.addressed([found["whom"]])[0] or self.people.called(
                found["whom"]) if found["whom"] else ""
            return Wish("drop", whom) if whom or not found["whom"] else None
        names = {" ".join(alarms._words(owners.to(name))): name for name in self.people.voices}
        whom = "|".join(name.replace("е", "[её]") for name in names)
        for pattern in (_LEAVE, _GREET):
            if found := re.fullmatch(pattern.replace("WHOM", whom), said, re.IGNORECASE):
                break
        else:
            return None
        parts = found.groupdict()
        if parts["whom"]:
            name = names[" ".join(alarms._words(parts["whom"]))]
        elif parts["whose"]:
            name = self.people.called(parts["whose"])
        else:  # «Когда придёт Маша, скажи ей …».
            name = next(filter(None, map(self.people.called, (parts["first"] or "").split())), "")
        words_ = "" if parts["words"].lower() == "сообщение" else parts["words"]
        so = "чтобы " if (parts.get("that") or "").lower() == "чтобы" and words_ else ""
        return Wish("leave", name, so + words_, bool(parts.get("first") or parts.get("later"))
                    ) if name else None

    def of(self, whom: str) -> list[str]:
        return [letter for letter in self.kept if letter.partition("\t")[0] == whom]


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
