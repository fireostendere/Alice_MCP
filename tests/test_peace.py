"""«Не беспокоить»: what is said, until when it holds, and what waits for its end."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from alice_mcp import follows, herself, later, peace

NOW = datetime(2026, 12, 23, 14, 30, 20, 700000)  # A Wednesday.


class Home:
    def __init__(self, folder: Path) -> None:
        self.at, self.night, self.said = NOW, False, list[str]()
        self.heard: list[bool | None] = []  # What is not in it was heard to its end.
        self.path, self.closing = folder / "kitchen.peace.json", threading.Event()
        self.peace = self.again()

    def again(self) -> peace.Peace:
        self.peace = peace.Peace(self.path, self.tell, lambda: False, lambda: self.night,
                                 lambda *_, **__: None, self.closing, lambda: self.at.timestamp())
        return self.peace

    def tell(self, text: str) -> bool | None:
        self.said.append(text)
        return self.heard.pop(0) if self.heard else True

    def says(self, words: str) -> str:
        work = self.peace.wish(words)
        return work() if work else ""

    @property
    def until(self) -> str:
        end = self.peace.until
        return datetime.fromtimestamp(end).strftime("%d %H:%M") if end else ""

    def passes(self, **time: float) -> None:
        """The clock looks once that much later."""
        self.at += timedelta(**time)
        looks = iter((False, True))
        self.closing.wait = lambda _=None: next(looks, True)  # type: ignore[method-assign]
        self.peace.run()


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path)


def test_what_is_for_anybody_is_told_in_one_room_and_what_is_for_a_room_in_that(
    home: Home, tmp_path: Path,
) -> None:
    there = Home(tmp_path / "there")
    there.path.parent.mkdir()
    home.peace.home = lambda: [home.peace, there.peace]
    for each in home, there:
        each.night = True
        each.peace.keep("Сообщение из кухни: чай готов.")
        each.peace.keep("Печать закончена.", NOW.timestamp())
    home.peace.hand_out()
    assert "чай готов" in home.said[0] and "Печать закончена" in home.said[0]
    assert not home.peace.mail and len(there.peace.mail) == 1
    there.passes(seconds=1)
    assert there.peace.waits
    there.peace.hand_out()
    assert "чай готов" in there.said[0] and "Печать" not in there.said[0]


@pytest.mark.parametrize(("words", "until", "answer"), [
    ("не беспокоить", "24 09:00", "до девяти утра"),
    ("не беспокой меня", "24 09:00", "до девяти утра"),
    ("пожалуйста не беспокойте нас", "24 09:00", "до девяти утра"),
    ("включи режим не беспокоить на два часа", "23 16:30", "два часа"),
    ("режим не беспокоить до шести", "23 18:00", "до шести вечера"),
    ("не мешай мне час", "23 15:30", "час"),
    ("не отвлекай меня до половины шестого", "23 17:30", "до пяти тридцати вечера"),
    ("не трогай меня до пяти", "23 17:00", "до пяти вечера"),
    ("не надо меня беспокоить до девяти", "23 21:00", "до девяти вечера"),
    ("не передавай мне сообщения до шести", "23 18:00", "до шести вечера"),
    ("тихий час", "23 16:30", "два часа"),
    ("сделай тихий час до четырех", "23 16:00", "до четырех дня"),
    ("полчаса тишины", "23 15:00", "тридцать минут"),
    ("не шуми до утра", "24 09:00", "до девяти утра"),
    ("не беспокой меня пока я сплю", "24 09:00", "до девяти утра"),
    ("у меня созвон не беспокой меня час", "23 15:30", "час"),
    ("у меня созвон до трех не беспокой меня", "23 15:00", "до трех дня"),
    ("не беспокой меня у меня созвон в три", "24 09:00", "до девяти утра"),
    ("ребенок уснул тихий час", "23 16:30", "два часа"),
    ("сделай тихий час у нас", "23 16:30", "два часа"),
    ("не беспокоить до завтрашнего утра", "24 09:00", "до девяти утра"),
    ("не беспокой меня до семи утра завтра", "24 07:00", "до семи утра"),
    ("не беспокой меня до пятницы", "25 09:00", "до девяти утра пятницы"),
    ("не беспокоить до понедельника", "28 09:00", "до девяти утра понедельника"),
    ("не беспокой меня два дня", "25 14:30", "два дня"),
    ("не беспокоить неделю", "30 14:30", "неделю"),
    ("помолчи до вечера", "23 19:00", "до семи вечера"),
    ("помолчи час", "23 15:30", "час"),
    ("не говори ничего до утра", "24 09:00", "до девяти утра"),
    ("я на работе созвон на полчаса", "23 15:00", "тридцать минут"),
    ("у меня созвон до трех", "23 15:00", "до трех дня"),
    ("не беспокой бабушку до пяти", "23 17:00", "до пяти вечера"),
    ("не беспокой меня и сына до трех", "23 15:00", "до трех дня"),
])
def test_what_somebody_says_and_until_when_that_holds(
        home: Home, words: str, until: str, answer: str) -> None:
    assert home.says(words) == f"Хорошо, не беспокою {answer}."
    assert home.until == until
    home.again()  # It outlives a restart.
    assert home.until == until


@pytest.mark.parametrize("words", [
    "не мешай", "тишина", "не беспокойся", "не беспокой машу", "ребенок спит", "мне нужна тишина",
    "почему ты меня беспокоишь", "меня беспокоит спина", "включи звуки тишины", "я освободилась",
    "включи песню не беспокоить", "не беспокой меня если я сплю", "не беспокоить две недели",
    "что такое режим не беспокоить", "не беспокоить каждый день", "не беспокоить и включи свет",
    "не беспокой меня до шести и включи свет", "помолчи", "не говори ничего", "можно шуметь",
    "у меня созвон в три", "у меня созвон через час", "поставь встречу на час", "созвон закончился",
    "не беспокоить кроме субботы", "завтра не говори погоду"])
def test_what_is_about_something_else_or_unclear(home: Home, words: str) -> None:
    assert home.peace.wish(words) is None


def test_more_of_it_and_its_end(home: Home) -> None:
    home.says("не беспокой меня час")
    assert home.says("не беспокой меня еще полчаса") == "Хорошо, не беспокою ещё тридцать минут."
    assert home.says("до скольки не беспокоить") == "Режим «не беспокоить» включён до четырех дня."
    assert home.says("продли режим не беспокоить на час") == "Хорошо, не беспокою ещё час."
    assert home.until == "23 17:00"
    assert home.says("я освободилась") == "Хорошо, снова на связи."
    assert not home.until
    assert home.says("режим не беспокоить включен") == "Режим «не беспокоить» сейчас выключен."
    assert home.says("можно беспокоить") == "Режим «не беспокоить» сейчас выключен."


@pytest.mark.parametrize("words", [
    "я проснулась можно беспокоить", "я закончил можно шуметь", "можно шуметь", "можешь говорить",
    "хватит не беспокоить", "не надо режим не беспокоить", "созвон закончился", "хватит молчать",
    "говори", "не молчи", "все можешь говорить", "выключи тишину",
    "больше не нужен режим не беспокоить", "не включай режим не беспокоить"])
def test_the_end_of_it_in_other_words(home: Home, words: str) -> None:
    home.says("не беспокой меня час")
    assert home.says(words) == "Хорошо, снова на связи."
    assert not home.until


@pytest.mark.parametrize(("words", "answer", "begins", "until"), [
    ("не беспокоить завтра с десяти до двенадцати", "завтра с десяти утра до двенадцати дня",
     "2026-12-24T10:00", "24 12:00"),
    ("не беспокоить в субботу до одиннадцати", "в субботу до одиннадцати утра",
     "2026-12-26T00:00", "26 11:00"),
    ("не беспокой меня завтра", "завтра", "2026-12-24T00:00", "25 00:00"),
])
def test_on_another_day(home: Home, words: str, answer: str, begins: str, until: str) -> None:
    assert home.says(words) == f"Хорошо, не беспокою {answer}."
    home.at = datetime.fromisoformat(begins) - timedelta(seconds=1)
    assert not home.until
    home.at += timedelta(seconds=1)
    assert home.until == until


def test_what_is_planned_and_what_holds_now_leave_each_other_alone(home: Home) -> None:
    home.says("не беспокоить завтра с десяти до двенадцати")
    assert home.says("не беспокой меня час") and home.until == "23 15:30"
    home.says("не беспокоить в субботу с девяти до десяти")
    assert home.until == "23 15:30"
    assert home.says("можно беспокоить") == "Хорошо, снова на связи." and not home.until
    plans = "Режим «не беспокоить» пока выключен, он будет завтра с десяти утра до двенадцати дня."
    assert home.says("можно беспокоить") == plans == home.says("включен ли режим не беспокоить")
    home.says("не беспокоить завтра с одиннадцати до часа")  # Another time in place of that.
    for at, until in (("2026-12-24T10:30", ""), ("2026-12-24T12:30", "24 13:00"),
                      ("2026-12-26T09:30", "26 10:00")):
        home.at = datetime.fromisoformat(at)
        home.again()
        assert home.until == until
    home.peace.keep("Сообщение из кухни: чай готов.")
    assert not home.said
    home.passes(minutes=31)
    assert home.said == ["Пока вас не беспокоили, пришло сообщение. Сообщение из кухни: чай готов. "
                         "Сказано в девять тридцать утра."]
    home.says("не беспокоить завтра с десяти до двенадцати")
    assert home.says("отмени режим не беспокоить") == "Хорошо, снова на связи."
    assert home.says("отмени режим не беспокоить").endswith("сейчас выключен.")
    assert not [key for key in home.peace.due if key.startswith(peace.PLAN)]


def test_she_names_the_day_if_it_is_another(home: Home) -> None:
    home.says("не беспокой меня до пятницы")
    assert home.says("до скольки не беспокоить") == (
        "Режим «не беспокоить» включён до девяти утра пятницы.")
    home.at += timedelta(days=1)
    assert home.says("до скольки не беспокоить") == "Режим «не беспокоить» включён до девяти утра."
    home.says("можно беспокоить")
    home.says("не беспокоить в субботу с десяти до двенадцати")
    assert "он будет послезавтра с десяти утра до двенадцати дня" in home.says(
        "включен ли режим не беспокоить")


def test_from_then_till_then(home: Home) -> None:
    assert home.says("не беспокоить сегодня с пяти до семи") == (
        "Хорошо, не беспокою с пяти вечера до семи вечера.")
    assert not home.until
    assert "он будет с пяти вечера до семи вечера" in home.says("включен ли режим не беспокоить")
    home.at += timedelta(hours=3)
    assert home.until == "23 19:00"
    home.at += timedelta(hours=2)
    assert not home.until


@pytest.mark.parametrize("missed", [False, True])
def test_what_waits_leaves_the_calm_that_is_planned(home: Home, missed: bool) -> None:
    home.says("не беспокоить сегодня с пяти до семи")
    home.night = not missed
    assert home.peace.keep("Сообщение из кухни: ужин готов.", missed=missed)
    home.passes(seconds=1)
    assert home.peace.waits and not home.said
    home.peace.hand_out()
    assert len(home.said) == 1 and not home.peace.mail
    assert "с пяти вечера до семи" in home.says("включен ли режим не беспокоить")
    home.at += timedelta(hours=3)
    assert home.until == "23 19:00"


def test_a_calm_that_begins_while_she_tells_what_has_waited_stays(
        home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    home.says("не беспокой меня час")
    home.peace.keep("Сообщение из кухни: ужин готов.")
    monkeypatch.setattr(home.peace, "tell", lambda text: bool(home.says("тихий час")))
    home.passes(hours=1)
    assert home.until == "23 17:30" and not home.peace.mail


def test_some_hours_of_every_day(home: Home) -> None:
    assert home.says("не беспокоить каждый день с часу до трех") == (
        "Хорошо, не беспокою каждый день с часу дня до трех дня.")
    assert home.until == "23 15:00"
    assert home.says("выключи режим не беспокоить") == "Хорошо, снова на связи."
    assert not home.until  # That is for today only.
    home.at += timedelta(days=1)
    assert home.until == "24 15:00"
    assert home.says("отмени режим не беспокоить каждый день") == "Хорошо, расписание удалено."
    assert not home.until
    assert home.says("отмени режим не беспокоить каждый день") == "Такого расписания нет."


@pytest.mark.parametrize(("words", "at", "until"), [
    ("не беспокоить каждую ночь с одиннадцати до восьми", "2026-12-24T07:59", "24 08:00"),
    ("не беспокоить каждую ночь с одиннадцати до восьми", "2026-12-23T23:00", "24 08:00"),
    ("не беспокоить каждую ночь с одиннадцати до восьми", "2026-12-24T12:00", ""),
    ("режим не беспокоить по будням с девяти до шести", "2026-12-25T17:59", "25 18:00"),
    ("режим не беспокоить по будням с девяти до шести", "2026-12-26T12:00", ""),
    # That of Sunday lasts into Monday, that of Friday does not begin.
    ("не беспокоить по выходным с десяти вечера до семи утра", "2026-12-28T06:00", "28 07:00"),
    ("не беспокоить по выходным с десяти вечера до семи утра", "2026-12-26T06:00", ""),
    ("не беспокоить по выходным до десяти", "2026-12-26T06:00", "26 10:00"),
    ("не беспокоить по выходным до десяти", "2026-12-28T06:00", ""),
    ("не беспокоить по субботам с двух до четырех", "2026-12-26T15:00", "26 16:00"),
    ("не беспокоить каждый день кроме воскресенья с двух до четырех", "2026-12-26T15:00",
     "26 16:00"),
    ("не беспокоить каждый день кроме воскресенья с двух до четырех", "2026-12-27T15:00", "")])
def test_nights_and_days_of_the_week(home: Home, words: str, at: str, until: str) -> None:
    assert home.says(words).startswith("Хорошо")
    home.at = datetime.fromisoformat(at)
    assert home.until == until


def test_a_message_is_told_when_the_time_is_over(home: Home) -> None:
    home.says("не беспокой меня час")
    assert home.peace.keep("Сообщение из кухни: ужин готов.")
    home.passes(minutes=59)
    assert not home.said
    home.heard = [False]  # She has no voice there just now.
    home.again()
    home.passes(minutes=1)
    home.passes(minutes=1)
    assert len(home.said) == 2
    assert home.said[1].startswith("Пока вас не беспокоили, пришло сообщение. Сообщение из кухни: "
                                   "ужин готов.")
    home.passes(minutes=1)
    assert len(home.said) == 2
    assert not home.peace.mail


@pytest.mark.parametrize("heard", [0, 1])
def test_who_cuts_it_off_hears_it_behind_an_answer(home: Home, heard: int) -> None:
    home.says("не беспокой меня час")
    home.peace.keep("Сообщение из кухни: ужин готов.")
    home.heard = [None]
    home.passes(hours=1)
    home.passes(minutes=5)
    assert len(home.said) == 1
    assert home.peace.waits
    home.heard = [None] * heard
    home.peace.hand_out()
    assert len(home.said) == 2
    assert not home.peace.waits  # Whoever has had enough of it twice hears it no more.


@pytest.mark.parametrize(("words", "night"), [
    ("не беспокоить", False), ("не беспокой меня до одиннадцати вечера", True)])
def test_after_an_open_end_and_at_night_it_waits_for_somebody(
        home: Home, words: str, night: bool) -> None:
    home.says(words)
    home.peace.keep("Сообщение из кухни: ужин готов.")
    home.peace.keep("Сообщение из зала: чай тоже.")
    assert not home.peace.waits
    home.night = night
    home.passes(hours=9 if night else 19)
    assert not home.said
    assert home.peace.waits
    home.peace.hand_out()
    assert home.said[0].startswith("Пока вас не беспокоили, пришли сообщения. Сообщение из кухни")
    assert "чай тоже" in home.said[0]


def test_what_waits_is_told_at_the_end_of_the_hours_of_every_day(home: Home) -> None:
    home.says("не беспокоить каждый день с часу до трех")
    home.peace.keep("Сообщение из кухни: ужин готов.")
    home.passes(minutes=29)
    assert not home.said
    home.passes(minutes=1)
    assert len(home.said) == 1


def test_it_is_told_at_once_if_somebody_ends_it(home: Home) -> None:
    home.says("не беспокоить")
    home.peace.keep("Сообщение из кухни: ужин готов.")
    home.night = True
    home.says("можно беспокоить")
    home.passes()
    assert len(home.said) == 1


def test_what_cannot_be_kept_is_not_promised(
        home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    home.says("не беспокой меня час")
    monkeypatch.setattr("alice_mcp.alarms.saved", lambda *_: False)
    assert not home.peace.keep("Сообщение из кухни: ужин готов.")
    assert not home.peace.mail
    assert home.says("не беспокоить до шести") == "Не получилось это сохранить."


@pytest.mark.parametrize(("before", "said", "means"), [
    ("не беспокой меня два часа", "нет, три часа", "не беспокоить три часа"),
    ("не беспокой меня до шести", "нет, до семи", "не беспокоить до семи"),
    ("не беспокой меня до шести", "ещё час", "не беспокоить еще час"),
    ("не беспокой меня до шести", "отмени", "выключи режим не беспокоить"),
    ("тихий час в спальне до четырёх", "нет, до пяти", "не беспокоить до пяти в спальне"),
    ("не беспокой меня до шести", "и в спальне", "не беспокой меня до шести в спальне"),
    ("не беспокой меня до шести", "какая погода", "")])
def test_what_goes_on_with_it(before: str, said: str, means: str) -> None:
    assert follows.known(before, said, now=NOW) == means


@pytest.mark.parametrize(("phrase", "parts"), [
    ("Включи джаз и не беспокой меня до шести", ["Включи джаз", "не беспокой меня до шести"]),
    ("Тихий час до трёх и выключи свет", ["Тихий час до трёх", "выключи свет"])])
def test_another_request_beside_it(phrase: str, parts: list[str]) -> None:
    assert later.parts(phrase, NOW) == parts


def test_she_tells_how_to_ask_for_it() -> None:
    which = herself.asked("как включить режим не беспокоить")
    says: Callable[..., dict[str, str]] = herself.ways
    assert which == "peace"
    assert "не беспокой меня два часа" in says(True, True, True, True, True)["peace"]
