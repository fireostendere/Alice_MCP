"""The last seconds of the year: which words ask for them, and when they are due."""

import time
from datetime import datetime
from pathlib import Path
from threading import Event, Thread
from typing import Any

import pytest

from alice_mcp import countdown, reminders


@pytest.mark.parametrize("wish, words", [
    ("year", "начни обратный отсчет до нового года"),
    ("year", "сделай нам обратный отсчет к новому году"),
    ("year", "обратный отчет до нового года"), ("year", "включи отсчет до полуночи"),
    ("year", "посчитай секунды до нового года"), ("year", "отсчитай с нами до нового года"),
    ("year", "отсчитай последние десять секунд до нового года"),
    ("year", "поздравь нас в полночь"), ("year", "поздравь всех с новым годом в двенадцать ночи"),
    ("now", "начни обратный отсчет"), ("now", "сделай обратный отсчет с десяти"),
    ("now", "посчитай от десяти до одного"),
    ("off", "отмени обратный отсчет"), ("off", "не надо обратный отсчет до нового года"),
    (None, "сколько секунд до нового года"), (None, "поздравь нас с новым годом"),
    (None, "сколько осталось до нового года"), (None, "посчитай сколько будет два плюс два"),
    (None, "напомни в полночь поздравить маму"), (None, "отмени будильник"),
])
def test_what_asks_for_it(wish: str | None, words: str) -> None:
    assert countdown.asked(words) == (wish and (wish, False))
    if wish:
        assert countdown.asked(f"{words} во всех комнатах") == (wish, True)


def test_it_is_kept_like_a_reminder(tmp_path: Path) -> None:
    clock, closing = datetime(2026, 12, 30, 20).timestamp(), Event()
    told: list[Any] = []

    def count(at: float) -> bool:
        told.append(datetime.fromtimestamp(at))
        closing.set()
        return True

    def started() -> reminders.Reminders:
        return reminders.Reminders(tmp_path / "kitchen.json", told.append, lambda: False,
                                   lambda event, **fields: None, closing, lambda: clock, count)

    kept = started()
    assert kept.counts(True) and kept.counts(True) and len(kept.due) == 1
    assert kept.said("какие у меня напоминания") == (
        f"Напомню завтра в одиннадцать пятьдесят девять вечера: {countdown.WHAT}.")
    assert kept.counts(False) and not kept.due
    assert kept.counts(True)
    kept, clock = started(), datetime(2026, 12, 31, 23, 59, 41).timestamp()  # After a restart.
    kept.run()
    assert told == [datetime(2027, 1, 1)] and not kept.due


@pytest.mark.parametrize(("late", "tries"), [(0, 3), (50, 3), (90, 0), (3 * 3600, 0)])
def test_nobody_is_woken_by_a_new_year_that_has_begun(
    tmp_path: Path, late: float, tries: int,
) -> None:
    """A station that cannot be reached at midnight says nothing when it is back at three."""
    began, came = time.monotonic(), datetime(2026, 12, 31, 23, 59, 40).timestamp() + late
    closing, outcomes = Event(), [None, OSError("synthetic"), False]  # The last one comes first.

    def count(at: float) -> bool | None:
        outcome = outcomes.pop()
        if isinstance(outcome, OSError):
            raise outcome
        return outcome

    kept = reminders.Reminders(tmp_path / "kitchen.json", str, lambda: False,
                               lambda event, **fields: None, closing,
                               lambda: came + time.monotonic() - began, count)
    kept.due = {f"2027-01-01T00:00:00 once {countdown.WHAT}": came - late}
    Thread(target=kept.run, daemon=True).start()
    while kept.due and time.monotonic() - began < 10:
        time.sleep(0.05)
    closing.set()
    assert not kept.due and 3 - len(outcomes) == tries  # What may have been heard is not repeated.
