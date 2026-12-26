"""Who speaks: the owners whom «Вега» has met (docs/SMART_HOME.md).

«Давай познакомимся»: she asks for the name and has a few phrases repeated. A row of numbers is
kept of each voice in one private file for the whole home, never a recording. It tells apart the
people of a home, but it is no lock: a similar voice, or a recording of one, passes for theirs.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import os
import re
import threading
from array import array
from collections.abc import Callable
from pathlib import Path

from alice_mcp import alarms
from alice_mcp import wake_listen as wl

# Measured with CAM++ on 48 Russian speakers in simulated rooms, four phrases learnt, a home of
# three: one of them is known by 2 s of speech in 89 % and taken for another in less than 0.1 %;
# a stranger passes for one of them in 5 %.
LIKE, LEAD = 0.45, 0.05  # The voice is at least so like the owner's, and more so than others'.
SAME = 0.3  # A phrase is so like those before it in 98 %, one of somebody else in 20 %.
ONE = 0.65  # So alike are two learnings of one voice in 95 %, two people in less than 0.5 %.
# What is said to her every day. Without the stations' own quick words, like «громче».
PHRASES = ("Какая завтра погода и нужен ли мне зонт?",
           "Добавь в список покупок молоко, хлеб и яблоки.",
           "Расскажи последние новости о науке и технологиях.",
           "Поставь будильник на половину восьмого утра.")
MISSES = 3  # Of one question.
# Her own name is in none of her texts: a station could hear it and wake.
INVITE = "Чтобы познакомиться, скажите: давай познакомимся."
LONGER = "Пока не узнаю. Скажите что-нибудь подлиннее."  # «Кто я?» is hardly a second.
Ask = Callable[[str], tuple[str, bytes] | None]  # Says something, or nothing, and brings the
# words and the sound of the reply. None if she was interrupted.
WISHES = {
    "meet": r"(?:(?:давай(?:те)?|я|мы|хочу|хотим|можем|пора|нам|с тобой|со мной|снова|заново) )*"
            r"(?:по)?знаком(?:имся|ься|ьтесь|иться)"
            r"(?: (?:со мной|с тобой|поближе|снова|заново|еще раз|пожалуйста))*"
            r"|запомни (?:мой голос|меня)"
            r"|(?:добавь|создай|запомни) нового (?:хозяина|владельца|пользователя)",
    "who": r"(?:(?:а|скажи|угадай|ты|знаешь) )*(?:кто я(?: так(?:ой|ая))?|как меня зовут"
           r"|(?:меня )?узна(?:ешь|ла)(?: меня)?|чей (?:это )?голос"
           r"|кто (?:это )?(?:с тобой )?(?:говорит|разговаривает))",
    "list": r"(?:скажи )?(?:кого ты (?:знаешь|узнаешь|помнишь)|с кем ты знакома"
            r"|кто (?:твои хозяева|твой хозяин|твоя хозяйка))",
    "forget": r"(?:забудь|удали) (?:мой голос|меня)",
    "forget them": r"забудь (?:голос )?(?P<name>\w+(?: \w+)?)"}
STOP = re.compile(r"\b(?:хватит|стоп|отмен[аи]|прекрати|передумала?|не (?:надо|хочу|буду))\b")
NO = re.compile(r"\b(?:нет|не так|не то|неверно|неправильно|ослышалась)\b")
_BEFORE = re.compile(r"^(?:(?:вега|vega|да|ну|а|и|я|это|привет|здравствуй|меня|мо[её]|имя|зовут"
                     r"|зови|зовите|называй|называйте|просто|можно|лучше|твой|хозяин|хозяйка) )+")
_AFTER = re.compile(r"(?: (?:меня|зовут|зови|зовите|называй|мо[её]|имя|очень|приятно|рада?"
                    r"|познакомиться))+ $")


def named(said: str) -> str:
    """The name in «меня зовут Саша», «я Саша», «Саша». Empty: it is not a name."""
    phrase = " ".join(re.findall(r"\w+", said.casefold())) + " "  # Her voice needs the «ё».
    words = _AFTER.sub(" ", _BEFORE.sub("", phrase)).split()
    whole = 0 < len(words) <= 2 and all(word.isalpha() and len(word) > 1 for word in words)
    return " ".join(words).title() if whole else ""


def spoken_part(pcm: bytes) -> array[int]:
    """From the first loud moment to the last: silence would change the numbers of a voice."""
    samples = array("h", pcm[:len(pcm) & ~1])
    step = wl.RATE // 50
    loud = [max(map(abs, samples[at:at + step])) for at in range(0, len(samples), step)]
    over = [at for at, peak in enumerate(loud) if peak * 8 > max(loud)]
    return samples[max(0, over[0] - 5) * step:(over[-1] + 6) * step] if over else samples


def model(path: Path) -> tuple[Callable[[bytes], list[float]], str]:
    """The numbers of a voice in 16 kHz sound, by a speaker model for sherpa-onnx; and which."""
    library = importlib.import_module("sherpa_onnx")
    extractor = library.SpeakerEmbeddingExtractor(
        library.SpeakerEmbeddingExtractorConfig(model=str(path), num_threads=1))
    lock = threading.Lock()

    def numbers(pcm: bytes) -> list[float]:
        with lock:
            stream = extractor.create_stream()
            stream.accept_waveform(wl.RATE, [sample / 32768 for sample in spoken_part(pcm)])
            stream.input_finished()
            return (list(extractor.compute(stream)) if extractor.is_ready(stream)
                    else [0.0] * extractor.dim)  # Too short: like nobody's.

    return numbers, hashlib.sha256(path.read_bytes()).hexdigest()


def _mean(voices: list[list[float]]) -> list[float]:
    """One voice out of several phrases, each of the same weight; its length is 1."""
    total = [math.fsum(column) for column in zip(*map(_unit, voices), strict=True)]
    return _unit(total)


def _unit(voice: list[float]) -> list[float]:
    length = math.hypot(*voice) or 1.0
    return [round(number / length, 5) for number in voice]


def _like(one: list[float], other: list[float]) -> float:
    return sum(a * b for a, b in zip(_unit(one), other, strict=True))


class Owners:
    """The voices of one home. `numbers` measures a voice, `kind` names the model that does."""

    def __init__(self, path: Path, numbers: Callable[[bytes], list[float]], kind: str,
                 log: Callable[..., None]) -> None:
        self.path, self.numbers, self.kind, self.log = path, numbers, kind, log
        self.lock = threading.Lock()
        self.voices: dict[str, list[float]] = {}  # Replaced, never changed.
        try:
            saved = json.loads(path.read_text())
            if saved["model"] == kind:
                self.voices = dict(saved["voices"])
            else:
                log("owners of another model", count=len(saved["voices"]))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError):
            log("unreadable", file=path.name)

    def change(self, drop: set[str], add: dict[str, list[float]] | None = None) -> bool:
        """Whether it is on disk; if not, nothing has changed."""
        with self.lock:
            voices = {name: voice for name, voice in self.voices.items() if name not in drop}
            voices |= add or {}
            if not alarms.saved(self.path, {"model": self.kind, "voices": voices}):
                self.log("not saved", file=self.path.name)
                return False
            self.voices = voices
            return True

    def wish(self, said: str) -> tuple[str, str] | None:
        """What a phrase wants from this, and whom it names. None: it is about something else."""
        phrase = re.sub(r"^(?:вега|vega) ", "", " ".join(alarms._words(said)))
        for wish, pattern in WISHES.items():
            if (match := re.fullmatch(pattern, phrase)) is None:
                continue
            if not (name := match.groupdict().get("name")):
                return wish, ""
            fits = [known for known in self.voices if _called(name, known)]
            return (wish, fits[0]) if len(fits) == 1 else None
        return None

    def who(self, pcm: bytes) -> str:
        """The owner who says this; empty if it is nobody's voice for sure."""
        mine = self.numbers(pcm)
        ranked = sorted(((_like(mine, voice), name) for name, voice in self.voices.items()),
                        reverse=True)
        first, name = ranked[0] if ranked else (0.0, "")
        lead = first - ranked[1][0] if len(ranked) > 1 else 1.0
        known = first >= LIKE and lead >= LEAD
        self.log("voice", known=known, like=round(first, 2), lead=round(lead, 2))
        return name if known else ""

    def answer(self, wish: str, name: str, pcm: bytes, ask: Ask) -> str:
        """What she says to a wish, after a conversation if there is one."""
        if wish == "meet":
            return self.meet(ask)
        if not self.voices:
            return f"Я ещё ни с кем не знакома. {INVITE}"
        if wish == "list":
            return f"Я знаю: {', '.join(sorted(self.voices))}."
        if not name and not (name := self.who(pcm)):
            if (reply := ask(LONGER)) is None:
                return ""
            if not (name := self.who(reply[1])):
                return "Не узнаю ваш голос. " + (
                    INVITE if wish == "who" else "Скажите имя, например: забудь Сашу.")
        if wish == "who":
            return f"Узнаю вас по голосу: вы {name}."
        return (f"Хорошо, больше не знаю этот голос: {name}." if self.change({name})
                else "Не получилось сохранить, голос не забыт.")

    def meet(self, ask: Ask) -> str:
        """The whole acquaintance, and what she says at its end."""
        name, missed = "", 0
        voices: list[list[float]] = []
        say = "Давайте познакомимся. Как вас зовут?"
        while len(voices) < len(PHRASES):
            if missed > MISSES:
                self.log("not met")
                return "Пока не получается. Давайте попробуем в другой раз."
            if (reply := ask(say)) is None:
                return ""
            said, pcm = " ".join(re.findall(r"\w+", reply[0].casefold())), reply[1]
            phrase = PHRASES[len(voices)]
            heard, wanted = set(alarms._words(said)), set(alarms._words(phrase))
            if STOP.search(said):
                return "Хорошо, познакомимся в другой раз."
            if name and NO.search(said):
                name, voices = "", []
                said = NO.sub("", said)
                say = "Простите. Как вас зовут?"
            if not name:
                if name := named(said):
                    missed = 0
                    say = (f"Приятно познакомиться, {name}! Если имя другое" if name not in
                           self.voices else f"{name} у меня уже есть, выучу этот голос заново. "
                           "Если вы другой человек")
                    say += f", скажите: нет. Повторяйте за мной. {PHRASES[0]}"
                    continue
                missed += 1
                if heard and heard <= set(alarms._words(say)):
                    say = ""  # The end of her own question.
                elif not say.startswith("Простите"):
                    say = "Не расслышала. Как вас зовут?"
            elif len(heard & wanted) * 2 < len(wanted):
                missed += 1
                say = "" if heard and heard <= wanted else f"Не расслышала. Повторите: {phrase}"
            else:
                voice = self.numbers(pcm)
                if voices and _like(voice, _mean(voices)) < SAME:
                    missed += 1
                    say = f"Голос звучит иначе. Повторите ещё раз: {phrase}"
                    continue
                voices.append(voice)
                missed = 0
                if len(voices) < len(PHRASES):
                    say = PHRASES[len(voices)]
        voice = _mean(voices)
        before = {other for other, known in self.voices.items() if _like(voice, known) >= ONE}
        if not self.change(before, {name: voice}):
            return "Не получилось сохранить, я вас пока не запомнила."
        self.log("met", owners=len(self.voices))
        renamed = "".join(f" Раньше я знала этот голос под именем {other}, его больше нет."
                          for other in sorted(before - {name}))
        return f"Готово, {name}, я запомнила ваш голос.{renamed} Можете спросить меня, кто вы."


def _called(asked: str, known: str) -> bool:
    """«Сашу» is «Саша»: the endings may differ."""
    return all(any(len(os.path.commonprefix([word, own])) >= len(own) - 1 - (len(own) > 4)
                   for own in alarms._words(known)) for word in asked.split())
