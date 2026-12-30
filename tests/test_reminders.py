"""Reminders: when and what is understood, that it is said at that time, and what survives."""

import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from alice_mcp import moments, reminders

NONE = "На этой станции напоминаний нет."
NOW = datetime(2026, 12, 23, 15, 40)  # A Wednesday.


@pytest.mark.parametrize(("said", "what", "when", "every"), [
    # The words about the time may stand anywhere.
    ("завтра в девять утра позвонить маме", "позвонить маме", "24 9:00", ""),
    ("позвонить маме завтра в девять утра", "позвонить маме", "24 9:00", ""),
    ("мне завтра позвонить маме в девять", "позвонить маме", "24 9:00", ""),
    ("в девять утра завтра что нужно позвонить маме", "позвонить маме", "24 9:00", ""),
    ("о встрече в пять", "о встрече", "23 17:00", ""),
    # Without a part of the day it is the next such time,
    ("в семь купить хлеб", "купить хлеб", "23 19:00", ""),
    ("в три тридцать купить хлеб", "купить хлеб", "24 3:30", ""),
    ("в четыре купить хлеб", "купить хлеб", "23 16:00", ""),
    ("сегодня в девять купить хлеб", "купить хлеб", "23 21:00", ""),
    ("в девять утра купить хлеб", "купить хлеб", "24 9:00", ""),
    ("в двадцать два ноль пять выключить свет", "выключить свет", "23 22:05", ""),
    ("в полвосьмого вечера выйти", "выйти", "23 19:30", ""),
    ("без пятнадцати шесть выйти", "выйти", "23 17:45", ""),
    # and on another day one at which people are up.
    ("завтра в три забрать посылку", "забрать посылку", "24 15:00", ""),
    ("завтра в три ночи забрать посылку", "забрать посылку", "24 3:00", ""),
    ("послезавтра в семь полить цветы", "полить цветы", "25 7:00", ""),
    ("завтра вечером полить цветы", "полить цветы", "24 19:00", ""),
    ("завтра вечером в восемь полить цветы", "полить цветы", "24 20:00", ""),
    ("завтра полить цветы", "полить цветы", "24 9:00", ""),
    ("вечером полить цветы", "полить цветы", "23 19:00", ""),
    ("утром полить цветы", "полить цветы", "24 9:00", ""),
    # From now on.
    ("через минуту проверить чай", "проверить чай", "23 15:41", ""),
    ("через двадцать минут выключить духовку", "выключить духовку", "23 16:00", ""),
    ("выключить духовку через 20 минут", "выключить духовку", "23 16:00", ""),
    ("через полчаса выйти", "выйти", "23 16:10", ""),
    ("через полтора часа выйти", "выйти", "23 17:10", ""),
    ("через час выйти", "выйти", "23 16:40", ""),
    ("через два часа двадцать минут выйти", "выйти", "23 18:00", ""),
    ("через две недели заплатить", "заплатить", "6.1.2027 15:40", ""),
    ("через три дня в десять утра заплатить", "заплатить", "26 10:00", ""),
    ("через месяц заплатить", "заплатить", "23.1.2027 15:40", ""),
    # Days of the week and dates.
    ("в пятницу в десять к врачу", "к врачу", "25 10:00", ""),
    ("во вторник к врачу", "к врачу", "29 9:00", ""),
    ("в среду в шесть вечера к врачу", "к врачу", "23 18:00", ""),
    ("в среду в десять утра к врачу", "к врачу", "30 10:00", ""),
    ("тридцать первого декабря в одиннадцать вечера открыть шампанское", "открыть шампанское",
     "31 23:00", ""),
    ("5 января в 10 30 к врачу", "к врачу", "5.1.2027 10:30", ""),
    ("пятого числа заплатить за квартиру", "заплатить за квартиру", "5.1.2027 9:00", ""),
    ("двадцать девятого февраля отметить", "отметить", "29.2.2028 9:00", ""),
    # Again and again.
    ("каждый день в девять вечера выпить таблетку", "выпить таблетку", "23 21:00", "day"),
    ("каждое утро делать зарядку", "делать зарядку", "24 9:00", "day"),
    ("каждый понедельник в семь вечера вынести мусор", "вынести мусор", "28 19:00", "week"),
    ("каждую неделю в пятницу в десять полить цветы", "полить цветы", "25 10:00", "week"),
    ("каждый месяц пятого числа в десять заплатить", "заплатить", "5.1.2027 10:00", "month"),
    ("каждый год первого мая в полдень поздравить", "поздравить", "1.5.2027 12:00", "year"),
    ("первого числа каждого месяца в десять заплатить", "заплатить", "1.1.2027 10:00", "month"),
    ("каждое первое число в десять заплатить", "заплатить", "1.1.2027 10:00", "month"),
    ("по будням в девять утра выпить таблетку", "выпить таблетку", "24 9:00", "01234"),
    ("каждые выходные полить цветы", "полить цветы", "26 9:00", "56"),
    ("по понедельникам и пятницам в десять к врачу", "к врачу", "25 10:00", "04"),
    # Every so many hours, days or weeks.
    ("каждый час пить воду", "пить воду", "23 16:40", "60m"),
    ("пить воду раз в два часа", "пить воду", "23 17:40", "120m"),
    ("каждые полчаса размяться", "размяться", "23 16:10", "30m"),
    ("каждые сорок пять минут встать", "встать", "23 16:25", "45m"),
    ("каждые полтора часа встать", "встать", "23 17:10", "90m"),
    ("каждые три дня поливать цветы", "поливать цветы", "24 9:00", "3d"),
    ("раз в три дня в семь вечера поливать цветы", "поливать цветы", "23 19:00", "3d"),
    ("каждые две недели в понедельник вынести бумагу", "вынести бумагу", "28 9:00", "14d"),
    ("раз в неделю поливать цветы", "поливать цветы", "24 9:00", "week"),
    ("через каждые два часа пить воду", "пить воду", "23 17:40", "120m"),
    ("каждые семь дней полить цветы", "полить цветы", "24 9:00", "week"),
    ("раз в полгода менять фильтр", "менять фильтр", "23.6.2027 9:00", "6M"),
    ("каждые три месяца первого числа менять фильтр", "менять фильтр", "1.1.2027 9:00", "3M"),
    ("раз в два года к врачу", "к врачу", "23.12.2028 9:00", "24M"),
    ("еще раз в час дня позвонить", "еще раз позвонить", "24 13:00", ""),
    ("еще один раз в час дня позвонить", "еще один раз позвонить", "24 13:00", ""),
    ("пять раз в день пить воду", "пять раз в день пить воду", None, ""),  # But when?
    ("каждые ноль дней пить воду", "каждые ноль дней пить воду", None, ""),
    ("каждую минуту моргать", "каждую минуту моргать", None, ""),
    # A date and its day of the week are one day, with or without the month.
    ("в понедельник одиннадцатого января в девять утра к врачу", "к врачу", "11.1.2027 9:00", ""),
    ("завтра двадцать четвертого декабря в десять к врачу", "к врачу", "24 10:00", ""),
    ("в понедельник одиннадцатого в девять к врачу", "к врачу", "11.1.2027 9:00", ""),
    ("тридцать первого в одиннадцать вечера открыть шампанское", "открыть шампанское",
     "31 23:00", ""),
    ("на следующей неделе в пятницу в десять к врачу", "к врачу", "1.1.2027 10:00", ""),
    ("в следующую пятницу в десять к врачу", "к врачу", "1.1.2027 10:00", ""),
    ("в ближайшую пятницу в десять к врачу", "к врачу", "25 10:00", ""),
    ("через неделю в пятницу в десять к врачу", "к врачу", "1.1.2027 10:00", ""),
    ("через две недели в понедельник к врачу", "к врачу", "4.1.2027 9:00", ""),
    ("в следующем месяце второго числа заплатить", "заплатить", "2.1.2027 9:00", ""),
    ("двадцать пятого числа следующего месяца заплатить", "заплатить", "25.1.2027 9:00", ""),
    ("в следующем месяце заплатить", "в следующем месяце заплатить", None, ""),
    ("в выходные в десять полить цветы", "в выходные полить цветы", None, ""),  # She asks.
    # Midnight ends the day that was named, but the new year begins with it.
    ("тридцать первого декабря в двенадцать ночи поздравить", "поздравить", "1.1.2027 0:00", ""),
    ("завтра в полночь выйти", "выйти", "25 0:00", ""),
    ("первого января в двенадцать ночи поздравить", "поздравить", "1.1.2027 0:00", ""),
    ("завтра в ноль часов выйти", "выйти", "24 0:00", ""),
    # What a clock shows, in other words.
    ("завтра в десять минут восьмого выйти", "выйти", "24 7:10", ""),
    ("завтра в четверть восьмого вечера выйти", "выйти", "24 19:15", ""),
    ("в пять минут первого выйти", "выйти", "24 0:05", ""),
    ("завтра в половине первого пообедать", "пообедать", "24 12:30", ""),
    ("завтра без четверти час пообедать", "пообедать", "24 12:45", ""),
    ("без пяти минут двенадцать выйти", "выйти", "23 23:55", ""),
    ("в полночь поздравить", "поздравить", "24 0:00", ""),
    ("завтра к шести вечера купить торт", "купить торт", "24 18:00", ""),
    ("завтра подойти к пяти магазинам", "подойти к пяти магазинам", "24 9:00", ""),
    ("через час двадцать выйти", "выйти", "23 17:00", ""),
    ("через два с половиной часа выйти", "выйти", "23 18:10", ""),
    ("через пять минуток выйти", "выйти", "23 15:45", ""),
    ("через час две таблетки выпить", "две таблетки выпить", "23 16:40", ""),
    # Numbers that are no time.
    ("завтра в девять два раза отжаться", "два раза отжаться", "24 9:00", ""),
    ("зайти в два банка завтра в девять", "зайти в два банка", "24 9:00", ""),
    ("завтра в девять купить два литра молока", "купить два литра молока", "24 9:00", ""),
    ("купить хлеб на два дня завтра в девять", "купить хлеб на два дня", "24 9:00", ""),
    ("через час купить пять яиц", "купить пять яиц", "23 16:40", ""),
    # Nothing to go by.
    ("позвонить маме", "позвонить маме", None, ""), ("сегодня позвонить", "позвонить", None, ""),
    ("", "", None, ""), ("через час", "", "23 16:40", "")])
def test_when_and_what(said: str, what: str, when: str | None, every: str) -> None:
    then = None
    if when:
        day, clock = when.split()
        date = [int(n) for n in day.split(".")] + [12, 2026][day.count("."):]
        then = datetime(date[2], date[1], date[0], *(int(n) for n in clock.split(":")))
    assert moments.understood(said, NOW) == (what, then, every)


def test_so_many_hours_are_that_many_when_the_clocks_change(monkeypatch: Any) -> None:
    monkeypatch.setenv("TZ", "Europe/Belgrade")
    time.tzset()
    try:
        now = datetime(2027, 3, 27, 23, 0)
        at = moments.understood("через восемь часов", now)[1]
        assert at and at.timestamp() - now.timestamp() == 8 * 3600
    finally:
        monkeypatch.undo()
        time.tzset()


class Station:
    def __init__(self, path: Path) -> None:
        self.path, self.wall = path, NOW.timestamp()
        self.told: list[str] = []
        self.works: bool | None = True
        self.talking = False
        self.logged: list[str] = []
        self.closing = threading.Event()
        self.reminders = self.started()

    def started(self) -> reminders.Reminders:
        """The program after a (re)start: only the file is left of the one before."""
        return reminders.Reminders(self.path, self.tell, lambda: self.talking,
                                   lambda event, **fields: self.logged.append(event),
                                   self.closing, now=lambda: self.wall)

    def tell(self, text: str) -> bool | None:
        self.told.append(text)
        return self.works

    def say(self, text: str) -> str:
        answer = self.reminders.said(text)
        assert answer is not None, "left to the hub"
        return answer

    def at(self, day: int, hour: int, minute: int = 0) -> None:
        self.wall = datetime(2026, 12, day, hour, minute, 30).timestamp()


def until(done: Callable[[], object]) -> None:
    deadline = time.monotonic() + 5
    while not done():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.01)


@pytest.fixture
def station(tmp_path: Path, monkeypatch: Any) -> Iterator[Station]:
    monkeypatch.setattr(reminders, "RETRY_S", 0.05)
    station = Station(tmp_path / "kitchen.reminders.json")
    yield station
    station.closing.set()


@pytest.mark.parametrize(("said", "answer"), [
    ("Напомни мне завтра в 9:30, позвонить маме.",
     "Хорошо, напомню завтра в девять тридцать утра: позвонить маме."),
    ("поставь напоминание на вторник в десять к врачу",
     "Хорошо, напомню во вторник, двадцать девятого декабря, в десять утра: к врачу."),
    ("напоминай каждую субботу вечером полить цветы",
     "Хорошо, напомню каждую субботу в семь вечера: полить цветы."),
    ("напоминай каждый месяц первого числа в десять платить",
     "Хорошо, напомню каждый месяц первого числа в десять утра: платить."),
    ("Пожалуйста, завтра в девять напомни мне позвонить маме.",
     "Хорошо, напомню завтра в девять утра: позвонить маме."),
    ("напоминай мне каждый час пить воду", "Хорошо, напомню каждый час, кроме ночи: пить воду."),
    ("напоминай каждые шесть часов пить лекарство",
     "Хорошо, напомню каждые шесть часов: пить лекарство."),
    ("напоминай каждые две недели вынести бумагу", "Хорошо, напомню каждые две недели, "
     "в следующий раз завтра в девять утра: вынести бумагу."),
    ("напоминай раз в полгода менять фильтр", "Хорошо, напомню каждые полгода, "
     "в следующий раз в среду, двадцать третьего июня, в девять утра: менять фильтр."),
    ("напоминай раз в два года менять фильтр", "Хорошо, напомню каждые два года, "
     "в следующий раз в субботу, двадцать третьего декабря 2028 года, в девять утра: "
     "менять фильтр."),
    # «Напоминай» is more than once if no day is named.
    ("напоминай через день поливать цветы", "Хорошо, напомню каждые два дня, "
     "в следующий раз завтра в девять утра: поливать цветы."),
    ("напоминай в девять вечера выносить мусор",
     "Хорошо, напомню каждый день в девять вечера: выносить мусор."),
    ("напоминай завтра в девять позвонить маме",
     "Хорошо, напомню завтра в девять утра: позвонить маме."),
    ("напоминай через час проверить пирог",
     "Хорошо, напомню сегодня в четыре сорок дня: проверить пирог."),
    ("напомни позвонить маме", reminders.WHEN), ("напомни через час", reminders.WHAT),
    ("какие у меня напоминания", NONE), ("удали все напоминания", NONE)])
def test_it_says_what_it_has_understood(station: Station, said: str, answer: str) -> None:
    assert station.say(said) == answer
    assert len(station.reminders.due) == answer.startswith("Хорошо")


def test_the_time_may_come_first(station: Station) -> None:
    said = [station.say(said) for said in (
        "напомни через час выключить духовку", "через час напомни выключить духовку",
        "ну напомни мне через час выключить духовку")]
    assert said[0].endswith(": выключить духовку.") and len({*said}) == 1


@pytest.mark.parametrize("said", [
    "поставь будильник на семь", "какая погода", "стоп", "", "вега",
    "найди песню напомни мне о лете", "спасибо за напоминание"])
def test_everything_else_is_left_to_others(station: Station, said: str) -> None:
    assert station.reminders.said(said) is None


def test_a_reminder_is_moved_or_deleted_by_its_day(station: Station) -> None:
    station.say("напомни завтра в девять утра позвонить маме")
    station.say("напомни в пятницу в десять утра купить торт")
    assert station.say("перенеси напоминание про маму на завтра на полдень") == (
        "Хорошо, напомню завтра в двенадцать дня: позвонить маме.")
    assert station.say("перенеси напоминание").endswith("Какое перенести?")
    assert station.say("отмени напоминание на пятницу") == "Удалила напоминание: купить торт."
    assert station.say("перенеси напоминание") == "На какое время перенести?"
    assert station.say("передвинь напоминание на час дня завтра") == (
        "Хорошо, напомню завтра в час дня: позвонить маме.")
    assert station.say("отмени напоминание на завтра") == "Удалила напоминание: позвонить маме."
    assert station.say("отмени напоминание на завтра") == NONE


def test_reminders_are_listed_and_deleted(station: Station) -> None:
    station.say("напомни завтра в девять позвонить маме")
    station.say("напоминай каждый день в девять вечера выпить таблетку")
    both = ("Напомню каждый день в девять вечера: выпить таблетку; "
            "завтра в девять утра: позвонить маме.")
    assert station.say("перечисли все напоминания") == both
    assert station.say("о чем ты мне напомнишь") == both
    assert station.say("удали напоминание") == both + " Какое удалить?"
    assert station.say("удали напоминание о враче") == "Такого напоминания нет. " + both
    assert station.say("удали напоминание про таблетки") == "Удалила напоминание: выпить таблетку."
    assert station.say("отмени напоминание") == "Удалила напоминание: позвонить маме."
    station.say("напомни через час выйти")
    assert station.say("удали все напоминания") == "Все напоминания удалены."
    assert station.started().due == {}


@pytest.mark.parametrize("said", [
    "больше не напоминай пить воду", "не напоминай больше про воду", "хватит напоминать",
    "перестань напоминать мне пить воду", "не надо напоминать о воде"])
def test_she_is_told_to_remind_no_more(station: Station, said: str) -> None:
    assert station.reminders.said(said) == NONE
    station.say("напоминай каждый час пить воду")
    assert station.say(said) == "Удалила напоминание: пить воду."
    assert not station.reminders.due


def test_what_comes_every_hour_rests_at_night(station: Station) -> None:
    station.say("напоминай каждый час пить воду")
    threading.Thread(target=station.reminders.run, daemon=True).start()
    station.at(23, 16, 40)
    until(lambda: "reminded" in station.logged)
    until(lambda: [*station.started().due.values()] == [datetime(2026, 12, 23, 17, 40).timestamp()])
    station.talking = True  # Nobody could be told until it was night,
    station.at(24, 1)
    time.sleep(0.6)
    station.talking = False  # and then nobody is.
    until(lambda: [*station.started().due.values()] == [datetime(2026, 12, 24, 9, 40).timestamp()])
    assert station.told == ["Напоминаю: пить воду."]
    first = datetime(2026, 12, 23, 22, 10)
    for every, at in (("60m", "24 9:10"), ("170m", "24 9:30"), ("360m", "24 4:10"),
                      ("2d", "25 22:10")):
        day, clock = at.split()
        due = datetime(2026, 12, int(day), *map(int, clock.split(":")))
        assert moments.following(first, every, datetime(2026, 12, 23, 22, 30)) == due


def test_it_is_said_once_at_its_time_and_not_over_somebody(station: Station) -> None:
    station.say("напомни в четыре выйти")
    station.reminders = station.started()
    threading.Thread(target=station.reminders.run, daemon=True).start()
    time.sleep(0.6)
    assert station.told == []
    station.talking, station.works = True, False
    station.at(23, 16)
    time.sleep(0.6)
    assert station.told == []
    station.talking = False
    until(lambda: len(station.told) > 1)  # The station is off: it is tried until it was said.
    station.works = True
    until(lambda: station.started().due == {})
    assert set(station.told) == {"Напоминаю: выйти."} and "reminded" in station.logged


def test_what_may_have_been_heard_is_not_repeated_for_ever(station: Station) -> None:
    station.say("напомни в четыре выйти")
    station.works = None  # It sounds, but the station never confirms its end.
    station.at(23, 16)
    threading.Thread(target=station.reminders.run, daemon=True).start()
    until(lambda: station.started().due == {})
    assert len(station.told) == reminders.TRIES


def test_what_comes_again_is_said_once_after_a_long_absence(station: Station) -> None:
    station.say("напоминай каждый день в девять вечера выпить таблетку")
    station.at(30, 8)
    station.reminders = station.started()
    threading.Thread(target=station.reminders.run, daemon=True).start()
    until(lambda: "reminded" in station.logged)
    time.sleep(0.6)
    assert station.told == ["Напоминаю: выпить таблетку."]
    (due,) = station.reminders.due.values()
    assert datetime.fromtimestamp(due) == datetime(2026, 12, 30, 21, 0)
    assert station.say("какие напоминания") == (
        "Напомню каждый день в девять вечера: выпить таблетку.")


def test_the_last_day_of_a_month_stays_the_last_day() -> None:
    first = datetime(2027, 1, 31, 10)
    assert moments.following(first, "month", datetime(2027, 2, 1)) == datetime(2027, 2, 28, 10)
    assert moments.following(first, "month", datetime(2027, 3, 1)) == datetime(2027, 3, 31, 10)
