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

from alice_mcp import alarms

NONE = "На этой станции будильников нет."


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
        self.alarms = self.started()

    def started(self) -> alarms.Alarms:
        """The program after a (re)start: only the file is left of the one before."""
        return alarms.Alarms(self.path, self.play, lambda: self.silenced.append(len(self.rung)),
                             self.ready, self.hear,
                             lambda: self.talking,
                             lambda event, **fields: self.logged.append(event), self.closing,
                             now=lambda: self.wall)

    @contextlib.contextmanager
    def ready(self) -> Iterator[None]:
        self.attentive.append(True)
        yield
        self.attentive.append(False)

    def play(self, seconds: float | None) -> None:
        self.rung.append(seconds)
        if self.broken:
            raise BrokenPipeError

    def hear(self) -> str:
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


def until(done: Callable[[], object]) -> None:
    deadline = time.monotonic() + 5
    while not done():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.01)


@pytest.fixture
def station(tmp_path: Path, monkeypatch: Any) -> Iterator[Station]:
    monkeypatch.setattr(alarms, "PAUSE_S", 0.05)
    station = Station(tmp_path / "kitchen.json")
    yield station
    station.closing.set()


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
    assert alarms.clock(said.split()) == time_of_day


@pytest.mark.parametrize(("said", "answer"), [
    ("поставь будильник на семь утра", "Будильник на завтра, семь утра."),
    ("разбуди меня в половине восьмого", "Будильник на завтра, семь тридцать утра."),
    ("Поставь, пожалуйста, будильник на 7:05!", "Будильник на завтра, семь ноль пять утра."),
    ("разбуди меня завтра в час дня", "Будильник на завтра, час дня."),
    ("будильник на двадцать три сорок", "Будильник на сегодня, одиннадцать сорок вечера."),
    ("разбуди меня завтра в двадцать три", "Будильник на завтра, одиннадцать вечера."),
    ("поставь на семь утра будильник", "Будильник на завтра, семь утра."),
    ("поставь будильник", None), ("поставь будильник через двадцать минут", None),
    ("поставь будильник на семь утра каждый день", None),
    ("не ставь будильник на семь", None), ("разбуди меня в понедельник в семь", None),
    ("включи свет и поставь будильник на семь", None)])
def test_an_alarm_is_set_only_if_every_word_was_understood(
    station: Station, said: str, answer: str | None,
) -> None:
    assert station.say(said) == (answer or alarms.HINT)
    assert len(station.alarms.due) == (answer is not None)


def test_at_night_tomorrow_is_still_this_morning(station: Station) -> None:
    station.at(0, 30, day=24)
    assert station.say("разбуди меня завтра в семь") == "Будильник на сегодня, семь утра."
    station.at(5, 0, day=25)
    assert station.say("разбуди меня завтра в семь") == "Будильник на завтра, семь утра."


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
    both = "Стоит: завтра, семь утра; завтра, восемь утра."
    assert station.say("на какое время стоит будильник") == both
    assert station.say("отмени будильник") == (
        both + " Скажите, какой отменить, или: отмени все будильники.")
    assert station.say("отмени будильник на девять") == "Такого будильника нет. " + both
    assert station.say("отмени тот будильник") == alarms.HINT and len(station.alarms.due) == 2
    assert station.say("удали будильник на семь утра") == "Отменён будильник на завтра, семь утра."
    assert station.say("отмени будильник") == "Отменён будильник на завтра, восемь утра."
    station.say("поставь будильник на семь")
    station.say("поставь будильник на восемь")
    assert station.say("отмени все будильники") == "Все будильники отменены."
    assert station.started().due == {}


@pytest.mark.parametrize("said", [
    "стоп", "хватит", "поставь таймер на пять минут", "отмени таймер", "включи свет", ""])
def test_everything_else_is_left_to_the_hub(station: Station, said: str) -> None:
    station.say("поставь будильник на семь")
    assert station.alarms.said(said) is None
    assert len(station.alarms.due) == 1


def test_only_what_is_on_disk_is_called_set(station: Station) -> None:
    station.path = station.path.parent / "gone" / "kitchen.json"
    station.alarms = station.started()
    assert station.say("разбуди меня в семь") == "Не могу сохранить будильник, он не поставлен."
    assert station.alarms.due == {} and station.logged[0] == "not saved"
    station.alarms.timer("timer-started", {"id": "a", "total_seconds": 60})
    assert set(station.alarms.due) == {"a"}  # A timer rings all the same.


def test_timers_follow_the_hub(station: Station) -> None:
    due = station.alarms
    due.timer("timer-started", {"id": "a", "total_seconds": 60, "name": "synthetic"})
    due.timer("timer-started", {"id": "b", "total_seconds": 600})
    assert due.due == {"a": station.wall + 62, "b": station.wall + 602}
    due.timer("timer-updated", {"id": "a", "is_active": False, "total_seconds": 30})
    assert set(due.due) == {"b"}  # Paused.
    station.wall += 1000
    due.timer("timer-updated", {"id": "a", "is_active": True, "total_seconds": 30})
    assert due.due["a"] == station.wall + 32
    due.timer("timer-cancelled", {"id": "b"})
    assert station.started().due == {"a": station.wall + 32}
    assert not due.ringing
    due.timer("timer-finished", {"id": "a"})
    due.timer("timer-finished", {"id": "begun before this program"})
    assert due.ringing and len(due.due) == 2


@pytest.mark.parametrize("bad", [
    {"id": 1, "total_seconds": 1}, {"id": "a", "total_seconds": -1},
    {"id": "a", "total_seconds": "1"}, {"id": "a", "total_seconds": True},
    {"id": "a", "total_seconds": 10**9}])
def test_nonsense_from_the_port_is_refused(station: Station, bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        station.alarms.timer("timer-started", bad)
    for number in range(alarms.MOST):
        station.alarms.timer("timer-started", {"id": str(number), "total_seconds": 9})
    with pytest.raises(ValueError):
        station.alarms.timer("timer-started", {"id": "one more", "total_seconds": 9})
    station.alarms.timer("timer-finished", {"id": "7"})
    assert station.alarms.ringing


def test_a_restart_loses_nothing_that_can_still_ring(station: Station) -> None:
    station.say("разбуди меня в семь")
    station.alarms.timer("timer-started", {"id": "a", "total_seconds": 60})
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
    # One more may have begun before the recognizer answered.
    assert 3 <= len(station.rung) <= 4 and station.logged == ["ringing", "stopped"]
    assert station.silenced == [len(station.rung)]
    assert len(station.started().due) == 1  # The one at eight still stands.


@pytest.mark.parametrize("said", [
    "стоп", "сток", "Вега, стоп.", "хватит", "ну всё, хватит", "выключи", "vega выключи",
    "выключи будильник", "отмени таймер", "останови сигнал"])
def test_what_ends_a_ring(station: Station, said: str) -> None:
    station.alarms.timer("timer-finished", {"id": "a"})
    assert station.say(said) == "" and not station.alarms.ringing
    assert station.say("стоп") == ""  # The same word, once more through the hub.


@pytest.mark.parametrize("said", [
    "да", "", "выключи свет", "вега выключи свет на кухне", "сколько времени", "стопка",
    "остановка"])
def test_what_does_not_end_a_ring(station: Station, said: str) -> None:
    station.alarms.timer("timer-finished", {"id": "a"})
    assert station.alarms.said(said) is None and station.alarms.ringing


def test_stop_belongs_to_the_hub_again_soon_after_a_ring(
    station: Station, monkeypatch: Any,
) -> None:
    station.alarms.timer("timer-finished", {"id": "a"})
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
    assert station.attentive == [True, False] and 2 <= rung <= 3
    station.alarms.timer("timer-started", {"id": "a", "total_seconds": 5})
    until(lambda: len(station.attentive) > 2)
    station.alarms.timer("timer-cancelled", {"id": "a"})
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
    station.alarms.timer("timer-finished", {"id": "a"})
    rung = len(station.rung)
    until(lambda: len(station.rung) > rung + 1)
    assert station.rung[-1] is None


def test_it_never_rings_for_ever(station: Station, monkeypatch: Any) -> None:
    monkeypatch.setattr(alarms, "RING_S", 0.3)
    station.alarms.timer("timer-finished", {"id": "a"})
    station.run()
    until(lambda: json.loads(station.path.read_text()) == {})
    assert station.rung and station.logged == ["ringing", "nobody stopped it"]


def test_a_failing_player_or_recognizer_does_not_end_a_ring(station: Station) -> None:
    station.broken = True
    station.alarms.timer("timer-finished", {"id": "a"})
    station.run()
    until(lambda: len(station.rung) > 2)
    station.broken = False
    station.heard = [TimeoutError(), OSError(), "хватит"]
    until(lambda: not station.alarms.ringing)


def test_the_next_ring_does_not_wait_for_a_slow_recognizer(station: Station) -> None:
    answers = threading.Event()
    station.alarms.hear = lambda: "выключи будильник" if answers.wait(5) else ""
    station.alarms.timer("timer-finished", {"id": "a"})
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
    station.alarms.timer("timer-finished", {"id": "a"})
    station.run()
    time.sleep(0.9)  # On a Mini 1 that plays music the card is taken, and it ends at once.
    assert 3 <= len(station.rung) <= 5


def test_a_ring_waits_for_a_phrase_but_not_for_ever(station: Station, monkeypatch: Any) -> None:
    monkeypatch.setattr(alarms, "PHRASE_S", 0.4)
    station.talking = True
    station.alarms.timer("timer-finished", {"id": "a"})
    station.run()
    until(lambda: station.rung)
    time.sleep(0.2)
    assert len(station.rung) == 1
    until(lambda: len(station.rung) > 1)  # Stuck, that flag must not silence an alarm.
