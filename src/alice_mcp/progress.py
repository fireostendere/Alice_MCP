"""How others at home are getting on with something long, which they write into a file themselves:
«как там обучение», and a word from her when it is done (docs/SMART_HOME.md).

The file is only read. Nobody can be told anything this way.
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import NamedTuple

from alice_mcp import alarms, moments

LOOKS_S = 10  # How often somebody looks whether anything is done.
FRESH = timedelta(hours=1)  # What is older is told with its time.
MOST, LONGEST = 2**16, 400  # Bytes of the file, letters that she says of one thing.
FAULTS = (OSError, ValueError, LookupError, TypeError, AttributeError)

# Beside its name a question about one of them has only these words, and one of the second kind.
_IDLE = re.compile(
    r"\b(?:а|и|ну|же|вега|слушай|скажи|подскажи|расскажи|узнай|посмотри|проверь|доложи|напомни"
    r"|знаешь|ты|мне|нам|нас|у|с|со|о|об|про|по|на|в|за|ли|то|там|тут|еще|уже|сейчас|теперь"
    r"|сегодня|вообще|пожалуйста|интересно|наш\w*|все|это|этот|эти|эта"
    r"|до конца|до окончания|до завершения|будет|будут|когда|скоро|или нет|не|есть|работу)\b")
_ASKS = re.compile(
    r"(?:как(?:ов[аоы]?|ой|ая|ие|ое|ом)?|что|чем|сколько|дела|обстоят|статус\w?|состояни[еи]"
    r"|прогресс\w?|успехи|новости|новост\w+|нового|слышно|происходит|творится"
    r"|долго|идет|идти|идут|шел|продвигает\w+|продвигают\w+|движет\w+|движут\w+|поживае\w+|поживаю\w+"
    r"|дела[ею]т|занят\w*|занимае\w+|занимаю\w+|работае\w*|работаю\w*|трудят\w+|справляю\w+"
    r"|готов[аоы]?|(?:(?:за|о)?конч|заверш)(?!ить|ать)\w+|доделал\w*|осталось|продлится|ждать"
    r"|проходит|прошл[аои]|упал[аои]?|живы?|(?:в )?порядке|успешно|нормально"
    r"|этап\w?|стади[ия]|процент\w*|шаг\w?)")
_ALL = re.compile(r"(?:доложи |какая |какой )?(?:обстановк[ау]|статус)(?: дома| сейчас)?|доложи")


class Subject(NamedTuple):
    names: tuple[str, ...]  # By which one can ask, the first is its own.
    text: str
    done: bool
    at: datetime


class Progress:
    """What the file says now. `tell` says something at home."""

    def __init__(self, source: Path, path: Path, tell: Callable[[str], object],
                 log: Callable[..., None], closing: threading.Event,
                 now: Callable[[], datetime] = datetime.now) -> None:
        self.source, self.path, self.tell, self.log = source, path, tell, log
        self.closing, self.now = closing, now
        self.told: list[str] = []  # What is done and was told, so that nobody hears that twice.
        with contextlib.suppress(OSError, ValueError, TypeError):
            self.told = list(json.loads(path.read_text()))

    def look(self) -> list[Subject]:
        """All that somebody has written about, nothing if there is no such file."""
        with contextlib.suppress(*FAULTS), self.source.open("rb") as file:
            told = json.loads(file.read(MOST))
            at = datetime.fromisoformat(told["at"])
            at = at.astimezone().replace(tzinfo=None) if at.tzinfo else at
            return [Subject(
                tuple(" ".join(alarms._words(name))
                      for name in (one["name"], *one.get("also", []))),
                " ".join(one["text"].split())[:LONGEST], one.get("done") is True, at)
                for one in told["subjects"] if one["text"].strip()]
        return []

    def wish(self, words: str) -> Callable[[], str] | None:
        """What answers this phrase in small letters, None if it is about something else."""
        return partial(self.answer, words) if asked(words, self.look()) else None

    def answer(self, words: str) -> str:
        subjects, now = asked(words, self.look()), self.now()
        texts = " ".join(dict.fromkeys(one.text for one in subjects))
        if not subjects or now - (at := subjects[0].at) < FRESH:
            return texts
        days = (now.date() - at.date()).days
        when = f"{'вчера ' * days}в {moments.hours(at)}" if days < 2 else (
            f"{at.day} {moments.MONTHS[at.month - 1]}")
        return f"{when[0].upper()}{when[1:]} было так. {texts}"

    def run(self) -> None:
        """Tells what is done, in a thread of its own."""
        while not self.closing.wait(LOOKS_S):
            try:
                self.note(self.look())
            except Exception as error:
                self.log("fault", error=type(error).__name__)

    def note(self, subjects: list[Subject]) -> None:
        done = [one.text for one in subjects if one.done]
        if not subjects or done == self.told:
            return
        new = [text for text in done if text not in self.told]
        self.told = done
        alarms.saved(self.path, done)
        if new:
            self.log("progress", done=len(new))
            self.tell(" ".join(new))


def asked(words: str, subjects: list[Subject]) -> list[Subject]:
    """Which of them this asks about: no word of it may be about anything else."""
    if _ALL.fullmatch(words):
        return subjects
    found = []
    for one in subjects:
        for name in one.names:
            said, parts = words.split(), name.split()
            if all(any(part == word or moments.alike(part, word) for word in said)
                   for part in parts):
                rest = [word for word in _IDLE.sub(" ", " ".join(
                    word for word in said if not any(
                        part == word or moments.alike(part, word) for part in parts))).split()]
                if rest and all(map(_ASKS.fullmatch, rest)):
                    found.append(one)
                    break
    return found
