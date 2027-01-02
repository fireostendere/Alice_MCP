"""Timers and alarms: what survives, what rings, what ends it, and what is understood."""

import contextlib
import json
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from alice_mcp import alarms, moments

NONE = alarms.NONE
WHEN = "На какое время поставить будильник?"
USUAL = "На будильнике стандартный звук."
NO_SUCH = "Такого у меня нет."
# What an alarm can play here, in the words that ask for it, and how she calls that.
SOUNDS = {"радио": "радио Европа плюс", "радио маяк": "Радио Маяк", "наше радио": "Наше Радио",
          "радио семь": "Радио 7", "джаз": "Радио JAZZ", "джазом": "Радио JAZZ",
          "музыку": "вашу музыку", "музыкой": "вашу музыку", "музыкальный": "вашу музыку",
          "шумом моря": "шум моря", "звуком дождя": "шум дождя", "песней битлз": "Битлз"}


class Station:
    """One synthetic station and the clock of the wall."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.wall = datetime(2026, 12, 23, 22, 15).timestamp()
        self.rung: list[float | None] = []  # For how long it had, each time.
        self.attentive: list[bool] = []  # Whether its ear and light got ready, or were let go.
        self.silenced: list[int] = []  # After how many rings the sound was ended.
        self.heard: list[str | Exception] = []  # After each look at the room, in turn.
        self.talking = False
        self.broken = False
        self.logged: list[str] = []
        self.closing = threading.Event()
        self.finds: Callable[[str, bool], tuple[str, str] | str | None] | None = None
        self.alarms = self.started()

    def started(self) -> alarms.Alarms:
        """The program after a (re)start: only the file is left of the one before."""
        return alarms.Alarms(self.path, self.play, lambda: self.silenced.append(len(self.rung)),
                             self.ready, self.hear,
                             lambda: self.talking,
                             lambda event, **fields: self.logged.append(event), self.closing,
                             now=lambda: self.wall, finds=self.finds)

    @contextlib.contextmanager
    def ready(self) -> Iterator[None]:
        self.attentive.append(True)
        yield
        self.attentive.append(False)

    def play(self, seconds: float | None) -> None:
        self.rung.append(seconds)
        if self.broken:
            raise BrokenPipeError

    def hear(self, seconds: float) -> str:
        assert 0 < seconds <= alarms.HEARS_S
        said = self.heard.pop(0) if self.heard else ""
        if isinstance(said, Exception):
            raise said
        return said

    def say(self, text: str) -> str:
        answer = self.alarms.said(text)
        assert answer is not None, "left to the hub"
        return answer

    def at(self, hour: int, minute: int, day: int = 23) -> None:
        self.wall = datetime(2026, 12, day, hour, minute).timestamp()

    def run(self) -> None:
        threading.Thread(target=self.alarms.run, daemon=True).start()

    def over(self) -> None:
        """A timer has run down."""
        self.alarms.change(set(), {f"timer {self.wall:.2f} 60 - ": self.wall})


def until(done: Callable[[], object]) -> None:
    deadline = time.monotonic() + 5
    while not done():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.01)


@pytest.fixture
def station(tmp_path: Path, monkeypatch: Any) -> Iterator[Station]:
    monkeypatch.setattr(alarms, "PAUSE_S", 0.05)
    monkeypatch.setattr(alarms, "HEAR_S", 0.05)
    station = Station(tmp_path / "kitchen.json")
    yield station
    station.closing.set()


@pytest.fixture
def musical(station: Station) -> Station:
    """One that has radio and music of its own."""
    station.finds = lambda words, sure: (
        (words, SOUNDS[words]) if words in SOUNDS else NO_SUCH if sure else None)
    station.alarms = station.started()
    return station


@pytest.mark.parametrize(("said", "time_of_day"), [
    ("семь", (7, 0)), ("семь утра", (7, 0)), ("семь вечера", (19, 0)), ("семь часов", (7, 0)),
    ("семь тридцать", (7, 30)), ("семь тридцать пять утра", (7, 35)), ("7 30", (7, 30)),
    ("семь часов пятнадцать минут утра", (7, 15)), ("семь ноль пять", (7, 5)),
    ("семь ноль ноль", (7, 0)), ("двадцать два", (22, 0)), ("двадцать тридцать", (20, 30)),
    ("двадцать один час", (21, 0)), ("двадцать два ноль пять", (22, 5)), ("час", (1, 0)),
    ("час дня", (13, 0)), ("час тридцать ночи", (1, 30)), ("три часа ночи", (3, 0)),
    ("одиннадцать ночи", (23, 0)), ("двенадцать дня", (12, 0)), ("двенадцать ночи", (0, 0)),
    ("половине восьмого", (7, 30)), ("полвосьмого вечера", (19, 30)),
    ("половину первого ночи", (0, 30)), ("пол второго дня", (13, 30)),
    ("без четверти восемь", (7, 45)), ("без пяти двенадцать ночи", (23, 55)),
    ("", None), ("через час", None), ("пять минут", None), ("семь и девять", None),
    ("семь утра каждый день", None), ("будням семь", None), ("семьдесят", None),
    ("семь девяносто", None), ("без семь", None), ("утра", None)])
def test_a_time_is_understood_as_it_is_said_or_not_at_all(
    said: str, time_of_day: tuple[int, int] | None,
) -> None:
    assert moments.clock(said.split()) == time_of_day


@pytest.mark.parametrize(("said", "answer"), [
    ("поставь будильник на семь утра", "Разбужу завтра в семь утра."),
    ("разбуди меня в половине восьмого", "Разбужу завтра в семь тридцать утра."),
    ("Поставь, пожалуйста, будильник на 7:05!", "Разбужу завтра в семь ноль пять утра."),
    ("разбуди меня завтра в час дня", "Разбужу завтра в час дня."),
    ("будильник на двадцать три сорок", "Разбужу сегодня в одиннадцать сорок вечера."),
    ("разбуди меня завтра в двадцать три", "Разбужу завтра в одиннадцать вечера."),
    ("поставь на семь утра будильник", "Разбужу завтра в семь утра."),
    ("поставь второй будильник на восемь", "Разбужу завтра в восемь утра."),
    ("поставь на будильник время семь тридцать", "Разбужу завтра в семь тридцать утра."),
    ("поставь будильник на восемь утра по будням", "Разбужу по будням в восемь утра."),
    ("разбуди нас по выходным в десять", "Разбужу по выходным в десять утра."),
    ("будильник на каждый вторник и четверг на шесть",
     "Разбужу по вторникам и четвергам в шесть утра."),
    ("поставь будильник на двадцать пятое октября на девятнадцать ноль ноль",
     "Разбужу в понедельник, двадцать пятого октября, в семь вечера."),
    ("поставь будильник на 25 октября 19:00",
     "Разбужу в понедельник, двадцать пятого октября, в семь вечера."),
    ("разбуди меня в понедельник в семь",
     "Разбужу в понедельник, двадцать восьмого декабря, в семь утра."),
    ("разбуди меня через двадцать минут", "Разбужу сегодня в десять тридцать пять вечера."),
    ("разбуди Сашу завтра в семь", "Разбужу завтра в семь утра."),
    ("разбуди меня завтра пораньше, в шесть", "Разбужу завтра в шесть утра."),
    ("разбуди меня часиков в семь", "Разбужу завтра в семь утра."),
    ("разбуди меня завтра не раньше десяти", "Разбужу завтра в десять утра."),
    ("поставь будильник на семь чтобы не проспать", "Разбужу завтра в семь утра."),
    ("разбуди меня в семь ровно", "Разбужу завтра в семь утра."),
    ("разбуди меня на работу в семь", "Разбужу завтра в семь утра."),
    ("разбуди меня в школу в понедельник в семь",
     "Разбужу в понедельник, двадцать восьмого декабря, в семь утра."),
    ("разбуди нас с мамой к завтраку в девять", "Разбужу завтра в девять утра."),
    ("разбуди меня через часик полтора", "Разбужу сегодня в одиннадцать пятнадцать вечера."),
    ("поставь будильник на полвосьмого", "Разбужу завтра в семь тридцать утра."),
    ("разбуди меня к семи", "Разбужу завтра в семь утра."),
    ("поставь будильник на будни на шесть сорок", "Разбужу по будням в шесть сорок утра."),
    ("разбуди меня в семь кроме выходных", "Разбужу по будням в семь утра."),
    ("поставь будильник каждый день кроме воскресенья на семь",
     "Разбужу каждый день, кроме воскресенья, в семь утра."),
    ("разбуди меня сегодня в одиннадцать", "Разбужу сегодня в одиннадцать вечера."),
    ("у меня самолет в семь разбуди меня за три часа", "Разбужу завтра в четыре утра."),
    ("у меня самолет в семь разбудит за три часа", "Разбужу завтра в четыре утра."),
    ("разбуди меня за час до поезда в девять", "Разбужу завтра в восемь утра."),
    ("поставь будильник за полчаса до урока в восемь", "Разбужу завтра в семь тридцать утра."),
    ("разбуди нас в пятницу за два часа до выезда в девять",
     "Разбужу послезавтра в семь утра."),
    ("поставь будильник на семь по будням с понедельника",
     "Разбужу по будням в семь утра, начиная с понедельника, двадцать восьмого декабря."),
    ("поставь будильник каждый будний день на семь сорок со второго января",
     "Разбужу по будням в семь сорок утра, начиная с понедельника, четвертого января."),
    ("начиная со следующего вторника разбуди меня каждый день в семь",
     "Разбужу каждый день в семь утра, начиная со вторника, двадцать девятого декабря."),
    ("разбуди меня каждый день в семь с завтрашнего дня", "Разбужу каждый день в семь утра."),
    ("разбуди меня в семь с понедельника", None),  # Once, or every day from then on?
    ("разбуди меня пораньше", WHEN), ("разбуди меня под утро", WHEN),
    ("поставь будильник на выходные", WHEN),
    ("поставь будильник на понедельник и вторник", WHEN), ("разбуди Сашу", WHEN),
    ("разбуди меня когда закипит чайник", None),
    # What is not known is asked for, and what is no alarm of this kind is left to others.
    ("поставь будильник", WHEN), ("разбуди меня завтра утром", WHEN),
    ("разбуди меня песней битлз в девять утра", None), ("поставь рок на будильник", None),
    ("не ставь будильник на семь", None), ("включи свет и поставь будильник на семь", None)])
def test_an_alarm_is_set_only_if_every_word_was_understood(
    station: Station, said: str, answer: str | None,
) -> None:
    assert station.alarms.said(said) == answer
    assert len(station.alarms.due) == (answer not in {None, WHEN})


@pytest.mark.parametrize(("said", "answer"), [
    ("разбуди меня завтра в семь и в семь тридцать",
     "Разбужу завтра в семь утра и в семь тридцать утра."),
    ("поставь будильник на семь и на восемь", "Разбужу завтра в семь утра и в восемь утра."),
    ("поставь два будильника на семь и восемь утра", "Разбужу завтра в семь утра и в восемь утра."),
    ("разбуди меня по будням в семь а по выходным в десять",
     "Разбужу по будням в семь утра, а по выходным в десять утра."),
    # At the usual hour only on the other days.
    ("разбуди меня каждый день в семь а по выходным в девять",
     "Разбужу по будням в семь утра, а по выходным в девять утра."),
    ("разбуди меня каждый день в семь а в субботу и воскресенье в девять",
     "Разбужу по будням в семь утра, а по выходным в девять утра."),
    ("разбуди меня каждый день в семь а в субботу в девять",
     "Разбужу каждый день, кроме субботы, в семь утра, а по субботам в девять утра."),
    ("разбуди меня по будням в семь а в пятницу в шесть",
     "Разбужу по понедельникам, вторникам, средам и четвергам в семь утра, а по пятницам в шесть "
     "утра."),
    ("разбуди меня по понедельникам и средам в семь а по вторникам и четвергам в восемь",
     "Разбужу по понедельникам и средам в семь утра, а по вторникам и четвергам в восемь утра."),
    ("разбуди меня по будням и субботам в семь",
     "Разбужу каждый день, кроме воскресенья, в семь утра."),
    ("разбуди меня в семь и восемь", "Разбужу завтра в семь утра и в восемь утра."),
    # A day at the end is that of each of them.
    ("разбуди меня в семь и в восемь по будням", "Разбужу по будням в семь утра и в восемь утра."),
    ("поставь будильник на семь семь пятнадцать и семь тридцать по выходным",
     "Разбужу по выходным в семь утра, в семь пятнадцать утра и в семь тридцать утра."),
    ("поставь будильники на семь и на восемь в субботу и воскресенье",
     "Разбужу в субботу, двадцать шестого декабря, в семь утра и в восемь утра, в воскресенье, "
     "двадцать седьмого декабря, в семь утра и в восемь утра."),
    ("разбуди меня завтра в семь и в девять по выходным",
     "Разбужу завтра в семь утра и по выходным в девять утра."),
    ("разбуди меня в семь семь тридцать и восемь",
     "Разбужу завтра в семь утра, в семь тридцать утра и в восемь утра."),
    ("поставь три будильника на семь семь ноль пять и семь десять",
     "Разбужу завтра в семь утра, в семь ноль пять утра и в семь десять утра."),
    ("поставь будильник на понедельник, вторник и среду на шесть",
     "Разбужу в понедельник, двадцать восьмого декабря, в шесть утра, во вторник, двадцать "
     "девятого декабря, в шесть утра и в среду, тридцатого декабря, в шесть утра."),
    ("поставь будильник на выходные на десять",
     "Разбужу в субботу, двадцать шестого декабря, в десять утра и в воскресенье, двадцать "
     "седьмого декабря, в десять утра."),
    ("разбуди меня в семь тридцать восемь", "Разбужу завтра в семь тридцать восемь утра.")])
def test_so_many_times_are_so_many_alarms(station: Station, said: str, answer: str) -> None:
    assert station.say(said) == answer
    assert len(station.alarms.due) == answer.count(" утра")


@pytest.mark.parametrize(("first", "said", "answer", "rings"), [
    ("каждый день в семь а завтра в девять", "", "каждый день в семь утра, а завтра в девять утра",
     "24 9, 25 7"),
    ("каждый день в семь а послезавтра в девять", "",
     "каждый день в семь утра, а послезавтра в девять утра", "24 7, 25 9, 26 7"),
    ("каждый день в семь", "перенеси будильник на завтра на девять", "завтра в девять утра",
     "24 9, 25 7"),
    ("каждый день в семь", "перенеси послезавтрашний будильник на девять",
     "послезавтра в девять утра", "24 7, 25 9, 26 7"),
    ("каждый день в семь", "перенеси субботний будильник на девять",
     "в субботу, двадцать шестого декабря, в девять утра", "24 7, 25 7, 26 9, 27 7"),
    ("в пятницу в семь", "перенеси будильник с пятницы на субботу",
     "в субботу, двадцать шестого декабря, в семь утра", "26 7"),
    ("каждый день в семь", "перенеси будильник на будни", "по будням в семь утра", "24 7"),
    ("каждый день в семь", "перенеси будильник на каждый день кроме четверга",
     "каждый день, кроме четверга, в семь утра", "25 7"),
    ("в одиннадцать вечера", "перенеси будильник на каждый день",
     "каждый день в одиннадцать вечера", "23 23"),
    ("каждый день в семь но в субботу в девять", "",
     "каждый день, кроме субботы, в семь утра, а по субботам в девять утра", "24 7, 26 9"),
    ("в семь но не в выходные", "", "по будням в семь утра", "24 7"),
    ("каждый день в семь а по выходным не надо", "", "по будням в семь утра", "24 7"),
    ("каждый день в семь", "перенеси последний будильник на каждый день неделю",
     "каждый день до тридцатого декабря включительно в семь утра", "24 7"),
    ("в семь", "перенеси будильник до субботы",
     "в субботу, двадцать шестого декабря, в семь утра", "26 7"),
    ("в семь и в восемь", "перенеси последний будильник на каждый день",
     "каждый день в семь утра и в восемь утра", "24 7, 24 8"),
    ("в семь и в восемь", "перенеси последний будильник на час раньше",
     "завтра в шесть утра и в семь утра", "24 6, 24 7")])
def test_one_day_or_other_days_take_the_place_of_the_usual_ones(
    station: Station, first: str, said: str, answer: str, rings: str,
) -> None:
    told = station.say(f"разбуди меня {first}")
    assert (station.say(said) if said else told) == f"Разбужу {answer}."
    assert ", ".join(f"{at:%d %-H}" for at in sorted(station.alarms.alarms().values())) == rings


def test_at_night_tomorrow_is_still_this_morning(station: Station) -> None:
    station.at(0, 30, day=24)
    assert station.say("разбуди меня завтра в семь") == "Разбужу сегодня в семь утра."
    assert station.say("разбуди меня послезавтра в семь") == (
        "Разбужу в пятницу, двадцать пятого декабря, в семь утра.")
    station.at(5, 0, day=25)
    assert station.say("разбуди меня завтра в семь") == "Разбужу завтра в семь утра."


def test_an_alarm_that_comes_again_does_so(station: Station) -> None:
    station.say("разбуди меня по будням в семь")  # On a Wednesday evening.
    station.run()
    station.heard = ["стоп"]
    station.at(7, 0, day=24)
    until(lambda: station.rung and not station.alarms.ringing)
    assert station.say("какие будильники стоят") == "Разбужу по будням в семь утра."
    assert set(station.alarms.due.values()) == {datetime(2026, 12, 25, 7).timestamp()}
    station.closing.set()
    station.at(12, 0, day=26)  # It was off on Friday, and there is none on Saturday.
    station.alarms = station.started()
    assert set(station.alarms.due.values()) == {datetime(2026, 12, 28, 7).timestamp()}
    assert station.say("отмени будильник") == "Будильник по будням в семь утра отменён."


@pytest.mark.parametrize(("said", "minutes", "answer"), [
    ("дай поспать", 10, "Хорошо, разбужу через десять минут."),
    ("Вега, ещё 5 минуточек", 5, "Хорошо, разбужу через пять минут."),
    ("отстань ещё пять минут", 5, "Хорошо, разбужу через пять минут."),
    ("ну всё всё ещё десять минут и встаю", 10, "Хорошо, разбужу через десять минут."),
    ("разбуди попозже", 10, "Хорошо, разбужу через десять минут."),
    ("разбуди меня через полчаса", 30, "Хорошо, разбужу через тридцать минут."),
    ("переведи будильник на восемь утра", 60, "Разбужу сегодня в восемь утра.")])
def test_whoever_is_woken_may_sleep_a_little_longer(
    station: Station, said: str, minutes: int, answer: str,
) -> None:
    station.say("разбуди меня каждый день в семь")
    station.at(7, 0, day=24)
    assert station.alarms.ringing and station.say(said) == answer
    assert not station.alarms.ringing and station.silenced == [0]
    assert sorted(station.alarms.due.values()) == [
        station.wall + minutes * 60, datetime(2026, 12, 25, 7).timestamp()]


def test_how_long_until_it_and_how_loud(station: Station) -> None:
    assert station.say("сколько осталось до будильника") == NONE
    station.say("поставь будильник на семь")
    assert station.say("сколько осталось до будильника") == (
        "До будильника восемь часов сорок пять минут.")
    assert station.alarms.loudest == 7
    for said, level in (("поставь громкость будильника на пять", 5),
                        ("измени громкость будильника на 10", 10), ("будильник потише", 9),
                        ("громкость будильника на максимум", 10), ("сделай будильник тише", 9),
                        ("какая громкость будильника", 9)):
        assert station.say(said).startswith("Громкость будильника ")
        assert station.alarms.loudest == station.started().loudest == level
    assert "от одного до десяти" in station.say("поставь громкость будильника на двадцать")
    assert station.say("поставь стандартный звук будильника") == "На будильнике стандартный звук."
    assert len(station.alarms.alarms()) == 1


def test_the_only_alarm_can_be_moved(station: Station) -> None:
    station.say("поставь будильник на восемь утра по будням")
    assert station.say("перенеси будильник на девять") == "Разбужу по будням в девять утра."
    assert len(station.alarms.due) == 1
    station.say("поставь будильник на семь")
    assert station.say("переведи будильник на десять").endswith(" Какой перенести?")
    assert len(station.alarms.due) == 2
    # The reply ends the phrase.
    assert station.say("переведи будильник на десять который на семь") == (
        "Разбужу завтра в десять утра.")
    assert station.say("какие будильники стоят") == (
        "Разбужу по будням в девять утра; завтра в десять утра.")


@pytest.mark.parametrize("said, answer, left", [
    ("отмени вечерний будильник", "Будильник сегодня в одиннадцать вечера отменён.", [7, 9]),
    ("отмени ближайший будильник", "Будильник сегодня в одиннадцать вечера отменён.", [7, 9]),
    ("отмени утренние будильники", "Разбужу сегодня в одиннадцать вечера; завтра в семь утра; "
     "послезавтра в девять утра. Какой отменить?", [23, 7, 9]),
    ("перенеси вечерний будильник на десять тридцать вечера",
     "Разбужу сегодня в десять тридцать вечера.", [22, 7, 9]),
    ("отмени ночной будильник", "Будильник сегодня в одиннадцать вечера отменён.", [7, 9]),
    ("отмени дневной будильник", "Такого будильника нет. Разбужу сегодня в одиннадцать вечера; "
     "завтра в семь утра; послезавтра в девять утра.", [23, 7, 9])])
def test_an_alarm_is_named_by_its_part_of_the_day(
    station: Station, said: str, answer: str, left: list[int],
) -> None:
    for each in ("на семь", "на послезавтра на девять", "на сегодня на одиннадцать вечера"):
        station.say(f"поставь будильник {each}")
    assert station.say(said) == answer
    assert [at.hour for at in station.alarms.alarms().values()] == left


def test_an_alarm_may_be_wanted_as_the_last_one_was(station: Station) -> None:
    for said in ("разбуди меня завтра как обычно", "поставь такой же будильник"):
        assert station.say(said) == alarms.WHEN  # Nobody knows yet when that is.
    station.say("разбуди меня в семь тридцать")
    station.alarms.due = {}  # It has rung.
    for said in ("разбуди меня послезавтра так же", "поставь такой же будильник на послезавтра",
                 "разбуди меня послезавтра в то же время"):
        assert station.say(said) == "Разбужу послезавтра в семь тридцать утра."
    assert station.say("разбуди меня завтра так же в девять") == "Разбужу завтра в девять утра."


@pytest.mark.parametrize(("said", "answer"), [
    ("перенеси будильник с семи на восемь", "завтра в восемь утра"),
    ("перенеси будильник с семи утра на шесть сорок", "завтра в шесть сорок утра"),
    ("перенеси будильник с семи часов на послезавтра на девять", "послезавтра в девять утра"),
    ("перенеси будильник с семи на час дня завтра", "завтра в час дня"),
    ("перенеси семичасовой будильник на восемь", None),  # What nobody here knows.
    ("сдвинь будильник на семь на полчаса", "завтра в семь тридцать утра"),
    ("сдвинь будильник на семь на десять минут раньше", "завтра в шесть пятьдесят утра"),
    ("перенеси завтрашний будильник на час позже", "завтра в восемь утра"),
    ("разбуди меня завтра на час раньше", "завтра в шесть утра"),
    ("передвинь будильник по выходным на полчаса раньше", "по выходным в девять тридцать утра"),
    ("перенеси будильник с десяти на одиннадцать", "по выходным в одиннадцать утра")])
def test_one_of_several_is_moved(station: Station, said: str, answer: str | None) -> None:
    station.say("поставь будильник на семь")
    station.say("поставь будильник на десять по выходным")
    before = station.alarms.due
    assert station.alarms.said(said) == (answer and f"Разбужу {answer}.")
    assert len(station.alarms.due) == 2 and (station.alarms.due == before) == (answer is None)


@pytest.mark.parametrize(("stands", "said", "answer", "count"), [
    ("на семь", "разбуди меня на час раньше", "завтра в шесть утра", 1),
    ("на семь", "измени время будильника на два часа", "завтра в девять утра", 1),
    ("на семь", "измени время будильника на два часа дня", "завтра в два дня", 1),
    ("на субботу на десять", "перенеси будильник на девять",
     "в субботу, двадцать шестого декабря, в девять утра", 1),
    ("на субботу на десять", "перенеси будильник на воскресенье",
     "в воскресенье, двадцать седьмого декабря, в десять утра", 1),
    ("каждый день на семь", "разбуди меня завтра на час позже", "завтра в восемь утра", 2),
    ("каждый день на семь", "перенеси будильник на девять по выходным",
     "по выходным в девять утра", 1),
    ("каждый понедельник на семь", "перенеси будильник на вторник на восемь",
     "каждый вторник в восемь утра", 1)])
def test_the_only_alarm_keeps_what_is_not_named(
    station: Station, stands: str, said: str, answer: str, count: int,
) -> None:
    station.say(f"поставь будильник {stands}")
    assert station.say(said) == f"Разбужу {answer}."
    assert len(station.alarms.due) == count


def test_the_last_alarm_is_the_one_that_was_set_last(station: Station) -> None:
    station.say("поставь будильник на девять")
    station.say("поставь будильник на семь")
    assert station.say("перенеси последний будильник в восемь") == "Разбужу завтра в восемь утра."
    station.say("поставь таймер на пять минут")
    assert station.say("перенеси последний будильник на полчаса раньше") == (
        "Разбужу завтра в семь тридцать утра.")
    assert station.say("отмени последний будильник") == (
        "Будильник завтра в семь тридцать утра отменён.")
    station.say("разбуди меня в шесть и в шесть десять")
    # Two that were asked for at once are both meant.
    assert station.say("отмени последний будильник") == (
        "Будильники завтра в шесть утра и завтра в шесть десять утра отменены.")
    assert station.say("какие будильники") == "Разбужу завтра в девять утра."
    station.alarms = station.started()  # Nobody knows any more, but one is there.
    assert station.say("отмени последний будильник") == "Будильник завтра в девять утра отменён."


def test_what_has_passed_is_no_time_to_move_an_alarm_to(station: Station) -> None:
    station.say("поставь будильник на одиннадцать вечера")
    assert station.say("перенеси будильник на час раньше") == "Это время уже прошло."
    assert station.say("какие будильники стоят") == "Разбужу сегодня в одиннадцать вечера."
    station.say("отмени будильник")
    assert station.say("разбуди меня на час раньше") == "На этой станции будильников нет."


def test_an_alarm_that_comes_again_is_moved_on_its_own_days(station: Station) -> None:
    station.at(22, 0, day=25)  # A Friday.
    station.say("поставь будильник на восемь по будням")
    station.say("поставь будильник на каждый вторник на шесть")
    assert station.say("перенеси будильник с восьми на девять").endswith("по будням в девять утра.")
    assert station.say("перенеси будильник с шести на семь").endswith("каждый вторник в семь утра.")
    assert sorted(datetime.fromtimestamp(due) for due in station.alarms.due.values()) == [
        datetime(2026, 12, 28, 9), datetime(2026, 12, 29, 7)]
    # Only on that day, and all the others stay.
    assert station.say("перенеси будильник в понедельник на час раньше") == (
        "Разбужу в понедельник, двадцать восьмого декабря, в восемь утра.")
    assert station.say("какие будильники стоят") == (
        "Разбужу в понедельник, двадцать восьмого декабря, в восемь утра; "
        "каждый вторник в семь утра; по будням в девять утра, начиная со вторника, двадцать "
        "девятого декабря.")


def test_an_alarm_keeps_its_time_of_day_when_the_clocks_change(
    station: Station, monkeypatch: Any,
) -> None:
    monkeypatch.setenv("TZ", "Europe/Belgrade")
    time.tzset()
    try:
        station.wall = datetime(2027, 3, 27, 23, 0).timestamp()  # Summer time begins at two.
        station.say("разбуди меня в семь")
        (due,) = station.alarms.due.values()
        assert datetime.fromtimestamp(due) == datetime(2027, 3, 28, 7, 0)
        assert due - station.wall == 7 * 3600
    finally:
        monkeypatch.undo()
        time.tzset()


def test_alarms_are_named_and_cancelled(station: Station) -> None:
    assert station.say("какие будильники стоят") == NONE
    assert station.say("отмени будильник") == NONE
    assert station.say("отмени будильник на семь") == NONE
    station.say("поставь будильник на восемь")
    station.say("поставь будильник на семь")
    station.say("поставь будильник на семь")  # Said twice, it is still one.
    both = "Разбужу завтра в семь утра и в восемь утра."
    assert station.say("на какое время стоит будильник") == both
    assert station.say("отмени будильник") == both + " Какой отменить?"
    assert station.say("отмени будильник на девять") == "Такого будильника нет. " + both
    # A reply to that question ends the phrase.
    assert station.say("отмени будильник на семь") == "Будильник завтра в семь утра отменён."
    assert station.say("отмени тот будильник") == "Будильник завтра в восемь утра отменён."
    station.say("поставь будильник на семь")
    station.say("поставь будильник на восемь")
    assert station.say("отмени будильник все") == "Все будильники отменены."
    assert station.started().due == {}


@pytest.mark.parametrize(("said", "answer", "left"), [
    ("отмени будильник на семь и на восемь",
     "Будильники завтра в семь утра и завтра в восемь утра отменены.", "ds"),
    ("отмени будильники на семь и восемь",
     "Будильники завтра в семь утра и завтра в восемь утра отменены.", "ds"),
    ("отмени будильники на восемь и на девять",
     "Будильник завтра в восемь утра отменён. На девять его нет.", "7ds"),
    ("отмени все будильники кроме семи",
     "Будильники завтра в восемь утра, по будням в девять тридцать утра и по выходным в "
     "одиннадцать утра отменены.", "7"),
    ("отмени все будильники кроме девяти тридцати",
     "Будильники завтра в семь утра, завтра в восемь утра и по выходным в одиннадцать утра "
     "отменены.", "d"),
    ("выключи все будильники кроме будильника на восемь",
     "Будильники завтра в семь утра, по будням в девять тридцать утра и по выходным в "
     "одиннадцать утра отменены.", "8"),
    ("отмени все будильники кроме первого", "Будильники завтра в восемь утра, по будням в девять "
     "тридцать утра и по выходным в одиннадцать утра отменены.", "7"),
    ("удали все будильники кроме семи и восьми", "Будильники по будням в девять тридцать утра и "
     "по выходным в одиннадцать утра отменены.", "78"),
    ("отмени все будильники кроме выходных", "Будильники завтра в семь утра, завтра в восемь утра "
     "и по будням в девять тридцать утра отменены.", "s"),
    ("отмени все будильники до десяти", "Будильники завтра в семь утра, завтра в восемь утра и "
     "завтра в девять тридцать утра отменены.", "ds"),  # «По будням» stands for the next days.
    ("отмени все будильники кроме шести", "Такого будильника нет. Разбужу завтра в семь утра и "
     "в восемь утра; по будням в девять тридцать утра; по выходным в одиннадцать утра.",
     "78ds")])
def test_several_are_cancelled_or_all_but_some(
    station: Station, said: str, answer: str, left: str,
) -> None:
    for each in ("на семь", "на восемь", "на девять тридцать по будням",
                 "на одиннадцать по выходным"):
        station.say(f"поставь будильник {each}")
    assert station.say(said) == answer
    names = {(7, 0): "7", (8, 0): "8", (9, 30): "d", (11, 0): "s"}
    assert "".join(names[at.hour, at.minute] for at in station.alarms.alarms().values()) == left


def test_only_the_alarms_of_the_days_that_were_named_are_cancelled(station: Station) -> None:
    """Now it is Wednesday evening."""
    for said in ("на семь", "на субботу на десять", "на следующую среду на девять"):
        station.say(f"поставь будильник {said}")
    assert station.say("отмени все будильники на следующих выходных").startswith(
        "Такого будильника нет. ")
    station.say("поставь будильник на шесть по выходным")
    assert station.say("отмени все будильники на выходные") == (
        "Будильники в субботу, двадцать шестого декабря, в шесть утра и в субботу, двадцать "
        "шестого декабря, в десять утра отменены.")
    # The one that comes again does not on Sunday, either.
    assert station.say("какие будильники стоят") == (
        "Разбужу завтра в семь утра; в среду, тридцатого декабря, в девять утра; по выходным в "
        "шесть утра, начиная с субботы, второго января.")
    assert station.say("отмени все будильники на этой неделе") == (
        "Будильник завтра в семь утра отменён.")
    assert station.say("отмени все будильники на следующей неделе") == (
        "Будильники в среду, тридцатого декабря, в девять утра и в субботу, второго января, в "
        "шесть утра отменены.")


def test_an_alarm_is_cancelled_only_for_the_day_that_was_named(station: Station) -> None:
    station.say("поставь будильник на девять по выходным")
    for said in ("отмени будильник на завтра", "отмени все будильники на завтра",
                 "отмени завтрашний будильник"):
        assert station.say(said).startswith("Такого будильника нет. ")
    station.say("поставь будильник на семь по будням")
    assert station.say("отмени все будильники на завтра") == "Будильник завтра в семь утра отменён."
    assert station.say("какие будильники стоят") == (
        "Разбужу по будням в семь утра, начиная с пятницы, двадцать пятого декабря; по выходным "
        "в девять утра.")
    assert station.say("отмени будильник по будням").startswith("Будильник по будням в семь утра")
    assert len(station.alarms.due) == 1


@pytest.mark.parametrize(("said", "answer", "rings"), [
    ("отмени все будильники до понедельника", "до понедельника", "28"),
    ("отмени будильник на семь до двадцать восьмого декабря", "до двадцать восьмого декабря", "28"),
    ("отмени все будильники до воскресенья включительно", "до воскресенья включительно", "28"),
    ("отмени все будильники до конца недели", "до конца недели", "28"),
    ("отмени все будильники всю неделю", "всю неделю", "31"),
    ("отмени будильник на три дня", "три дня", "27"),
    ("отмени все будильники на выходные", "на выходные", "24 25 28"),
    ("отмени все будильники в субботу", "в субботу", "24 25 27"),
    ("отмени будильник на субботу", "в субботу", "24 25 27"),
    ("отмени все будильники на следующую неделю", "на следующей неделе", "24 25 26 27 04"),
    ("отмени все будильники на завтра и послезавтра", "завтра и послезавтра", "26")])
def test_what_comes_again_is_left_out_only_for_a_while(station: Station, said: str, answer: str,
                                                       rings: str) -> None:
    """Not for ever: «не буди меня до понедельника»."""
    station.say("разбуди меня каждый день в семь")
    assert station.say(said) == f"Хорошо, {answer} не разбужу."
    assert " ".join(f"{at:%d}" for at in station.alarms.alarms().values()) == rings


def test_a_day_without_the_last_alarm_is_one_without_the_others(station: Station) -> None:
    station.say("разбуди меня по будням в семь")
    station.say("разбуди меня по выходным в девять")
    assert station.say("отмени последний будильник на завтра") == "Хорошо, завтра не разбужу."
    assert {at.strftime("%d %H") for at in station.alarms.alarms().values()} == {"25 07", "26 09"}


def test_what_is_behind_a_while_without_alarms_stays(musical: Station) -> None:
    assert musical.say("отмени все будильники до понедельника") == NONE
    musical.say("разбуди меня в понедельник в девять")
    assert musical.say("отмени все будильники до понедельника") == (
        "Такого будильника нет. Разбужу в понедельник, двадцать восьмого декабря, в девять утра.")
    musical.say("отмени все будильники")
    musical.say("поставь будильник на два дня")  # That is at two, and not for two days.
    assert musical.say("отмени будильник на два дня") == "Будильник завтра в два дня отменён."
    musical.say("разбуди меня каждый день в семь под радио маяк")
    musical.say("отмени все будильники на выходные")
    assert musical.say("какие будильники стоят").count(" под ") == 3


@pytest.mark.parametrize(("said", "answer", "count"), [
    ("разбуди меня до пятницы в семь",
     "каждый день до пятницы, двадцать пятого декабря, включительно в семь утра", 2),
    ("разбуди меня всю неделю в семь",
     "каждый день до тридцатого декабря включительно в семь утра", 7),
    ("поставь будильник на семь на всю неделю",
     "каждый день до тридцатого декабря включительно в семь утра", 7),
    ("разбуди меня по будням в семь до десятого января",
     "по будням до десятого января включительно в семь утра", 12)])
def test_an_alarm_may_come_to_an_end(station: Station, said: str, answer: str, count: int) -> None:
    assert station.say(said) == f"Разбужу {answer}."
    for _ in range(count):
        [(key, due)] = station.alarms.due.items()
        station.wall = due + 1
        station.alarms.over({key})
    assert not station.alarms.due


def test_it_is_told_how_long_until_an_alarm_after_the_holidays(station: Station) -> None:
    station.wall = datetime(2026, 12, 31, 20, 0).timestamp()
    station.say("разбуди меня одиннадцатого января в семь утра")
    assert station.say("сколько осталось до будильника") == (
        "До будильника десять дней одиннадцать часов.")
    assert moments.length(275 * 86400) == "275 дней"


@pytest.mark.parametrize("said", [
    "стоп", "хватит", "дай поспать", "ещё пять минут", "включи свет", ""])
def test_everything_else_is_left_to_the_hub(station: Station, said: str) -> None:
    station.say("поставь будильник на семь")
    assert station.alarms.said(said) is None
    assert len(station.alarms.due) == 1


def test_only_what_is_on_disk_is_called_set(station: Station) -> None:
    station.path = station.path.parent / "gone" / "kitchen.json"
    station.alarms = station.started()
    assert station.say("разбуди меня в семь") == "Не могу сохранить будильник, он не поставлен."
    assert station.alarms.due == {} and station.logged[0] == "not saved"
    station.say("поставь таймер на минуту")
    assert len(station.alarms.due) == 1  # A timer rings all the same.


def test_a_restart_loses_nothing_that_can_still_ring(station: Station) -> None:
    station.say("разбуди меня в семь")
    station.say("поставь таймер на минуту")
    station.at(7, 40, day=24)
    station.alarms = station.started()
    assert station.alarms.ringing and len(station.alarms.due) == 1  # The timer is long over.
    assert station.logged == ["came due too long ago"]
    station.at(8, 1, day=24)
    assert not station.started().ringing


@pytest.mark.parametrize("content", ["", "{", "[]", '{"a": "x"}', '{"a": null}'])
def test_a_broken_file_does_not_stop_the_program(station: Station, content: str) -> None:
    station.path.write_text(content)
    assert station.started().due == {} and station.logged == ["unreadable"]


def test_it_rings_until_somebody_says_stop(station: Station) -> None:
    station.say("разбуди меня в семь")
    station.say("разбуди меня в восемь")
    station.run()
    time.sleep(0.3)
    assert station.rung == []
    station.heard = ["да", "", "ну хватит"]
    station.at(7, 0, day=24)
    until(lambda: not station.alarms.ringing)
    time.sleep(0.3)
    assert 2 <= len(station.rung) <= 5 and station.logged == ["ringing", "stopped"]
    assert station.silenced == [len(station.rung)]
    assert len(station.started().due) == 1  # The one at eight still stands.


@pytest.mark.parametrize("said", [
    "стоп", "сток", "Вега, стоп.", "хватит", "ну всё, хватит", "выключи", "vega выключи",
    "выключи будильник", "отмени таймер", "останови сигнал"])
def test_what_ends_a_ring(station: Station, said: str) -> None:
    station.over()
    assert station.say(said) == "" and not station.alarms.ringing
    assert station.say("стоп") == ""  # The same word, once more through the hub.


@pytest.mark.parametrize("said", [
    "да", "", "выключи свет", "вега выключи свет на кухне", "сколько времени", "стопка",
    "остановка"])
def test_what_does_not_end_a_ring(station: Station, said: str) -> None:
    station.over()
    assert station.alarms.said(said) is None and station.alarms.ringing


def test_stop_belongs_to_the_hub_again_soon_after_a_ring(
    station: Station, monkeypatch: Any,
) -> None:
    station.over()
    station.say("стоп")
    monkeypatch.setattr(alarms, "ECHO_S", 0.0)
    assert station.alarms.said("стоп") is None


def test_its_light_and_ear_are_ready_when_it_begins(station: Station) -> None:
    station.say("разбуди меня в семь")
    station.run()
    station.wall = datetime(2026, 12, 24, 6, 59, 40).timestamp()
    time.sleep(0.3)
    assert station.attentive == []
    station.wall += 10
    until(lambda: station.attentive)
    time.sleep(0.1)
    assert station.attentive == [True] and station.rung == []
    station.heard = ["", "стоп"]
    station.wall += 10
    until(lambda: len(station.attentive) > 1)
    rung = len(station.rung)
    assert station.attentive == [True, False] and 1 <= rung <= 3
    station.say("поставь таймер на пять секунд")
    until(lambda: len(station.attentive) > 2)
    station.say("отмени таймер")
    until(lambda: len(station.attentive) > 3)
    assert len(station.rung) == rung


def test_an_alarm_is_told_apart_from_a_timer_which_is_loud_at_once(station: Station) -> None:
    station.say("разбуди меня в семь")
    station.heard = ["", "", ""]
    station.run()
    station.at(7, 0, day=24)
    until(lambda: len(station.rung) > 2)
    alone = station.rung[:3]
    assert None not in alone and alone == sorted(alone, key=float)  # type: ignore[arg-type]
    station.over()
    rung = len(station.rung)
    until(lambda: len(station.rung) > rung + 1)
    assert station.rung[-1] is None


def test_it_never_rings_for_ever(station: Station, monkeypatch: Any) -> None:
    monkeypatch.setattr(alarms, "RING_S", 0.3)
    station.over()
    station.run()
    until(lambda: json.loads(station.path.read_text()) == {})
    assert station.rung and station.logged == ["ringing", "nobody stopped it"]


def test_a_failing_player_or_recognizer_does_not_end_a_ring(station: Station) -> None:
    station.broken = True
    station.over()
    station.run()
    until(lambda: len(station.rung) > 2)
    station.broken = False
    station.heard = [TimeoutError(), OSError(), "хватит"]
    until(lambda: not station.alarms.ringing)


def test_a_word_is_heard_in_the_middle_of_a_ring(station: Station) -> None:
    over = threading.Event()
    station.alarms.play = lambda seconds: over.wait(3)  # Real ones last for nine seconds.
    station.alarms.silence = over.set
    station.heard = ["", "да", "стоп"]
    station.over()
    station.run()
    until(lambda: station.logged)
    assert over.wait(2) and station.logged == ["ringing", "stopped"]


def test_the_next_one_is_listened_to_as_well(station: Station, monkeypatch: Any) -> None:
    monkeypatch.setattr(alarms, "PAUSE_S", 0.5)
    lately: list[float] = []
    station.alarms.hear = lambda seconds: lately.append(seconds) or ""
    station.over()
    station.run()
    until(lambda: len(lately) > 3)
    station.say("стоп")
    time.sleep(0.2)
    asked = len(lately)
    station.over()  # Before the pause after the first one is over.
    until(lambda: len(lately) > asked)
    assert lately[asked] < 0.15 < lately[asked - 1] + 0.05
    station.alarms.hear = lambda seconds: "стоп"
    until(lambda: not station.alarms.ringing)
    # On a slow machine the first ring was over by then, and the next one is told of, too.
    assert [each for each in station.logged if each != "ringing"] == [
        "stopped by a phrase", "stopped"]


def test_nobody_is_overheard_who_talks_with_it(station: Station) -> None:
    station.talking = True
    station.heard = ["стоп"]
    station.over()
    station.run()
    until(lambda: station.rung)
    time.sleep(0.3)
    assert station.alarms.ringing and station.heard
    station.talking = False
    until(lambda: not station.alarms.ringing)


def test_the_next_ring_does_not_wait_for_a_slow_recognizer(station: Station) -> None:
    answers = threading.Event()
    station.alarms.hear = lambda seconds: "выключи будильник" if answers.wait(5) else ""
    station.over()
    station.run()
    until(lambda: len(station.rung) > 3)
    assert station.silenced == []
    answers.set()
    until(lambda: not station.alarms.ringing)
    until(lambda: station.silenced)  # In the middle of the ring that has begun meanwhile.


def test_a_ring_that_cannot_sound_is_not_tried_again_at_once(
    station: Station, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(alarms, "PAUSE_S", 0.2)
    station.over()
    station.run()
    time.sleep(0.9)  # On a Mini 1 that plays music the card is taken, and it ends at once.
    assert 3 <= len(station.rung) <= 5


def test_a_ring_waits_for_a_phrase_but_not_for_ever(station: Station, monkeypatch: Any) -> None:
    monkeypatch.setattr(alarms, "PHRASE_S", 0.4)
    station.talking = True
    station.over()
    station.run()
    until(lambda: station.rung)
    time.sleep(0.2)
    assert len(station.rung) == 1
    until(lambda: len(station.rung) > 1)  # Stuck, that flag must not silence an alarm.


SEVEN = "Разбужу завтра в семь утра"


@pytest.mark.parametrize(("said", "answer"), [
    ("разбуди меня в семь под радио", f"{SEVEN} под радио Европа плюс."),
    ("разбуди меня под радио в семь", f"{SEVEN} под радио Европа плюс."),
    ("Вега, разбуди меня, пожалуйста, завтра под Радио Маяк в семь утра",
     f"{SEVEN} под Радио Маяк."),
    ("поставь будильник на семь тридцать по будням с джазом",
     "Разбужу по будням в семь тридцать утра под Радио JAZZ."),
    ("поставь будильник на семь под наше радио", f"{SEVEN} под Наше Радио."),
    ("разбуди меня под радио семь в восемь", "Разбужу завтра в восемь утра под Радио 7."),
    ("разбуди меня с шумом моря в семь", f"{SEVEN} под шум моря."),
    ("поставь будильник на семь со звуком дождя", f"{SEVEN} под шум дождя."),
    ("разбуди меня музыкой в семь", f"{SEVEN} под вашу музыку."),
    ("разбуди меня песней битлз в семь", f"{SEVEN} под Битлз."),
    ("поставь музыкальный будильник на семь", f"{SEVEN} под вашу музыку."),
    ("поставь на будильник на семь радио маяк", f"{SEVEN} под Радио Маяк."),
    ("поставь радио маяк на будильник на семь", f"{SEVEN} под Радио Маяк."),
    ("разбуди меня через полчаса под джаз",
     "Разбужу сегодня в десять сорок пять вечера под Радио JAZZ."),
    ("разбуди меня в семь", f"{SEVEN}."), ("поставь обычный будильник на семь", f"{SEVEN}."),
    ("разбуди меня в семь стандартным звуком", f"{SEVEN}."),
    ("поставь будильник на семь без музыки", f"{SEVEN}."),
    ("поставь будильник на семь но без музыки", f"{SEVEN}."),
    ("разбуди меня в семь обычным звонком", f"{SEVEN}."),
    ("поставь будильник под джаз", WHEN), ("поставь музыкальный будильник", WHEN),
    # What nobody here has is refused, and no alarm is set without it.
    ("разбуди меня в семь под моцарта", NO_SUCH), ("разбуди меня под моцарта", NO_SUCH),
    ("поставь будильник на семь с песней моцарта", NO_SUCH),
    ("поставь моцарта на будильник", NO_SUCH), ("смени звук будильника", NO_SUCH),
    ("поставь другую мелодию на будильник", NO_SUCH)])
def test_an_alarm_may_play_radio_or_music(musical: Station, said: str, answer: str) -> None:
    assert musical.alarms.said(said) == answer
    assert len(musical.alarms.alarms()) == answer.startswith("Разбужу")


@pytest.mark.parametrize("said", [
    "мне к девяти на работу разбуди в семь", "поставь будильник на семь для мамы",
    "поставь будильник на семь с повтором", "поставь будильник на семь с вибрацией",
    "поставь будильник с понедельника по пятницу на семь",
    "разбуди меня под новый год в девять", "поставь будильник на семь чтобы играл джаз",
    "разбуди меня в семь тихо", "разбуди меня ласково в семь", "не ставь будильник на семь",
    "поставь будильник на семь и включи кофеварку", "разбуди меня с рассветом",
    "перенеси семичасовой будильник",
    "расскажи про будильник", "перенеси старый будильник на восемь", "что у меня на будильнике",
    "поставь на будильник повтор по будням",
    "поставь будильник на семь под названием работа", "поставь на будильник название работа",
    # Not about alarms at all.
    "включи радио", "поставь радио маяк", "какая музыка играет", "убери музыку", "верни звук",
    "включи музыку", "верни стандартный звук", "под какую музыку засыпать"])
def test_what_says_more_than_an_alarm_can_do_is_left_to_the_hub(
    musical: Station, said: str,
) -> None:
    assert musical.alarms.said(said) is None and not musical.alarms.due


def test_what_stands_changes_its_sound_or_else_the_next_ones(musical: Station) -> None:
    asks = ("какая музыка на будильнике", "какая мелодия стоит на будильнике",
            "какой звук будильника", "что играет на будильнике", "под что ты меня разбудишь")
    assert {musical.say(said) for said in asks} == {USUAL}
    nexts = "Следующие будильники будут под {}."
    assert musical.say("поставь на будильник радио маяк") == nexts.format("Радио Маяк")
    assert {musical.say(said) for said in asks} == {nexts.format("Радио Маяк")}
    assert musical.say("разбуди меня в семь") == f"{SEVEN} под Радио Маяк."
    assert musical.say("поставь обычный будильник на девять по выходным") == (
        "Разбужу по выходным в девять утра.")
    assert musical.say("какие будильники стоят") == (
        f"{SEVEN} под Радио Маяк; по выходным в девять утра.")
    both = f"{SEVEN} под Радио JAZZ; по выходным в девять утра под Радио JAZZ."
    for said in ("поставь на будильник джаз", "поставь джаз на будильник",
                 "смени музыку на будильнике на джаз", "поменяй мелодию будильника на джаз"):
        assert musical.say(said) == both
        assert {musical.say(said) for said in asks} == {both}
    assert musical.say("поставь на будильник моцарта") == NO_SUCH
    assert musical.say("разбуди меня в десять") == "Разбужу завтра в десять утра под Радио JAZZ."
    musical.alarms = musical.started()
    assert musical.say("какая музыка на будильнике") == (
        "Разбужу завтра в семь утра и в десять утра под Радио JAZZ; по выходным в девять утра под "
        "Радио JAZZ.")
    assert not any(key.startswith("alarm") and "JAZZ" in key for key in musical.alarms.due)


@pytest.mark.parametrize("said", [
    "верни обычный будильник", "верни стандартный звук будильника", "верни стандартный звук",
    "верни обычную мелодию", "поставь обычный звук на будильник", "поставь стандартный будильник",
    "убери музыку с будильника", "убери шум моря с будильника", "выключи музыку на будильнике"])
def test_the_usual_ring_comes_back_and_the_alarm_stays(musical: Station, said: str) -> None:
    musical.say("поставь на будильник джаз")
    musical.say("разбуди меня в семь под радио маяк")
    assert musical.say(said) == USUAL
    assert musical.say("какие будильники стоят") == f"{SEVEN}."
    assert musical.say("разбуди меня в восемь") == "Разбужу завтра в восемь утра."
    assert musical.say("убери музыку с будильника") == USUAL  # That was no order to cancel it.
    assert len(musical.alarms.alarms()) == 2


@pytest.mark.parametrize(("said", "answer"), [
    ("каждый день в семь под радио маяк а по выходным в девять",
     "по будням в семь утра, а по выходным в девять утра"),
    ("по будням в семь а по выходным в девять под радио маяк",
     "по будням в семь утра, а по выходным в девять утра"),
    ("в семь и в восемь под радио маяк", "завтра в семь утра и в восемь утра")])
def test_several_alarms_may_wake_with_the_same_music(
    musical: Station, said: str, answer: str,
) -> None:
    told = musical.say(f"разбуди меня {said}")
    assert told.startswith(f"Разбужу {answer} под ") and told.lower().endswith("маяк.")
    assert len([key for key in musical.alarms.due if "МАЯК" in key.upper()]) == 2
    unknown = "разбуди меня каждый день в семь под шум пилы а по выходным в девять"
    assert musical.alarms.said(unknown) is None


def test_the_last_alarm_gets_music_and_the_others_stay(musical: Station) -> None:
    musical.say("разбуди меня каждый день в шесть")
    musical.say("разбуди меня в семь")
    assert musical.say("поставь радио маяк на последний будильник") == (
        "Разбужу каждый день в шесть утра; завтра в семь утра под Радио Маяк.")
    assert musical.say("поставь шум пилы на последний будильник") == "Такого у меня нет."
    assert musical.say("поставь радио маяк на будильник").count(" под ") == 2


def test_an_alarm_with_music_is_cancelled_like_any_other(musical: Station) -> None:
    for said in ("отмени музыкальный будильник", "отмени будильник с музыкой", "убери будильник"):
        musical.say("разбуди меня в семь под джаз")
        assert musical.say(said) == "Будильник завтра в семь утра отменён."
        assert not musical.alarms.due


def test_an_alarm_that_is_moved_or_put_off_keeps_its_sound(musical: Station) -> None:
    musical.say("разбуди меня каждый день в семь под джаз")
    assert musical.say("перенеси будильник на восемь") == (
        "Разбужу каждый день в восемь утра под Радио JAZZ.")
    musical.at(8, 0, day=24)
    assert musical.alarms.wakes == ("джаз", "Радио JAZZ")
    assert musical.say("ещё пять минут") == "Хорошо, разбужу через пять минут."
    assert musical.alarms.wakes is None
    musical.wall += 300
    assert musical.alarms.wakes == ("джаз", "Радио JAZZ")
    assert musical.say("стоп") == "" and musical.alarms.wakes is None
    # The one that was put off is over with all that belonged to it.
    assert len(musical.alarms.due) == 2
    musical.say("отмени будильник")
    assert musical.started().due == {}


def test_only_the_last_sound_of_an_alarm_counts(musical: Station) -> None:
    musical.say("разбуди меня в семь под джаз")
    assert musical.say("разбуди меня в семь под радио маяк") == f"{SEVEN} под Радио Маяк."
    assert musical.say("какие будильники стоят") == f"{SEVEN} под Радио Маяк."
    assert musical.say("поставь обычный будильник на семь") == f"{SEVEN}."
    assert len(musical.alarms.due) == 1


def test_the_program_before_this_one_can_read_the_file(musical: Station) -> None:
    musical.say("разбуди меня в семь под джаз")
    kept = json.loads(musical.path.read_text())
    assert all(isinstance(due, float) for due in kept.values())
    # It knows its own entries by how they begin, and nothing else is ever due.
    assert [due for key, due in kept.items() if not key.startswith(("alarm ", "timer "))] == [
        float("inf")]


@pytest.mark.parametrize("said", ["выключи радио", "выключи песню", "останови мелодию"])
def test_what_an_alarm_plays_is_ended_like_the_ring(musical: Station, said: str) -> None:
    musical.say("разбуди меня в семь под радио")
    assert musical.alarms.said(said) is None
    musical.at(7, 0, day=24)
    assert musical.say(said) == "" and not musical.alarms.ringing
