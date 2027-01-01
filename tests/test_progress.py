from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from alice_mcp import progress, wishes

NOW = datetime(2026, 12, 30, 18, 2, 7, 250000)
LEARNS = "Готово семьдесят процентов, закончится около девяти вечера."
WORK = "Работают двое: один проверяет плату, другой разбирает архив."


class Home:
    """The file that somebody else writes, and what is said at home."""

    def __init__(self, folder: Path) -> None:
        self.source, self.now, self.told = folder / "status.json", NOW, list[str]()
        self.logged: list[str] = []
        self.path = folder / "progress.json"
        self.start()

    def start(self) -> None:
        self.progress = progress.Progress(
            self.source, self.path, self.told.append,
            lambda event, **more: self.logged.append(f"{event} {more}"), threading.Event(),
            now=lambda: self.now)

    def writes(self, *subjects: dict[str, Any], at: str = "2026-12-30T18:00:00") -> None:
        self.source.write_text(json.dumps({"at": at, "subjects": subjects}, ensure_ascii=False))

    def says(self, words: str) -> str | None:
        answer = self.progress.wish(wishes.plain(words))
        return answer and answer()


@pytest.fixture
def home(tmp_path: Path) -> Home:
    home = Home(tmp_path)
    home.writes({"name": "обучение", "also": ["тренировка модели"], "text": LEARNS, "done": False},
                {"name": "агенты", "text": WORK})
    return home


@pytest.mark.parametrize("words", [
    "как там обучение", "как идет обучение", "что с обучением", "обучение уже закончилось",
    "когда закончится обучение", "сколько осталось до конца обучения", "готово ли обучение",
    "на сколько процентов готово обучение", "какие новости по обучению", "обучение не упало",
    "узнай как там обучение", "как там тренировка модели", "все ли в порядке с обучением",
    "долго еще обучение", "обучение еще долго", "долго ли еще будет обучение"])
def test_what_somebody_else_has_written_is_said(home: Home, words: str) -> None:
    assert home.says(words) == LEARNS


@pytest.mark.parametrize("words", [
    "что делают агенты", "как дела у агентов", "чем заняты наши агенты", "статус агентов",
    "агенты еще работают", "сколько агентов сейчас работает", "доложи что с агентами"])
def test_everything_in_it_has_its_own_name(home: Home, words: str) -> None:
    assert home.says(words) == WORK


@pytest.mark.parametrize("words", [
    "что такое обучение", "расскажи про обучение", "как закончить обучение", "обучение",
    "когда обучение", "когда закончится моя тренировка", "сколько стоит обучение",
    "напомни про обучение завтра", "запиши обучение на завтра в семь", "как дела", "что нового",
    "кто такие агенты", "как называется фильм про агентов", "как там погода",
    "сколько осталось печатать", "когда закончится дождь", "какой статус у заказа"])
def test_other_questions_are_not_about_that(home: Home, words: str) -> None:
    assert home.says(words) is None


def test_all_of_it_is_told_at_once(home: Home) -> None:
    assert home.says("доложи обстановку") == home.says("доложи") == f"{LEARNS} {WORK}"


@pytest.mark.parametrize("at, said", [
    ("2026-12-30T17:02:08", ""), ("2026-12-30T14:50:00", "В два пятьдесят дня было так. "),
    ("2026-12-29T20:31:00", "Вчера в восемь тридцать одну вечера было так. "),
    ("2026-12-27T20:31:00", "27 декабря было так. ")])
def test_what_is_old_is_told_with_its_time(home: Home, at: str, said: str) -> None:
    home.writes({"name": "обучение", "text": LEARNS}, at=at)
    assert home.says("как там обучение") == said + LEARNS


def test_the_time_may_be_that_of_another_place(home: Home) -> None:
    at = datetime(2026, 12, 30, 14, 50).astimezone().astimezone(
        progress.datetime.fromisoformat("2026-12-30T14:50:00+09:00").tzinfo)
    home.writes({"name": "обучение", "text": LEARNS}, at=at.isoformat())
    assert home.says("как там обучение") == f"В два пятьдесят дня было так. {LEARNS}"


def test_what_is_done_is_told_once(home: Home) -> None:
    done = {"name": "обучение", "text": "Обучение закончилось.", "done": True}

    def looks() -> list[str]:
        home.progress.note(home.progress.look())
        told = home.told[:]
        home.told.clear()
        return told

    assert looks() == []
    home.writes(done, {"name": "агенты", "text": WORK})
    assert looks() == ["Обучение закончилось."]
    assert looks() == []
    home.start()  # Nor after a restart.
    assert looks() == []
    assert "закончилось" not in str(home.logged)
    home.source.unlink()
    assert looks() == []
    home.writes(done, {"name": "агенты", "text": "Агенты всё сделали.", "done": True})
    assert looks() == ["Агенты всё сделали."]
    home.writes({"name": "обучение", "text": LEARNS})  # It has begun anew.
    assert looks() == []
    home.writes(done)
    assert looks() == ["Обучение закончилось."]


@pytest.mark.parametrize("written", [
    "", "[]", "{", '{"at": "gestern", "subjects": []}', '{"at": "2026-12-30", "subjects": [1]}',
    '{"at": "2026-12-30T18:00", "subjects": [{"name": 1, "text": "а"}]}', "\udcff"])
def test_a_file_that_makes_no_sense_is_none(home: Home, written: str) -> None:
    home.source.write_bytes(written.encode(errors="surrogateescape"))
    assert home.says("как там обучение") is None
    home.progress.note(home.progress.look())
    assert home.told == []


def test_no_more_is_said_than_somebody_listens_to(home: Home) -> None:
    home.writes({"name": "обучение", "text": "Слово \n" * 1000})
    assert home.says("как там обучение") == ("Слово " * 1000)[:progress.LONGEST]
