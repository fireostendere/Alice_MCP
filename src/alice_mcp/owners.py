"""Who speaks: the owners whom «Вега» has met (docs/SMART_HOME.md).

«Давай познакомимся»: she asks for the name and has a few phrases repeated. Rows of numbers are
kept of each voice in one private file for the whole home, never a recording. Whom she has met
she gets to know better with each phrase that is surely theirs; nobody else is learnt. It tells
apart the people of a home, but it is no lock: a similar voice, or a recording of one, passes
for theirs.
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

# The numbers of a phrase hold the sound of the station, too, which all voices there have in
# common: `COMMON` is taken off before voices are compared (docs/SMART_HOME.md: how measured).
COMMON = Path(__file__).with_name("data") / "voices.json"
LIKE, LEAD = 0.34, 0.08  # The voice is at least so like the owner's, and more so than others'.
SURE, SURELY, LONG_S = 0.45, 0.15, 1.4  # And so is a phrase, of so many seconds, learnt from.
MOST = 50  # Phrases of an owner that count, for each model of a station; older ones fade.
SAME = 0.15  # A phrase is so like those before it in 98 %, one of somebody else in 45 %.
ONE = 0.5  # So alike are two learnings of one voice in 80 %, two people in 1 %.
# What is said to her every day. Without the stations' own quick words, like «громче».
PHRASES = ("Какая завтра погода и нужен ли мне зонт?",
           "Добавь в список покупок молоко, хлеб и яблоки.",
           "Расскажи последние новости о науке и технологиях.")
MISSES = 3  # Of one question.
# Her own name is in none of her texts: a station could hear it and wake.
INVITE = "Чтобы познакомиться, скажите: давай познакомимся."
LONGER = "Пока не узнаю. Скажите что-нибудь подлиннее."  # «Кто я?» is hardly a second.
# How an answer begins that greets somebody, or thanks.
GREETING = re.compile(
    r"(?:Привет|Здравствуйте|Доброе утро|Добрый (?:день|вечер)|Доброй ночи|Спокойной ночи"
    r"|Сладких снов|Пока|До (?:встречи|свидания)|Хорошего (?:дня|вечера)|Пожалуйста|Не за что"
    r"|(?:И вас )?[сС] (?:Новым годом|наступающим|Рождеством|праздником)|С днём рождения)\b")
Ask = Callable[[str], tuple[str, bytes] | None]  # Says something, or nothing, and brings the
# words and the sound of the reply. None if she was interrupted.
WISHES = {
    "meet": r"(?:(?:давай(?:те)?|я|мы|хочу|хотим|можем|пора|нам|с тобой|со мной|снова|заново) )*"
            r"(?:по)?знаком(?:имся|ься|ьтесь|иться)"
            r"(?: (?:со мной|с тобой|поближе|снова|заново|еще раз|пожалуйста))*"
            r"(?: (?:меня зовут|я) (?P<name>\w+(?: \w+)?))?"
            r"|запомни (?:мой голос|меня)"
            r"|(?:добавь|создай|запомни) нового (?:хозяина|владельца|пользователя)",
    "name": r"меня зовут (?P<name>\w+(?: \w+)?)",
    "who": r"(?:(?:а|скажи|угадай|ты|знаешь) )*(?:кто я(?: так(?:ой|ая))?|как меня зовут"
           r"|(?:меня )?узна(?:ешь|ла|й)(?: меня)?(?: по голосу)?|узна(?:ешь|й) мой голос"
           r"|чей (?:это )?голос"
           r"|кто (?:это )?(?:с тобой )?(?:говорит|разговаривает))",
    "list": r"(?:скажи )?(?:кого ты (?:знаешь|узнаешь|помнишь)|с кем ты знакома"
            r"|кто (?:твои хозяева|твой хозяин|твоя хозяйка))",
    "forget": r"(?:забудь|удали|сотри) (?:мой голос|меня)|(?:больше )?не узнавай меня(?: больше)?",
    "forget all": r"(?:забудь|удали|сотри) (?:всех(?: (?:домашних|хозяев|кого (?:ты )?знаешь))?"
                  r"|все голоса)",
    "forget them": r"(?:забудь|удали|сотри) (?:голос )?(?P<name>\w+(?: \w+)?)"}
STOP = re.compile(r"\b(?:хватит|стоп|отмен[аи]|прекрати|передумала?|не (?:надо|хочу|буду))\b")
NO = re.compile(r"\b(?:нет|не так|не то|неверно|неправильно|ослышалась)\b")
_BEFORE = re.compile(r"^(?:(?:вега|vega|да|ну|а|и|я|это|привет|здравствуй|меня|мо[её]|имя|зовут"
                     r"|зови|зовите|называй|называйте|просто|можно|лучше|твой|хозяин|хозяйка) )+")
_AFTER = re.compile(r"(?: (?:меня|зовут|зови|зовите|называй|мо[её]|имя|очень|приятно|рада?"
                    r"|познакомиться|алло))+ $")  # That is what the recognizer makes of «Мария».


def named(said: str) -> str:
    """The name in «меня зовут Саша», «я Саша», «Саша». Empty: it is not a name."""
    phrase = " ".join(re.findall(r"\w+", said.casefold())) + " "  # Her voice needs the «ё».
    words = _AFTER.sub(" ", _BEFORE.sub("", phrase)).split()
    whole = 0 < len(words) <= 2 and all(word.isalpha() and len(word) > 1 for word in words)
    return " ".join(words).title() if whole else ""


_TO = {"павел": "павлу", "лев": "льву", "петр": "петру", "пётр": "петру", "любовь": "любови",
       "отец": "отцу", "мать": "матери", "дочь": "дочери", "адель": "адели", "николь": "николь"}
_ENDS = (("ия", "ии"), ("а", "е"), ("я", "е"), ("й", "ю"), ("ь", "ю"))


def to(name: str) -> str:
    """«Маше», «Ивану»: whom something is for."""
    words = []
    for word in name.split():
        end, other = next((ends for ends in _ENDS if word.endswith(ends[0])),
                          ("", "" if word[-1] in "оеёиыуэю" else "у"))
        words.append(_TO.get(word.lower(), word.removesuffix(end) + other))
    return " ".join(words).title()


_OF = {"павел": "павла", "лев": "льва", "петр": "петра", "пётр": "петра", "любовь": "любови",
       "отец": "отца", "мать": "матери", "дочь": "дочери", "адель": "адели", "николь": "николь"}


def of(name: str) -> str:
    """«От Маши», «от Ивана»: whom something comes from."""
    words = []
    for word in name.split():
        stem, last = word[:-1], word[-1].lower()
        ends = {"а": stem + ("и" if stem[-1:].lower() in {*"гкхжшщч"} else "ы"), "я": stem + "и",
                "й": stem + "я", "ь": stem + "я"}
        words.append(_OF.get(word.lower(), ends.get(
            last, word + "а" * (last in "бвгджзклмнпрстфхцчшщ"))))
    return " ".join(words).title()


def greeted(answer: str, who: Callable[[], str]) -> str:
    """«Привет, Саша!» instead of «Привет!», if that is who was greeted."""
    found = GREETING.match(answer)
    if found is None or answer[found.end():found.end() + 1] not in {"!", ".", ","}:
        return answer
    name = who()
    return f"{found[0]}, {name}{answer[found.end():]}" if name else answer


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


def common(kind: str, path: Path = COMMON) -> dict[str, list[float]]:
    """What the numbers of all voices have in common at each model of a station, and "" at any
    other, as this speaker model measures them."""
    known = json.loads(path.read_text())
    return dict(known["common"]) if known["model"] == kind else {}


# Of each model of a station: how many phrases were learnt there, and the sum of their numbers.
Voice = dict[str, list[float]]


class Owners:
    """The voices of one home. `numbers` measures a voice, `kind` names the model that does,
    `common` is what all voices have in common at each model of a station."""

    def __init__(self, path: Path, numbers: Callable[[bytes], list[float]], kind: str,
                 log: Callable[..., None], common: dict[str, list[float]] | None = None) -> None:
        self.path, self.numbers, self.kind, self.log = path, numbers, kind, log
        self.common = common or {}
        self.lock = threading.Lock()
        self.voices: dict[str, Voice] = {}  # Replaced, never changed.
        try:
            saved = json.loads(path.read_text())
            if saved["model"] == kind:
                self.voices = {name: voice if isinstance(voice, dict) else {"": [1, *voice]}
                               for name, voice in saved["voices"].items()}
            else:
                log("owners of another model", count=len(saved["voices"]))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            log("unreadable", file=path.name)

    def change(self, drop: set[str], add: dict[str, Voice] | None = None, *,
               more: tuple[str, str, list[float]] | None = None) -> bool:
        """Whether it is on disk; if not, nothing has changed. `more` is one more phrase of an
        owner, heard by such a station."""
        with self.lock:
            voices = {name: voice for name, voice in self.voices.items() if name not in drop}
            voices |= add or {}
            if more is not None:
                name, at, row = more
                if name not in voices:
                    return False  # Forgotten meanwhile.
                voices[name] = _learnt(voices[name], at, row)
            if not alarms.saved(self.path, {"model": self.kind, "voices": voices}):
                self.log("not saved", file=self.path.name)
                return False
            self.voices = voices
            return True

    def row(self, pcm: bytes) -> list[float]:
        """One phrase as a voice has it: it counts once, and not at all if it was too short."""
        heard = self.numbers(pcm)
        length = math.hypot(*heard)
        return [float(length > 0), *(number / (length or 1) for number in heard)]

    def like(self, one: Voice, other: Voice) -> float:
        """How alike two voices are in what is their own, from -1 to 1."""
        common = self.common
        mine, theirs = ([math.fsum(column) for column in zip(*(
            [number - count * same for number, same in zip(
                numbers, common.get(at) or common.get("") or [0.0] * len(numbers), strict=True)]
            for at, (count, *numbers) in voice.items()), strict=True)] for voice in (one, other))
        alike = (sum(a * b for a, b in zip(mine, theirs, strict=True))
                 / (math.hypot(*mine) * math.hypot(*theirs) or 1))
        # As another speaker model measures them, a quarter of that is what all have in common.
        return alike if common else (alike - 0.25) / 0.75

    def wish(self, said: str) -> tuple[str, str] | None:
        """What a phrase wants from this, and whom it names. None: it is about something else."""
        phrase = re.sub(r"^(?:вега|vega) ", "", " ".join(alarms._words(said)))
        for wish, pattern in WISHES.items():
            if (match := re.fullmatch(pattern, phrase)) is None:
                continue
            if not (name := match.groupdict().get("name")):
                return wish, ""
            if wish in {"meet", "name"}:  # With its «ё», which her voice needs.
                return wish, named(re.split(r"\b(?:зовут|я)\b", said.casefold())[-1])
            return (wish, known) if (known := self.called(name)) else None
        return None

    def called(self, asked: str) -> str:
        """The only owner whom this can name, in whatever case: «Сашу»."""
        fits = [name for name in self.voices if _called(asked, name)]
        return fits[0] if len(fits) == 1 else ""

    def addressed(self, words: list[str]) -> tuple[str, list[str]]:
        """The owner whom these words begin with, «маше завтра в семь», or «маше и ивану», and the
        rest of them."""
        for name in self.voices:
            whom = alarms._words(to(name))
            if words[:len(whom)] == whom:
                rest = words[len(whom):]
                other, left = self.addressed(rest[1:]) if rest[:1] == ["и"] else ("", rest)
                return (f"{name} и {other}", left) if other else (name, rest)
        return "", words

    def who(self, pcm: bytes, at: str = "") -> str:
        """The owner who says this at such a station; empty if it is nobody's voice for sure."""
        row = self.row(pcm)
        ranked = sorted(((self.like({at: row}, voice), name)
                         for name, voice in self.voices.items()), reverse=True)
        first, name = ranked[0] if ranked else (0.0, "")
        lead = first - ranked[1][0] if len(ranked) > 1 else 1.0
        known = first >= LIKE and lead >= LEAD
        learnt = (first >= SURE and lead >= SURELY and len(spoken_part(pcm)) >= LONG_S * wl.RATE
                  and self.change(set(), more=(name, at, row)))
        self.log("voice", known=known, like=round(first, 2), lead=round(lead, 2), learnt=learnt)
        return name if known else ""

    def answer(self, wish: str, name: str, pcm: bytes, ask: Ask, at: str = "") -> str:
        """What she says to a wish, after a conversation if there is one."""
        if wish == "name" and name in self.voices and self.who(pcm, at) == name:
            return f"Да, {name}, я вас узнаю."
        if wish in {"meet", "name"}:
            return self.meet(ask, name, pcm, at)
        if not self.voices:
            return f"Я ещё ни с кем не знакома. {INVITE}"
        if wish == "list":
            return f"Я знаю: {', '.join(sorted(self.voices))}."
        if wish == "forget all":
            them = set(self.voices)
            if (reply := ask(f"Точно забыть все голоса: {', '.join(sorted(them))}?")) is None:
                return ""
            if not re.match(r"(?:да|ага|угу|конечно|точно|забудь)\b", reply[0].casefold()):
                return "Хорошо, никого не забываю."
            return ("Хорошо, больше никого не знаю." if self.change(them)
                    else "Не получилось сохранить, голоса не забыты.")
        if not name and not (name := self.who(pcm, at)):
            if (reply := ask(LONGER)) is None:
                return ""
            if not (name := self.who(reply[1], at)):
                return "Не узнаю ваш голос. " + (
                    INVITE if wish == "who" else "Скажите имя, например: забудь Сашу.")
        if wish == "who":
            return f"Узнаю вас по голосу: вы {name}."
        return (f"Хорошо, больше не знаю этот голос: {name}." if self.change({name})
                else "Не получилось сохранить, голос не забыт.")

    def welcome(self, name: str) -> str:
        return (f"Приятно познакомиться, {name}! Если имя другое" if name not in self.voices else
                f"{name} у меня уже есть, выучу этот голос заново. Если вы другой человек"
                ) + f", скажите: нет. Повторяйте за мной. {PHRASES[0]}"

    def meet(self, ask: Ask, name: str = "", pcm: bytes = b"", at: str = "") -> str:
        """The whole acquaintance, and what she says at its end. `pcm` is what it began with."""
        missed = taught = 0
        voice: Voice = {}
        before = [pcm]  # That and the name are short, but she hears more of the voice in them.
        say = self.welcome(name) if name else "Давайте познакомимся. Как вас зовут?"
        while taught < len(PHRASES):
            if missed > MISSES:
                self.log("not met")
                return "Пока не получается. Давайте попробуем в другой раз."
            if (reply := ask(say)) is None:
                return ""
            said, pcm = " ".join(re.findall(r"\w+", reply[0].casefold())), reply[1]
            phrase = PHRASES[taught]
            heard, wanted = set(alarms._words(said)), set(alarms._words(phrase))
            if STOP.search(said):
                return "Хорошо, познакомимся в другой раз."
            if name and NO.search(said):
                name, voice, taught = "", {}, 0
                said = NO.sub("", said)
                say = "Простите. Как вас зовут?"
            if not name:
                if name := named(said):
                    before.append(pcm)
                    missed = 0
                    say = self.welcome(name)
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
                row = self.row(pcm)
                if not row[0] or taught and self.like(voice, {at: row}) < SAME:
                    missed += 1
                    say = f"Голос звучит иначе. Повторите ещё раз: {phrase}"
                    continue
                voice, missed, taught = _learnt(voice, at, row), 0, taught + 1
                if taught < len(PHRASES):
                    say = PHRASES[taught]
        for pcm in before:  # Somebody may have begun it for another person.
            if self.like(voice, {at: (row := self.row(pcm))}) >= LIKE:
                voice = _learnt(voice, at, row)
        same = {other for other, known in self.voices.items() if self.like(voice, known) >= ONE}
        if not self.change(same, {name: voice}):
            return "Не получилось сохранить, я вас пока не запомнила."
        self.log("met", owners=len(self.voices))
        renamed = "".join(f" Раньше я знала этот голос под именем {other}, его больше нет."
                          for other in sorted(same - {name}))
        return (f"Готово, {name}, я запомнила ваш голос.{renamed} Чем больше вы со мной говорите, "
                "тем лучше я вас узнаю. Можете спросить меня, кто вы.")


def _learnt(voice: Voice, at: str, row: list[float]) -> Voice:
    """A voice with one more phrase; the old ones fade."""
    count, *numbers = voice.get(at) or [0.0] * len(row)
    keep = min(1, (MOST - 1) / count) if count else 0
    return {**voice, at: [keep * count + row[0], *(
        round(keep * old + new, 4) for old, new in zip(numbers, row[1:], strict=True))]}


def _called(asked: str, known: str) -> bool:
    """«Сашу» is «Саша»: the endings may differ. «Машину» is not «Маша»."""
    return all(any(len(os.path.commonprefix([word, own])) >= max(2, len(own) - 1 - (len(own) > 4))
                   and len(word) < len(own) + 2
                   for own in alarms._words(known)) for word in alarms._words(asked))
