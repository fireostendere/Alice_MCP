"""The moon: its phase is computed here, and compared with the table of F. Espenak, NASA's GSFC."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest

from alice_mcp import moon


@pytest.fixture
def belgrade(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    with monkeypatch.context() as local:
        local.setenv("TZ", "CET-1CEST,M3.5.0,M10.5.0/3")
        time.tzset()
        yield
    time.tzset()


@pytest.mark.parametrize("kind, at", [
    (0, "2001-01-24 13:07"), (0, "2018-04-16 01:57"), (0, "2025-12-20 01:43"),
    (1, "2001-01-02 22:31"), (1, "2025-12-27 19:10"),
    (2, "2001-01-09 20:24"), (2, "2025-12-04 23:14"),
    (3, "2001-01-16 12:35"), (3, "2006-03-22 19:10"), (3, "2015-03-13 17:48")])
def test_a_phase_begins_when_the_table_says_so(kind: int, at: str) -> None:
    told = datetime.fromisoformat(at).replace(tzinfo=UTC)
    number = moon.last(told + timedelta(hours=1))
    assert number % 4 == kind
    assert abs(moon.quarter(number) - told) < timedelta(minutes=6)
    assert moon.last(told - timedelta(hours=1)) == number - 1


@pytest.mark.parametrize("said, told", [
    ("какая сейчас луна", "Убывающая луна, последняя четверть, освещена наполовину. "
                          "Новолуние 7 января, в четверг, через 8 дней."),
    ("какая будет луна на новый год", "Убывающая луна, освещена на 31 процент. "
                                      "Новолуние 7 января, в четверг, через 8 дней."),
    ("в какой фазе луна десятого января", "Растущая луна, освещена на 8 процентов. "
                                          "Полнолуние 22 января, в пятницу, через 23 дня."),
    ("какая луна вечером", "Убывающая луна, последняя четверть, освещена наполовину. "
                           "Новолуние 7 января, в четверг, через 8 дней."),
    ("какая луна в пятницу", "Убывающая луна, освещена на 31 процент. "
                             "Новолуние 7 января, в четверг, через 8 дней."),
    ("луна растёт или убывает завтра", "Убывающая луна, освещена на 40 процентов. "
                                       "Новолуние 7 января, в четверг, через 8 дней."),
    ("фаза луны двадцать второго января", "Полнолуние."),
    ("скажи когда следующее полнолуние", "Полнолуние 22 января, в пятницу, через 23 дня."),
    ("скоро ли у нас будет полнолуние", "Полнолуние 22 января, в пятницу, через 23 дня."),
    ("сколько дней до полнолуния", "Полнолуние 22 января, в пятницу, через 23 дня."),
    ("когда новая луна", "Новолуние 7 января, в четверг, через 8 дней."),
    ("сегодня полнолуние", "Нет, полнолуние 22 января, в пятницу, через 23 дня."),
    *((said, None) for said in (
        "луна", "полная луна", "включи полная луна", "что такое луна", "почему луна светит",
        "какая луна у марса", "какая температура на луне", "сколько лететь до луны",
        "какая сегодня красивая луна", "какая сегодня погода", "когда новый год", ""))])
def test_what_somebody_wants_to_know_about_the_moon(
    belgrade: None, said: str, told: str | None,
) -> None:
    assert moon.answer(said, datetime(2026, 12, 30, 21, 5)) == told


def test_on_the_day_itself_it_is_today(belgrade: None) -> None:
    for hour in 0, 23:  # Before and after 02:28 there.
        now = datetime(2026, 12, 24, hour, 50)
        assert moon.answer("когда полнолуние", now) == "Полнолуние сегодня."
        assert moon.answer("сегодня полнолуние", now) == "Да, сегодня."
        assert moon.answer("какая сегодня луна", now) == "Полнолуние."
        assert moon.answer("завтра полнолуние", now) == (
            "Нет, полнолуние сегодня.")
    assert moon.answer("завтра полнолуние", datetime(2026, 12, 23, 9)) == "Да, завтра."
    assert moon.answer("какая луна", datetime(2026, 12, 25, 9)) == (
        "Убывающая луна, освещена на 98 процентов. Новолуние 7 января, в четверг, через 13 дней.")
