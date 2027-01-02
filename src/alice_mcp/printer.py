"""How far the 3D printer is: «сколько осталось печатать», and a word from her when it is ready
(docs/SMART_HOME.md).

It runs Klipper, and its server Moonraker is only asked: nothing here starts, stops or changes a
print. Mostly the printer is off, so that nothing answers at its address is no fault.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import queue
import re
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta
from fractions import Fraction
from functools import partial
from itertools import takewhile
from pathlib import Path
from typing import Any, NamedTuple

from alice_mcp import alarms, moments, sums

OBJECTS = ("webhooks", "print_stats", "virtual_sdcard", "display_status", "extruder", "heater_bed")
FIND_S, ASK_S, MORE_S = 0.5, 1.2, 0.6  # Mostly all of it takes a quarter of a second.
MOST = 2**20  # Bytes of an answer.
WORKS_S, RESTS_S = 15, 60  # How often it is asked while it prints, and else.
STANDS = timedelta(minutes=2)  # Whoever has paused it by hand goes on sooner, or knows.
LATELY = timedelta(hours=12)  # So long she tells when the last print ended.
EARLY = 0.03  # Before that its speed says nothing yet.
RUNS, ENDS = {"printing", "paused"}, {"complete", "error", "down"}
HANDS_OFF, READY = "Печатью я не управляю.", "Печать закончена."
FAULTS = (OSError, ValueError, LookupError, TypeError, AttributeError, http.client.HTTPException)
# Why it has stopped, which Klipper tells in English.
_WHY = [(re.compile(heard, re.IGNORECASE), said) for heard, said in (
    ("emergency|m112|webhooks request", "нажали аварийную остановку"),
    ("heat|temperature|adc|therm", "что-то не так с нагревом"),
    ("filament|runout", "закончился пластик"),
    ("communication|serial|unable to connect", "пропала связь с платой"))]
_SPOOLS = "filament_switch_sensor ", "filament_motion_sensor "
# Of the name of a file only its first words are said, without what a slicer adds.
_ADDED = re.compile(r".*\d.*|pla|petg|abs|asa|tpu|nylon|mm|plate", re.IGNORECASE)
_SOUNDS = re.compile(r".*[aeiouyаеёиоуыэюя].*|[вкс]", re.IGNORECASE)

# What may stand anywhere in a question and changes nothing in it.
_IDLE = re.compile(
    r"\b(?:а|и|ну|вот|вега|слушай|скажи|подскажи|покажи|расскажи|посмотри|погляди|глянь|проверь"
    r"|узнай|доложи|знаешь|пожалуйста|мне|нам|нас|интересно|там|здесь|тут|уже|еще|сейчас|теперь|ли"
    r"|то|же|все еще|наш\w*|этот|эта|это|эту|вообще|примерно|где то|3d|3д|тридэ|3 [dд]"
    r"|три (?:[dд]|дэ|де)|или нет)\b")
_PRINT = r"принтер\w{0,2}|печат(?:ь|и|ью)"
_PART = (r"детал(?:ь|и|ей|ька|ью)|модел(?:ь|и|ью|ька)|фигурк\w|издели[ея]|штук\w|заготовк\w")
_FILE = r"файл\w?|задани[ея]"
_MADE = r"(?:до|на)печата(?:л|ла|лся|лось|лась|на|но|н)"
# What one of these must have, what of a printer, and what else it may say: with any other word it
# is about something else. The first that fits is meant.
_ASKED = {kind: (re.compile(rf"(?=.*\b(?:{has})\b)(?=.*\b(?:{about})\b).*"),
                 re.compile(rf"(?:(?:{has}|{about}|{more})(?: |$))+"))
          for kind, has, about, more in (
    ("hands", r"останови|отмени|прекрати|приостанови|продолж(?:и|ай)|возобнови|начни|перестань"
              r"|хватит|прерви|перезапусти|сбрось|напечатай|(?:запусти|выключи)(?! принтер)"
              r"|на паузу|с паузы|пауза",
     rf"{_PRINT}|печатать|снова|раз", rf"поставь|сними|на|с|заново|сначала|{_PART}|{_FILE}"),
    ("heat", r"температур\w|градус\w*|(?:на|разо)?грел(?:ся|ось|ась)?|греется|остыл[ао]?"
             r"|остывает|горяч\w+|холодн\w+",
     r"стол\w{0,2}|сопл\w{1,2}|экструдер\w?|хот[эе]нд\w?|принтер\w?",
     rf"какая|какой|у|в|на|до|скольки|сколько|при|печатает|можно|снимать|снять|{_PART}"),
    ("share", r"процент\w*|прогресс|сколько (?:\w+ )?напечат\w+|(?:на)?сколько готов\w?|много"
              r"|половин\w",
     rf"{_PRINT}|{_MADE}|(?<=готова )(?:{_PART})", rf"на|каком|какой|сколько|готов[ао]?|{_PART}"),
    ("what", r"что|какой|какую|какая|как называется", r"печатает|печатается|печатаем|на печати",
     rf"за|мы|на|принтер\w?|он|который|{_PART}|{_FILE}"),
    ("left", r"сколько|скольки|долго|надолго|много|когда|скоро|какому|время|успе(?:ет|ют)",
     rf"{_PRINT}|(?:на)?печататься|печатать|(?:до|на)печатает(?:ся)?|допечатать(?:ся)?",
     r"осталось|времени|часов|минут|во?|до|к|на|через|с|что|конца|окончания|будет|ждать|ему|ей|он"
     r"|(?:за)?кончи(?:т|тся)|готов\w?|утра|обеда|вечера|ночи|работать|освободится|все|можно"
     rf"|забрать|снять|{_PART}"),
    ("done", r"(?:за|о)?кончил(?:а|ся|ась|ось)?|завершил(?:а|ся|ась|ось)?"
             rf"|(?:за|о)?кончена|завершена|{_MADE}|готов[ао]?|можно",
     rf"{_PRINT}|печатать|{_PART}|{_MADE}", "что|все|не|на|с|работу|снимать|снять|заб(?:и)?рать"),
    ("how", r"как|что|чем|(?<!как )работает|печатает|печатается|идет|нормально|хорошо|порядке"
            r"|завис|живой|жив|статус|состояние|почему|отчет|остановил(?:ся|ась)|сломал(?:ся|ась)"
            r"|на паузе",
     rf"{_PRINT}|печатается", r"дела|с|со|о|об|у|в|во|на|все|не|так|продвигается|поживает|успехи"
     rf"|делает|занят|стоит|молчит|встал|случилось|или|{_PART}"))}
_ALONE = re.compile(rf"(?:(?:о|об|про) )?(?:{_PRINT})")  # «Проверь принтер».
_TELL = (r"(?:скажи|сообщи(?:шь)?|предупреди|напомни|объяви|позови|дай (?:мне |нам )?знать)(?:те)?"
         r"(?: (?:мне|нам|меня|нас|пожалуйста))*")
_AWAITS = re.compile(rf"(?P<before>{_TELL} )?(?:когда|как только|если) (?P<what>.+?)"
                     rf"(?P<behind> {_TELL})?")
_FAILS = re.compile(r"\b(?:остановится|сломается|прервется|сорвется|зависнет|закончится пластик)\b")


def asked(words: str) -> str:
    """Which of these things a phrase in small letters asks, "" if none. Of two questions, like «что
    печатает принтер и сколько осталось», each answer is in that to «как там принтер»."""
    first, *second = re.split(" (?:и|а|или) ", words, maxsplit=1)
    kinds = {_asked(first), *(_asked(f"{each} печать") for each in second)}
    return _asked(words) or "how" * bool(second and not kinds & {"", "hands"})


def awaited(words: str) -> bool:
    """«Скажи, когда принтер закончит»: that she does anyway."""
    found = _AWAITS.fullmatch(words)
    if not found or not (found["before"] or found["behind"]):
        return False
    end = _FAILS.sub("закончится", found["what"])
    return bool({_asked(f"когда {end}"), _asked(end.replace("будет ", ""))} & {"left", "done"})


def _asked(words: str) -> str:
    left = " ".join(_IDLE.sub("", words).split())
    if _ALONE.fullmatch(left):
        return "how"
    return next((kind for kind, (has, only) in _ASKED.items()
                 if has.fullmatch(left) and only.fullmatch(left)), "")


class Job(NamedTuple):
    """What the printer does: Klipper's own state of the print, or that the printer is `off`, does
    not let her in (`barred`) or has no Klipper that runs (`down`)."""

    state: str
    file: str = ""
    share: float = 0  # From 0 to 1.
    spent: float = 0  # Seconds.
    why: str = ""
    heat: tuple[tuple[str, float, float], ...] = ()  # What is how hot, and is to be.


class Printer:
    """One printer, asked now and then in a thread of its own. `tell` says something at home."""

    def __init__(self, url: str, path: Path, tell: Callable[[str], object],
                 log: Callable[..., None], closing: threading.Event,
                 now: Callable[[], datetime] = datetime.now) -> None:
        self.url, self.path, self.tell, self.log = url.rstrip("/"), path, tell, log
        self.host = urllib.parse.urlsplit(url).hostname or ""
        self.closing, self.now = closing, now
        # The last print: its state, since when if she has seen that begin, and if she has told
        # that it pauses.
        self.last: dict[str, str] = {}
        with contextlib.suppress(OSError, ValueError, TypeError):
            self.last = dict(json.loads(path.read_text()))
        self.seen = ""  # What it did when it was asked last.
        self.plan = "", 0.0  # How many seconds this file takes, as its slicer thinks.

    def wish(self, words: str) -> Callable[[], str] | None:
        """What answers this phrase in small letters, None if it is about something else."""
        kind = "tell" if awaited(words) else asked(words)
        return partial(self.answer, kind, words) if kind else None

    def answer(self, kind: str, words: str) -> str:
        if kind == "hands":
            return HANDS_OFF
        job = self.look()
        if kind == "heat" and job.heat:
            return _warm(job.heat, words)
        if job.state not in RUNS:
            return {"off": f"Принтер выключен. {self.ended()}".strip(),
                    "barred": "Принтер не пускает меня к себе.",
                    "down": "Принтер включён, но его программа не готова.",
                    "complete": self.ended() or "Печать уже закончена.",
                    "cancelled": "Печать отменили.", "error": _stopped(job.why),
                    }.get(job.state, "Принтер включён, но ничего не печатает.")
        said = [{"done": "Пока нет.", "tell": "Хорошо, скажу."}[kind]] if kind in {
            "done", "tell"} else []
        if kind == "what":
            name = named(job.file)
            said.append(f"Печатается «{name}»." if name else "Название файла вслух не прочитать.")
        if job.state == "paused":
            said.append("Печать на паузе.")
        elif kind == "how":
            said.append("Печатает.")
        if kind in {"what", "share", "how"}:
            percent = sums.amount(Fraction(int(100 * job.share)), "процент|процента|процентов")
            said.append(f"Готово {percent}.")
        if kind in {"left", "done", "how", "tell"}:
            said.append(self.left(job))
        return " ".join(said)

    def ended(self) -> str:
        """What she knows of the last print if the printer does not tell it."""
        if self.last.get("state") in RUNS:
            return "Конца печати я не видела."
        at = datetime.fromisoformat(self.last.get("at") or "2000-01-01")
        return (f"Печать закончилась в {moments.hours(at)}."
                if self.last.get("state") == "complete" and self.now() - at < LATELY else "")

    def left(self, job: Job) -> str:
        """As long as the slicer thinks for what is left of the file, or else as fast as it went."""
        plan = self.planned(job.file) or (job.spent / job.share if job.share > EARLY else 0)
        if not plan:
            return "Печать только началась, сколько осталось, пока не сказать."
        seconds, now = (1 - job.share) * plan, self.now()
        if seconds < 60:
            return "Осталось меньше минуты."
        step = (60 if seconds < 600 else 300 if seconds < 3600 else 600 if seconds < 18000
                else 1800)
        said = f"Ещё примерно {moments.length(round(seconds / step) * step)}"
        step = 300 if seconds < 3600 else 900
        at = datetime.fromtimestamp(round((now.timestamp() + seconds) / step) * step)
        days = (at.date() - now.date()).days
        if job.state == "paused" or days > 2:
            return f"{said}."
        day = ("", "завтра ", "послезавтра ")[days] * (days > 1 or at.hour > 3)
        return f"{said}, закончит {day}около {moments.of(at)}."

    def planned(self, file: str) -> float:
        """How long the slicer thinks that this file takes, 0 if it does not tell."""
        if self.plan[0] != file:
            with contextlib.suppress(*FAULTS):
                query = urllib.parse.urlencode({"filename": file})
                told = self.get(f"server/files/metadata?{query}", MORE_S)
                self.plan = file, float(told.get("estimated_time") or 0)
        return self.plan[1] if self.plan[0] == file else 0

    def look(self) -> Job:
        """What it does now."""
        try:
            told = self.get(f"printer/objects/query?{'&'.join(OBJECTS)}", ASK_S)["status"]
            klipper, print_, card, shown, nozzle, bed = (told.get(each) or {} for each in OBJECTS)
            state, why = print_.get("state") or "standby", print_.get("message")
            if klipper.get("state") != "ready":  # Then the other still says that it prints,
                if self.cut():
                    return Job("off")
                state, why = "error" if state in RUNS else "down", klipper.get("state_message")
                nozzle = bed = {}  # and that it is as cold as ice.
            share = float(shown.get("progress") or card.get("progress") or 0)
            return Job(state, print_.get("filename") or "", min(max(share, 0.0), 1.0),
                       float(print_.get("print_duration") or 0), why or "", tuple(
                           (name, float(part["temperature"]), float(part.get("target") or 0))
                           for name, part in (("Сопло", nozzle), ("Стол", bed)) if part))
        except urllib.error.HTTPError as error:
            return Job("barred" if error.code in {401, 403} else
                       "off" if self.cut() else "down")
        except FAULTS:
            return Job("off")

    def cut(self) -> bool:
        """Whether the printer has no power, though the computer beside it runs on."""
        with contextlib.suppress(*FAULTS):
            switches = self.get("machine/device_power/devices", MORE_S)["devices"]
            its = [each for each in switches if "print" in each["device"].lower()] or switches
            return bool(its) and all(each["status"] == "off" for each in its)
        return False

    def get(self, path: str, seconds: float) -> dict[str, Any]:
        if not _there(self.host):
            raise OSError("nobody answers for its name")
        with urllib.request.urlopen(f"{self.url}/{path}", timeout=seconds) as reply:
            return dict(json.loads(reply.read(MOST))["result"])

    def run(self) -> None:
        """Looks at it now and then, in a thread of its own."""
        while True:
            try:
                self.note(self.look())
            except Exception as error:
                self.log("fault", error=type(error).__name__)
            if self.closing.wait(WORKS_S if self.seen in RUNS | {"lost"} else RESTS_S):
                return

    def note(self, job: Job) -> None:
        """Tells at home what has become of a print, once: that is on disk before she says it."""
        before, self.seen = self.seen, job.state
        was, state, now = self.last.get("state"), job.state, self.now()
        if state not in RUNS:
            self.plan = "", 0.0  # The next file may have the same name.
        if state in {"off", "barred"}:
            return
        if state == "down" and before != "lost":  # Moonraker begins before Klipper does.
            if before in RUNS:
                self.seen = "lost"
            return
        if state != was:
            knows = before in RUNS or state == "paused"
            self.keep({"state": state, "at": now.isoformat(timespec="seconds") if knows else ""})
            self.log("print", state=state)
            if was in RUNS and state in ENDS:
                self.tell(READY if state == "complete" else _stopped(job.why))
        if state == "paused" and "told" not in self.last:
            empty = self.empty()
            if empty or now - datetime.fromisoformat(self.last["at"]) >= STANDS:
                self.keep(self.last | {"told": "yes"})
                self.tell(_stopped("filament") if empty else "Печать стоит на паузе.")

    def keep(self, last: dict[str, str]) -> None:
        self.last = last
        if not alarms.saved(self.path, last):
            self.log("not saved", file=self.path.name)

    def empty(self) -> bool:
        """Whether a sensor of the printer finds no filament."""
        with contextlib.suppress(*FAULTS):
            there = [name for name in self.get("printer/objects/list", MORE_S)["objects"]
                     if name.startswith(_SPOOLS)]
            query = "&".join(map(urllib.parse.quote, there))
            told = self.get(f"printer/objects/query?{query}", MORE_S)["status"] if there else {}
            return any(each.get("enabled") and not each.get("filament_detected", True)
                       for each in told.values())
        return False


def _there(host: str) -> bool:
    """Whether somebody has this name, which finds a printer at another address each time. If it
    is off, the system waits five seconds for that, a person does not."""
    found = queue.SimpleQueue[bool]()

    def ask() -> None:
        try:
            socket.getaddrinfo(host, None)
            found.put(True)
        except OSError:
            found.put(False)

    threading.Thread(target=ask, daemon=True).start()
    with contextlib.suppress(queue.Empty):
        return found.get(timeout=FIND_S)
    return False


def named(file: str) -> str:
    """The name of this file if it reads like words, else nothing."""
    name = re.sub(r"(?<=[a-zа-яё])(?=[A-ZА-ЯЁ])", " ", file.rpartition("/")[2].rpartition(".")[0])
    words = [*takewhile(lambda word: not _ADDED.fullmatch(word),
                        filter(None, re.split(r"[\W_]+", name)))]
    return " ".join(words[:6]) if any(len(word) > 2 for word in words) and all(
        map(_SOUNDS.fullmatch, words)) else ""


def _stopped(why: str) -> str:
    said = next((said for heard, said in _WHY if heard.search(why)), "")
    return f"Печать остановилась: {said}." if said else (
        "Печать остановилась, подробности на экране принтера.")


def _warm(heat: tuple[tuple[str, float, float], ...], words: str) -> str:
    bed, nozzle = "стол" in words, re.search("сопл|экструд|хот[эе]нд", words)
    return " ".join(
        f"{name} {sums.amount(Fraction(round(now)), 'градус|градуса|градусов')}"
        + f", греется до {round(aim)}" * (aim > now + 3) + "."
        for name, now, aim in heat if bool(bed) == bool(nozzle) or bool(bed) == (name == "Стол"))
