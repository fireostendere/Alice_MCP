"""What people at home ask her to remember. All names and things are made up."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice_mcp import notes

KEYS = "Запомни, что ключи от гаража в синей коробке."


class Home:
    """The notes of one home, and somebody who answers her questions."""

    def __init__(self, path: Path) -> None:
        self.path, self.logged = path, list[Any]()
        self.notes = notes.Notes(path, self.log)
        self.asked, self.replies = list[str](), list[str | None]()

    def log(self, event: str, **fields: Any) -> None:
        self.logged.append((event, fields))

    def ask(self, text: str) -> tuple[str, bytes] | None:
        self.asked.append(text)
        reply = self.replies.pop(0)
        return None if reply is None else (reply, b"")

    def __call__(self, *said: str) -> str | None:
        """What she says to the last of these; None if it is somebody else's."""
        for phrase in said:
            work = self.notes.wish(phrase)
            answer = work(self.ask) if work else None
        return answer


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path / "notes.json")


@pytest.mark.parametrize("asked", [
    "где ключи от гаража", "Где ключи?", "где лежат ключи", "где у нас ключи от гаража",
    "где мои ключи", "напомни, где ключи", "напомни мне пожалуйста где ключи от гаража",
    "ты помнишь, где ключи?", "куда мы положили ключи", "где ключ от гаража",
    "что ты помнишь про гараж", "что ты помнишь о ключах", "что ты запомнила про ключи от гаража",
    "что я просил запомнить про гараж", "напомни что я просила запомнить о ключах",
    "что я просил запомнить",
])
def test_what_she_was_asked_to_remember_she_tells(home: Home, asked: str) -> None:
    assert home(KEYS) == "Запомнила."
    assert home(asked) == "Ключи от гаража в синей коробке."


@pytest.mark.parametrize(("said", "asked", "answer"), [
    ("запомни что я положил паспорт в сейф", "где паспорт",
     "Вы просили запомнить: я положил паспорт в сейф."),
    ("запомни, что положила паспорт в сейф", "где мой паспорт",
     "Вы просили запомнить: положила паспорт в сейф."),
    ("Запомни, пожалуйста, что ёлочные игрушки на балконе.", "где елочные игрушки",
     "Ёлочные игрушки на балконе."),
    ("вега запомни что коробка с инструментами стоит под лестницей", "где инструменты",
     "Коробка с инструментами стоит под лестницей."),
    ("запомни что в синей коробке лежат ключи от гаража", "где ключи",
     "В синей коробке лежат ключи от гаража."),
    ("запомни что в синей коробке ключи от гаража", "где ключи",
     "В синей коробке ключи от гаража."),
    ("запомни ключи лежат в ящике", "где ключи", "Ключи лежат в ящике."),
    *(("запомни пароль от вайфая один два три", asked, "Пароль от вайфая один два три.")
      for asked in ("что ты помнишь про вайфай", "какой пароль от вайфая", "пароль от вайфая",
                    "напомни пароль от вайфая", "скажи какой у нас пароль от вайфая")),
    ("Запомни, Вега: мой телефон девять один один.", "что ты помнишь про телефон",
     "Вы просили запомнить: мой телефон девять один один."),
    ("запомни что у мамы день рождения пятого мая", "что ты помнишь про день рождения мамы",
     "У мамы день рождения пятого мая."),
    ("запомни что мама на даче", "где мама", "Мама на даче."),
    ("запомни что у Саши велосипед в подвале", "где велосипед", "У Саши велосипед в подвале."),
    ("запомни что у соседки лежат запасные ключи", "где запасные ключи",
     "У соседки лежат запасные ключи."),
    ("запомни что машина на третьем этаже парковки", "где моя машина",
     "Машина на третьем этаже парковки."),
    ("запомни что очки дома", "где очки", "Очки дома."),
    ("запомни что мойка за углом", "где мойка", "Мойка за углом."),
    ("запомни что я нашёл шарф в шкафу", "где шарф",
     "Вы просили запомнить: я нашёл шарф в шкафу."),
    ("запомни что документы на машину в бардачке", "где документы на машину",
     "Документы на машину в бардачке."),
])
def test_an_answer_is_what_was_said(home: Home, said: str, asked: str, answer: str) -> None:
    assert home(said) == "Запомнила."
    assert home(asked) == answer


@pytest.mark.parametrize(("hour", "said", "asked", "answer"), [
    (16, "запомни что завтра в девять врач", "что ты помнишь про врача",
     "Тридцать первого декабря в девять врач."),
    (16, "Запомни, что на послезавтра билеты в театр.", "что ты помнишь про билеты",
     "Первого января билеты в театр."),
    (16, "запомни что я вчера положил паспорт в сейф", "где паспорт",
     "Вы просили запомнить: я двадцать девятого декабря положил паспорт в сейф."),
    (16, "запомни что машина сегодня у гаража", "где машина",
     "Машина тридцатого декабря у гаража."),
    (1, "запомни что завтра в девять врач", "что ты помнишь про врача",  # Nobody has slept yet.
     "Тридцатого декабря в девять врач."),
])
def test_tomorrow_is_kept_as_a_date(home: Home, monkeypatch: Any, hour: int, said: str,
                                    asked: str, answer: str) -> None:
    monkeypatch.setattr(notes, "datetime", SimpleNamespace(
        now=lambda: datetime(2026, 12, 30, hour)))
    assert home(said) == "Запомнила."
    assert home(asked) == answer


MANY = ["ключи от гаража в синей коробке", "я положил паспорт в сейф", "стоматолог в среду в три",
        "зарядка от телефона в спальне", "у меня аллергия на орехи", "код от домофона сорок пять",
        "машина на третьем этаже парковки", "у мамы день рождения пятого мая",
        "у Саши новый велосипед", "кот в подвале"]


@pytest.fixture
def full(tmp_path: Path) -> Home:
    """One that remembers all of these."""
    path = tmp_path / "notes.json"
    path.write_text(json.dumps(MANY))
    return Home(path)


@pytest.mark.parametrize("asked", [
    "где гараж", "где синяя коробка", "где коробка", "где ключи от машины", "где мой телефон",
    "где сейф", "где стоматолог", "где орехи", "где код от домофона", "где спальня",
    "где находится Хорватия", "где находится парковка", "где купить ключи", "где ближайшая аптека",
    "где", "где я", "где мы", "где это", "где он", "где все", "где пробки", "где моя посылка",
    "куда я положил очки", "куда пойти", "где лежат мои ключи от машины", "где у меня это лежит",
    "где мама", "где велосипед", "где ты была все эти дни", "где кто",
])
def test_a_place_that_no_note_tells_is_asked_of_others(full: Home, asked: str) -> None:
    assert full(asked) is None


@pytest.mark.parametrize("said", [
    "запомни мой голос", "запомни меня", "запомни нового хозяина", "запомни этот день",
    "запомни это", "запомни эту песню", "запомни мои слова", "запомни что я сказал",
    "запомни, что я тебе сейчас скажу", "запомни что ты обещала", "запомни как меня зовут",
    "запомни где стоит машина", "запомни кто стоит у двери",
    "запомни номер этого телефона", "запомни громкость на пять", "запомни яркость света в спальне",
    "запомни меня в этой комнате", "я запомнил что ключи в коробке", "ты запомнила мой голос",
    "напомни мне забрать ключи", "напомни завтра что ключи в коробке", "напомни про ключи",
    "напомни мне про ключи от гаража в девять", "напомни что в магазине", "забудь мой голос",
    "забудь меня", "забудь Сашу", "забудь голос Саши", "забудь таймер", "забудь список покупок",
    "забудь", "забудь всё", "забудь про это", "забудь про него", "забудь что я сказал",
    "забудь про таймер", "забудь про машину и включи свет", "не забудь купить хлеб",
    "не забудь про ключи", "не забудь что ключи в синей коробке", "что ты знаешь про гараж",
    "что ты помнишь про войну", "что ты помнишь обо мне", "кого ты помнишь", "ты меня помнишь",
    "что такое гараж", "запиши что нужен хлеб", "ключи от гаража в синей коробке",
    "что в синей коробке", "расскажи про ключи",
])
def test_what_only_sounds_like_a_note_is_none(full: Home, said: str) -> None:
    assert full(said) is None
    assert json.loads(full.path.read_text()) == MANY


def test_all_of_them_are_told_the_last_one_first(home: Home) -> None:
    assert home("что я просил запомнить") == "Вы пока ничего не просили запомнить."
    home(*(f"запомни что {note}" for note in MANY[:2]))
    for asked in ("что я просил запомнить", "что мы просили тебя запомнить", "что ты запомнила",
                  "что ты помнишь", "расскажи что я просила запомнить"):
        assert home(asked) == ("Вы просили запомнить: я положил паспорт в сейф. "
                               "Ключи от гаража в синей коробке.")


def test_what_lies_somewhere_else_now_is_not_told_from_before(home: Home) -> None:
    home(KEYS, "запомни что ключи от машины на крючке", "запомни что ключи от гаража в ящике")
    assert home("где ключи от гаража") == "Ключи от гаража в ящике."
    assert home("где ключи") == "Ключи от гаража в ящике. Ключи от машины на крючке."
    assert "в синей коробке" in str(home("что я просил запомнить"))  # It is not lost.


def test_one_note_is_forgotten_at_once(full: Home) -> None:
    assert full("Забудь про ключи.") == "Забыла: ключи от гаража в синей коробке."
    assert full("где ключи") is None and full("забудь про ключи") is None
    assert full("забудь, где паспорт") == "Забыла: я положил паспорт в сейф."
    assert full("пожалуйста забудь что машина на третьем этаже") == (
        "Забыла: машина на третьем этаже парковки.")
    assert full("забудь про код от домофона") == "Забыла: код от домофона сорок пять."
    assert full.asked == [] and len(json.loads(full.path.read_text())) == len(MANY) - 4


def test_a_note_may_be_called_one(home: Home) -> None:
    assert home("какие у меня заметки") == home("удали заметку") == notes.NONE
    for said in ("Запиши, что соседка вернула дрель.", "Запиши себе, что соседка вернула дрель",
                 "Сделай заметку: соседка вернула дрель", "заметка соседка вернула дрель"):
        assert home(said) == "Запомнила."
        assert home.notes.kept == ["соседка вернула дрель"]
    assert home("запиши хлеб") is home("запиши соседка вернула дрель") is None
    home(KEYS)
    both = "Ключи от гаража в синей коробке. Соседка вернула дрель."
    for asked in ("какие у меня заметки", "прочитай мои заметки", "заметки", "есть ли заметки"):
        assert home(asked) == both
    assert home("покажи заметку про дрель") == "Соседка вернула дрель."
    assert home("удали заметку про кота") == "Такой заметки нет."
    assert home("удали заметку про дрель") == "Забыла: соседка вернула дрель."
    home.replies = ["да"]
    assert home("удали заметку") == "Забыла." and not home.notes.kept


def test_a_word_may_be_written_otherwise_once(home: Home) -> None:
    home("запомни, что дрель у соседки")
    assert home("где дриэль") == "Дрель у соседки."
    assert home("где драка") is None
    home.replies = ["да"]  # No note is forgotten for a word that it does not have.
    assert home("удали заметку про дриэль") == "Забыла."
    assert home.asked == ["Дрель у соседки. Забыть это?"] and home.notes.kept == []


def test_a_note_about_something_else_is_not_forgotten_by_itself(full: Home) -> None:
    full.replies = ["нет", "да"]
    assert full("забудь про телефон") == "Хорошо, всё помню."
    assert full("забудь про телефон") == "Забыла."
    assert full.asked == ["Зарядка от телефона в спальне. Забыть это?"] * 2
    assert json.loads(full.path.read_text()) == [note for note in MANY if "телефон" not in note]


@pytest.mark.parametrize(("reply", "answer", "left"), [
    ("да", "Забыла.", []), ("да, забудь", "Забыла.", []),
    ("от машины", "Забыла: ключи от машины на крючке.", ["ключи от гаража в синей коробке"]),
    ("нет", "Хорошо, всё помню.", None), ("давай не надо", "Хорошо, всё помню.", None),
    ("", "Хорошо, всё помню.", None), (None, "", None),
])
def test_of_several_notes_she_asks_which(home: Home, reply: str | None, answer: str,
                                         left: list[str] | None) -> None:
    both = ["ключи от гаража в синей коробке", "ключи от машины на крючке"]
    home(*(f"запомни что {note}" for note in both))
    home.replies = [reply]
    assert home("забудь про ключи") == answer
    assert home.asked == ["Ключи от машины на крючке. Ключи от гаража в синей коробке. "
                          "Забыть всё это?"]
    assert json.loads(home.path.read_text()) == (both if left is None else left)


@pytest.mark.parametrize("said", [
    "забудь всё, что я просил запомнить", "забудь все что ты запомнила", "забудь все заметки",
    "забудь все что я просила тебя запомнить", "забудь все что помнишь"])
def test_everything_is_forgotten_only_after_a_yes(home: Home, said: str) -> None:
    assert home(said) == "Вы пока ничего не просили запомнить." and home.asked == []
    home(KEYS)
    home.replies = ["нет", "ну давай не надо", "", None, "Да, конечно."]
    assert [home(said) for _ in range(5)] == [*["Хорошо, всё помню."] * 3, "", "Всё забыла."]
    assert home.asked == ["Точно забыть всё, что вы просили запомнить?"] * 5
    assert home("что я просил запомнить") == "Вы пока ничего не просили запомнить."


def test_they_outlive_a_restart_and_nobody_else_may_read_them(home: Home) -> None:
    home(KEYS)
    assert home.path.stat().st_mode & 0o777 == 0o600
    again = Home(home.path)
    assert again("где ключи") == "Ключи от гаража в синей коробке."
    assert again.logged == home.logged == []
    home.path.write_text("[\"ключи")
    broken = Home(home.path)
    assert broken.logged == [("unreadable", {"file": "notes.json"})]
    assert broken(KEYS) == "Запомнила."  # What was in there is not lost by that.
    assert home.path.with_suffix(".unreadable").read_text() == "[\"ключи"


def test_what_cannot_be_saved_she_does_not_promise(tmp_path: Path) -> None:
    home = Home(tmp_path / "none" / "notes.json")
    assert home(KEYS) == "Не получилось сохранить, я этого не запомнила."
    assert home("где ключи") is None
    assert home.logged == [("not saved", {"file": "notes.json"})]


def test_she_asks_for_what_was_left_out(home: Home) -> None:
    home.replies = ["ключи в коробке", "Что очки на полке", "", None]
    assert home("Запомни.") == home("запомни, что") == "Запомнила."
    assert home.asked == ["Что запомнить?"] * 2
    assert home("где ключи") == "Ключи в коробке." and home("где очки") == "Очки на полке."
    assert (home("запомни"), home("запомни")) == ("Ничего не запомнила.", "")


def test_there_is_an_end_to_what_she_remembers(home: Home, monkeypatch: Any) -> None:
    monkeypatch.setattr(notes, "MOST", 2)
    assert [home(f"запомни что {note}") for note in MANY[:3]] == [
        "Запомнила.", "Запомнила.", "Я помню уже слишком много. Скажите, что из этого забыть."]
    assert home("где ключи") == "Ключи от гаража в синей коробке."
